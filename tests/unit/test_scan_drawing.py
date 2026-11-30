"""A scan's run folder as the plate map draws it, and its cells as boxes (m5 §24.5 D11, D15, #680).

The scan is seeded by ``select_fields_seed`` and loaded back by ``load_scan``, as a
notebook loads one: no stand, no Panel.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path

import pytest

from select_fields_seed import (
    CENTRES,
    PIXEL_UM,
    READBACK_OFFSET_UM,
    SHAPE,
    cell_at,
    matrix_of,
    seed_run,
)
from smc.data import load_scan
from smc.data.draw import CLASS_COLOURS
from smc.plugins.slots import Cell, RoutePosition, RouteResult
from smc.run import StageRecord, StageStatus, write_stage
from smc.ui.plate_drawing import well_frame
from smc.ui.scan_drawing import cell_boxes, scan_drawing


def _hex(k: int) -> str:
    red, green, blue = CLASS_COLOURS[k % len(CLASS_COLOURS)][1]
    return f"#{red:02x}{green:02x}{blue:02x}"


def test_scan_drawing_puts_the_frames_at_their_readbacks_with_the_scans_shape(
    tmp_path: Path,
) -> None:
    # The plan was laid with an upright camera, the scan taken with one turned 30°: the
    # frames are drawn with the scan's (FM-124), the plan's fields with the plan's.
    turned = matrix_of(PIXEL_UM, 30.0, False)
    seed = seed_run(
        tmp_path,
        cells=[],
        wells=("A1", "B2"),
        matrix=turned,
        plan_matrix=matrix_of(PIXEL_UM, 0.0, False),
    )
    scan = load_scan(seed.path)
    drawing = scan_drawing(scan)
    frames = seed.scan.frames
    assert [(f.x_um, f.y_um) for f in drawing.imaged] == [
        (frame.x_um, frame.y_um) for frame in frames
    ]
    # The readbacks, not the plan's targets.
    assert drawing.imaged[0].x_um == pytest.approx(
        seed.plan.fields[0].x_um + READBACK_OFFSET_UM[0]
    )
    assert [f.frame for f in drawing.imaged] == list(range(len(frames)))
    assert [(f.well, f.name) for f in drawing.imaged] == [
        (frame.well, frame.name) for frame in frames
    ]
    height, width = SHAPE
    taken = drawing.imaged[0].shape
    assert taken.angle_deg == pytest.approx(30.0)
    assert (taken.width_um, taken.height_um) == pytest.approx(
        (width * PIXEL_UM, height * PIXEL_UM)
    )
    planned = drawing.fields[0].shape
    assert planned.angle_deg == pytest.approx(0.0)
    assert [(f.x_um, f.y_um) for f in drawing.fields] == [
        (f.x_um, f.y_um) for f in seed.plan.fields
    ]
    assert all(f.frame is None for f in drawing.fields)
    # The plan's wells, each outlined as selected, with no density, framed all together.
    assert [w.name for w in drawing.wells] == ["A1", "B2"]
    assert all(w.selected for w in drawing.wells)
    assert all(math.isnan(w.value) for w in drawing.wells)
    assert drawing.wells[0].center_um == pytest.approx(CENTRES["A1"])
    assert drawing.frame_wells == ("A1", "B2")
    assert drawing.pitch_um == 9000.0
    assert drawing.sides == ()
    # No route record: no stop.
    assert drawing.route == ()
    # The model frames a well the drawing holds.
    assert well_frame(drawing.wells[0])[0][0] < CENTRES["A1"][0] - 3200.0


def test_cell_boxes_take_the_class_colours_in_the_records_order(
    tmp_path: Path,
) -> None:
    cells = [
        cell_at("A1", 0.0, 0.0, "doublet", box_px=(10, 20, 40, 60)),
        cell_at("A1", 1.0, 1.0, "single", box_px=(1, 2, 3, 4)),
        cell_at("A1", 2.0, 2.0, "unknown", box_px=(5, 6, 7, 8)),
    ]
    boxes = cell_boxes(cells, ("single", "doublet", "debris"))
    # Doublet is the record's second class: cyan; single the first: gold; a label the
    # record does not name takes the colour after the last class's.
    assert [b.colour for b in boxes] == [_hex(1), _hex(0), _hex(3)]
    assert boxes[0].colour == "#00c8ff"
    assert (boxes[0].row0, boxes[0].col0, boxes[0].row1, boxes[0].col1) == (
        10,
        20,
        40,
        60,
    )
    assert [b.text for b in boxes] == ["doublet 0.90", "single 0.90", "unknown 0.90"]
    # Past the sixth class, the first's colour again (as `smc dataset draw`).
    many = tuple(f"c{k}" for k in range(8))
    seventh = Cell(
        well="A1",
        x_um=0.0,
        y_um=0.0,
        label="c6",
        score=0.5,
        frame=0,
        box_px=(0, 0, 1, 1),
    )
    assert cell_boxes([seventh], many)[0].colour == _hex(0)
    assert cell_boxes([], many) == ()


def _write_route(path: Path, *, profile: str) -> None:
    then = datetime(2026, 10, 29, 9, 30, tzinfo=timezone.utc)
    result = RouteResult(
        objective="Nikon 10X S Fluor",
        matrix_um_per_px=matrix_of(PIXEL_UM, 0.0, False),
        image_shape_px=SHAPE,
        fov_um=(400.0, 300.0),
        labels=("single",),
        positions=tuple(
            RoutePosition(
                order=order,
                well="A1",
                name=f"A1_r{k:03d}",
                x_um=1000.0 + 10.0 * k,
                y_um=-500.0,
                z_um=None,
                pfs_offset=None,
                counts={"single": 1},
                score=None,
            )
            for k, order in enumerate((2, 0, 1))
        ),
        uncovered={},
        distance_um=0.0,
        travel_s=None,
    )
    write_stage(
        path,
        StageRecord(
            plugin="route",
            provides="route",
            attempt="a1",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile=profile,
            dry_run=False,
            smc_version="0",
            params={},
            result=result.model_dump(mode="json"),
        ),
    )


def test_a_usable_route_draws_its_stops_in_their_order(tmp_path: Path) -> None:
    seed = seed_run(tmp_path, cells=[])
    _write_route(seed.path, profile="demo")
    drawing = scan_drawing(load_scan(seed.path))
    assert [stop.order for stop in drawing.route] == [0, 1, 2]
    assert [stop.tip for stop in drawing.route] == ["A1_r001", "A1_r002", "A1_r000"]


def test_a_route_that_is_not_usable_draws_no_stop(tmp_path: Path) -> None:
    # A route run on another stand is not this scan's: `route_of` says why, and the map
    # draws nothing rather than stops it cannot vouch for.
    seed = seed_run(tmp_path, cells=[])
    _write_route(seed.path, profile="another-stand")
    drawing = scan_drawing(load_scan(seed.path))
    assert drawing.route == ()
    assert len(drawing.imaged) == len(seed.scan.frames) > 0
