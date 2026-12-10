"""``objective-shift``'s arithmetic: two centres of one radius, the order of the edges, the wells' agreement (m3 §34.2 D3, D4).

The points are drawn by hand on circles of a 96-well's radius, 3200 µm, through frame windows
of the Ti2-E's two widths (the 10x's 1553 µm and the 40x's 392 µm, m3 §34.1), each window
centred where the origin's frame was centred on its wall, as the owner's method takes them.
The shift is (+64.9, +167.3), session 7's number, both components non-zero (FM-203), and
every expected value is written out (FM-124).
"""

from __future__ import annotations

import math

import numpy as np
import numpy.typing as npt
import pytest

from smc.plugins.objective_shift.algorithm import (
    TwoCentres,
    edge_order,
    fit_two_centres,
    plate_shift,
)

pytestmark = pytest.mark.filterwarnings("error::RuntimeWarning")

RADIUS_UM = 3200.0
ORIGIN_UM = (-40_500.0, 22_500.0)
SHIFT_UM = (64.9, 167.3)
TARGET_UM = (ORIGIN_UM[0] + SHIFT_UM[0], ORIGIN_UM[1] + SHIFT_UM[1])
WIDE_UM = 1553.0
NARROW_UM = 392.0
POINTS = 64


def _top(
    centre: tuple[float, float], frame_x_um: float, width_um: float
) -> npt.NDArray[np.float64]:
    """The +Y wall's points in a frame of ``width_um`` centred at ``frame_x_um``: x evenly across it."""
    xs = np.linspace(frame_x_um - width_um / 2.0, frame_x_um + width_um / 2.0, POINTS)
    ys = centre[1] + np.sqrt(RADIUS_UM**2 - (xs - centre[0]) ** 2)
    return np.column_stack((xs, ys))


def _left(
    centre: tuple[float, float], frame_y_um: float, width_um: float
) -> npt.NDArray[np.float64]:
    """The -X wall's points in a frame of ``width_um`` centred at ``frame_y_um``: y evenly across it."""
    ys = np.linspace(frame_y_um - width_um / 2.0, frame_y_um + width_um / 2.0, POINTS)
    xs = centre[0] - np.sqrt(RADIUS_UM**2 - (ys - centre[1]) ** 2)
    return np.column_stack((xs, ys))


def _points() -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """The origin's two edges through the wide frame and the target's through the narrow one, at the same frame centres."""
    origin = np.vstack(
        (
            _top(ORIGIN_UM, ORIGIN_UM[0], WIDE_UM),
            _left(ORIGIN_UM, ORIGIN_UM[1], WIDE_UM),
        )
    )
    target = np.vstack(
        (
            _top(TARGET_UM, ORIGIN_UM[0], NARROW_UM),
            _left(TARGET_UM, ORIGIN_UM[1], NARROW_UM),
        )
    )
    return origin, target


def _shift(fit: TwoCentres) -> tuple[float, float]:
    return (
        fit.target_xy_um[0] - fit.origin_xy_um[0],
        fit.target_xy_um[1] - fit.origin_xy_um[1],
    )


def test_two_centres_of_one_radius_give_the_shift_from_arcs_of_two_widths() -> None:
    origin, target = _points()

    fit = fit_two_centres(
        origin, target, start_xy_um=(-40_400.0, 22_400.0), start_radius_um=RADIUS_UM
    )

    assert _shift(fit) == pytest.approx((64.9, 167.3), abs=0.01)
    assert fit.origin_xy_um == pytest.approx((-40_500.0, 22_500.0), abs=0.01)
    assert fit.radius_um == pytest.approx(3200.0, abs=0.01)
    assert fit.rms_um < 0.01


