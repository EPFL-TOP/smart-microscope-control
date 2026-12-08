"""The plate map's pure model (m5 §24.5, #680): the fields' shapes, what a well and a field hold, the frames.

No Panel, no Bokeh, no stand: ``smc.ui.plate_drawing`` is the standard library alone, and
these tests compare it with what the rest of smc says of the same things
(``WellGeometry.contains``, ``geometry.footprint``).
"""

from __future__ import annotations

import itertools
import math

import pytest

from smc.plugins.geometry import footprint
from smc.plugins.slots import WellGeometry
from smc.ui import guide
from smc.ui.plate_drawing import (
    WELL_FRAME_MARGIN,
    FieldShape,
    MapCell,
    MapField,
    MapFlips,
    MapWell,
    PlateDrawing,
    cells_title,
    field_shape,
    map_frame,
    operator_flips,
    plate_frame,
    thin_cells,
    well_frame,
)


def _matrix(
    pixel_um: float, rotation_deg: float, mirrored: bool
) -> tuple[tuple[float, float], tuple[float, float]]:
    """``ps * R(theta) * diag(s, -1)`` of m3 §3.1, written here and not taken from the code."""
    angle = math.radians(rotation_deg)
    cos, sin = math.cos(angle), math.sin(angle)
    sign = -1.0 if mirrored else 1.0
    return (
        (pixel_um * cos * sign, pixel_um * sin),
        (pixel_um * sin * sign, -pixel_um * cos),
    )


def _corners(field: MapField) -> list[tuple[float, float]]:
    """The four corners of a field's turned rectangle, by the shape's own numbers."""
    angle = math.radians(field.shape.angle_deg)
    cos, sin = math.cos(angle), math.sin(angle)
    half_w, half_h = field.shape.width_um / 2, field.shape.height_um / 2
    return [
        (field.x_um + u * cos - v * sin, field.y_um + u * sin + v * cos)
        for u, v in (
            (-half_w, -half_h),
            (half_w, -half_h),
            (half_w, half_h),
            (-half_w, half_h),
        )
    ]


def _same_points(
    first: list[tuple[float, float]], second: list[tuple[float, float]]
) -> bool:
    """Two lists of corners are the same set, whatever their order."""
    return all(
        any(
            math.isclose(a[0], b[0], abs_tol=1e-6)
            and math.isclose(a[1], b[1], abs_tol=1e-6)
            for b in second
        )
        for a in first
    ) and len(first) == len(second)


def test_the_shape_of_an_unturned_camera_is_its_fov() -> None:
    # (height, width) = (60, 80) at 5 µm: 400 µm wide and 300 µm high, not square (FM-73).
    shape = field_shape(_matrix(5.0, 0.0, False), (60, 80))
    assert shape == FieldShape(width_um=400.0, height_um=300.0, angle_deg=0.0)


def test_the_shape_follows_the_cameras_rotation() -> None:
    shape = field_shape(_matrix(5.0, 30.0, False), (60, 80))
    assert shape is not None
    assert shape.angle_deg == pytest.approx(30.0)
    assert shape.width_um == pytest.approx(80 * 5.0)
    assert shape.height_um == pytest.approx(60 * 5.0)
    # The rectangle is the frame's own footprint: its corners are `footprint`'s.
    field = MapField(1000.0, -500.0, shape)
    expected = list(
        footprint(
            1000.0, -500.0, matrix=_matrix(5.0, 30.0, False), image_shape_px=(60, 80)
        )
    )
    assert _same_points(_corners(field), expected)


def test_a_mirrored_camera_draws_the_same_rectangle() -> None:
    for rotation in (0.0, 30.0, -75.0):
        shape = field_shape(_matrix(5.0, rotation, True), (60, 80))
        assert shape is not None
        field = MapField(0.0, 0.0, shape)
        expected = list(
            footprint(
                0.0, 0.0, matrix=_matrix(5.0, rotation, True), image_shape_px=(60, 80)
            )
        )
        assert _same_points(_corners(field), expected)


@pytest.mark.parametrize(
    ("matrix", "shape_px"),
    [
        (((math.nan, 0.0), (0.0, -5.0)), (60, 80)),
        (((math.inf, 0.0), (0.0, -5.0)), (60, 80)),
        (((5.0, 0.0), (0.0, 0.0)), (60, 80)),
        (((5.0, 0.0), (0.0, -5.0)), (0, 80)),
        (((5.0, 0.0), (0.0, -5.0)), (60, 0)),
        (((0.0, 0.0), (0.0, 0.0)), (60, 80)),
    ],
)
def test_a_side_that_is_not_finite_gives_no_shape(
    matrix: tuple[tuple[float, float], tuple[float, float]], shape_px: tuple[int, int]
) -> None:
    assert field_shape(matrix, shape_px) is None


