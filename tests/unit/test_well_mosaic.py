"""``WellMosaics``: the scan's frames placed in each well's canvas as they come (m5 §30.11, #927).

No stand and no Panel. A plan of two wells of the 96-well plate is built by hand, with a
camera turned 30 degrees and mirrored, and the frames are handed in as the scan hands them
(``ShownFrame``). Expected values are written out here, never read back from the code under
test (FM-124). The placement's accuracy on the simulated cells is ``test_well_mosaic_demo``'s.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PIL import Image

import smc.ui.well_mosaic as well_mosaic_mod
from smc.data.draw import UNPLACED_GREY
from smc.plugins.api import ShownFrame
from smc.plugins.geometry import Matrix2, footprint
from smc.plugins.scan_plan.algorithm import plan_fields
from smc.plugins.slots import PlannedField, PlateResult, ScanPlanResult, well_geometry
from smc.run import MosaicField, RunDocument, RunDocumentError, WellMosaicRecord
from smc.run import files as run_files
from smc.run.files import AtomicWriteError
from smc.ui.plate_drawing import MapFlips
from smc.ui.well_mosaic import (
    MISSING_COLOUR,
    WellMosaics,
    WellPicture,
    drawn_grey,
    drawn_point,
    field_of,
    frame_tilt_deg,
    missing_boxes,
    picture_point,
    read_field,
    words_of,
)

SHAPE = (60, 80)
PIXEL_UM = 5.0
TOKEN = "0123456789ab"
FLIPS = [
    MapFlips(x=False, y=False),
    MapFlips(x=True),
    MapFlips(y=True),
    MapFlips(True, True),
]
LOGGER = "smc.ui.well_mosaic"
#: What the restart says once of B3's PNG, held at its first read (the error is built by the test).
REFUSED_B3 = "the recorded mosaic of B3 could not be read back: Permission denied"


def _said(caplog: pytest.LogCaptureFixture) -> list[str]:
    """The lines the mosaic's own logger wrote, at any level the test lets through, and no other logger's.

    ``caplog.records`` holds every record of every logger of the call phase, and the root
    is left at DEBUG once a core was opened in the process (pymmcore-plus): the stats line a
    Bokeh server writes every 15 s (``bokeh.server.tornado``, three DEBUG records) fell into
    the count of a test of this module on the Windows py3.11 nightly (#1053: 4 where 1 was
    expected). The claim of these tests is the mosaic's lines (FM-178), a DEBUG one too (a
    read that a loop repeats wrote one per failure, FM-178), so the name is the filter and
    each test sets its logger's level to the lowest line it means to see.
    """
    return [r.getMessage() for r in caplog.records if r.name == LOGGER]


def _stray(level: int, text: str) -> None:
    """A record of another logger: what a library, or a server of another test, writes in the window of the running one."""
    logging.getLogger("stray.library").log(level, text)


def _camera(rotation_deg: float = 30.0, mirrored: bool = True) -> Matrix2:
    """``ps * R(theta) * diag(1, f)``, ``f`` -1 for the upright camera (geometry.py's convention)."""
    c, s = math.cos(math.radians(rotation_deg)), math.sin(math.radians(rotation_deg))
    f = 1.0 if mirrored else -1.0
    return (
        (PIXEL_UM * c, -PIXEL_UM * s * f),
        (PIXEL_UM * s, PIXEL_UM * c * f),
    )


def _plan(
    *,
    wells: tuple[str, ...] = ("B2", "B3"),
    offsets_um: tuple[float, ...] = (-450.0, -150.0, 150.0, 450.0),
    rows_um: tuple[float, ...] = (0.0,),
    matrix: Matrix2 | None = None,
) -> ScanPlanResult:
    """Two wells of the 96-well plate, rows of overlapping fields along X in each (400 x 300 um frames).

    ``rows_um`` are the rows' Y offsets from the well's centre: one row on the centre's line
    by default. A test of a flip needs rows off that line: a vertical flip maps the middle
    row of the canvas onto itself, and a field on it cannot tell the flip from none (FM-73).
    """
    matrix = _camera() if matrix is None else matrix
    plate = PlateResult(
        plate="96-well",
        a1_center_xy_um=(14380.0, 11240.0),
        rotation_deg=0.0,
        method="seed",
        residual_um=None,
        scale_error=None,
        n_refs=0,
    )
    plate_plan, _ = plan_fields(
        plate,
        list(wells),
        fov_um=(400.0, 300.0),
        footprint_of=lambda x, y: footprint(x, y, matrix=matrix, image_shape_px=SHAPE),
        rows=1,
        columns=1,
        overlap=0.0,
        clip_to_well=False,
    )
    fields: list[PlannedField] = []
    for well in wells:
        centre = well_geometry(plate_plan, well).center_um
        for k, (dy, dx) in enumerate((dy, dx) for dy in rows_um for dx in offsets_um):
            fields.append(
                PlannedField(
                    well=well,
                    index=k,
                    name=f"{well}_{k:04d}",
                    x_um=centre[0] + dx,
                    y_um=centre[1] + dy,
                )
            )
    return ScanPlanResult(
        plate_plan=plate_plan,
        wells=wells,
        objective="2-Plan Fluor 10x",
        pixel_size_um=PIXEL_UM,
        matrix_um_per_px=matrix,
        matrix_source="parameter",
        image_shape_px=SHAPE,
        fov_um=(400.0, 300.0),
        overlap=0.0,
        rows=len(rows_um),
        columns=len(offsets_um),
        fields=tuple(fields),
        estimate_s=None,
    )


def _shown(
    plan: ScanPlanResult,
    name: str,
    *,
    value: int = 1000,
    file: str | None = None,
    **overrides: Any,
) -> ShownFrame:
    """The frame of field ``name``: all its pixels ``value``, at the plan's position, with a file as the scan names it."""
    field = next(f for f in plan.fields if f.name == name)
    given: dict[str, Any] = {
        "plugin": "scan",
        "image": np.full(SHAPE, value, dtype=np.uint16),
        "xy_um": (field.x_um, field.y_um),
        "label": name,
        "taken_utc": datetime(2026, 12, 9, 9, 30, tzinfo=timezone.utc),
        "file": f"scan/{TOKEN}/{field.well}/{name}.tif" if file is None else file,
    }
    return ShownFrame(**{**given, **overrides})


def _feed(
    mosaics: WellMosaics,
    plan: ScanPlanResult,
    wells: tuple[str, ...],
    *,
    skip: tuple[str, ...] = (),
) -> None:
    """Every field of ``wells`` but ``skip``, in the scan's order, each a brighter frame than the one before."""
    for k, field in enumerate(f for f in plan.fields if f.well in wells):
        if field.name not in skip:
            mosaics.put(_shown(plan, field.name, value=1000 + 100 * k))


def _builder(
    tmp_path: Path, plan: ScanPlanResult | None = None, *, max_px: int = 400
) -> tuple[WellMosaics, ScanPlanResult]:
    plan = _plan() if plan is None else plan
    return WellMosaics(tmp_path, plan, max_px=max_px), plan


# --- the builder ------------------------------------------------------------------------


def test_the_first_frame_of_the_next_well_finishes_the_last_as_eight_bits(
    tmp_path: Path,
) -> None:
    mosaics, plan = _builder(tmp_path)
    assert (mosaics.wells(), mosaics.imaging(), mosaics.ended()) == (
        (),
        None,
        "running",
    )

    _feed(mosaics, plan, ("B2",))
    first = mosaics.picture("B2")
    assert first is not None
    assert (first.imaging, first.placed, first.planned, first.missing) == (
        True,
        4,
        4,
        (),
    )
    assert mosaics.imaging() == "B2"

    mosaics.put(_shown(plan, "B3_0000"))
    assert mosaics.wells() == ("B2", "B3")
    assert mosaics.imaging() == "B3"
    done, imaged = mosaics.picture("B2"), mosaics.picture("B3")
    assert done is not None
    assert imaged is not None
    assert (done.imaging, imaged.imaging) == (False, True)
    # Eight bits, kept as the picture: the float canvas is gone (D40), and a view cannot edit it.
    assert done.grey.dtype == np.uint8
    assert not done.grey.flags.writeable
    assert mosaics._states["B2"].mosaic is None
    assert mosaics._states["B3"].mosaic is not None
    # Stretched once: the same array every time it is asked for.
    again = mosaics.picture("B2")
    assert again is not None
    assert again.grey is done.grey
    assert mosaics.picture("B9") is None


def test_the_well_is_the_registered_wells_canvas_and_the_frames_are_placed_in_it(
    tmp_path: Path,
) -> None:
    mosaics, plan = _builder(tmp_path)
    _feed(mosaics, plan, ("B2",))
    picture = mosaics.picture("B2")
    assert picture is not None
    geometry = well_geometry(plan.plate_plan, "B2")
    canvas = picture.canvas
    # The canvas is the well's bounding box plus 2 %, whatever the frames did (FM-136).
    half = geometry.size_um[0] / 2.0 * 1.02
    assert canvas.x_min_um == pytest.approx(geometry.center_um[0] - half)
    assert canvas.y_max_um == pytest.approx(geometry.center_um[1] + half)
    assert picture.grey.shape == (canvas.height_px, canvas.width_px)
    # Where a field's centre is, its value is drawn; far from every field the grey is unplaced.
    col, row = canvas.px_of(plan.fields[0].x_um, plan.fields[0].y_um)
    assert picture.grey[round(row), round(col)] != UNPLACED_GREY
    assert picture.grey[0, 0] == UNPLACED_GREY
    assert picture.grey[-1, -1] == UNPLACED_GREY


def test_a_frame_with_no_position_is_placed_where_the_plan_puts_its_field(
    tmp_path: Path,
) -> None:
    mosaics, plan = _builder(tmp_path)
    mosaics.put(_shown(plan, "B2_0001", xy_um=None))
    picture = mosaics.picture("B2")
    assert picture is not None
    field = plan.fields[1]
    col, row = picture.canvas.px_of(field.x_um, field.y_um)
    assert picture.grey[round(row), round(col)] != UNPLACED_GREY
    placed = mosaics._states["B2"].placed["B2_0001"]
    assert (placed.x_um, placed.y_um) == (field.x_um, field.y_um)


def test_a_frame_not_in_the_plan_of_another_shape_or_of_a_finished_well_is_dropped_and_its_field_missing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    mosaics, plan = _builder(tmp_path)
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    _feed(mosaics, plan, ("B2",), skip=("B2_0002",))
    mosaics.put(_shown(plan, "B3_0000"))  # B2 is finished from here
    assert mosaics.dropped == 0
    _stray(logging.WARNING, "another logger's warning, in the window of the test")

    mosaics.put(_shown(plan, "B2_0002", label="Z9_0000"))  # not a field of the plan
    # A frame of a finished well, even a field it was missing: the scan visits each well once.
    mosaics.put(_shown(plan, "B2_0002"))
    assert mosaics.dropped == 2
    # A dropped frame did not open a well, finish one or place anything.
    assert mosaics.wells() == ("B2", "B3")
    assert mosaics.imaging() == "B3"
    done = mosaics.picture("B2")
    assert done is not None
    assert done.placed == 3
    assert [f.name for f in done.missing] == ["B2_0002"]
    # Said once, never per frame (FM-62, FM-178).
    (warned,) = _said(caplog)
    assert "Z9_0000" in warned


@pytest.mark.parametrize(
    "bad",
    [
        {"image": np.zeros((60, 80, 3), dtype=np.uint16)},  # not 2-D
        {"image": np.zeros((80, 60), dtype=np.uint16)},  # another shape than the plan's
        {"image": np.zeros((60,), dtype=np.uint16)},  # one-dimensional
        {"image": np.full(SHAPE, "x")},  # not numbers
        {"image": [[1, 2], [3, 4]]},  # not an array
        {"image": np.full(SHAPE, math.nan, dtype=np.float32)},  # not finite
        {"image": np.full(SHAPE, math.inf, dtype=np.float64)},
        {"xy_um": (math.nan, 0.0)},  # a readback that is not a number, either axis
        {"xy_um": (0.0, math.nan)},
        {"xy_um": (math.inf, 0.0)},
        {"xy_um": (0.0, -math.inf)},
    ],
    ids=[
        "3-d",
        "other-shape",
        "1-d",
        "text",
        "list",
        "nan-pixels",
        "inf-pixels",
        "nan-x",
        "nan-y",
        "inf-x",
        "inf-y",
    ],
)
def test_a_malformed_frame_of_the_well_being_imaged_is_dropped_and_counted_and_places_nothing(
    tmp_path: Path, bad: dict[str, Any]
) -> None:
    # The frame is for a field of the well being imaged, so that nothing but the validity guard
    # can refuse it (a finished well's drop would answer the same way, FM-208).
    mosaics, plan = _builder(tmp_path)
    mosaics.put(_shown(plan, "B3_0000"))
    assert mosaics.count("B3") == (1, True)

    mosaics.put(_shown(plan, "B3_0001", **bad))

    assert mosaics.dropped == 1
    assert mosaics.count("B3") == (1, True)
    assert (mosaics.wells(), mosaics.imaging()) == (("B3",), "B3")
    picture = mosaics.picture("B3")
    assert picture is not None
    assert picture.placed == 1
    # The field is still to come, and a good frame of it is placed: the guard keeps no state.
    mosaics.put(_shown(plan, "B3_0001"))
    assert mosaics.count("B3") == (2, True)


def test_a_finite_float_frame_of_the_plans_shape_is_placed(tmp_path: Path) -> None:
    # The positive control of the guard above: a float32 frame is a frame (a camera that
    # delivers floats), and only the non-finite ones are refused.
    mosaics, plan = _builder(tmp_path)

    mosaics.put(_shown(plan, "B3_0000", image=np.full(SHAPE, 12.5, dtype=np.float32)))

    assert mosaics.dropped == 0
    assert mosaics.count("B3") == (1, True)


def test_a_frame_is_placed_at_its_readback_and_not_at_the_plans_position(
    tmp_path: Path,
) -> None:
    # The stage does not land on its target: the frame is where the stage read it, the field's
    # record, the picture and a click say so (D39). 300 um along the frame's long axis (turned
    # 30 degrees) is beyond its 200 um half length, so the plan's point is off the frame.
    mosaics, plan = _builder(tmp_path, _plan(offsets_um=(0.0,)))
    field = plan.fields[0]
    c, s = math.cos(math.radians(30.0)), math.sin(math.radians(30.0))
    read = (field.x_um + 300.0 * c, field.y_um + 300.0 * s)

    mosaics.put(_shown(plan, field.name, xy_um=read))

    picture = mosaics.picture("B2")
    assert picture is not None
    canvas = picture.canvas
    col, row = canvas.px_of(*read)
    assert picture.grey[round(row), round(col)] != UNPLACED_GREY
    col, row = canvas.px_of(field.x_um, field.y_um)
    assert picture.grey[round(row), round(col)] == UNPLACED_GREY
    placed = mosaics._states["B2"].placed[field.name]
    assert (placed.x_um, placed.y_um) == read
    found = mosaics.field_at("B2", *read)
    assert found is not None
    assert found.name == field.name
    assert mosaics.field_at("B2", field.x_um, field.y_um) is None


def test_a_finished_wells_missing_fields_are_the_plans_that_never_arrived_and_none_while_imaged(
    tmp_path: Path,
) -> None:
    mosaics, plan = _builder(tmp_path)
    _feed(mosaics, plan, ("B2",), skip=("B2_0001", "B2_0003"))
    while_imaged = mosaics.picture("B2")
    assert while_imaged is not None
    # A field not there yet is not missing while the well is imaged.
    assert (while_imaged.placed, while_imaged.planned, while_imaged.missing) == (
        2,
        4,
        (),
    )

    mosaics.put(_shown(plan, "B3_0000"))
    finished = mosaics.picture("B2")
    assert finished is not None
    assert (finished.placed, finished.planned) == (2, 4)
    # Where the plan puts them, in the plan's order, with no file.
    assert [(f.name, f.x_um, f.y_um, f.file) for f in finished.missing] == [
        (field.name, field.x_um, field.y_um, "")
        for field in plan.fields
        if field.name in ("B2_0001", "B2_0003")
    ]
    assert finished.matrix_um_per_px == plan.matrix_um_per_px
    assert finished.image_shape_px == SHAPE


def test_a_camera_that_cannot_place_a_frame_raises_and_leaves_the_state_as_it_was(
    tmp_path: Path,
) -> None:
    plan = _plan(matrix=((0.0, 0.0), (0.0, 0.0)))
    mosaics = WellMosaics(tmp_path, plan, max_px=400)
    # The scan's own fault, not a frame's: the runner's listener guard drops the listener.
    with pytest.raises(ValueError, match="cannot be inverted"):
        mosaics.put(_shown(plan, "B2_0000"))
    # Nothing was opened by the frame that could not be placed.
    assert (mosaics.wells(), mosaics.imaging(), mosaics.dropped) == ((), None, 0)


# --- clicks and boxes -------------------------------------------------------------------


def test_field_at_takes_the_last_placed_of_two_overlapping_fields_and_none_off_every_field(
    tmp_path: Path,
) -> None:
    mosaics, plan = _builder(tmp_path)
    _feed(mosaics, plan, ("B2",))
    first, second = (
        plan.fields[1],
        plan.fields[2],
    )  # 300 um apart, 400 um wide: they overlap
    middle = ((first.x_um + second.x_um) / 2.0, first.y_um)
    # On both frames: the later one is drawn over the earlier, so it is the one a click opens.
    found = mosaics.field_at("B2", *middle)
    assert found is not None
    assert (found.name, found.file) == ("B2_0002", f"scan/{TOKEN}/B2/B2_0002.tif")
    # On the first only: 150 um from its centre one way, 250 from the next one's.
    only_first = mosaics.field_at("B2", first.x_um - 150.0, first.y_um)
    assert only_first is not None
    assert only_first.name == "B2_0001"
    # Off every field, in another well, and in a well that has no picture.
    assert mosaics.field_at("B2", first.x_um + 2000.0, first.y_um) is None
    assert mosaics.field_at("B3", *middle) is None
    assert mosaics.field_at("Z9", *middle) is None


def test_field_at_uses_the_frames_edge_and_not_a_circle_around_its_centre(
    tmp_path: Path,
) -> None:
    # A camera turned 30 degrees: the frame is a rotated 400 x 300 um rectangle. A point
    # 190 um from the centre along the frame's long side is on it, along its short side it
    # is not (the half-pixel bound is the footprint's own edge).
    mosaics, plan = _builder(tmp_path, _plan(offsets_um=(0.0,)))
    field = plan.fields[0]
    c, s = math.cos(math.radians(30.0)), math.sin(math.radians(30.0))
    along_long = (field.x_um + 190.0 * c, field.y_um + 190.0 * s)
    along_short = (field.x_um - 190.0 * s, field.y_um + 190.0 * c)
    mosaics.put(_shown(plan, field.name))
    assert mosaics.field_at("B2", *along_long) is not None
    assert mosaics.field_at("B2", *along_short) is None


def test_field_of_a_record_is_field_at_of_the_live_mosaic(tmp_path: Path) -> None:
    # A mark placed after a restart reads the record, one placed before it the builder's
    # state (timelapse D24): the same point must lie on the same field both ways. The camera
    # is turned 30 degrees and mirrored, two rows of overlapping fields.
    mosaics, plan = _builder(tmp_path, _plan(rows_um=(-150.0, 150.0)))
    _feed(mosaics, plan, ("B2",))
    assert mosaics.finish("done", _doc(tmp_path)) == ()
    (record,) = RunDocument.load(_doc(tmp_path)).mosaics
    assert record.matrix_um_per_px == _camera()

    centre = well_geometry(plan.plate_plan, "B2").center_um
    seen: set[str | None] = set()
    for dx in np.arange(-700.0, 701.0, 37.0):
        for dy in np.arange(-450.0, 451.0, 29.0):
            x_um, y_um = centre[0] + float(dx), centre[1] + float(dy)
            live = mosaics.field_at("B2", x_um, y_um)
            recorded = field_of(record, x_um, y_um)
            assert recorded == live, (dx, dy)
            seen.add(None if live is None else live.name)
    # The grid crossed every field and the space off them: the comparison is not vacuous.
    assert seen == {None, *(f"B2_{k:04d}" for k in range(8))}


@pytest.mark.parametrize(
    ("rotation_deg", "mirrored", "tilt_deg"),
    [
        (0.0, False, 0.0),
        (90.0, False, 0.0),
        (180.0, False, 0.0),
        (-90.0, True, 0.0),
        # The Ti2-E's kept calibration of 2026-12-07 (#1048): 2.47 degrees from the stage's axes.
        (177.53, False, -2.47),
        (-177.53, False, 2.47),
        (2.5, False, 2.5),
        (30.0, False, 30.0),
        (30.0, True, 30.0),
        (44.0, False, 44.0),
        (46.0, False, -44.0),
    ],
)
def test_frame_tilt_is_the_angle_of_the_frames_columns_from_the_nearest_stage_axis(
    rotation_deg: float, mirrored: bool, tilt_deg: float
) -> None:
    # The numbers are written out: a camera upright at 180 degrees is as square to the stage as
    # one at 0, a mirror turns nothing, and 45 degrees is the farthest an edge can be from an axis.
    assert frame_tilt_deg(_camera(rotation_deg, mirrored)) == pytest.approx(
        tilt_deg, abs=1e-9
    )


def test_frame_tilt_of_a_matrix_that_is_not_finite_is_not_a_number() -> None:
    nan = float("nan")

    assert math.isnan(frame_tilt_deg(((nan, 0.0), (nan, 1.0))))
    assert math.isnan(frame_tilt_deg(((math.inf, 0.0), (0.0, 1.0))))
    # Every entry is looked at, the second column's too: a matrix with a hole says nothing.
    assert math.isnan(frame_tilt_deg(((1.0, nan), (0.0, 1.0))))
    assert math.isnan(frame_tilt_deg(((1.0, 0.0), (0.0, nan))))


def test_frame_tilt_of_a_matrix_whose_columns_are_zero_is_not_a_number() -> None:
    # atan2(0, 0) is 0 degrees: an upright camera by accident. A frame with no direction has no tilt.
    assert math.isnan(frame_tilt_deg(((0.0, 1.0), (0.0, 1.0))))


@pytest.mark.parametrize("flips", FLIPS)
def test_picture_point_round_trips_a_stage_point_under_the_four_flips(
    tmp_path: Path, flips: MapFlips
) -> None:
    # Two rows 1 mm apart, one on each side of the well's middle line: a vertical flip moves each
    # of them to the other side of the canvas, where a field on the middle line stays put.
    mosaics, plan = _builder(tmp_path, _plan(rows_um=(-500.0, 500.0)))
    _feed(mosaics, plan, ("B2",))
    picture = mosaics.picture("B2")
    assert picture is not None
    canvas = picture.canvas
    scale = canvas.um_per_px
    for field in plan.fields[:8]:
        # The stage point as a drawn pixel, by hand: canvas pixel (px_of is centre-based, so
        # +0.5 is the continuous coordinate), then the flips, then the view's scale.
        col, row = (v + 0.5 for v in canvas.px_of(field.x_um, field.y_um))
        if flips.x:
            col = canvas.width_px - col
        if flips.y:
            row = canvas.height_px - row
        clicked = (col * scale, row * scale)
        x_um, y_um = picture_point(canvas, flips, *clicked)
        assert x_um == pytest.approx(field.x_um, abs=1e-6)
        assert y_um == pytest.approx(field.y_um, abs=1e-6)
        # And the click opens the field it is on.
        found = mosaics.field_at("B2", x_um, y_um)
        assert found is not None
        assert found.name in {f.name for f in plan.fields if f.well == "B2"}


@pytest.mark.parametrize("flips", FLIPS)
def test_drawn_point_is_picture_points_inverse_under_the_four_flips(
    tmp_path: Path, flips: MapFlips
) -> None:
    # The tool draws the layers of the choice (the fields' corners, the cells) with
    # ``drawn_point`` and a click is read back by ``picture_point``: the two must agree.
    mosaics, plan = _builder(tmp_path, _plan(rows_um=(-500.0, 500.0)))
    _feed(mosaics, plan, ("B2",))
    picture = mosaics.picture("B2")
    assert picture is not None
    canvas = picture.canvas
    scale = canvas.um_per_px
    for field in plan.fields[:8]:
        row, col = drawn_point(canvas, flips, field.x_um, field.y_um)
        # The drawn pixel, by hand as the test above does it (``px_of`` is centre-based).
        want_col, want_row = (v + 0.5 for v in canvas.px_of(field.x_um, field.y_um))
        if flips.x:
            want_col = canvas.width_px - want_col
        if flips.y:
            want_row = canvas.height_px - want_row
        assert (row, col) == pytest.approx((want_row, want_col))
        # And a click on the drawn point lands on the stage point within a nanometre.
        x_um, y_um = picture_point(canvas, flips, col * scale, row * scale)
        assert x_um == pytest.approx(field.x_um, abs=1e-3)
        assert y_um == pytest.approx(field.y_um, abs=1e-3)


@pytest.mark.parametrize("flips", FLIPS)
def test_drawn_grey_flips_the_columns_for_x_and_the_rows_for_y(
    tmp_path: Path, flips: MapFlips
) -> None:
    mosaics, plan = _builder(tmp_path)
    _feed(mosaics, plan, ("B2",))
    picture = mosaics.picture("B2")
    assert picture is not None
    grey = picture.grey
    expected = grey
    if flips.x:
        expected = expected[:, ::-1]
    if flips.y:
        expected = expected[::-1, :]
    drawn = drawn_grey(picture, flips)
    np.testing.assert_array_equal(drawn, expected)
    assert drawn.flags.c_contiguous
    assert drawn.shape == grey.shape


@pytest.mark.parametrize("flips", FLIPS)
def test_missing_boxes_surround_the_footprint_in_the_drawn_pixels(
    tmp_path: Path, flips: MapFlips
) -> None:
    # The missing field is in the row 500 um above the well's middle line (see the round trip's
    # test): a vertical flip puts its box in the lower half of the picture.
    mosaics, plan = _builder(tmp_path, _plan(rows_um=(-500.0, 500.0)))
    _feed(mosaics, plan, ("B2",), skip=("B2_0005",))
    mosaics.put(_shown(plan, "B3_0000"))
    picture = mosaics.picture("B2")
    assert picture is not None
    boxes = missing_boxes(picture, flips)
    assert len(boxes) == 1
    box = boxes[0]
    assert (box.colour, box.text) == (MISSING_COLOUR, "5")  # the field's number

    canvas = picture.canvas
    field = plan.fields[5]
    corners = footprint(
        field.x_um, field.y_um, matrix=plan.matrix_um_per_px, image_shape_px=SHAPE
    )
    cols = [(x - canvas.x_min_um) / canvas.um_per_px for x, _ in corners]
    rows = [(canvas.y_max_um - y) / canvas.um_per_px for _, y in corners]
    if flips.x:
        cols = [canvas.width_px - c for c in cols]
    if flips.y:
        rows = [canvas.height_px - r for r in rows]
    assert box.col0 == pytest.approx(min(cols))
    assert box.col1 == pytest.approx(max(cols))
    assert box.row0 == pytest.approx(min(rows))
    assert box.row1 == pytest.approx(max(rows))
    # The turned frame's box is larger than the frame's own 80 x 60 reduced pixels.
    assert box.col1 - box.col0 > 80 * PIXEL_UM / canvas.um_per_px
    # The box of a turned rectangle is centred on the field's centre, drawn as the picture is.
    centre_col, centre_row = (v + 0.5 for v in canvas.px_of(field.x_um, field.y_um))
    if flips.x:
        centre_col = canvas.width_px - centre_col
    if flips.y:
        centre_row = canvas.height_px - centre_row
    assert (box.col0 + box.col1) / 2.0 == pytest.approx(centre_col, abs=1e-6)
    assert (box.row0 + box.row1) / 2.0 == pytest.approx(centre_row, abs=1e-6)


def test_a_box_at_the_rim_is_clipped_to_the_picture_and_one_off_it_has_no_area(
    tmp_path: Path,
) -> None:
    far = _plan(
        offsets_um=(0.0, 3200.0, 9000.0)
    )  # the 6.4 mm well's rim, and beyond it
    mosaics, plan = _builder(tmp_path, far)
    mosaics.put(_shown(plan, "B2_0000"))
    mosaics.put(_shown(plan, "B3_0000"))
    picture = mosaics.picture("B2")
    assert picture is not None
    boxes = missing_boxes(picture, MapFlips())
    assert [b.text for b in boxes] == ["1", "2"]
    width, height = picture.canvas.width_px, picture.canvas.height_px
    for box in boxes:
        assert 0.0 <= box.col0 <= box.col1 <= width
        assert 0.0 <= box.row0 <= box.row1 <= height
    # The one 9 mm from the centre is beyond the picture: nothing of it is left to draw.
    assert boxes[1].col1 == boxes[1].col0 == float(width)


# --- writes and resume ------------------------------------------------------------------


def _doc(tmp_path: Path) -> Path:
    return tmp_path / "run.json"


def test_finish_done_writes_every_well_and_its_record_and_stopped_only_the_finished(
    tmp_path: Path,
) -> None:
    done_dir, stopped_dir = tmp_path / "done", tmp_path / "stopped"
    done_dir.mkdir()
    stopped_dir.mkdir()
    plan = _plan()

    finished, _ = _builder(done_dir, plan)
    _feed(finished, plan, ("B2", "B3"))
    assert finished.finish("done", _doc(done_dir)) == ()
    assert (finished.ended(), finished.imaging()) == ("done", None)
    # A frame that comes after the run's end places nothing: the pictures are written.
    finished.put(_shown(plan, "B2_0000", value=9))
    assert finished.dropped == 1
    loaded = RunDocument.load(_doc(done_dir))
    assert [m.well for m in loaded.mosaics] == ["B2", "B3"]
    for record in loaded.mosaics:
        assert record.file == f"scan/{TOKEN}/mosaic/{record.well}.png"
        picture = finished.picture(record.well)
        assert picture is not None
        on_disk = np.array(Image.open(done_dir / record.file))
        np.testing.assert_array_equal(on_disk, picture.grey)
        assert (record.width_px, record.height_px) == (
            picture.canvas.width_px,
            picture.canvas.height_px,
        )
        assert record.x_min_um == picture.canvas.x_min_um
        assert record.y_max_um == picture.canvas.y_max_um
        assert record.um_per_px == picture.canvas.um_per_px
        assert record.reduction == 3  # 16.6 um a canvas pixel over 5 um: 3, not 7
        assert record.matrix_um_per_px == plan.matrix_um_per_px
        assert record.image_shape_px == SHAPE
        assert record.objective == "2-Plan Fluor 10x"
        assert [f.name for f in record.fields] == [
            f"{record.well}_{k:04d}" for k in range(4)
        ]
        assert (
            record.fields[0].file
            == f"scan/{TOKEN}/{record.well}/{record.well}_0000.tif"
        )
        assert record.missing == ()

    # Stopped in the second well: the first is finished and written, the interrupted one is not.
    halted, _ = _builder(stopped_dir, plan)
    _feed(halted, plan, ("B2",))
    halted.put(_shown(plan, "B3_0000"))
    assert halted.finish("stopped", _doc(stopped_dir)) == ()
    assert (halted.ended(), halted.imaging()) == ("stopped", None)
    assert [m.well for m in RunDocument.load(_doc(stopped_dir)).mosaics] == ["B2"]
    assert not (stopped_dir / "scan" / TOKEN / "mosaic" / "B3.png").exists()
    # The interrupted well is still a picture for a view, with its holes said.
    interrupted = halted.picture("B3")
    assert interrupted is not None
    assert (interrupted.imaging, interrupted.placed, interrupted.planned) == (
        False,
        1,
        4,
    )
    assert [f.name for f in interrupted.missing] == ["B3_0001", "B3_0002", "B3_0003"]
    # Asked again, it writes nothing more.
    assert halted.finish("done", _doc(stopped_dir)) == ()
    assert halted.ended() == "stopped"


def test_a_stop_between_two_wells_writes_the_well_whose_every_field_is_on_it(
    tmp_path: Path,
) -> None:
    # The scan saves its checkpoint at the end of each well, so a STOP after the last field
    # of B2 and before the first of B3 leaves B2 done: the resume does not scan it again, and
    # no later frame would ever finish it here.
    mosaics, plan = _builder(tmp_path)
    _feed(mosaics, plan, ("B2",))
    assert mosaics.finish("failed", _doc(tmp_path)) == ()
    assert [m.well for m in RunDocument.load(_doc(tmp_path)).mosaics] == ["B2"]
    # A frame of a well that had none, after the end: it opens nothing that is never written.
    mosaics.put(_shown(plan, "B3_0000"))
    assert (mosaics.wells(), mosaics.dropped) == (("B2",), 1)


def test_a_well_the_checkpoint_lists_is_written_whatever_its_placed_count(
    tmp_path: Path,
) -> None:
    # The scan saves B2 in its checkpoint although its last field failed, and the resume never
    # scans B2 again: a STOP or a failure before B3's first frame must not cost B2 its picture
    # and its record (#960). Only the wells the checkpoint lists are written: B3, interrupted,
    # is scanned again by the resume.
    plan = _plan()
    control_dir, marked_dir, other_dir, late_dir = (
        tmp_path / "control",
        tmp_path / "marked",
        tmp_path / "other",
        tmp_path / "late",
    )
    for folder in (control_dir, marked_dir, other_dir, late_dir):
        folder.mkdir()

    # The control: the same frames and no checkpoint's wells, as before the fix: nothing is written.
    control, _ = _builder(control_dir, plan)
    _feed(control, plan, ("B2",), skip=("B2_0003",))
    assert control.finish("failed", _doc(control_dir)) == ()
    assert not (control_dir / "scan").exists()
    assert not _doc(control_dir).exists()

    # The STOP comes before B3's first frame: B2 is still the well being imaged.
    marked, _ = _builder(marked_dir, plan)
    _feed(marked, plan, ("B2",), skip=("B2_0003",))
    # B9 has no frame at all: a well none of whose fields arrived has nothing to draw.
    marked.mark_checkpointed(("B2", "B9"))
    assert marked.finish("stopped", _doc(marked_dir)) == ()
    (record,) = RunDocument.load(_doc(marked_dir)).mosaics
    assert record.well == "B2"
    assert record.missing == ("B2_0003",)
    assert [f.name for f in record.fields] == ["B2_0000", "B2_0001", "B2_0002"]
    assert (marked_dir / record.file).is_file()
    # The picture a view draws is the finished well with its hole said.
    picture = marked.picture("B2")
    assert picture is not None
    assert (picture.imaging, picture.placed, picture.planned) == (False, 3, 4)
    assert [f.name for f in picture.missing] == ["B2_0003"]
    assert marked.picture("B9") is None

    # A well the checkpoint does not list is not written: B3 was interrupted, and the resume
    # scans it again from its first field.
    other, _ = _builder(other_dir, plan)
    _feed(other, plan, ("B2",), skip=("B2_0003",))
    other.put(_shown(plan, "B3_0000"))
    other.mark_checkpointed(("B2",))
    assert other.finish("failed", _doc(other_dir)) == ()
    assert [m.well for m in RunDocument.load(_doc(other_dir)).mosaics] == ["B2"]
    assert not (other_dir / "scan" / TOKEN / "mosaic" / "B3.png").exists()

    # Asked after the run ended, it changes nothing: the state is final (D46).
    late, _ = _builder(late_dir, plan)
    _feed(late, plan, ("B2",), skip=("B2_0003",))
    assert late.finish("stopped", _doc(late_dir)) == ()
    late.mark_checkpointed(("B2",))
    assert late._states["B2"].complete is False
    assert late.finish("done", _doc(late_dir)) == ()
    assert not (late_dir / "scan").exists()


def test_a_well_whose_frames_named_no_file_is_written_beside_the_run_document(
    tmp_path: Path,
) -> None:
    mosaics, plan = _builder(tmp_path)
    mosaics.put(_shown(plan, "B2_0000", file=""))
    assert mosaics.finish("done", _doc(tmp_path)) == ()
    (record,) = RunDocument.load(_doc(tmp_path)).mosaics
    assert record.file == "mosaic/B2.png"
    assert (tmp_path / "mosaic" / "B2.png").is_file()
    assert record.fields[0].file == ""
    assert record.missing == ("B2_0001", "B2_0002", "B2_0003")


def test_a_png_that_cannot_be_written_is_a_sentence_without_a_path_and_the_others_are_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mosaics, plan = _builder(tmp_path)
    _feed(mosaics, plan, ("B2", "B3"))
    real = well_mosaic_mod.write_atomically

    def refuse_b2(path: Path, data: bytes, **kwargs: Any) -> None:
        if path.name == "B2.png":
            raise AtomicWriteError(PermissionError(13, "Permission denied", str(path)))
        real(path, data, **kwargs)

    monkeypatch.setattr(well_mosaic_mod, "write_atomically", refuse_b2)
    sentences = mosaics.finish("done", _doc(tmp_path))

    assert sentences == ("the mosaic of B2 was not written: Permission denied",)
    # No path of this PC in what is said (FM-50), and the other well is written and recorded.
    assert str(tmp_path) not in sentences[0]
    assert [m.well for m in RunDocument.load(_doc(tmp_path)).mosaics] == ["B3"]
    assert (tmp_path / "scan" / TOKEN / "mosaic" / "B3.png").is_file()
    assert mosaics.ended() == "done"


def test_a_record_that_cannot_be_written_is_a_sentence_and_the_scan_is_not_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mosaics, plan = _builder(tmp_path)
    _feed(mosaics, plan, ("B2",))

    def refuse(path: Path, record: WellMosaicRecord) -> RunDocument:
        raise RunDocumentError(path, f"could not be replaced; kept as {tmp_path}/x.tmp")

    monkeypatch.setattr(well_mosaic_mod, "write_mosaic", refuse)
    (sentence,) = mosaics.finish("done", _doc(tmp_path))
    assert sentence == (
        "the mosaic of B2 was written but not recorded in the run document: "
        "could not be replaced; kept as <run folder>/x.tmp"
    )


def test_seed_and_from_records_give_the_recorded_wells_back(tmp_path: Path) -> None:
    plan = _plan()
    first, _ = _builder(tmp_path, plan)
    _feed(first, plan, ("B2",), skip=("B2_0002",))
    first.put(_shown(plan, "B3_0000"))
    assert first.finish("stopped", _doc(tmp_path)) == ()
    records = RunDocument.load(_doc(tmp_path)).mosaics
    assert [m.well for m in records] == ["B2"]
    assert records[0].missing == ("B2_0002",)
    before = first.picture("B2")
    assert before is not None

    # A service restarted after the map: no plan, no frame to come, the wells as recorded.
    restored = WellMosaics.from_records(tmp_path, records)
    assert (restored.wells(), restored.imaging(), restored.ended()) == (
        ("B2",),
        None,
        "done",
    )
    assert restored.run_id != first.run_id
    picture = restored.picture("B2")
    assert picture is not None
    np.testing.assert_array_equal(picture.grey, before.grey)
    assert not picture.grey.flags.writeable
    assert (picture.placed, picture.planned, picture.imaging) == (3, 4, False)
    # Without its plan it knows one field is missing and not where.
    assert picture.missing == ()
    assert picture.canvas == before.canvas
    middle = plan.fields[1]
    found = restored.field_at("B2", middle.x_um, middle.y_um)
    assert found is not None
    assert found.name == "B2_0001"
    restored.put(_shown(plan, "B2_0002"))  # nothing is built on a restored one
    assert restored.dropped == 1

    # The resume: its builder is seeded with B2 and images B3 again from its first field.
    resumed = WellMosaics(tmp_path, plan, max_px=400)
    resumed.seed(records)
    assert (resumed.wells(), resumed.imaging()) == (("B2",), None)
    seeded = resumed.picture("B2")
    assert seeded is not None
    assert [f.name for f in seeded.missing] == ["B2_0002"]  # the plan knows where
    _feed(resumed, plan, ("B3",))
    resumed.put(_shown(plan, "B2_0003"))  # a finished well's: dropped
    assert resumed.dropped == 1
    assert resumed.wells() == ("B2", "B3")
    assert resumed.imaging() == "B3"
    # The frame that came for the finished well is said (#960): one frame, its reason.
    assert resumed.finish("done", _doc(tmp_path)) == (
        "the well mosaic left out 1 frame of the scan (the first: B2_0003: its well is "
        "already finished); its pictures lack those fields, the frames themselves are saved",
    )
    # B2 is not written again; B3 is, and replaces the stopped run's record of nothing.
    assert [m.well for m in RunDocument.load(_doc(tmp_path)).mosaics] == ["B2", "B3"]


def test_a_recorded_png_that_is_missing_or_not_its_records_size_is_left_out_and_said(
    tmp_path: Path,
) -> None:
    plan = _plan()
    first, _ = _builder(tmp_path, plan)
    _feed(first, plan, ("B2", "B3"))
    first.finish("done", _doc(tmp_path))
    records = RunDocument.load(_doc(tmp_path)).mosaics
    (tmp_path / records[0].file).unlink()
    Image.fromarray(np.zeros((5, 7), dtype=np.uint8)).save(tmp_path / records[1].file)

    resumed = WellMosaics(tmp_path, plan, max_px=400)
    resumed.seed(records)
    assert resumed.wells() == ()
    _feed(resumed, plan, ("B3",))
    sentences = resumed.finish("done", _doc(tmp_path))
    assert sentences[0] == (
        "the recorded mosaic of B2 could not be read back: No such file or directory"
    )
    assert sentences[1] == (
        "the recorded mosaic of B3 could not be read back: it is 7 x 5 pixels and "
        "the record says "
        f"{records[1].width_px} x {records[1].height_px}"
    )
    assert str(tmp_path) not in " ".join(sentences)


def test_a_record_with_a_path_that_leaves_the_run_folder_is_not_read(
    tmp_path: Path,
) -> None:
    plan = _plan()
    first, _ = _builder(tmp_path, plan)
    _feed(first, plan, ("B2",))
    first.finish("done", _doc(tmp_path))
    (record,) = RunDocument.load(_doc(tmp_path)).mosaics
    outside = record.model_copy(update={"file": "../secret.png"})
    restored = WellMosaics.from_records(tmp_path, [outside])
    assert restored.wells() == ()


def _recorded_two_wells(folder: Path) -> tuple[WellMosaicRecord, ...]:
    """The records of a finished scan of B2 and B3, their PNGs in ``folder``."""
    plan = _plan()
    first, _ = _builder(folder, plan)
    _feed(first, plan, ("B2", "B3"))
    assert first.finish("done", _doc(folder)) == ()
    return RunDocument.load(_doc(folder)).mosaics


def _hold_png(
    monkeypatch: pytest.MonkeyPatch, held: set[str]
) -> tuple[list[str], list[float]]:
    """``Image.open`` refuses (``PermissionError``) the PNGs named in ``held``; what was opened, and every wait asked.

    The waits are recorded and not slept: the scan's own patience with a locked file is five
    tries 0.05 s apart (FM-24), and a read that a tick repeats must ask for none.
    """
    real_open = Image.open
    opened: list[str] = []
    waits: list[float] = []

    def open_png(fp: Any, *args: Any, **kwargs: Any) -> Any:
        opened.append(Path(fp).name)
        if Path(fp).name in held:
            raise PermissionError(13, "Permission denied", str(fp))
        return real_open(fp, *args, **kwargs)

    monkeypatch.setattr(well_mosaic_mod.Image, "open", open_png)
    # Only the retry's own clock is replaced, never the process's ``time.sleep``.
    monkeypatch.setattr(run_files, "time", SimpleNamespace(sleep=waits.append))
    return opened, waits


def test_a_recorded_png_refused_at_the_first_read_is_read_again_and_its_well_joins_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # An indexer or a copy holds B3's PNG at the restart's first read (Windows): the well was a
    # gap for as long as the document did not change (#960). A tick reads it again.
    records = _recorded_two_wells(tmp_path)
    held = {"B3.png"}
    opened, waits = _hold_png(monkeypatch, held)
    # The root is at DEBUG once a core was opened in the process (pymmcore-plus), and a library
    # writes into the window of whichever test runs: the nightly of 2026-12-14 found three DEBUG
    # lines of a Bokeh server's stats beside the one warning (#1053). One of each, on purpose:
    # the test reads the mosaic's own lines, so a record of another logger changes nothing.
    caplog.set_level(logging.DEBUG)
    _stray(logging.DEBUG, "a server's stats line, before the restart's first read")

    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        restored = WellMosaics.from_records(tmp_path, records)
        assert (restored.wells(), restored.unread()) == (("B2",), ("B3",))
        # The restart's first read is the server's loop's: one attempt, no wait (a locked file
        # costs 0.224 s a try there, and 96 wells would freeze every tab).
        assert opened.count("B3.png") == 1
        assert waits == []

        # Still held: one attempt each time, no wait, no new line, and the gap stays a gap.
        for _ in range(3):
            assert restored.read_again() == ()
        _stray(logging.WARNING, "a library's warning, between two ticks")
        assert opened.count("B3.png") == 4
        assert waits == []
        assert restored.unread() == ("B3",)
        assert _said(caplog) == [REFUSED_B3]

        # Released: the well is read, joins the others and stops being unread.
        held.clear()
        assert restored.read_again() == ("B3",)
    assert (restored.wells(), restored.unread()) == (("B2", "B3"), ())
    picture = restored.picture("B3")
    assert picture is not None
    assert picture.placed == 4
    assert restored.read_again() == ()
    assert opened.count("B3.png") == 5
    assert _said(caplog) == [REFUSED_B3]


def test_a_resume_seeds_its_wells_with_the_patient_read_of_the_scans_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ``seed`` runs on the scan's thread (a resume): there the five tries, 0.05 s apart, are
    # right (FM-24). Only the server's loop (``from_records``) makes one attempt.
    records = _recorded_two_wells(tmp_path)
    opened, waits = _hold_png(monkeypatch, {"B3.png"})

    resumed = WellMosaics(tmp_path, _plan(), max_px=400)
    resumed.seed(records)

    tries = opened.count("B3.png")
    assert tries > 1
    assert len(waits) == tries - 1
    assert (resumed.wells(), resumed.unread()) == (("B2",), ("B3",))


def test_a_recorded_png_of_another_size_is_refused_before_its_pixels_are_decoded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Tried again at every tick for as long as the view is on the image: a PNG of another
    # canvas costs its header (0.1 ms), not its decode (about 10 ms at 2000 x 2000, FM-145).
    records = _recorded_two_wells(tmp_path)
    Image.fromarray(np.zeros((5, 7), dtype=np.uint8)).save(tmp_path / records[1].file)
    decoded: list[bool] = []
    real_convert = Image.Image.convert

    def convert(self: Any, *args: Any, **kwargs: Any) -> Any:
        decoded.append(True)
        return real_convert(self, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "convert", convert)

    restored = WellMosaics.from_records(tmp_path, records)

    assert (restored.wells(), restored.unread()) == (("B2",), ("B3",))
    assert restored.read_again() == ()
    # B2's only: B3's size was read from its header and refused.
    assert decoded == [True]


def test_a_png_gone_or_replaced_since_the_first_read_stays_unread_and_never_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ``read_again`` runs inside ``StandSession.mosaics()`` on the server's loop at each tick: any
    # failure of a re-read (a file deleted, replaced by another picture, garbled) leaves the
    # record for the next tick and raises nothing (FM-125).
    records = _recorded_two_wells(tmp_path)
    held = {"B3.png"}
    _hold_png(monkeypatch, held)
    restored = WellMosaics.from_records(tmp_path, records)
    assert restored.unread() == ("B3",)
    held.clear()
    target = tmp_path / records[1].file

    target.unlink()
    assert restored.read_again() == ()
    assert restored.unread() == ("B3",)

    Image.fromarray(np.zeros((3, 3), dtype=np.uint8)).save(target)
    assert restored.read_again() == ()
    assert restored.unread() == ("B3",)

    target.write_bytes(b"not a png")
    assert restored.read_again() == ()
    assert restored.unread() == ("B3",)


def test_a_well_read_again_takes_its_sentence_out_of_finish_and_one_still_unread_keeps_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _recorded_two_wells(tmp_path)
    plan = _plan()
    held = {"B3.png"}
    _hold_png(monkeypatch, held)

    still_held = WellMosaics(tmp_path, plan, max_px=400)
    still_held.seed(records)
    assert still_held.read_again() == ()
    (sentence,) = still_held.finish("stopped", _doc(tmp_path))
    assert sentence == (
        "the recorded mosaic of B3 could not be read back: Permission denied"
    )

    read = WellMosaics(tmp_path, plan, max_px=400)
    read.seed(records)
    held.clear()
    assert read.read_again() == ("B3",)
    assert read.finish("stopped", _doc(tmp_path)) == ()
    assert read.wells() == ("B2", "B3")


def test_a_well_a_frame_opened_since_is_not_replaced_by_the_record_read_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The record that could not be read is dropped from the list when the well has a state by
    # now: the picture being built is never replaced by an older one from a file.
    records = _recorded_two_wells(tmp_path)
    held = {"B3.png"}
    _hold_png(monkeypatch, held)
    plan = _plan()
    resumed = WellMosaics(tmp_path, plan, max_px=400)
    resumed.seed(records)
    resumed.put(_shown(plan, "B3_0000"))
    held.clear()

    assert resumed.read_again() == ()
    assert resumed.unread() == ()
    picture = resumed.picture("B3")
    assert picture is not None
    assert (picture.placed, picture.imaging) == (1, True)


def test_every_frame_dropped_is_said_by_finish_with_the_count_and_the_first_reason(
    tmp_path: Path,
) -> None:
    # A plan whose image_shape_px is not the camera's: every frame is dropped, no well opens,
    # the radio never appears and, before #960, nothing said why.
    mosaics, plan = _builder(tmp_path)
    for k in range(3):
        mosaics.put(
            _shown(
                plan,
                f"B2_{k:04d}",
                image=np.zeros((SHAPE[0] + 1, SHAPE[1]), dtype=np.uint16),
            )
        )
    assert (mosaics.wells(), mosaics.dropped) == ((), 3)

    sentences = mosaics.finish("done", _doc(tmp_path))

    assert sentences == (
        "the well mosaic left out 3 frames of the scan (the first: B2_0000 is not a "
        "frame of the plan: uint16 (61, 80), the plan's is (60, 80)); its pictures lack "
        "those fields, the frames themselves are saved",
    )
    assert not _doc(tmp_path).exists()


def test_a_frame_dropped_in_a_scan_that_placed_the_others_is_said_and_the_wells_are_still_written(
    tmp_path: Path,
) -> None:
    mosaics, plan = _builder(tmp_path)
    _feed(mosaics, plan, ("B2",))
    mosaics.put(_shown(plan, "B2_0000", label="X9"))
    assert mosaics.dropped == 1

    sentences = mosaics.finish("done", _doc(tmp_path))

    assert sentences == (
        "the well mosaic left out 1 frame of the scan (the first: 'X9' is not a field "
        "of the scan plan); its pictures lack those fields, the frames themselves are saved",
    )
    assert [m.well for m in RunDocument.load(_doc(tmp_path)).mosaics] == ["B2"]


def test_the_sentence_of_the_dropped_frames_comes_after_those_of_the_wells_not_read_back(
    tmp_path: Path,
) -> None:
    # A gap in the wells the resume seeded is said before the fields that were left out: the
    # operator reads what is missing from the picture first, then why the others are short.
    records = _recorded_two_wells(tmp_path)
    (tmp_path / records[0].file).unlink()
    plan = _plan()
    resumed = WellMosaics(tmp_path, plan, max_px=400)
    resumed.seed(records)
    resumed.put(_shown(plan, "B2_0000", label="X9"))

    sentences = resumed.finish("stopped", _doc(tmp_path))

    assert len(sentences) == 2, sentences
    assert sentences[0].startswith("the recorded mosaic of B2 could not be read back")
    assert sentences[1].startswith("the well mosaic left out 1 frame of the scan")


def test_the_picture_of_a_well_imaged_is_stretched_from_a_copy_outside_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mosaics, plan = _builder(tmp_path)
    mosaics.put(_shown(plan, "B2_0000"))
    held: list[bool] = []
    real = well_mosaic_mod.stretch_to_uint8

    def stretch(pixels: Any) -> Any:
        held.append(mosaics._lock.locked())
        return real(pixels)

    monkeypatch.setattr(well_mosaic_mod, "stretch_to_uint8", stretch)
    before = mosaics.picture("B2")
    assert before is not None
    mosaics.put(_shown(plan, "B2_0001", value=60000))
    assert held == [False]  # the scan's thread is never held for the stretch
    # The picture taken is a copy: the frame placed afterwards is not in it.
    after = mosaics.picture("B2")
    assert after is not None
    assert not np.array_equal(before.grey, after.grey)
    assert isinstance(before, WellPicture)


def test_each_builder_has_its_own_run_id(tmp_path: Path) -> None:
    plan = _plan()
    ids = {WellMosaics(tmp_path, plan).run_id for _ in range(3)}
    assert len(ids) == 3
    assert MosaicField(name="a", x_um=0.0, y_um=0.0, file="").name == "a"


def test_count_says_the_fields_placed_and_whether_the_well_is_imaged_without_a_picture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # What a view asks at each tick to know whether to draw again: a copy and a stretch are
    # not paid for it (FM-145).
    mosaics, plan = _builder(tmp_path)
    assert mosaics.count("B2") is None
    mosaics.put(_shown(plan, "B2_0000"))
    mosaics.put(_shown(plan, "B2_0001"))
    assert mosaics.count("B2") == (2, True)

    monkeypatch.setattr(
        well_mosaic_mod,
        "stretch_to_uint8",
        lambda pixels: pytest.fail("count stretches nothing"),
    )
    mosaics.put(_shown(plan, "B3_0000"))
    assert mosaics.count("B2") == (2, False)
    assert mosaics.count("B3") == (1, True)
    mosaics.finish("done", _doc(tmp_path))
    assert mosaics.count("B3") == (1, False)
    assert mosaics.count("C9") is None


def test_read_field_reads_the_frame_as_the_scan_wrote_it_and_refuses_what_is_not_the_run_folders(
    tmp_path: Path,
) -> None:
    import tifffile

    frame = (np.arange(SHAPE[0] * SHAPE[1]) % 4000).astype(np.uint16).reshape(SHAPE)
    folder = tmp_path / "scan" / TOKEN / "B2"
    folder.mkdir(parents=True)
    tifffile.imwrite(folder / "B2_0001.tif", frame)

    def field(file: str) -> MosaicField:
        return MosaicField(name="B2_0001", x_um=0.0, y_um=0.0, file=file)

    read = read_field(tmp_path, field(f"scan/{TOKEN}/B2/B2_0001.tif"))
    assert read.dtype == np.uint16
    assert np.array_equal(read, frame)

    with pytest.raises(ValueError, match="did not say which file"):
        read_field(tmp_path, field(""))
    with pytest.raises(ValueError, match=r"'\.\.' part"):
        read_field(tmp_path, field("../B2_0001.tif"))
    with pytest.raises(FileNotFoundError):
        read_field(tmp_path, field(f"scan/{TOKEN}/B2/B2_9999.tif"))


def test_words_of_a_failure_say_what_the_system_said_without_a_path_of_this_pc(
    tmp_path: Path,
) -> None:
    here = tmp_path / "scan" / "x.tif"
    missing = FileNotFoundError(2, "No such file or directory", str(here))

    assert words_of(missing, tmp_path) == "No such file or directory"
    # A path in the posix form is scrubbed to the same text on every platform; the native form
    # of Windows keeps its backslashes after the folder, so it is compared by its pieces (FM-24:
    # a path compared with a literal compares flavours).
    quoted = ValueError(f"{here.as_posix()} is not a TIFF file")
    assert words_of(quoted, tmp_path) == "<run folder>/scan/x.tif is not a TIFF file"
    native = words_of(ValueError(f"{here} is not a TIFF file"), tmp_path)
    assert native.startswith("<run folder>")
    assert native.endswith("x.tif is not a TIFF file")
    assert str(tmp_path) not in native
    assert str(tmp_path) not in words_of(RuntimeError(f"in {tmp_path}"), tmp_path)