def test_the_radius_is_fitted_from_a_start_300_um_off() -> None:
    origin, target = _points()

    fit = fit_two_centres(
        origin, target, start_xy_um=ORIGIN_UM, start_radius_um=RADIUS_UM + 300.0
    )

    assert fit.radius_um == pytest.approx(3200.0, abs=0.01)
    assert _shift(fit) == pytest.approx((64.9, 167.3), abs=0.01)


def test_a_projection_of_the_same_points_is_off_by_the_arc_and_the_fit_is_not() -> None:
    # The way m3 §34.1 rejects: each edge's position as the median projection of its
    # points on the outward direction, from the same centre, differenced between the
    # objectives. The arc's sagitta over the wide frame (about 24 µm) and the shift's
    # component along the wall move it; the fit is exact on the same points.
    origin, target = _points()
    top_o, left_o = origin[:POINTS], origin[POINTS:]
    top_t, left_t = target[:POINTS], target[POINTS:]
    dy_projected = float(np.median(top_t[:, 1]) - np.median(top_o[:, 1]))
    dx_projected = float(np.median(left_t[:, 0]) - np.median(left_o[:, 0]))

    fit = fit_two_centres(
        origin, target, start_xy_um=ORIGIN_UM, start_radius_um=RADIUS_UM
    )

    assert abs(dy_projected - 167.3) > 5.0
    assert abs(dx_projected - 64.9) > 5.0
    assert _shift(fit) == pytest.approx((64.9, 167.3), abs=0.01)


def test_a_single_arc_or_too_few_points_is_refused() -> None:
    origin, target = _points()
    top_only = origin[:POINTS]

    with pytest.raises(ValueError, match="one arc"):
        fit_two_centres(
            top_only, target, start_xy_um=ORIGIN_UM, start_radius_um=RADIUS_UM
        )
    with pytest.raises(ValueError, match="one arc"):
        fit_two_centres(
            origin,
            target[:POINTS],
            start_xy_um=ORIGIN_UM,
            start_radius_um=RADIUS_UM,
        )
    with pytest.raises(ValueError, match="too few"):
        fit_two_centres(
            origin[:2], target, start_xy_um=ORIGIN_UM, start_radius_um=RADIUS_UM
        )
    with pytest.raises(ValueError, match="too few"):
        fit_two_centres(
            origin, target[:2], start_xy_um=ORIGIN_UM, start_radius_um=RADIUS_UM
        )


def test_a_point_that_is_not_a_number_is_refused() -> None:
    origin, target = _points()
    origin[3, 1] = math.nan

    with pytest.raises(ValueError, match="not a finite number"):
        fit_two_centres(
            origin, target, start_xy_um=ORIGIN_UM, start_radius_um=RADIUS_UM
        )


def test_wells_within_the_bound_give_their_mean_and_wells_over_it_give_none() -> None:
    # Spreads of 4.0 and 6.0 µm against the 5.0 bound, never 5.0 itself.
    within = [(16.0, -40.0), (16.0, -36.0)]
    over = [(16.0, -40.0), (16.0, -34.0)]

    assert plate_shift(within, 5.0) == (
        pytest.approx((16.0, -38.0)),
        pytest.approx(4.0),
    )
    assert plate_shift(over, 5.0) == (None, pytest.approx(6.0))
    # One well: its own, no spread; none: nothing.
    assert plate_shift([(16.0, -40.0)], 5.0) == ((16.0, -40.0), None)
    assert plate_shift([], 5.0) == (None, None)


def test_edge_order_alternates_the_objectives_and_ends_at_the_target() -> None:
    order = edge_order(("B2", "C3"), ("+Y", "-X"), "target")

    assert order == (
        ("B2", "+Y", "target"),
        ("B2", "-X", "origin"),
        ("C3", "+Y", "target"),
        ("C3", "-X", "origin"),
    )
    # The last edge's first objective is the origin: its turn ends at the target.
    assert edge_order(("B2",), ("+Y", "-X"), "origin") == (
        ("B2", "+Y", "origin"),
        ("B2", "-X", "target"),
    )
