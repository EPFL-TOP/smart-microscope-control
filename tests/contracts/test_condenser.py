"""The ``Condenser`` contract, on every backend (m2 §14.4, §14.9).

Neither the demo configuration nor ``FakeCore.demo_like()`` has a condenser,
and neither changes (m2 §14.2 D10): here ``fake`` is ``demo_like`` with a State
device ``Condenser`` added, and ``demo`` a demo core with ``load_demo_condenser``,
each under a profile that maps the demo's two objectives. ``zeiss-fake`` is the
Zeiss profile's stand and ``demo-zeiss`` the same devices over the demo camera,
whose ``Condenser`` fills the role with no map, and ``hardware`` the stand
``--profile`` names; all three skip without a condenser.

**On ``hardware`` the condenser is selected at its current position only**, as
the objective is (m2 §8.8): a turn there is a session step, not a contract.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING, cast

import pytest
from pymmcore_plus import DeviceType

from smc.hardware import Microscope
from smc.hardware.capabilities import Condenser
from smc.hardware.profile import CondenserSection, Profile
from smc.testing import FakeCore, FakeDevice, FakeProperty
from smc.testing.demo_condenser import (
    DEMO_CONDENSER_LABEL,
    DEMO_CONDENSER_LABELS,
    load_demo_condenser,
)

if TYPE_CHECKING:
    from pymmcore_plus import CMMCorePlus

#: The backends whose stand may have no condenser, and then skip: the replay stand has the
#: demo's devices without the one ``[sample] condenser`` loads (m1 §8), and the Zeiss stands
#: and a real one have what they have.
_MAY_LACK_ONE = ("hardware", "zeiss-fake", "demo-zeiss", "replay")
#: The demo's two objectives that have a pixel size, mapped as on demo-sample.
_MAP = {"Nikon 10X S Fluor": "2-Ph1", "Nikon 40X Plan Fluor ELWD": "7-N2"}


def _mapped_demo_profile() -> Profile:
    return Profile.demo().model_copy(
        update={
            "condenser": CondenserSection(
                for_objective=dict(_MAP), measured="by construction (contract)"
            )
        }
    )


def _fake_condenser() -> FakeDevice:
    labels = DEMO_CONDENSER_LABELS
    return FakeDevice(
        DEMO_CONDENSER_LABEL,
        DeviceType.State,
        library="DemoCamera",
        name="DStateDevice",
        properties={
            "State": FakeProperty("0"),
            "Label": FakeProperty(labels[0], allowed=labels),
        },
        state_labels=labels,
    )


@pytest.fixture
def stand(backend: str, request: pytest.FixtureRequest) -> Iterator[Microscope]:
    """The backend's stand with a condenser: this module's ``fake`` and ``demo``."""
    if backend == "fake":
        core = FakeCore.demo_like(extra_devices=(_fake_condenser(),))
        microscope = Microscope.from_core(
            cast("CMMCorePlus", core), _mapped_demo_profile()
        )
    elif backend == "demo":
        demo_core = request.getfixturevalue("demo_core")
        load_demo_condenser(demo_core)
        microscope = Microscope.from_core(demo_core, _mapped_demo_profile())
    else:
        fixture = {
            "zeiss-fake": "zeiss_fake_microscope",
            "demo-zeiss": "demo_zeiss_microscope",
            "replay": "replay_microscope",
        }.get(backend, "hardware_microscope")
        yield request.getfixturevalue(fixture)
        return
    try:
        yield microscope
    finally:
        microscope.close()


@pytest.fixture
def condenser(microscope: Microscope, backend: str) -> Condenser:
    """The live condenser; on ``hardware`` it never turns."""
    if backend in _MAY_LACK_ONE and not microscope.has(Condenser):
        pytest.skip("this stand has no Condenser")
    return microscope.require(Condenser)


@pytest.fixture
def dry_condenser(dry_microscope: Microscope, backend: str) -> Condenser:
    """The condenser in dry run."""
    if backend in _MAY_LACK_ONE and not dry_microscope.has(Condenser):
        pytest.skip("this stand has no Condenser")
    return dry_microscope.require(Condenser)


def _another(condenser: Condenser) -> str:
    current = condenser.current()
    return next(label for label in condenser.labels() if label != current)


def _never_on_hardware(backend: str) -> None:
    if backend == "hardware":
        pytest.skip("the condenser never turns in a contract on hardware (m2 §14.9)")


def test_current_is_one_of_the_labels(condenser: Condenser) -> None:
    labels = condenser.labels()
    assert labels
    assert condenser.current() in labels


def test_an_unknown_position_is_refused(condenser: Condenser) -> None:
    start = condenser.current()
    with pytest.raises(ValueError, match=r"has no position 'smc-no-such-position'"):
        condenser.select("smc-no-such-position")
    assert condenser.current() == start


def test_selecting_the_current_position_reads_back(condenser: Condenser) -> None:
    # The one select made on hardware: it sends nothing.
    start = condenser.current()
    assert condenser.select(start) == start
    assert condenser.current() == start


def test_selecting_another_position_reads_back(
    condenser: Condenser, backend: str
) -> None:
    _never_on_hardware(backend)
    start = condenser.current()
    other = _another(condenser)
    assert condenser.select(other) == other
    assert condenser.current() == other
    assert condenser.select(start) == start
    assert condenser.current() == start


def test_dry_run_turns_nothing(dry_condenser: Condenser, backend: str) -> None:
    _never_on_hardware(backend)
    start = dry_condenser.current()
    other = _another(dry_condenser)
    assert dry_condenser.select(other) == other
    assert dry_condenser.current() == start


def test_for_objective_is_none_or_one_of_the_labels(
    condenser: Condenser, microscope: Microscope, backend: str
) -> None:
    # m2 §14.4: the profile's map and nothing else. Every mapped position is one
    # of the stand's labels, read and never turned, so on hardware too: a typo
    # in the stand's profile fails here before a turn refuses it.
    mapping = microscope.profile.condenser.for_objective
    labels = condenser.labels()
    for objective, position in mapping.items():
        assert condenser.for_objective(objective) == position
        assert position in labels, f"{objective!r} -> {position!r} not in {labels}"
    assert condenser.for_objective("smc-no-such-objective") is None
    if backend in ("fake", "demo"):
        assert labels == list(DEMO_CONDENSER_LABELS)
        assert mapping == _MAP
