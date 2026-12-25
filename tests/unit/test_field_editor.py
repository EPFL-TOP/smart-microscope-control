"""The field editor's pure part (m5 §36.2 D7 to D10): the arrows, the click, the two images' layers.

No Panel server, no stand: a route built here and the demo's measured matrix.
"""

from __future__ import annotations

import math

import pytest

from smc.data.draw import canvas_of
from smc.plugins.fields_edit.algorithm import FieldProblem
from smc.plugins.geometry import Matrix2, pixel_of_stage
from smc.plugins.slots import RoutePosition, RouteResult, WellGeometry
from smc.ui.field_editor import (
    CURRENT_COLOUR,
    EDIT_KEYS,
    LIGHT_LEFT,
    LIGHT_LINE,
    LIGHT_LIVE,
    LIGHT_UNKNOWN,
    NO_PROBLEM,
    OVERLAP_COLOUR,
    TIME_TARGET,
    FieldVisit,
    click_delta,
    field_at,
    frame_layers,
    light_line,
    map_layers,
    nudge_delta,
    problems_line,
    time_line,
)
from smc.ui.plate_drawing import MapFlips
from smc.ui.well_choice import BAND_COLOUR, FIELD_COLOUR

#: The demo's 40x at the question, measured (m5 §36.1): the 10x calibration scaled.
DEMO: Matrix2 = ((0.25, 0.0), (-0.000195, -0.249805))
SHAPE = (512, 512)
UPRIGHT: Matrix2 = ((1.0, 0.0), (0.0, -1.0))
TURNED: Matrix2 = ((0.0, 1.0), (1.0, 0.0))
MIRRORED: Matrix2 = ((1.0, 0.0), (0.0, 1.0))


def _centre_px(shape: tuple[int, int]) -> tuple[float, float]:
    return ((shape[1] - 1) / 2.0, (shape[0] - 1) / 2.0)


@pytest.mark.parametrize("matrix", [UPRIGHT, TURNED, MIRRORED, DEMO])
@pytest.mark.parametrize(
    ("side", "away"),
    [("right", (-1, 0)), ("left", (1, 0)), ("up", (0, 1)), ("down", (0, -1))],
)
def test_an_arrow_moves_the_field_toward_that_side_of_the_image(
    matrix: Matrix2, side: str, away: tuple[int, int]
) -> None:
    dx, dy = nudge_delta(side, 10.0, matrix=matrix)  # type: ignore[arg-type]

    assert math.hypot(dx, dy) == pytest.approx(10.0)
    # The old centre, seen from the new frame, moved the opposite way of the side.
    col, row = pixel_of_stage(dx, dy, 0.0, 0.0, matrix=matrix, image_shape_px=SHAPE)
    c0, r0 = _centre_px(SHAPE)
    d_col, d_row = col - c0, row - r0
    assert math.copysign(1, d_col) == away[0] if away[0] else abs(d_col) < 1e-6
    assert math.copysign(1, d_row) == away[1] if away[1] else abs(d_row) < 1e-6


def test_an_arrow_refuses_a_step_that_is_not_a_positive_number() -> None:
    for step in (0.0, -1.0, math.nan, math.inf):
        with pytest.raises(ValueError, match="a step"):
            nudge_delta("right", step, matrix=UPRIGHT)


def test_a_click_brings_the_clicked_pixel_to_the_centre() -> None:
    c0, r0 = _centre_px(SHAPE)

    dx, dy = click_delta(c0 + 100.0, r0, matrix=DEMO, image_shape_px=SHAPE)

    # Measured for the plan (m5 §36.1): 100 px right gives (+25.0, -0.02) um.
    assert (dx, dy) == pytest.approx((25.0, -0.0195))
    # The clicked pixel is the new frame's centre.
    assert pixel_of_stage(
        dx, dy, dx, dy, matrix=DEMO, image_shape_px=SHAPE
    ) == pytest.approx((c0, r0))
    # The old centre lies 100 px left of the new one.
    col, _row = pixel_of_stage(dx, dy, 0.0, 0.0, matrix=DEMO, image_shape_px=SHAPE)
    assert col == pytest.approx(c0 - 100.0)


