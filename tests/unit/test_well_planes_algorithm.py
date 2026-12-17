"""``well-planes``' pure part: what a sweep asks, the next correction, whose a plane is (m5 §30.13.3)."""

from __future__ import annotations

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from smc.plugins.cell_focus.algorithm import MIN_PLANES, Peak, find_peak
from smc.plugins.well_planes.algorithm import (
    LEFT_OUT_NEAR_PEAK,
    MAX_CORRECTIONS,
    PLANE_TOLERANCE_UM,
    SAME_OFFSET_NATIVE,
    asked_for_peak,
    correction_steps,
    edge_side,
    left_out_near_peak,
    next_correction,
    source_of,
    too_few_landed,
)
from smc.plugins.well_planes.plugin import WellPlanesParams, why_words


def _peak(outcome: str) -> Peak:
    return Peak(
        outcome=outcome,  # type: ignore[arg-type]
        best_index=3,
        z_um=12.0 if outcome == "peak" else None,
        prominence=5.0,
    )


@pytest.mark.parametrize(
    ("outcome", "asked"),
    [
        ("peak", "confirm"),
        ("flat", "flat"),
        ("at-edge", "at-edge"),
        ("two-peaks", "two-peaks"),
    ],
)
def test_a_peak_is_confirmed_and_every_other_outcome_is_asked_by_hand(
    outcome: str, asked: str
) -> None:
    assert asked_for_peak(_peak(outcome)) == asked


def test_the_constants_are_the_designs() -> None:
    assert PLANE_TOLERANCE_UM == 1.0
    assert MAX_CORRECTIONS == 3
    assert SAME_OFFSET_NATIVE == 0.5


@pytest.mark.parametrize(
    ("best", "now", "expected"),
    [
        (15.0, 15.0, None),
        (15.0, 14.0, None),  # at the tolerance: within
        (15.0, 16.0, None),
        (15.0, 13.9, 1.1),
        (15.0, 0.0, 15.0),
        (-15.0, 0.0, -15.0),
        (0.0, 10.0, -10.0),
    ],
)
def test_next_correction_is_none_within_the_tolerance_and_signed_outside(
    best: float, now: float, expected: float | None
) -> None:
    correction = next_correction(best, now)
    if expected is None:
        assert correction is None
    else:
        assert correction == pytest.approx(expected)


@pytest.mark.parametrize("now", [math.nan, math.inf, -math.inf])
def test_a_z_that_is_not_finite_is_never_a_move(now: float) -> None:
    assert next_correction(15.0, now) is None


@pytest.mark.parametrize(
    ("asked", "offset", "sweep_offset", "source"),
    [
        ("confirm", 150.0, 150.0, "sweep"),  # kept as it was
        ("confirm", 150.4, 150.0, "sweep"),  # the offset holds whole units (FM-119)
        ("confirm", 170.0, 150.0, "operator"),  # a knob turned
        ("confirm", 150.0, None, "operator"),
        ("flat", 150.0, 150.0, "operator"),  # a focus by hand
        ("no-lock", 0.0, None, "operator"),
        ("off-target", 90.0, None, "operator"),
    ],
)
def test_source_of_tells_a_confirmation_kept_from_the_operators_focus(
    asked: str, offset: float, sweep_offset: float | None, source: str
) -> None:
    assert source_of(asked, offset, sweep_offset) == source  # type: ignore[arg-type]


def test_a_correction_is_split_into_equal_moves_within_the_jog() -> None:
    # The Ti2-E: 50 units at 5.9 units/µm, 8.47 µm a move; 15 µm is two moves of 7.5.
    assert correction_steps(15.0, 50.0 / 5.9) == pytest.approx((7.5, 7.5))
    assert correction_steps(-20.0, 10.0) == pytest.approx((-10.0, -10.0))
    assert correction_steps(3.0, 10.0) == (3.0,)


@pytest.mark.parametrize("limit", [None, 0.0, -1.0, math.nan, math.inf])
def test_with_no_usable_jog_a_correction_is_one_move(limit: float | None) -> None:
    assert correction_steps(15.0, limit) == (15.0,)


