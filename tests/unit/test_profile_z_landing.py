"""``[safety] z_landing_wait_s``, ``[safety.turn_z_step_um]`` and ``turn_z_step`` (m2 §16, #838).

The wait is how long a Z move's end read is read again when it lies beyond 1 µm of
its target, and the Ti2-E sets none until session 9 measures it. The bands are the
steps a turn between two objectives was read to make, and a step outside its band
brings Z back by the one farther from the sample. Messages are compared whole
(FM-45).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from smc.hardware.profile import (
    MAX_Z_OFFSET_UM,
    TURN_Z_STEP_TOLERANCE_UM,
    Profile,
    SafetySection,
    TurnZStep,
)
from smc.hardware.safety import MAX_Z_LANDING_WAIT_S

REPO = Path(__file__).resolve().parents[2]
TEN, FORTY, FOUR = "2-Plan Fluor 10x", "3-Plan Apo LmbdD0.25 40x", "1-Plan Fluor 4x"
#: A table of bands needs a direction and a height (m2 §16 D7, §16.7 D16).
DECREASING = {"z_away_from_sample": "decreasing", "turret_turn_z_um": 3700.0}
INCREASING = {"z_away_from_sample": "increasing", "turret_turn_z_um": 3700.0}
BAND = {TEN: {FORTY: [-47.6, -47.3]}}


def _refusal(**safety: Any) -> str:
    with pytest.raises(ValidationError) as refused:
        SafetySection.model_validate(safety)
    return str(refused.value)


def _decreasing(**more: Any) -> SafetySection:
    return SafetySection.model_validate({**DECREASING, "turn_z_step_um": BAND, **more})


# --- z_landing_wait_s ------------------------------------------------------------------


def test_z_landing_wait_s_loads_and_defaults_to_none() -> None:
    assert SafetySection().z_landing_wait_s is None
    assert Profile.demo().safety.z_landing_wait_s is None
    assert (
        SafetySection.model_validate({"z_landing_wait_s": 0.7}).z_landing_wait_s == 0.7
    )
    assert SafetySection.model_validate({"z_landing_wait_s": 2}).z_landing_wait_s == 2.0
    at_the_bound = SafetySection.model_validate(
        {"z_landing_wait_s": MAX_Z_LANDING_WAIT_S}
    )
    assert at_the_bound.z_landing_wait_s == 120.0


def test_z_landing_wait_s_refuses_a_boolean() -> None:
    # pydantic's lax mode would read `true` as a wait of one second (#106).
    assert "z_landing_wait_s must be a number, not a boolean (got true)" in _refusal(
        z_landing_wait_s=True
    )


@pytest.mark.parametrize(
    "value",
    [0.0, -1.0, math.inf, -math.inf, math.nan, 120.5],
    ids=["zero", "negative", "inf", "-inf", "nan", "above-120"],
)
def test_z_landing_wait_s_refuses_zero_negative_infinite_and_above_120(
    value: float,
) -> None:
    assert (
        f"z_landing_wait_s must be a finite number of seconds above 0 and at most "
        f"120, got {value}: the wait holds the microscope lock; leave it out to read "
        f"a move's end once"
    ) in _refusal(z_landing_wait_s=value)


# --- [safety.turn_z_step_um] -----------------------------------------------------------


def test_turn_z_step_um_loads_from_nested_tables() -> None:
    section = SafetySection.model_validate(
        {
            **DECREASING,
            "turn_z_step_um": {
                TEN: {FORTY: [-47.6, -47.3], FOUR: [8.0, 9.2]},
                FORTY: {TEN: [47.0, 47.35]},
            },
        }
    )
    assert section.turn_z_step_um == {
        TEN: {FORTY: (-47.6, -47.3), FOUR: (8.0, 9.2)},
        FORTY: {TEN: (47.0, 47.35)},
    }
    assert SafetySection().turn_z_step_um == {}
    assert Profile.demo().safety.turn_z_step_um == {}


def test_turn_z_step_um_loads_from_a_toml_file(tmp_path: Path) -> None:
    path = tmp_path / "bands.toml"
    path.write_text(
        '[microscope]\nname = "bands"\n\n[safety]\nz_away_from_sample = "decreasing"\n'
        "turret_turn_z_um = 3700.0\n\n"
        f'[safety.turn_z_step_um."{TEN}"]\n"{FORTY}" = [-47.6, -47.3]\n',
        encoding="utf-8",
    )
    assert Profile.load(path).safety.turn_z_step_um == {TEN: {FORTY: (-47.6, -47.3)}}


@pytest.mark.parametrize(
    ("bands", "message"),
    [
        (
            {TEN: {FORTY: [-47.3, -47.6]}},
            f"turn_z_step_um['{TEN}']['{FORTY}'] must be two finite numbers [low, high] "
            f"of µm with low <= high, got [-47.3, -47.6]",
        ),
        (
            {TEN: {FORTY: [-47.6, math.inf]}},
            f"turn_z_step_um['{TEN}']['{FORTY}'] must be two finite numbers [low, high] "
            f"of µm with low <= high, got [-47.6, inf]",
        ),
        (
            {TEN: {FORTY: [math.nan, -47.3]}},
            f"turn_z_step_um['{TEN}']['{FORTY}'] must be two finite numbers [low, high] "
            f"of µm with low <= high, got [nan, -47.3]",
        ),
        (
            {TEN: {FORTY: [-500.5, -47.3]}},
            f"turn_z_step_um['{TEN}']['{FORTY}'] is [-500.5, -47.3] µm: an objective's "
            f"step is within ±{MAX_Z_OFFSET_UM:g} µm, so this is a unit or a sign mistake",
        ),
        (
            {TEN: {FORTY: [-47.6, 500.5]}},
            f"turn_z_step_um['{TEN}']['{FORTY}'] is [-47.6, 500.5] µm: an objective's "
            f"step is within ±{MAX_Z_OFFSET_UM:g} µm, so this is a unit or a sign mistake",
        ),
        (
            {TEN: {TEN: [-1.0, 1.0]}},
            f"turn_z_step_um['{TEN}']['{TEN}']: a turn from an objective to itself "
            f"moves nothing; name another objective",
        ),
        (
            {"": {FORTY: [-47.6, -47.3]}},
            "turn_z_step_um names an objective with an empty label",
        ),
        (
            {TEN: {" ": [-47.6, -47.3]}},
            f"turn_z_step_um['{TEN}'] names an objective with an empty label",
        ),
        (
            {TEN: {FORTY: [True, -47.3]}},
            f"each number of turn_z_step_um['{TEN}']['{FORTY}'] must be a number, not "
            f"a boolean (got true)",
        ),
    ],
    ids=[
        "reversed",
        "infinite",
        "nan",
        "below-the-bound",
        "above-the-bound",
        "its-own-target",
        "empty-from",
        "empty-to",
        "boolean",
    ],
)
def test_turn_z_step_um_refuses_a_bad_band(bands: dict[str, Any], message: str) -> None:
    assert message in _refusal(**DECREASING, turn_z_step_um=bands)


def test_turn_z_step_um_refuses_an_objective_that_names_no_table() -> None:
    # A number where the table of targets goes: pydantic's own refusal, naming the
    # key, never a bare AttributeError out of the before-validator.
    message = _refusal(**DECREASING, turn_z_step_um={TEN: 5})
    assert f"turn_z_step_um.{TEN}" in message
    assert "Input should be a valid dictionary" in message


def test_turn_z_step_um_refuses_a_band_of_three_numbers() -> None:
    assert "Tuple should have at most 2 items" in _refusal(
        **DECREASING, turn_z_step_um={TEN: {FORTY: [-47.6, -47.5, -47.3]}}
    )


def test_turn_z_step_um_accepts_a_band_of_one_step_and_the_bound() -> None:
    section = SafetySection.model_validate(
        {
            **DECREASING,
            "turn_z_step_um": {TEN: {FORTY: [-47.4, -47.4], FOUR: [-500.0, 500.0]}},
        }
    )
    assert section.turn_z_step_um[TEN][FORTY] == (-47.4, -47.4)
    assert section.turn_z_step_um[TEN][FOUR] == (-500.0, 500.0)


def test_turn_z_step_um_needs_z_away_from_sample() -> None:
    assert (
        "turn_z_step_um needs [safety] z_away_from_sample: which edge of a band is "
        "farther from the sample is seen at the stand, never guessed (#98)"
    ) in _refusal(turn_z_step_um=BAND)


def test_turn_z_step_um_needs_turret_turn_z_um() -> None:
    # A band checks the step of a turn that lowered Z; with no height no turn lowers
    # it, and the table was accepted and never used (m2 §16.7 D16, #877).
    refusal = _refusal(z_away_from_sample="decreasing", turn_z_step_um=BAND)
    assert (
        "turn_z_step_um needs [safety] turret_turn_z_um: a band checks the step of a "
        "turn that lowered Z, and with no height no turn lowers it"
    ) in refusal


def test_turn_z_step_um_without_a_direction_names_the_direction_first() -> None:
    # Neither key: the direction's message, the first thing to add; the height's
    # comes once it is there.
    refusal = _refusal(turn_z_step_um=BAND)
    assert "turn_z_step_um needs [safety] z_away_from_sample" in refusal
    assert "turret_turn_z_um" not in refusal


# --- turn_z_step ---------------------------------------------------------------------


def test_turn_z_step_inside_the_band_is_used_as_read() -> None:
    assert _decreasing().turn_z_step(TEN, FORTY, -47.4) == TurnZStep(
        -47.4, (-47.6, -47.3), False
    )


@pytest.mark.parametrize("step", [-48.5, -46.5, -48.6, -46.3])
def test_turn_z_step_within_1_um_outside_is_used_as_read(step: float) -> None:
    # The tolerance is 1 µm around [-47.6, -47.3], the edge included.
    assert TURN_Z_STEP_TOLERANCE_UM == 1.0
    assert _decreasing().turn_z_step(TEN, FORTY, step) == TurnZStep(
        step, (-47.6, -47.3), False
    )


@pytest.mark.parametrize("step", [-39.5, -46.1, -46.29, -0.74, 39.3])
def test_turn_z_step_beyond_1_um_on_the_near_side_takes_the_far_edge(
    step: float,
) -> None:
    # A step read short brings the new objective nearer the sample: Z comes back
    # by the band's edge farther from it (F5's +39.30 and the 10x to 4x's +0.74).
    assert _decreasing().turn_z_step(TEN, FORTY, step) == TurnZStep(
        -47.6, (-47.6, -47.3), True
    )


@pytest.mark.parametrize("step", [-48.7, -50.02, -48.61])
def test_turn_z_step_beyond_1_um_on_the_far_side_keeps_the_read(step: float) -> None:
    # Farther from the sample than the band: nothing nearer to protect, so the
    # step read is used, and the turn warns (session 7's -50.02 from 500 µm down).
    assert _decreasing().turn_z_step(TEN, FORTY, step) == TurnZStep(
        step, (-47.6, -47.3), True
    )


def test_turn_z_step_with_increasing_takes_the_high_edge() -> None:
    section = SafetySection.model_validate(
        {**INCREASING, "turn_z_step_um": {FORTY: {TEN: [47.0, 47.35]}}}
    )
    band = (47.0, 47.35)
    # Mirror of the decreasing cases: the far edge is the high one, so a step read
    # short is the one that is replaced, and one read long is kept.
    assert section.turn_z_step(FORTY, TEN, 47.2) == TurnZStep(47.2, band, False)
    assert section.turn_z_step(FORTY, TEN, 48.3) == TurnZStep(48.3, band, False)
    assert section.turn_z_step(FORTY, TEN, 46.1) == TurnZStep(46.1, band, False)
    assert section.turn_z_step(FORTY, TEN, 39.3) == TurnZStep(47.35, band, True)
    assert section.turn_z_step(FORTY, TEN, 45.9) == TurnZStep(47.35, band, True)
    assert section.turn_z_step(FORTY, TEN, 48.5) == TurnZStep(48.5, band, True)
    assert section.turn_z_step(FORTY, TEN, 50.0) == TurnZStep(50.0, band, True)


def test_turn_z_step_with_no_band_is_used_as_read() -> None:
    section = _decreasing()
    # A pair never read, a turn the other way round, and a table with no entry.
    assert section.turn_z_step(FOUR, FORTY, -39.0) == TurnZStep(-39.0, None, False)
    assert section.turn_z_step(FORTY, TEN, 47.0) == TurnZStep(47.0, None, False)
    assert SafetySection().turn_z_step(TEN, FORTY, -47.5) == TurnZStep(
        -47.5, None, False
    )


@pytest.mark.parametrize("step", [math.nan, math.inf, -math.inf])
def test_turn_z_step_refuses_a_step_that_is_not_a_number(step: float) -> None:
    # nan compares false both ways and would read as inside the band (FM-104).
    with pytest.raises(ValueError, match="is not a finite number"):
        _decreasing().turn_z_step(TEN, FORTY, step)


def test_turn_z_step_is_pure_and_depends_on_the_pair_in_order() -> None:
    section = SafetySection.model_validate(
        {
            **DECREASING,
            "turn_z_step_um": {
                TEN: {FORTY: [-47.6, -47.3]},
                FORTY: {TEN: [47.0, 47.35]},
            },
        }
    )
    # The same step is far outside one pair's band and inside no band of the other.
    assert section.turn_z_step(TEN, FORTY, 47.2).outside is True
    assert section.turn_z_step(FORTY, TEN, 47.2).outside is False
    assert section.turn_z_step(TEN, FORTY, 47.2) == section.turn_z_step(
        TEN, FORTY, 47.2
    )


# --- the shipped profile ---------------------------------------------------------------


def test_nikon_ti2_loads_its_four_bands_and_no_wait() -> None:
    safety = Profile.load(REPO / "profiles" / "nikon-ti2.toml").safety
    assert safety.z_landing_wait_s is None
    assert safety.turn_z_step_um == {
        TEN: {FORTY: (-47.6, -47.3), FOUR: (8.0, 9.2)},
        FORTY: {TEN: (47.0, 47.35)},
        FOUR: {TEN: (-9.2, -8.0)},
    }
    # F5's +39.30 for the stand's +47.2 and the 10x to 4x's +0.74 for +8.7 were read
    # 8 µm lower than the stand alone: away from the sample, so kept as read (and
    # warned of); a step read 8 µm higher would be the one that is replaced.
    assert safety.turn_z_step(FORTY, TEN, 39.30) == TurnZStep(
        39.30, (47.0, 47.35), True
    )
    assert safety.turn_z_step(TEN, FOUR, 0.74) == TurnZStep(0.74, (8.0, 9.2), True)
    assert safety.turn_z_step(TEN, FOUR, 16.7) == TurnZStep(8.0, (8.0, 9.2), True)
    assert safety.turn_z_step(FORTY, TEN, 55.2) == TurnZStep(47.0, (47.0, 47.35), True)


def test_demo_toml_and_the_demo_profile_set_neither_key() -> None:
    loaded = Profile.load(REPO / "profiles" / "demo.toml")
    assert loaded.safety == Profile.demo().safety
    assert loaded.safety.z_landing_wait_s is None
    assert loaded.safety.turn_z_step_um == {}
