"""The seed of a first lock from an objective's offset law, on numbers alone (m2 §12.14 D21).

The law is the Ti2-E's at the 10x (session 8, #839): Z ~ 3020.3 + 0.1575 x offset under lock,
measured over Z 3018.8 to 4239.8 µm, the seed 10 µm under Z by eye. The offset's soft limits are
the shipped (0, 20000) unless a test says otherwise. Messages are compared whole (FM-45).
"""

from __future__ import annotations

import math

import pytest

from smc.hardware.offset_law import (
    SeedOutcome,
    agreed_z_um,
    place_constant_um,
    seed_offset,
)
from smc.hardware.profile import OffsetLaw

LAW = OffsetLaw(
    intercept_um=3020.3,
    um_per_unit=0.1575,
    z_range_um=(3018.8, 4239.8),
    below_um=10.0,
    measured="Ti2-E session 8",
)
LIMITS = (0.0, 20000.0)
#: Session 9's Z by eye at the 10x, in C5 (#884).
S9_EYE_Z_UM = 4234.60


def test_session_9s_eye_z_gives_the_seed_7646() -> None:
    outcome = seed_offset(LAW, S9_EYE_Z_UM, away="decreasing", limits=LIMITS)

    assert outcome.offset == 7646.0
    assert outcome.target_um == pytest.approx(4224.60)
    assert outcome.why == ""


def test_the_seed_is_rounded_down_to_a_whole_unit() -> None:
    # A Z whose raw offset is 7646.9: rounded to the nearest it would be 7647, whose plane lies
    # nearer the sample than the target (FM-119, D20's sign rule).
    z_um = 3020.3 + 10.0 + 7646.9 * 0.1575
    raw = (z_um - 10.0 - 3020.3) / 0.1575
    assert raw - math.floor(raw) > 0.5

    outcome = seed_offset(LAW, z_um, away="decreasing", limits=LIMITS)

    assert outcome.offset == 7646.0


def test_an_increasing_stand_puts_the_seed_above_the_eyes_z() -> None:
    # On an "increasing" stand a lower offset names a higher Z (D20): the slope is negative, and
    # the target lies below_um above Z by eye, away from the sample.
    law = LAW.model_copy(update={"intercept_um": 5000.0, "um_per_unit": -0.1575})

    outcome = seed_offset(law, S9_EYE_Z_UM, away="increasing", limits=LIMITS)

    assert outcome.target_um == pytest.approx(S9_EYE_Z_UM + 10.0)
    assert outcome.offset == math.floor((S9_EYE_Z_UM + 10.0 - 5000.0) / -0.1575)
    assert outcome.offset == 4796.0  # raw 4796.19: rounded down, to a higher Z


@pytest.mark.parametrize("z_um", [4239.81, 3018.79])
def test_a_z_outside_the_measured_range_gets_no_seed_and_names_the_range(
    z_um: float,
) -> None:
    outcome = seed_offset(LAW, z_um, away="decreasing", limits=LIMITS)

    assert outcome == SeedOutcome(
        None,
        z_um - 10.0,
        f"Z {z_um:.2f} µm lies outside the law's measured range [3018.8, 4239.8] µm",
    )


@pytest.mark.parametrize(("z_um", "offset"), [(4239.8, 7679.0), (3035.0, 29.0)])
def test_a_z_on_or_inside_the_ranges_bounds_is_seeded(
    z_um: float, offset: float
) -> None:
    assert seed_offset(LAW, z_um, away="decreasing", limits=LIMITS).offset == offset


@pytest.mark.parametrize(
    ("z_um", "offset"),
    # 3025.0 gives -34; 3030.4 gives 0 (raw 0.63), which equals the floor.
    [(3025.0, -34), (3030.4, 0)],
)
def test_a_seed_at_or_below_the_floor_gets_no_seed(z_um: float, offset: int) -> None:
    outcome = seed_offset(LAW, z_um, away="decreasing", limits=LIMITS)

    assert outcome.offset is None
    assert outcome.why == (
        f"the law gives offset {offset} for Z {z_um - 10.0:.2f} µm, at or below the "
        f"floor (0)"
    )