def _stop(order: int, name: str, x: float, y: float, well: str = "B2") -> RoutePosition:
    return RoutePosition(
        order=order,
        well=well,
        name=name,
        x_um=x,
        y_um=y,
        z_um=None,
        pfs_offset=None,
        counts={"single": 0},
    )


def _route(*stops: RoutePosition) -> RouteResult:
    return RouteResult(
        objective="40x",
        matrix_um_per_px=UPRIGHT,
        image_shape_px=(60, 100),
        fov_um=(100.0, 60.0),
        labels=("single",),
        positions=stops,
        uncovered={},
        distance_um=0.0,
        travel_s=None,
    )


def _visit(name: str | None, at: tuple[float, float]) -> FieldVisit:
    return FieldVisit(
        name=name,
        well="B2",
        target_um=at,
        reached_um=at,
        frame_number=3,
        asked_s=0.0,
        move_s=0.01,
        frame_s=0.02,
        channel="DAPI",
    )


def test_the_frame_layers_name_the_other_fields_that_reach_into_the_frame() -> None:
    shift = (80.0, -90.0)
    route = _route(
        _stop(0, "B2_r000", 0.0, 0.0),
        _stop(1, "B2_r001", 60.0, 0.0),  # overlaps r000 by 40 um along X
        _stop(2, "B2_r002", 500.0, 0.0),  # far away
    )
    # The stage is at r000 plus the shift.
    visit = _visit("B2_r000", (0.0 + shift[0], 0.0 + shift[1]))
    edge = [(-200.0, 20.0), (200.0, 20.0), (200.0, 400.0), (-200.0, 400.0)]

    others, allowed = frame_layers(route, visit, shift, edge, pixel_size_um=1.0)

    assert (others.name, others.kind, others.colour) == (
        "Others",
        "outlines",
        OVERLAP_COLOUR,
    )
    assert others.texts == ("B2_r001",)
    # Held to the frame: r001's left edge at col 59.5 (its centre 60 px right of the
    # frame's centre at 49.5), its right edge past the frame held to 99.5.
    cols = sorted({c for c, _ in others.rings[0]})
    assert cols == pytest.approx([59.5, 99.5])
    # The allowed area's edge crosses the frame along y = 20 um, row 29.5 - 20 = 9.5.
    assert allowed.kind == "path"
    (path,) = allowed.rings
    assert path, "the edge that crosses the frame is drawn"
    assert all(row == pytest.approx(9.5) for _c, row in path)
    assert min(c for c, _ in path) == pytest.approx(-0.5)
    assert max(c for c, _ in path) == pytest.approx(99.5)
    # No shift: the stage stands on the stop itself.
    alone, _ = frame_layers(
        route, _visit("B2_r000", (0.0, 0.0)), None, [], pixel_size_um=0.0
    )
    assert alone.texts == ("B2_r001",)


def test_the_map_layers_colour_the_current_the_overlapping_and_the_outside_fields() -> (
    None
):
    geometry = WellGeometry(
        well="B2",
        center_um=(0.0, 0.0),
        size_um=(2000.0, 2000.0),
        circular=True,
        rotation_deg=0.0,
    )
    canvas = canvas_of(geometry, 400)
    route = _route(
        _stop(0, "B2_r000", 0.0, 0.0),
        _stop(1, "B2_r001", 60.0, 0.0),
        _stop(2, "B2_r002", -500.0, 0.0),
        _stop(3, "B2_r003", 0.0, 900.0),
        _stop(4, "C3_r000", 0.0, 0.0, well="C3"),
    )
    problems = (
        FieldProblem("B2_r000", "overlap", "B2_r001"),
        FieldProblem("B2_r003", "outside", None),
    )

    band, fields, stage = map_layers(
        canvas,
        MapFlips(x=False, y=False),
        geometry,
        route,
        problems,
        well="B2",
        band_um=100.0,
        current="B2_r002",
        stage_um=(-500.0, 0.0),
    )

    assert band.kind == "ring"
    assert fields.texts == ("1", "2", "3", "4")
    assert fields.colours == (
        OVERLAP_COLOUR,
        OVERLAP_COLOUR,
        CURRENT_COLOUR,
        BAND_COLOUR,
    )
    assert FIELD_COLOUR not in fields.colours
    (point,) = stage.rings
    assert point[0] == pytest.approx(
        (canvas.width_px / 2.0 - 500.0 / canvas.um_per_px, canvas.height_px / 2.0),
        abs=1.0,
    )
    # A field the current one is not, in no problem, is the fields' colour.
    _, plain, no_stage = map_layers(
        canvas,
        MapFlips(x=False, y=False),
        geometry,
        route,
        (),
        well="B2",
        band_um=100.0,
        current=None,
        stage_um=None,
    )
    assert set(plain.colours) == {FIELD_COLOUR}
    assert no_stage.rings == ()


