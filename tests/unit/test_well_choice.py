"""``smc.ui.well_choice``: one well's layers of the survey's choice, in the drawn picture's pixels (m5 §34.3).

Pure, over records written by hand: the fields are where ``drawn_point`` puts the corners of
the stops' footprints under the four ``MapFlips`` and a camera turned and mirrored, and the band's
inner ring lies on the well shrunk by the band (``WellGeometry.contains``' own rule).
"""

from __future__ import annotations

import math
from collections.abc import Iterable

import pytest

from select_fields_seed import CENTRES, RADIUS_UM, SHAPE, cell_at, matrix_of
from smc.data.draw import canvas_of
from smc.plugins.geometry import footprint
from smc.plugins.slots import Cell, RoutePosition, RouteResult, WellGeometry
from smc.recipes.plate_to_nis import WALL_MARGIN_UM
from smc.ui.plate_drawing import MapFlips
from smc.ui.well_choice import (
    MAX_BAND_UM,
    WellChoice,
    band_of,
    band_rings,
    choice_counts,
    well_choice,
)
from smc.ui.well_mosaic import drawn_point, picture_point

#: The 40x camera of the route: turned 30 degrees and mirrored, so that a footprint is neither
#: upright nor its corners in the order an upright camera would give.
TURNED = matrix_of(5.0, 30.0, True)
FLIPS = [MapFlips(x=x, y=y) for x in (False, True) for y in (False, True)]
GEOMETRY = {
    well: WellGeometry(
        well=well,
        center_um=centre,
        size_um=(2 * RADIUS_UM, 2 * RADIUS_UM),
        circular=True,
        rotation_deg=0.0,
    )
    for well, centre in CENTRES.items()
}
CANVAS = canvas_of(GEOMETRY["A1"], 2000)


def _stop(
    well: str, order: int, dx: float, dy: float, counts: dict[str, int]
) -> RoutePosition:
    cx, cy = CENTRES[well]
    return RoutePosition(
        order=order,
        well=well,
        name=f"{well}_{order:04d}",
        x_um=cx + dx,
        y_um=cy + dy,
        z_um=None,
        pfs_offset=None,
        counts=counts,
    )


def _route(*stops: RoutePosition, labels: tuple[str, ...] = ("single",)) -> RouteResult:
    return RouteResult(
        objective="Nikon 40X Plan Fluor",
        matrix_um_per_px=TURNED,
        image_shape_px=SHAPE,
        fov_um=(400.0, 300.0),
        labels=labels,
        positions=stops,
        uncovered={},
        distance_um=0.0,
        travel_s=None,
    )


#: Three stops in A1 and two in A2, interleaved in the list as the route orders them.
STOPS = (
    _stop("A1", 0, -900.0, 400.0, {"single": 2}),
    _stop("A2", 1, 0.0, 0.0, {"single": 5}),
    _stop("A1", 2, 600.0, -300.0, {"single": 1}),
    _stop("A1", 3, 1200.0, 900.0, {"single": 4}),
    _stop("A2", 4, -500.0, 800.0, {"single": 3}),
)


NO_FLIPS = MapFlips()


def _choice(
    flips: MapFlips = NO_FLIPS,
    *,
    route: RouteResult | None = None,
    cells: tuple[Cell, ...] = (),
    well: str = "A1",
    band_um: float = 800.0,
) -> WellChoice:
    return well_choice(
        CANVAS,
        flips,
        GEOMETRY[well],
        route or _route(*STOPS),
        cells,
        well=well,
        band_um=band_um,
    )


def _flat(points: Iterable[tuple[float, float]]) -> list[float]:
    """Points as one list of numbers: ``pytest.approx`` does not take nested ones."""
    return [value for point in points for value in point]


def test_the_fields_are_the_footprints_of_the_wells_stops_only() -> None:
    choice = _choice()

    # A1's three stops, not A2's two; each a rectangle of four corners.
    assert choice.n_fields == 3
    assert len(choice.fields) == 3
    assert all(len(corners) == 4 for corners in choice.fields)
    # Each stop's footprint, as the camera turned and mirrored puts it, drawn by drawn_point.
    for stop, corners in zip(
        (STOPS[0], STOPS[2], STOPS[3]), choice.fields, strict=True
    ):
        stage = footprint(stop.x_um, stop.y_um, matrix=TURNED, image_shape_px=SHAPE)
        for (x, y), (col, row) in zip(stage, corners, strict=True):
            want_row, want_col = drawn_point(CANVAS, MapFlips(), x, y)
            assert (col, row) == pytest.approx((want_col, want_row))
    # The turned footprint is not an upright box: the first edge is not horizontal.
    first, second = choice.fields[0][0], choice.fields[0][1]
    assert abs(second[1] - first[1]) > 1.0
    # A2 draws its own two.
    other = _choice(well="A2")
    assert other.n_fields == 2
    assert len(other.fields) == 2