@pytest.mark.parametrize(
    ("circular", "rotation_deg", "size_um"),
    [
        (True, 0.0, (6400.0, 6400.0)),
        (False, 7.0, (3300.0, 3300.0)),
        (False, -20.0, (3000.0, 2000.0)),
    ],
)
def test_a_well_contains_what_well_geometry_contains(
    circular: bool, rotation_deg: float, size_um: tuple[float, float]
) -> None:
    # 81 x 81 points over the well and past its edge, the edge itself among them: the map's
    # double-click and the controller's click must name the same well (0 disagreement on the
    # prototype, §24.5).
    centre = (1000.0, -500.0)
    well = MapWell("A1", centre, size_um, circular, rotation_deg)
    geometry = WellGeometry(
        well="A1",
        center_um=centre,
        size_um=size_um,
        circular=circular,
        rotation_deg=rotation_deg,
    )
    reach = max(size_um) * 0.6
    steps = [-reach + 2 * reach * k / 80 for k in range(81)]
    disagree = [
        (dx, dy)
        for dx, dy in itertools.product(steps, steps)
        if well.contains(centre[0] + dx, centre[1] + dy)
        != geometry.contains(centre[0] + dx, centre[1] + dy)
    ]
    assert disagree == []
    inside = sum(
        well.contains(centre[0] + dx, centre[1] + dy)
        for dx, dy in itertools.product(steps, steps)
    )
    assert 0 < inside < 81 * 81
    # The edge is in, a point that is not finite is out.
    assert well.contains(
        centre[0] + (size_um[0] / 2 if rotation_deg == 0.0 else 0.0), centre[1]
    )
    assert not well.contains(math.nan, centre[1])
    assert not well.contains(centre[0], math.inf)


def test_a_field_holds_its_edge_and_not_a_point_past_it() -> None:
    field = MapField(100.0, 200.0, FieldShape(400.0, 300.0, 0.0))
    assert field.contains(300.0, 200.0)  # the right edge
    assert field.contains(100.0, 350.0)  # the top edge
    assert not field.contains(300.001, 200.0)
    assert not field.contains(100.0, 350.001)
    assert not field.contains(math.nan, 200.0)
    # Turned by 90°: the 400 µm side is along y.
    turned = MapField(0.0, 0.0, FieldShape(400.0, 300.0, 90.0))
    assert turned.contains(0.0, 199.0)
    assert not turned.contains(0.0, 201.0)
    assert turned.contains(149.0, 0.0)
    assert not turned.contains(151.0, 0.0)
    # Turned by 30°: a point along the turned x axis, inside and just past the half-width.
    sloped = MapField(0.0, 0.0, FieldShape(400.0, 300.0, 30.0))
    along = math.radians(30.0)
    assert sloped.contains(199.0 * math.cos(along), 199.0 * math.sin(along))
    assert not sloped.contains(201.0 * math.cos(along), 201.0 * math.sin(along))


def test_the_frame_of_a_well_is_its_outline_grown_by_the_margin() -> None:
    well = MapWell("A1", (1000.0, -500.0), (6400.0, 6400.0), True, 0.0)
    margin = WELL_FRAME_MARGIN * 6400.0
    assert well_frame(well) == (
        pytest.approx((1000.0 - 3200.0 - margin, 1000.0 + 3200.0 + margin)),
        pytest.approx((-500.0 - 3200.0 - margin, -500.0 + 3200.0 + margin)),
    )
    # A square well turned by the plate is framed on its turned box, the larger side's margin
    # on both axes.
    square = MapWell("A1", (0.0, 0.0), (3000.0, 2000.0), False, 90.0)
    (x0, x1), (y0, y1) = well_frame(square)
    assert (x0, x1) == pytest.approx((-1000.0 - 300.0, 1000.0 + 300.0))
    assert (y0, y1) == pytest.approx((-1500.0 - 300.0, 1500.0 + 300.0))