@given(
    dz=st.floats(-200.0, 200.0, allow_nan=False).filter(lambda v: abs(v) > 1e-6),
    limit=st.floats(0.1, 100.0, allow_nan=False),
)
def test_the_moves_add_up_to_the_correction_and_each_is_within_the_jog(
    dz: float, limit: float
) -> None:
    moves = correction_steps(dz, limit)
    assert sum(moves) == pytest.approx(dz)
    assert all(abs(move) <= limit * (1 + 1e-9) for move in moves)
    assert all(math.copysign(1.0, move) == math.copysign(1.0, dz) for move in moves)


# --- a plane left out of the sweep (m5 §30.13.7 D82, #1044) ----------------------

#: The rig's sweep: ±30 µm at 2 µm around 0, the cells' plane at 15 µm.
_PLANES = tuple(float(z) for z in range(-30, 31, 2))


def _landed(
    left_out: tuple[float, ...], true_um: float = 15.0
) -> tuple[list[float], list[float]]:
    """The planes that landed and their scores: a Gaussian of 6 µm around ``true_um``."""
    z = [p for p in _PLANES if p not in left_out]
    return z, [math.exp(-(((p - true_um) / 6.0) ** 2) / 2.0) for p in z]


def test_too_few_landed_ends_below_min_planes_and_not_at_it() -> None:
    assert MIN_PLANES == 9
    assert too_few_landed(8, 31) == (
        "only 8 of 31 planes of the sweep landed on their target, fewer than 9"
    )
    assert too_few_landed(0, 31) == (
        "only 0 of 31 planes of the sweep landed on their target, fewer than 9"
    )
    assert too_few_landed(9, 31) is None
    assert too_few_landed(31, 31) is None


def test_the_left_out_bound_is_the_designs() -> None:
    assert LEFT_OUT_NEAR_PEAK == 1


def test_one_plane_left_out_next_to_the_peak_is_allowed() -> None:
    z, scores = _landed((14.0,))
    peak = find_peak(z, scores)
    assert peak.outcome == "peak"
    assert peak.z_um is not None
    near = left_out_near_peak(z, (14.0,), peak.best_index)
    assert near == (14.0,)
    assert len(near) <= LEFT_OUT_NEAR_PEAK
    # Measured: it moves the peak by at most half a step.
    assert abs(peak.z_um - 15.0) <= 1.0


@pytest.mark.parametrize("left_out", [(12.0, 14.0), (16.0, 18.0)])
def test_two_planes_left_out_where_the_peak_is_made_are_named(
    left_out: tuple[float, float],
) -> None:
    z, scores = _landed(left_out)
    peak = find_peak(z, scores)
    assert peak.outcome == "peak"
    assert peak.z_um is not None
    assert left_out_near_peak(z, left_out, peak.best_index) == left_out
    # Why two end the well: the peak moved beyond the plane tolerance.
    assert abs(peak.z_um - 15.0) > PLANE_TOLERANCE_UM


@pytest.mark.parametrize("left_out", [(0.0,), (-20.0, 28.0), (8.0,), (22.0,)])
def test_a_plane_left_out_far_from_the_peak_is_not_near_it(
    left_out: tuple[float, ...],
) -> None:
    z, scores = _landed(left_out)
    peak = find_peak(z, scores)
    assert peak.outcome == "peak"
    assert left_out_near_peak(z, left_out, peak.best_index) == ()
    # Unchanged: the peak is where every plane landed would put it.
    every_z, every_score = _landed(())
    assert peak.z_um == pytest.approx(find_peak(every_z, every_score).z_um)


def test_left_out_near_peak_keeps_the_sweeps_order_and_the_bounds_strict() -> None:
    landed = [0.0, 2.0, 4.0, 6.0, 8.0]
    # The bounds are landed planes 0 and 4 (0 and 8 µm): on them is not between them.
    assert left_out_near_peak(landed, (7.0, 3.0, 8.0, 0.0, -1.0), 2) == (7.0, 3.0)


