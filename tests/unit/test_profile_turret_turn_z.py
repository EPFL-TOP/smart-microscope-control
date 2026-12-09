"""``[safety] turret_turn_z_um`` and ``SafetySection.turn_z_for`` (m2 §15.3, #776).

The height a turn lowers Z to is absolute, read only when Z lies nearer the
sample than it, and which side is nearer is the profile's
``z_away_from_sample``, seen at the stand, never guessed (#98). Messages are
compared whole (FM-45).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from smc.hardware.profile import Profile, SafetySection

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

REPO = Path(__file__).resolve().parents[2]
DECREASING = {"z_away_from_sample": "decreasing"}


def _refusal(**safety: Any) -> str:
    with pytest.raises(ValidationError) as refused:
        SafetySection.model_validate(safety)
    return str(refused.value)


def test_the_key_loads_and_defaults_to_none() -> None:
    assert SafetySection().turret_turn_z_um is None
    assert Profile.demo().safety.turret_turn_z_um is None
    section = SafetySection.model_validate(
        {**DECREASING, "turret_turn_z_um": 3700, "z_soft_limits_um": [10.0, 4350.0]}
    )
    assert section.turret_turn_z_um == 3700.0


def test_a_boolean_is_refused() -> None:
    # pydantic's lax mode would read `true` as a height of 1 µm (#106).
    assert "turret_turn_z_um must be a number, not a boolean (got true)" in _refusal(
        **DECREASING, turret_turn_z_um=True
    )


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_a_height_that_is_not_finite_is_refused(value: float) -> None:
    assert f"turret_turn_z_um must be a finite number of µm, got {value}" in _refusal(
        **DECREASING, turret_turn_z_um=value
    )


@pytest.mark.parametrize("height", [5.0, 4350.5])
def test_a_height_outside_the_soft_limits_is_refused(height: float) -> None:
    message = _refusal(
        **DECREASING, turret_turn_z_um=height, z_soft_limits_um=[10.0, 4350.0]
    )
    assert (
        f"turret_turn_z_um {height:g} lies outside z_soft_limits_um [10, 4350]: a "
        f"turn could not lower Z to it"
    ) in message


@pytest.mark.parametrize("height", [10.0, 4350.0])
def test_a_height_on_a_soft_limit_is_accepted(height: float) -> None:
    section = SafetySection.model_validate(
        {**DECREASING, "turret_turn_z_um": height, "z_soft_limits_um": [10.0, 4350.0]}
    )
    assert section.turret_turn_z_um == height


def test_a_height_without_z_away_from_sample_is_refused() -> None:
    assert (
        "turret_turn_z_um needs [safety] z_away_from_sample: which side of the "
        "height is nearer the sample is seen at the stand, never guessed (#98)"
    ) in _refusal(turret_turn_z_um=3700.0)


def test_a_height_without_soft_limits_loads() -> None:
    section = SafetySection.model_validate({**DECREASING, "turret_turn_z_um": 3700.0})
    assert section.turret_turn_z_um == 3700.0


@pytest.mark.parametrize(
    ("direction", "z_um", "lowered"),
    [
        ("decreasing", 4195.0, 3700.0),  # above: nearer the sample, lowered
        ("decreasing", 3700.0, None),  # at the height: no move
        ("decreasing", 3000.0, None),  # under it: never raised toward the sample
        ("increasing", 3000.0, 3700.0),  # the mirror
        ("increasing", 3700.0, None),
        ("increasing", 4195.0, None),
    ],
)
def test_turn_z_for_lowers_only_from_the_samples_side(
    direction: str, z_um: float, lowered: float | None
) -> None:
    section = SafetySection.model_validate(
        {"z_away_from_sample": direction, "turret_turn_z_um": 3700.0}
    )
    assert section.turn_z_for(z_um) == lowered


def test_turn_z_for_without_a_height_moves_nothing() -> None:
    assert SafetySection().turn_z_for(4195.0) is None
    assert SafetySection.model_validate(DECREASING).turn_z_for(4195.0) is None


@pytest.mark.parametrize("z_um", [float("nan"), float("inf")])
def test_turn_z_for_refuses_a_z_that_is_not_finite(z_um: float) -> None:
    # FM-104: a NaN compares false both ways and would read as "at the height".
    section = SafetySection.model_validate({**DECREASING, "turret_turn_z_um": 3700.0})
    message = f"Z {z_um} is not a finite number: whether a turn lowers it is unknown"
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        section.turn_z_for(z_um)


def test_the_ti2_profile_carries_its_chosen_height() -> None:
    loaded = Profile.load(REPO / "profiles" / "nikon-ti2.toml")
    assert loaded.safety.turret_turn_z_um == 3700.0
    assert loaded.safety.turn_z_for(4195.0) == 3700.0


def test_the_demo_profiles_commented_turn_height_loads_when_uncommented() -> None:
    # The example a person copies from the demo profile must load: 3700 µm is the Ti2's
    # height and lies outside the demo's z_soft_limits_um of [-1000, 1000] µm, so the
    # profile refused to load with the line uncommented (m2 §15.10 D10).
    text = (REPO / "profiles" / "demo.toml").read_text(encoding="utf-8")
    uncommented, count = re.subn(
        r"^# (turret_turn_z_um = |z_away_from_sample = )", r"\1", text, flags=re.M
    )
    assert count == 2

    section = Profile.model_validate(tomllib.loads(uncommented)).safety

    assert section.turret_turn_z_um == 10.0
    assert section.z_away_from_sample == "decreasing"
    # Z at 500 µm lies nearer the sample than the height by "decreasing": it is lowered.
    assert section.turn_z_for(500.0) == 10.0
    # The README's annotated sample has the same limits and carries the same example.
    readme = (REPO / "profiles" / "README.md").read_text(encoding="utf-8")
    assert "# z_soft_limits_um = [-1000.0, 1000.0]\n" in readme
    assert "\n# turret_turn_z_um = 10.0  " in readme