def test_the_plates_frame_is_its_frame_wells_or_all_grown_by_a_pitch() -> None:
    a1 = MapWell("A1", (0.0, 0.0), (6000.0, 6000.0), True, 0.0)
    a2 = MapWell("A2", (9000.0, 0.0), (6000.0, 6000.0), True, 0.0)
    drawing = PlateDrawing(wells=(a1, a2), pitch_um=9000.0)
    assert plate_frame(drawing) == ((-12000.0, 21000.0), (-12000.0, 12000.0))
    # Only A2 named: A2 alone. A name not on the plate: all of them again.
    named = PlateDrawing(wells=(a1, a2), pitch_um=9000.0, frame_wells=("A2",))
    assert plate_frame(named) == ((-3000.0, 21000.0), (-12000.0, 12000.0))
    elsewhere = PlateDrawing(wells=(a1, a2), pitch_um=9000.0, frame_wells=("H12",))
    assert plate_frame(elsewhere) == plate_frame(drawing)
    # A plate with no spacing takes the outline's extent as its margin; no well, no frame.
    coverslip = PlateDrawing(wells=(a1,), pitch_um=0.0)
    assert plate_frame(coverslip) == ((-9000.0, 9000.0), (-9000.0, 9000.0))
    assert plate_frame(PlateDrawing(wells=(), pitch_um=9000.0)) is None


def test_guide_map_frame_is_the_models() -> None:
    # Moved from the guide, which gives it back: every caller and test keeps it.
    assert guide.map_frame is map_frame
    assert map_frame([(0.0, 0.0, 10.0, 20.0)], 5.0) == ((-5.0, 15.0), (-5.0, 25.0))
    with pytest.raises(ValueError, match="at least one outline"):
        map_frame([], 5.0)


@pytest.mark.parametrize(
    ("back", "right", "x", "y"),
    [
        # The demo sample's stand: the map is the stage's drawing.
        ("+Y", "+X", False, False),
        # The Ti2-E's (#540): the map's right and top are the stage's -X and -Y.
        ("-Y", "-X", True, True),
        # Each axis on its own: a lost sign, or X and Y swapped, fails one of these (FM-73).
        ("+Y", "-X", True, False),
        ("-Y", "+X", False, True),
    ],
)
def test_operator_flips_follow_back_and_right_by_direction(
    back: str, right: str, x: bool, y: bool
) -> None:
    assert operator_flips(back, right) == MapFlips(x=x, y=y)


def test_a_pair_on_the_other_axes_or_a_missing_side_has_no_flips() -> None:
    # The back on X and the right on Y is a quarter turn, which the map does not draw.
    assert operator_flips("+X", "+Y") is None
    assert operator_flips("-X", "-Y") is None
    # No side, or one side alone, says nothing about the operator's view.
    assert operator_flips(None, None) is None
    assert operator_flips("-Y", None) is None
    assert operator_flips(None, "-X") is None
    # A side on its own axis twice is not a pair the profile accepts: no flips either.
    assert operator_flips("+Y", "+Y") is None
    assert operator_flips("+X", "+X") is None


def test_one_flip_is_a_mirror_and_two_are_a_turn() -> None:
    assert not MapFlips().mirrored
    assert MapFlips(x=True).mirrored
    assert MapFlips(y=True).mirrored
    assert not MapFlips(x=True, y=True).mirrored


def test_a_drawing_flips_nothing_unless_it_is_told_to() -> None:
    assert PlateDrawing(wells=(), pitch_um=0.0).flips == MapFlips()


def test_the_model_imports_nothing_but_the_standard_library() -> None:
    import ast
    from pathlib import Path

    import smc.ui.plate_drawing as model

    tree = ast.parse(Path(model.__file__).read_text(encoding="utf-8"))
    modules = {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        (node.module or "").split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
    }
    assert modules <= {"__future__", "collections", "dataclasses", "math"}, modules


# --- the cells layer (m5 §27.2 D7) --------------------------------------------------


def _cells(n: int) -> list[MapCell]:
    return [MapCell(float(i), -float(i)) for i in range(n)]


@pytest.mark.parametrize("n", [0, 1, 9, 10])
def test_thin_cells_keeps_every_cell_up_to_the_bound(n: int) -> None:
    cells = _cells(n)
    kept, every = thin_cells(cells, 10)
    assert every == 1
    assert kept == tuple(cells)


@pytest.mark.parametrize(("n", "every"), [(11, 2), (20, 2), (21, 3), (95, 10)])
def test_thin_cells_keeps_every_kth_over_the_bound(n: int, every: int) -> None:
    cells = _cells(n)
    kept, found = thin_cells(cells, 10)
    assert found == every == math.ceil(n / 10)
    # Every k-th from the first, across the whole list: the last wells are drawn too.
    assert kept == tuple(cells[::every])
    assert len(kept) <= 10
    assert kept[-1].x_um >= n - every


def test_thin_cells_takes_a_bound_under_one_as_one() -> None:
    cells = _cells(5)
    assert thin_cells(cells, 0) == ((cells[0],), 5)
    assert thin_cells(cells, -3) == ((cells[0],), 5)


def test_cells_title_is_empty_when_nothing_is_thinned() -> None:
    assert cells_title(5000, 1) == ""
    assert cells_title(45000, 3) == ", 1 in 3 of the 45000 cells drawn"