def test_a_seed_above_the_upper_soft_limit_gets_no_seed() -> None:
    outcome = seed_offset(LAW, S9_EYE_Z_UM, away="decreasing", limits=(0.0, 7000.0))

    assert outcome.offset is None
    assert outcome.why == (
        "the law gives offset 7646 for Z 4224.60 µm, above the offset's soft limits "
        "(7000)"
    )


def test_a_seed_at_the_upper_soft_limit_is_seeded() -> None:
    # The upper bound is a value the device may hold: only above it is refused.
    outcome = seed_offset(LAW, S9_EYE_Z_UM, away="decreasing", limits=(0.0, 7646.0))

    assert outcome.offset == 7646.0


@pytest.mark.parametrize("z_um", [math.nan, math.inf, -math.inf])
def test_a_z_that_is_not_finite_gets_no_seed(z_um: float) -> None:
    outcome = seed_offset(LAW, z_um, away="decreasing", limits=LIMITS)

    assert outcome.offset is None
    assert outcome.why == f"Z {z_um!r} µm is not a finite number"


# --- two locks: the probe, the place's constant, the second seed (m2 §12.14.4) ------------


def test_the_probe_seed_for_session_9s_eye_z_is_7201() -> None:
    # floor((4234.60 - 80 - 3020.3) / 0.1575) = floor(7201.9)
    outcome = seed_offset(
        LAW, S9_EYE_Z_UM, away="decreasing", limits=LIMITS, below_um=80.0
    )

    assert outcome.offset == 7201.0
    assert outcome.target_um == pytest.approx(4154.60)


def test_a_seed_from_the_place_constant_lands_10_um_under_the_eye() -> None:
    # floor((4224.60 - 2954.3) / 0.1575) = floor(8065.4): the law's below_um, the place's constant.
    outcome = seed_offset(
        LAW, S9_EYE_Z_UM, away="decreasing", limits=LIMITS, intercept_um=2954.3
    )

    assert outcome.offset == 8065.0
    assert outcome.target_um == pytest.approx(4224.60)
    assert pytest.approx(4224.54, abs=0.01) == 2954.3 + 0.1575 * 8065


def test_the_place_constant_of_c3_on_2026_12_15_is_2954_37() -> None:
    # C3 of the plate of 2026-12-15: Z 4126.8 µm under the lock at the seed 7444 (#1047).
    assert place_constant_um(LAW, 4126.8, 7444.0) == pytest.approx(2954.37)


@pytest.mark.parametrize(
    ("below_um", "intercept_um", "why"),
    [
        (None, math.nan, "the intercept nan µm is not a finite number"),
        (math.inf, None, "below_um inf µm is not a finite number"),
    ],
    ids=["nan-intercept", "inf-below"],
)
def test_an_override_that_is_not_finite_gets_no_seed(
    below_um: float | None, intercept_um: float | None, why: str
) -> None:
    outcome = seed_offset(
        LAW,
        S9_EYE_Z_UM,
        away="decreasing",
        limits=LIMITS,
        below_um=below_um,
        intercept_um=intercept_um,
    )

    assert outcome.offset is None
    assert outcome.why == why


def test_agreed_z_is_the_median_of_reads_within_the_tolerance() -> None:
    # Asymmetric: the median 4088.44 is neither the mean (4088.4467) nor the last read.
    assert agreed_z_um([4088.40, 4088.50, 4088.44], 0.5) == 4088.44


def test_reads_further_apart_than_the_tolerance_agree_on_nothing() -> None:
    assert agreed_z_um([4088.0, 4089.2, 4088.1], 0.5) is None


def test_one_late_read_of_8_um_among_three_agrees_on_nothing() -> None:
    # Two of three agree; the late one is refused, not outvoted (FM-39, m2 §12.14.4 D30).
    assert agreed_z_um([4080.46, 4088.46, 4088.46], 0.5) is None


@pytest.mark.parametrize("bad", [math.nan, math.inf])
def test_a_read_that_is_not_finite_agrees_on_nothing(bad: float) -> None:
    assert agreed_z_um([4088.46, bad, 4088.46], 0.5) is None


def test_no_reads_agree_on_nothing() -> None:
    assert agreed_z_um([], 0.5) is None
