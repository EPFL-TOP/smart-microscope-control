"""A well's shift from its edges' texture, the walls' fit as a record (m3 §34.8 D14, D15, #1043).

Pure rules of ``objective_shift.plugin``: no stand and no frame. The demo tests
(``tests/test_objective_shift_demo.py``) run the whole plugin; these pin the cases a demo
stand cannot be made to show cheaply, with the Ti2-E's numbers of 2026-12-15 (the walls
gave (-48.1, +51.2) µm, the droplets (+17, -38) µm).
"""

from __future__ import annotations

import math

import numpy as np
import numpy.typing as npt
import pytest

from smc.plugins.objective_shift import plugin as shift_module
from smc.plugins.objective_shift.algorithm import Objective
from smc.plugins.slots import EdgeTexture, ShiftEdge, ShiftWell, WallFrame, WallSide

RADIUS_UM = 7750.0
WALLS_TARGET_CENTRE = (-48.1, 51.2)


def _frame(side: WallSide) -> WallFrame:
    return WallFrame(side=side, x_um=0.0, y_um=0.0, n_points=176, frames=1)


def _edge(
    side: WallSide,
    shift: tuple[float, float] | None = None,
    *,
    texture_problem: str | None = None,
    wall_problem: str | None = None,
) -> ShiftEdge:
    """An edge that told ``shift``, one whose texture did not (``texture_problem``), or one whose wall was lost (``wall_problem``)."""
    if wall_problem is not None:
        return ShiftEdge(
            side=side,
            first="origin",
            origin=_frame(side),
            target=None,
            moved_um=None,
            problem=wall_problem,
        )
    texture = EdgeTexture(
        shift_xy_um=shift,
        peak=0.3 if shift is not None else None,
        ratio=3.0 if shift is not None else None,
        problem=texture_problem,
    )
    return ShiftEdge(
        side=side,
        first="origin",
        origin=_frame(side),
        target=_frame(side),
        moved_um=0.0,
        problem=None,
        texture=texture,
    )


def _arc(centre: tuple[float, float], theta_deg: float) -> npt.NDArray[np.float64]:
    """Points on the circle about ``centre`` at ``theta_deg`` (0 is +X, 90 is +Y), 128 µm of it."""
    half = math.degrees(64.0 / RADIUS_UM)
    thetas = np.radians(np.linspace(theta_deg - half, theta_deg + half, 30))
    return np.column_stack(
        (centre[0] + RADIUS_UM * np.cos(thetas), centre[1] + RADIUS_UM * np.sin(thetas))
    )


def _points(
    target_centre: tuple[float, float],
) -> dict[Objective, list[npt.NDArray[np.float64]]]:
    """The wall points of a well's +Y and -X edges: the origin's circle about (0, 0), the target's about ``target_centre``."""
    return {
        "origin": [_arc((0.0, 0.0), 90.0), _arc((0.0, 0.0), 180.0)],
        "target": [_arc(target_centre, 90.0), _arc(target_centre, 180.0)],
    }


def _well(
    edges: tuple[ShiftEdge, ...],
    *,
    walls_target: tuple[float, float] = WALLS_TARGET_CENTRE,
    problem: str | None = None,
    max_spread_um: float = 5.0,
) -> tuple[ShiftWell, list[str]]:
    return shift_module._well_result(
        "B3",
        edges,
        _points(walls_target),
        problem,
        centre=(0.0, 0.0),
        radius_um=RADIUS_UM,
        coarser_um=1.125,
        max_spread_um=max_spread_um,
    )


def test_session_10s_two_edges_give_their_mean_and_the_walls_stay_a_record() -> None:
    # The Ti2-E, 2026-12-15: the texture of the +Y edge says (+16.92, -42.96) and of the -X
    # edge (+18.99, -40.33), 3.35 µm apart against a bound of 5; the walls' two circles say
    # (-48.1, +51.2), 127 µm from them, with an rms that passes every bound.
    top = _edge("+Y", (16.92, -42.96))
    side = _edge("-X", (18.99, -40.33))

    well, lines = _well((top, side))

    assert well.problem is None
    assert well.shift_xy_um == pytest.approx((17.955, -41.645), abs=1e-6)
    assert well.walls_shift_xy_um == pytest.approx(WALLS_TARGET_CENTRE, abs=0.5)
    assert well.radius_um == pytest.approx(RADIUS_UM, abs=1.0)
    assert len(lines) == 1
    assert "do not lie at one place under the two objectives" in lines[0]
    assert "B3's walls give a shift of (-48.1, +51.2)" in lines[0]