def test_a_point_on_a_field_names_it_and_off_every_field_names_none() -> None:
    route = _route(_stop(0, "B2_r000", 0.0, 0.0), _stop(1, "B2_r001", 500.0, 0.0))

    assert field_at(route, "B2", 40.0, 20.0) == "B2_r000"
    assert field_at(route, "B2", 510.0, -25.0) == "B2_r001"
    assert field_at(route, "B2", 250.0, 0.0) is None
    assert field_at(route, "C3", 0.0, 0.0) is None


def test_the_lines_say_the_problems_the_light_and_the_time() -> None:
    assert problems_line(()) == NO_PROBLEM
    many = tuple(FieldProblem(f"B2_r{k:03d}", "outside", None) for k in range(8))
    line = problems_line((FieldProblem("B2_a001", "overlap", "B2_r000"), *many))
    assert line.startswith("1 overlap and 8 fields outside the allowed area are left: ")
    assert "B2_a001 and B2_r000" in line
    assert line.endswith("and 3 more")
    assert "channel DAPI" in light_line("DAPI", True)
    assert "(not named by the stand)" in light_line("", None)
    assert "auto shutter is off" in light_line(None, False)
    assert time_line(()) == TIME_TARGET
    said = time_line(
        [(0.9, 0.3, 0.4), (0.5, 0.1, 0.2), (0.7, 0.1, 0.2), (0.6, 0.1, 0.2)]
    )
    assert "Key to image: 0.60 s (move 0.10 s, frame 0.20 s)" in said
    assert "4 fields: the first 0.90 s, then a median of 0.60 s" in said


@pytest.mark.parametrize(
    ("overlaps", "outside", "words"),
    [
        (1, 0, "1 overlap and 0 fields outside"),
        (2, 1, "2 overlaps and 1 field outside"),
        (0, 1, "0 overlaps and 1 field outside"),
    ],
)
def test_the_problems_line_says_one_overlap_and_one_field_in_the_singular(
    overlaps: int, outside: int, words: str
) -> None:
    problems = (
        *(FieldProblem(f"B2_a{k}", "overlap", "B2_r000") for k in range(overlaps)),
        *(FieldProblem(f"B2_r{k:03d}", "outside", None) for k in range(outside)),
    )

    assert problems_line(problems).startswith(f"{words} the allowed area are left: ")


def test_the_light_line_tells_on_off_unknown_and_live_apart() -> None:
    on = light_line("BF", True)
    off = light_line("BF", False)
    unknown = light_line("BF", None)
    live = light_line("BF", True, live=True)

    assert on == LIGHT_LINE.format(channel="BF")
    assert off == LIGHT_LEFT.format(channel="BF")
    # An auto shutter that could not be read is not "on": smc says it cannot tell.
    assert unknown == LIGHT_UNKNOWN.format(channel="BF")
    assert live == LIGHT_LIVE.format(channel="BF")
    assert len({on, off, unknown, live}) == 4
    # Live changes nothing of what an off or an unread auto shutter says.
    assert light_line("BF", False, live=True) == off
    assert light_line("BF", None, live=True) == unknown


def test_the_keys_are_the_tables_and_neither_space_nor_enter() -> None:
    assert " " not in EDIT_KEYS
    assert "Enter" not in EDIT_KEYS
    assert {EDIT_KEYS[k] for k in ("n", "PageDown")} == {"next"}
    assert {EDIT_KEYS[k] for k in ("d", "Delete")} == {"delete"}
    # The cells' classes over the frame (m5 §41 D4, D10): the mode and the acceptance.
    assert (EDIT_KEYS["c"], EDIT_KEYS["v"]) == ("cells", "accept")
    assert all(len(k) > 1 or k == k.lower() for k in EDIT_KEYS)
