"""The trackers by name: the group ``smc.trackers``, checked, never trusted (timelapse §2.3 D7).

The fake entries name classes of this module, ``EntryPoint(value=f"{__name__}:<Class>")``:
a module already in ``sys.modules`` is what ``EntryPoint.load`` imports.
"""

from __future__ import annotations

from collections.abc import Sequence
from importlib.metadata import EntryPoint
from typing import Any

import numpy.typing as npt
import pytest

from smc.inference import tracker as registry
from smc.inference.tracker import (
    TRACKER_GROUP,
    RoiPx,
    Tracker,
    TrackerError,
    TrackStep,
    load_tracker,
    tracker_names,
)

THIS = __name__


class _Track:
    def update(self, stack: npt.NDArray[Any], t: int) -> TrackStep:
        return TrackStep(0.0, 0.0, 0.0, "tracking", (), 0.0)


class GoodTracker:
    name = "good"
    identity = "good:v1"

    def start(
        self,
        position: str,
        stack: npt.NDArray[Any],
        rois: Sequence[RoiPx],
        voxel_um: tuple[float, float],
    ) -> _Track:
        return _Track()


class OtherTracker(GoodTracker):
    identity = "other:v1"


class NoStart:
    name = "no-start"
    identity = "no-start:v1"


class NeedsAnArgument(GoodTracker):
    def __init__(self, weights: str) -> None:
        self.weights = weights


def _entry(name: str, target: str) -> EntryPoint:
    return EntryPoint(name=name, value=f"{THIS}:{target}", group=TRACKER_GROUP)


@pytest.fixture
def installed(monkeypatch: pytest.MonkeyPatch) -> list[EntryPoint]:
    """The group as the registry reads it, a list the test fills."""
    entries: list[EntryPoint] = []

    def fake(*, group: str) -> list[EntryPoint]:
        assert group == TRACKER_GROUP
        return list(entries)

    monkeypatch.setattr(registry, "entry_points", fake)
    return entries


def test_synthetic_is_a_tracker_name() -> None:
    # The installed metadata of this checkout (pyproject.toml), read with no import.
    assert "synthetic" in tracker_names()
    tracker = load_tracker("synthetic")
    assert isinstance(tracker, Tracker)
    assert tracker.name == "synthetic"
    assert tracker.identity == "synthetic:phase-correlation:v1"


def test_an_unknown_name_is_a_tracker_error(installed: list[EntryPoint]) -> None:
    installed += [_entry("good", "GoodTracker"), _entry("other", "OtherTracker")]
    with pytest.raises(TrackerError) as info:
        load_tracker("lilittool")
    assert str(info.value) == "no tracker named 'lilittool'; known: good, other"


def test_no_tracker_registered_says_to_reinstall(installed: list[EntryPoint]) -> None:
    with pytest.raises(TrackerError) as info:
        load_tracker("synthetic")
    assert "pip install -e ." in str(info.value)


def test_a_target_that_fails_to_import_is_named(installed: list[EntryPoint]) -> None:
    installed.append(
        EntryPoint(
            name="broken",
            value="smc_no_such_module_anywhere:Tracker",
            group=TRACKER_GROUP,
        )
    )
    with pytest.raises(TrackerError) as info:
        load_tracker("broken")
    text = str(info.value)
    assert text.startswith("tracker 'broken' could not be imported: ")
    assert "ModuleNotFoundError" in text
    assert "smc_no_such_module_anywhere" in text
    # Text only, never the exception (FM-98).
    assert info.value.__cause__ is None
    assert info.value.__context__ is None


def test_a_target_that_needs_an_argument_is_named(
    installed: list[EntryPoint],
) -> None:
    installed.append(_entry("needs", "NeedsAnArgument"))
    with pytest.raises(TrackerError) as info:
        load_tracker("needs")
    assert str(info.value).startswith(
        "tracker 'needs' could not be created with no argument: TypeError: "
    )


def test_a_class_that_is_no_tracker_is_refused(installed: list[EntryPoint]) -> None:
    installed.append(_entry("no-start", "NoStart"))
    with pytest.raises(TrackerError) as info:
        load_tracker("no-start")
    assert str(info.value) == (
        "tracker 'no-start' is not a Tracker: it needs name, identity and start"
    )


def test_one_name_with_two_targets_is_refused(installed: list[EntryPoint]) -> None:
    installed += [_entry("good", "GoodTracker"), _entry("good", "OtherTracker")]
    with pytest.raises(TrackerError) as info:
        load_tracker("good")
    assert str(info.value) == (
        f"tracker 'good' is registered twice, with different targets: "
        f"{THIS}:GoodTracker, {THIS}:OtherTracker"
    )


def test_one_name_listed_twice_with_one_target_is_one_tracker(
    installed: list[EntryPoint],
) -> None:
    # An editable install can list one distribution twice.
    installed += [_entry("good", "GoodTracker"), _entry("good", "GoodTracker")]
    assert isinstance(load_tracker("good"), GoodTracker)


def test_the_names_are_sorted_and_nothing_is_imported(
    installed: list[EntryPoint],
) -> None:
    installed += [
        _entry("zeta", "GoodTracker"),
        EntryPoint(name="alpha", value="smc_no_such_module:X", group=TRACKER_GROUP),
    ]
    assert tracker_names() == ("alpha", "zeta")