@pytest.mark.parametrize("flips", FLIPS)
def test_a_field_corner_is_drawn_where_drawn_point_puts_it_under_the_four_flips(
    flips: MapFlips,
) -> None:
    choice = _choice(flips)
    scale = CANVAS.um_per_px
    stop = STOPS[0]
    stage = footprint(stop.x_um, stop.y_um, matrix=TURNED, image_shape_px=SHAPE)
    for (x, y), (col, row) in zip(stage, choice.fields[0], strict=True):
        # By hand, not by drawn_point: the canvas pixel's continuous coordinate (px_of is
        # centre-based), then the flips.
        want_col, want_row = (v + 0.5 for v in CANVAS.px_of(x, y))
        if flips.x:
            want_col = CANVAS.width_px - want_col
        if flips.y:
            want_row = CANVAS.height_px - want_row
        assert (col, row) == pytest.approx((want_col, want_row))
        # And picture_point, the click's own rule, brings the stage corner back.
        back_x, back_y = picture_point(CANVAS, flips, col * scale, row * scale)
        assert back_x == pytest.approx(x, abs=1e-9)
        assert back_y == pytest.approx(y, abs=1e-9)


def test_the_route_is_in_the_records_order_and_the_numbers_are_the_lists() -> None:
    choice = _choice()

    # A1's stops are orders 0, 2 and 3 of the whole list: numbered 1, 3 and 4.
    assert choice.orders == (1, 3, 4)
    scale_free = [
        drawn_point(CANVAS, MapFlips(), s.x_um, s.y_um)
        for s in (STOPS[0], STOPS[2], STOPS[3])
    ]
    assert _flat(choice.route) == pytest.approx(
        _flat((col, row) for row, col in scale_free)
    )
    # A route written out of order still draws in the list's order.
    shuffled = _route(STOPS[3], STOPS[0], STOPS[2], STOPS[1], STOPS[4])
    again = _choice(route=shuffled)
    assert again.orders == (1, 3, 4)
    assert again.route == choice.route


def test_only_the_cells_of_the_routes_labels_and_of_the_well_are_drawn() -> None:
    cells = (
        cell_at("A1", 10.0, 10.0),
        cell_at("A1", -300.0, 200.0),
        cell_at("A1", 5.0, 5.0, label="debris"),  # a label the route did not want
        cell_at("A2", 10.0, 10.0),  # another well's
        cell_at(
            "A1", 1.0e9, 0.0
        ),  # a record gone wrong: off the picture, not drawn (FM-74)
    )
    choice = _choice(cells=cells)

    assert len(choice.cells) == 2
    want = [drawn_point(CANVAS, MapFlips(), c.x_um, c.y_um) for c in cells[:2]]
    assert _flat(choice.cells) == pytest.approx(_flat((col, row) for row, col in want))
    # A route that wanted the other label draws that one.
    debris = _choice(cells=cells, route=_route(*STOPS, labels=("debris",)))
    assert len(debris.cells) == 1


def test_the_bands_inner_ring_lies_on_the_well_shrunk_by_the_band() -> None:
    geometry = GEOMETRY["A1"]
    scale = CANVAS.um_per_px
    for flips in FLIPS:
        choice = _choice(flips, band_um=800.0)
        assert choice.band_um == 800.0
        assert choice.band_inner
        for col, row in choice.band_inner:
            x, y = picture_point(CANVAS, flips, col * scale, row * scale)
            assert geometry.contains(x, y, margin_um=800.0 - 1e-6)
            assert not geometry.contains(x, y, margin_um=800.0 + 1.0)
        # The outer ring is the wall itself.
        for col, row in choice.band_outer:
            x, y = picture_point(CANVAS, flips, col * scale, row * scale)
            assert math.hypot(
                x - CENTRES["A1"][0], y - CENTRES["A1"][1]
            ) == pytest.approx(RADIUS_UM, abs=1e-6)