@pytest.mark.parametrize("best_index", [0, 1, 3, 4, -1])
def test_left_out_near_peak_refuses_an_index_with_no_two_planes_on_a_side(
    best_index: int,
) -> None:
    with pytest.raises(ValueError, match="no two landed planes on each side"):
        left_out_near_peak([0.0, 2.0, 4.0, 6.0, 8.0], (3.0,), best_index)


def test_the_why_words_are_the_designs() -> None:
    assert (
        why_words("flat", range_um=30.0, first="B2")
        == "no peak within 30 µm of B2's plane"
    )
    assert (
        why_words("at-edge", range_um=30.0, first="B2")
        == "the sharpest plane at the sweep's edge"
    )
    assert why_words("two-peaks", range_um=30.0, first="B2") == "two planes of cells"
    assert (
        why_words("no-lock", range_um=30.0, first="B2")
        == "the autofocus did not lock there"
    )
    assert (
        why_words("off-target", range_um=30.0, first="B2")
        == "the lock did not reach the plane it found"
    )
    with pytest.raises(ValueError, match="confirmation"):
        why_words("confirm", range_um=30.0, first="B2")


def _gaussian(centre_um: float, planes: int = 31, step_um: float = 2.0) -> list[float]:
    """The scores of a sweep of ``planes`` from -30 µm, a Gaussian of 6 µm at ``centre_um``."""
    return [
        0.1 + math.exp(-(((-30.0 + k * step_um) - centre_um) ** 2) / (2 * 6.0**2))
        for k in range(planes)
    ]


def test_edge_side_reads_up_when_the_sharpest_run_reaches_the_last_plane() -> None:
    # The issue's case: the cells above the sweep (the sharp plane beyond its highest Z).
    scores = _gaussian(40.0)
    z = [-30.0 + 2.0 * k for k in range(31)]
    assert find_peak(z, scores).outcome == "at-edge"
    assert edge_side(scores) == "up"
    # A rise that ends one plane short of the end still makes the last smoothed plane best.
    assert edge_side([1.0, 2.0, 3.0, 4.0, 5.0, 6.0]) == "up"


def test_edge_side_reads_down_when_it_reaches_the_first() -> None:
    scores = _gaussian(-40.0)
    z = [-30.0 + 2.0 * k for k in range(31)]
    assert find_peak(z, scores).outcome == "at-edge"
    assert edge_side(scores) == "down"
    assert edge_side([6.0, 5.0, 4.0, 3.0, 2.0, 1.0]) == "down"


def test_edge_side_reads_a_plateau_by_the_end_it_reaches() -> None:
    # The run of the smoothed maximum, not its middle, as find_peak reads it: a plateau
    # whose middle is inside but that reaches an end is at that end.
    assert edge_side([0.0, 0.0, 1.0, 5.0, 5.0, 5.0, 5.0, 5.0]) == "up"
    assert edge_side([5.0, 5.0, 5.0, 5.0, 5.0, 1.0, 0.0, 0.0]) == "down"
    # A plateau that reaches both ends is find_peak's flat: no side.
    assert edge_side([5.0] * 8) is None


def test_edge_side_is_none_inside_or_with_fewer_than_three_scores() -> None:
    assert edge_side(_gaussian(0.0)) is None
    assert edge_side([]) is None
    assert edge_side([1.0, 2.0]) is None
    # Three scores make one smoothed plane, which is both the first and the last.
    assert edge_side([1.0, 2.0, 3.0]) is None
    assert edge_side([1.0, math.nan, 3.0, 4.0]) is None


def test_the_params_take_the_wells_as_json_normalised_and_once() -> None:
    params = WellPlanesParams.model_validate({"wells": ["b02", "B3"]})
    assert params.wells == ["B2", "B3"]
    assert params.range_um == 30.0
    assert params.step_um == 2.0
    with pytest.raises(ValueError, match="at least one"):
        WellPlanesParams.model_validate({"wells": []})
    with pytest.raises(ValueError, match="B3 is given twice"):
        WellPlanesParams.model_validate({"wells": ["B3", "b3"]})
