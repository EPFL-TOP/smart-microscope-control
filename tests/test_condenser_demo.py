"""The condenser that follows the objective, on Micro-Manager's demo devices (m2 §14.7, #628).

The demo has no condenser; ``load_demo_condenser`` puts ``DemoCamera``'s
``DStateDevice`` in its place, with the Ti2-E's labels, and the demo-sample
stand loads it from ``[sample] condenser`` before its roles are resolved. These
tests run the real adapter, so they say what the fakes cannot: that the device
takes the labels, fills the role and turns.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from smc.hardware import Microscope
from smc.hardware.capabilities import Condenser, ObjectiveTurret
from smc.hardware.profile import CondenserSection, Profile
from smc.hardware.roles import Role
from smc.testing.demo_condenser import (
    DEMO_CONDENSER_LABEL,
    DEMO_CONDENSER_LABELS,
    load_demo_condenser,
)

if TYPE_CHECKING:
    from pymmcore_plus import CMMCorePlus

DEMO_SAMPLE_TOML = Path(__file__).resolve().parents[1] / "profiles" / "demo-sample.toml"
TEN, FORTY, TWENTY = (
    "Nikon 10X S Fluor",
    "Nikon 40X Plan Fluor ELWD",
    "Nikon 20X Plan Fluor ELWD",
)


@pytest.fixture
def demo(mm_available: bool) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")


@pytest.fixture
def sample_stand(demo: None) -> Iterator[Microscope]:
    microscope = Microscope.open(Profile.load(DEMO_SAMPLE_TOML))
    try:
        yield microscope
    finally:
        microscope.close()


@pytest.mark.demo
def test_a_turn_on_the_demo_sets_the_condenser_the_profile_names(
    demo_core: CMMCorePlus,
) -> None:
    assert load_demo_condenser(demo_core) == DEMO_CONDENSER_LABEL
    # A second call leaves the device as it is: two facades over one core.
    assert load_demo_condenser(demo_core, ("a", "b")) == DEMO_CONDENSER_LABEL
    profile = Profile.demo().model_copy(
        update={
            "condenser": CondenserSection(
                for_objective={TEN: "2-Ph1", FORTY: "7-N2"}, measured="test"
            )
        }
    )
    microscope = Microscope.from_core(demo_core, profile)
    try:
        assert microscope.roles.get(Role.condenser) == DEMO_CONDENSER_LABEL
        condenser = microscope.require(Condenser)
        assert condenser.labels() == list(DEMO_CONDENSER_LABELS)
        turret = microscope.require(ObjectiveTurret)
        assert turret.select(FORTY, confirm=True) == FORTY
        assert condenser.current() == "7-N2"
        assert turret.select(TEN, confirm=True) == TEN
        assert condenser.current() == "2-Ph1"
        # The 20x is not in the map: the condenser stays where it is.
        assert turret.select(TWENTY, confirm=True) == TWENTY
        assert condenser.current() == "2-Ph1"
        assert microscope.state().condenser == "2-Ph1"
    finally:
        microscope.close()


@pytest.mark.demo
def test_the_demo_sample_stand_has_a_condenser_that_follows_the_objective(
    sample_stand: Microscope,
) -> None:
    assert sample_stand.roles.get(Role.condenser) == DEMO_CONDENSER_LABEL
    # Every other role is the demo's (m2 §14.1: measured, unchanged with it loaded).
    with Microscope.open(Profile.demo()) as demo:
        assert {
            role: label
            for role, label in sample_stand.roles.assigned.items()
            if role is not Role.condenser
        } == demo.roles.assigned
    condenser = sample_stand.require(Condenser)
    assert condenser.labels() == list(DEMO_CONDENSER_LABELS)
    turret = sample_stand.require(ObjectiveTurret)
    assert turret.select(FORTY, confirm=True) == FORTY
    assert condenser.current() == "7-N2"
    assert turret.select(TEN, confirm=True) == TEN
    assert condenser.current() == "2-Ph1"


@pytest.mark.demo
def test_the_demo_sample_stand_in_dry_run_has_its_condenser_and_turns_nothing(
    demo: None,
) -> None:
    # load_demo_condenser loads a device and moves nothing: dry run builds it too.
    microscope = Microscope.open(Profile.load(DEMO_SAMPLE_TOML), dry_run=True)
    try:
        condenser = microscope.require(Condenser)
        start = condenser.current()
        turret = microscope.require(ObjectiveTurret)
        assert turret.select(FORTY, confirm=True) == FORTY
        assert turret.current() == TEN
        assert condenser.current() == start
    finally:
        microscope.close()