def test_walls_that_agree_with_the_texture_leave_no_line() -> None:
    top = _edge("+Y", (16.0, -40.0))
    side = _edge("-X", (16.5, -40.5))

    well, lines = _well((top, side), walls_target=(16.0, -40.0))

    assert well.shift_xy_um == pytest.approx((16.25, -40.25))
    assert well.walls_shift_xy_um == pytest.approx((16.0, -40.0), abs=0.5)
    assert lines == []


def test_two_edges_that_lie_further_apart_than_the_bound_give_no_shift() -> None:
    top = _edge("+Y", (10.0, -40.0))
    side = _edge("-X", (18.0, -40.0))

    well, lines = _well((top, side))

    assert well.shift_xy_um is None
    assert well.problem is not None
    assert "two edges do not agree" in well.problem
    assert "+Y edge's (+10.00, -40.00)" in well.problem
    assert "-X edge's (+18.00, -40.00)" in well.problem
    assert "8.00 µm apart against a bound of 5 µm" in well.problem
    # The walls are fitted all the same, and never fill the gap.
    assert well.walls_shift_xy_um is not None
    assert not any("alone" in line for line in lines)


def test_the_edges_bound_is_the_parameters() -> None:
    top = _edge("+Y", (10.0, -40.0))
    side = _edge("-X", (18.0, -40.0))

    well, _ = _well((top, side), max_spread_um=10.0)

    assert well.shift_xy_um == pytest.approx((14.0, -40.0))


def test_one_edge_that_tells_gives_the_well_its_shift_and_a_line_names_the_other() -> (
    None
):
    top = _edge("+Y", texture_problem="too little of the well inside the wall")
    side = _edge("-X", (16.2, -39.9))

    well, lines = _well((top, side), walls_target=(16.0, -40.0))

    assert well.shift_xy_um == (16.2, -39.9)
    assert well.problem is None
    alone = [line for line in lines if "alone" in line]
    assert len(alone) == 1
    assert "B3's shift is the -X edge's texture alone" in alone[0]
    assert "no second edge checked it" in alone[0]
    assert "+Y edge: too little of the well inside the wall" in alone[0]


def test_one_edge_that_tells_and_one_whose_wall_was_lost_gives_the_well_its_shift() -> (
    None
):
    # An edge with a wall problem ends the well's edges (D5): the well is the first edge's.
    top = _edge("+Y", (16.2, -39.9))
    side = _edge("-X", wall_problem="the wall of B3's -X side was lost")

    well, lines = _well((top, side), problem="the wall of B3's -X side was lost")

    assert well.shift_xy_um == (16.2, -39.9)
    assert well.problem is None
    # No walls' fit when an edge was lost: one arc, not two edges.
    assert well.walls_shift_xy_um is None
    assert well.origin_centre_xy_um is None
    assert any(
        "+Y edge's texture alone" in line
        and "the wall of B3's -X side was lost" in line
        for line in lines
    )


def test_no_edge_that_tells_gives_no_shift_and_the_reasons_of_each() -> None:
    top = _edge("+Y", texture_problem="the texture does not tell: 1.10 times the next")
    side = _edge("-X", texture_problem="too little of the well inside the wall")

    well, lines = _well((top, side))

    assert well.shift_xy_um is None
    assert well.problem == (
        "+Y edge: the texture does not tell: 1.10 times the next; "
        "-X edge: too little of the well inside the wall"
    )
    # The walls' value is in the record and nowhere else.
    assert well.walls_shift_xy_um == pytest.approx(WALLS_TARGET_CENTRE, abs=0.5)
    assert lines == []


def test_an_edge_lost_first_is_the_wells_problem_as_it_was_before() -> None:
    lost = "under 10x: no wall found on B3's +Y side in 12 frames"

    well, lines = _well((_edge("+Y", wall_problem=lost),), problem=lost)

    assert well.shift_xy_um is None
    assert well.problem == lost
    assert lines == []


def test_a_walls_fit_that_is_refused_is_a_line_and_not_the_wells_problem() -> None:
    # Both edges' points on one arc of the circle (the same side twice): the fit is refused
    # ("one arc"), and that is no reason to drop a shift the texture gave.
    top = _edge("+Y", (16.0, -40.0))
    side = _edge("-X", (16.5, -40.5))
    one_arc = {
        "origin": [_arc((0.0, 0.0), 90.0), _arc((0.0, 0.0), 90.0)],
        "target": [_arc((16.0, -40.0), 90.0), _arc((16.0, -40.0), 90.0)],
    }

    well, lines = shift_module._well_result(
        "B3",
        (top, side),
        one_arc,
        None,
        centre=(0.0, 0.0),
        radius_um=RADIUS_UM,
        coarser_um=1.125,
        max_spread_um=5.0,
    )

    assert well.shift_xy_um == pytest.approx((16.25, -40.25))
    assert well.problem is None
    assert well.walls_shift_xy_um is None
    assert any("refused" in line and "record only" in line for line in lines)