def test_a_band_at_the_radius_leaves_no_inner_ring() -> None:
    choice = _choice(band_um=RADIUS_UM)

    assert choice.band_inner == ()
    # The wall is still drawn: the whole well is band.
    assert choice.band_outer
    # A band beyond the radius too.
    assert _choice(band_um=MAX_BAND_UM).band_inner == ()


def test_a_band_that_is_negative_is_refused() -> None:
    with pytest.raises(ValueError, match="margin_um"):
        _choice(band_um=-1.0)
    with pytest.raises(ValueError, match="margin_um"):
        band_rings(CANVAS, MapFlips(), GEOMETRY["A1"], band_um=-1.0)


def test_the_bands_rings_alone_are_the_choices_when_no_route_was_made() -> None:
    # A choice that was stopped or failed leaves no route: the picture keeps the band alone, and
    # it is the very ring a choice draws (one function makes both).
    for flips in FLIPS:
        choice = _choice(flips, band_um=1500.0)
        assert band_rings(CANVAS, flips, GEOMETRY["A1"], band_um=1500.0) == (
            choice.band_outer,
            choice.band_inner,
        )
    outer, inner = band_rings(CANVAS, MapFlips(), GEOMETRY["A1"], band_um=MAX_BAND_UM)
    assert outer
    assert inner == ()


def test_a_field_far_off_the_picture_is_held_on_its_edge_and_cannot_grow_the_range() -> (
    None
):
    # A route record is data (FM-125, FM-74, FM-75): a stop 1e300 um away is a finite number,
    # whose drawn corners would take the figure's range with them. They are held on the edge.
    far = _stop("A1", 5, 1.0e300, 0.0, {"single": 1})
    choice = _choice(route=_route(*STOPS, far))

    assert choice.n_fields == 4
    assert len(choice.fields) == 4
    for corners in (*choice.fields, choice.route):
        for col, row in corners:
            assert 0.0 <= col <= CANVAS.width_px
            assert 0.0 <= row <= CANVAS.height_px


def test_a_stop_whose_position_is_not_a_number_is_counted_and_not_drawn() -> None:
    # The model refuses a nan, so the record is built around its validation: whatever a file
    # of another smc holds, no nan reaches the figure.
    broken = RoutePosition.model_construct(
        order=5,
        well="A1",
        name="A1_0005",
        x_um=math.nan,
        y_um=0.0,
        z_um=None,
        pfs_offset=None,
        counts={"single": 1},
    )
    route = RouteResult.model_construct(
        **{**_route(*STOPS).__dict__, "positions": (*STOPS, broken)}
    )
    choice = _choice(route=route)

    assert choice.n_fields == 4
    assert len(choice.fields) == 3
    assert choice.orders == (1, 3, 4)
    assert len(choice.route) == 3


def test_choice_counts_per_well_with_a_well_with_no_stop() -> None:
    counts = choice_counts(_route(*STOPS), ["A1", "B1", "A2"])

    # In the plan's order; A1 holds the objects of its three stops, B1 has none.
    assert list(counts) == ["A1", "B1", "A2"]
    assert counts == {"A1": (3, 7), "B1": (0, 0), "A2": (2, 8)}
    # A stop of a well that the plan does not list is counted nowhere.
    assert choice_counts(_route(*STOPS), ["A1"]) == {"A1": (3, 7)}


def test_n_objects_is_the_sum_of_the_stops_counts() -> None:
    assert _choice().n_objects == 2 + 1 + 4


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"wall_margin_um": "650"},
        {"wall_margin_um": -5},
        {"wall_margin_um": math.nan},
        {"wall_margin_um": math.inf},
        {"wall_margin_um": True},
        {"wall_margin_um": None},
    ],
)
def test_band_of_a_missing_a_text_a_negative_and_a_nan_value_is_the_stands(
    params: dict[str, object],
) -> None:
    assert band_of(params) == WALL_MARGIN_UM == 800.0


def test_band_of_a_number_is_that_number() -> None:
    assert band_of({"wall_margin_um": 650}) == 650.0
    assert band_of({"wall_margin_um": 0.0}) == 0.0
    assert band_of({"wall_margin_um": 1234.5, "other": "x"}) == 1234.5
