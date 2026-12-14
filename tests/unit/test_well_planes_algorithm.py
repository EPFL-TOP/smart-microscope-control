"""``well-planes``' pure part: what a sweep asks, the next correction, whose a plane is (m5 §30.13.3)."""

from __future__ import annotations

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from smc.plugins.cell_focus.algorithm import Peak
from smc.plugins.well_planes.algorithm import (
    MAX_CORRECTIONS,
    PLANE_TOLERANCE_UM,
    SAME_OFFSET_NATIVE,
    asked_for_peak,
    correction_steps,
    next_correction,
    source_of,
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


def test_the_params_take_the_wells_as_json_normalised_and_once() -> None:
    params = WellPlanesParams.model_validate({"wells": ["b02", "B3"]})
    assert params.wells == ["B2", "B3"]
    assert params.range_um == 30.0
    assert params.step_um == 2.0
    with pytest.raises(ValueError, match="at least one"):
        WellPlanesParams.model_validate({"wells": []})
    with pytest.raises(ValueError, match="B3 is given twice"):
        WellPlanesParams.model_validate({"wells": ["B3", "b3"]})
