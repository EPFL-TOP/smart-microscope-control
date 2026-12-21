"""The rough demo-sample stand: the Ti2-E's measured misbehaviours on one fake, at once (m1 §8, #1066).

Each catalogue entry is observable on ``rough_core``'s core, with the value the stand
gave, and gone when ``[rough] off`` names it. The probes below are the one place that
says how each is seen; a new entry without a probe fails here. No Micro-Manager is
loaded.
"""

from __future__ import annotations

import logging
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest

import smc.hardware.microscope as microscope_module
from smc.hardware.capabilities import Camera, XYStage
from smc.hardware.errors import CoreError, ProfileError
from smc.hardware.microscope import Microscope
from smc.hardware.profile import Profile, RoughSection
from smc.testing.fakes import FakeCore
from smc.testing.rough_stand import (
    CATALOGUES,
    NIKON_TI2,
    Misbehaviour,
    rough_core,
    rough_lines,
)

ROUGH = Path(__file__).resolve().parents[2] / "profiles" / "demo-sample-rough.toml"
TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
NAMES = (
    "z-move-unlocks",
    "z-lands-off",
    "z-read-stale",
    "turn-reads-500",
    "turn-sets-offset",
    "offset-whole-units",
    "stop-refused",
    "property-read-stale",
)


def _section(*off: str) -> RoughSection:
    return RoughSection(like="nikon-ti2", off=off)


def _refused(call: Callable[[], object]) -> bool:
    try:
        call()
    except RuntimeError:
        return True
    return False


# --- how each misbehaviour is seen, on a core of its own -----------------------------


def _z_move_unlocks(core: FakeCore) -> object:
    core.enableContinuousFocus(True)
    core.setPosition("Z", 1.0)
    return core.isContinuousFocusEnabled()


def _z_lands_off(core: FakeCore) -> object:
    # Three reads a move: the third is the target again, so that a stand that owed a third
    # off read (the catalogue says two) is seen.
    reads = []
    for target in range(1, 9):
        core.setPosition("Z", float(target))
        reads.append(tuple(core.getPosition("Z") for _ in range(3)))
    return reads


def _z_read_stale(core: FakeCore) -> object:
    for target in range(1, 32):
        core.setPosition("Z", float(target))
    return (core.getPosition("Z"), core.getPosition("Z"))


def _turn_reads_500(core: FakeCore) -> object:
    # A turn to each of the two objectives, the 10x as well as the 40x (the catalogue says both).
    core.setPosition("Z", 5.0)
    core.setStateLabel("Objective", FORTY)
    at_the_40x = (core.getPosition("Z"), core.getPosition("Z"))
    core.setStateLabel("Objective", TEN)
    return (at_the_40x, (core.getPosition("Z"), core.getPosition("Z")))


def _turn_sets_offset(core: FakeCore) -> object:
    core.setStateLabel("Objective", FORTY)
    at_the_40x = core.getAutoFocusOffset()
    core.setStateLabel("Objective", TEN)
    return (at_the_40x, core.getAutoFocusOffset())


def _offset_whole_units(core: FakeCore) -> object:
    core.setAutoFocusOffset(7927.5)
    return core.getAutoFocusOffset()


def _stop_refused(core: FakeCore) -> object:
    return (_refused(lambda: core.stop("XY")), _refused(lambda: core.stop("Z")))


def _property_read_stale(core: FakeCore) -> object:
    core.setExposure(25.0)
    return (core.getExposure(), core.getExposure())


#: name -> (what is seen, the value on the rough stand, the demo's value).
PROBES: dict[str, tuple[Callable[[FakeCore], object], Any, Any]] = {
    "z-move-unlocks": (_z_move_unlocks, False, True),
    "z-lands-off": (
        _z_lands_off,
        [(float(k),) * 3 for k in range(1, 8)] + [(16.0, 16.0, 8.0)],
        [(float(k),) * 3 for k in range(1, 9)],
    ),
    "z-read-stale": (_z_read_stale, (30.0, 31.0), (31.0, 31.0)),
    "turn-reads-500": (
        _turn_reads_500,
        ((500.0, 5.0), (500.0, 5.0)),
        ((5.0, 5.0), (5.0, 5.0)),
    ),
    "turn-sets-offset": (_turn_sets_offset, (17794.0, 9370.0), (0.0, 0.0)),
    "offset-whole-units": (_offset_whole_units, 7927.0, 7927.5),
    "stop-refused": (_stop_refused, (True, True), (False, False)),
    "property-read-stale": (_property_read_stale, (10.0, 25.0), (25.0, 25.0)),
}


def test_the_catalogue_is_the_eight_misbehaviours_the_design_lists_in_its_order() -> (
    None
):
    assert tuple(entry.name for entry in NIKON_TI2) == NAMES
    assert CATALOGUES == {"nikon-ti2": NIKON_TI2}
    # A new entry needs a probe here, or it is switched on and never seen.
    assert set(PROBES) == set(NAMES)


def test_every_misbehaviour_has_a_unique_name_and_names_the_issue_that_measured_it() -> (
    None
):
    names = [entry.name for entry in NIKON_TI2]
    assert len(set(names)) == len(names)
    for entry in NIKON_TI2:
        assert isinstance(entry, Misbehaviour)
        assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", entry.name), entry.name
        assert re.search(r"#\d+", entry.measured), entry.name
        for line in (entry.does, entry.measured, entry.assumed):
            assert "\n" not in line
        assert entry.does
        assert entry.measured


#: name -> (the issues its `measured` line names, whether its shape is partly assumed). The
#: catalogue is the one place each entry's source is said, and `smc doctor` prints it: a
#: wrong issue or a lost "assumed" would read as measured at the stand (m1 §8).
SOURCES: dict[str, tuple[set[int], bool]] = {
    "z-move-unlocks": ({330}, False),
    "z-lands-off": ({838, 1044}, True),
    "z-read-stale": ({622}, True),
    "turn-reads-500": ({330, 401}, True),
    "turn-sets-offset": ({405, 407}, False),
    "offset-whole-units": ({207}, False),
    "stop-refused": ({208}, False),
    "property-read-stale": ({330}, True),
}


def test_each_misbehaviour_names_the_issues_that_measured_it_and_says_what_it_assumes() -> (
    None
):
    assert set(SOURCES) == set(NAMES)
    for entry in NIKON_TI2:
        issues, assumes = SOURCES[entry.name]
        named = {int(number) for number in re.findall(r"#(\d+)", entry.measured)}
        assert named == issues, entry.name
        assert bool(entry.assumed) is assumes, entry.name


@pytest.mark.parametrize("name", NAMES)
def test_each_misbehaviour_is_on_in_the_rough_core(name: str) -> None:
    probe, on, _ = PROBES[name]

    assert probe(rough_core(_section())) == on


def test_the_z_misbehaviours_come_one_move_in_eight_and_one_in_thirty_one() -> None:
    # D4: owed after every move, the late and the stale read together lose all 31
    # planes of a sweep; at the stand they were one move in 8 and one in 504.
    core = rough_core(_section())
    first_reads = []
    for target in range(1, 33):
        core.setPosition("Z", float(target))
        first_reads.append(core.getPosition("Z"))

    late = [k for k in range(1, 33) if first_reads[k - 1] == k + 8.0]
    stale = [k for k in range(1, 33) if first_reads[k - 1] == k - 1.0]
    assert late == [8, 16, 24, 32]
    assert stale == [31]


@pytest.mark.parametrize("name", NAMES)
def test_a_misbehaviour_named_off_is_left_off(name: str) -> None:
    probe, _, demo = PROBES[name]
    core = rough_core(_section(name))

    assert probe(core) == demo
    # The others are still on: one name leaves one entry, not the stand.
    for other in NAMES:
        if other != name:
            other_probe, other_on, _ = PROBES[other]
            assert other_probe(rough_core(_section(name))) == other_on, other


def test_with_every_misbehaviour_off_the_core_behaves_as_the_demo() -> None:
    for name in NAMES:
        probe, _, demo = PROBES[name]
        assert probe(rough_core(_section(*NAMES))) == demo, name
    core = rough_core(_section(*NAMES))
    assert core.quirk_z_move_disables_autofocus is False
    assert core.stop_refused == set()


def test_each_call_builds_a_new_core_that_starts_from_the_knobs_start() -> None:
    first = rough_core(_section())
    for target in range(1, 8):
        first.setPosition("Z", float(target))
    second = rough_core(_section())

    assert second is not first
    # The first core has counted seven sets, the second none: its eighth set is the
    # one that reads off, not its first.
    first.setPosition("Z", 8.0)
    assert first.getPosition("Z") == 16.0
    second.setPosition("Z", 1.0)
    assert second.getPosition("Z") == 1.0


def test_an_unknown_name_in_off_is_refused_with_the_catalogues_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*_: object, **__: object) -> FakeCore:
        raise AssertionError("a core was built before the name was refused")

    monkeypatch.setattr(FakeCore, "demo_like", boom)

    with pytest.raises(ProfileError) as caught:
        rough_core(_section("stop-refused", "z-lands-of"))

    message = str(caught.value)
    assert "'z-lands-of'" in message
    assert "'stop-refused'" not in message
    assert "[rough] off" in message
    for name in NAMES:
        assert name in message


def test_rough_lines_name_each_misbehaviour_its_source_and_what_is_off() -> None:
    lines = rough_lines(_section("stop-refused"))

    assert lines[0] == (
        "Rough: FakeCore's copy of the demo devices (no adapter is loaded), with "
        "nikon-ti2's misbehaviours that have a fake on at once:"
    )
    assert len(lines) == 1 + len(NIKON_TI2) + 1
    for entry, line in zip(NIKON_TI2, lines[1:-1], strict=True):
        if entry.name == "stop-refused":
            assert line == "  off  stop-refused: named in [rough] off"
            continue
        assert line.startswith(f"  on   {entry.name}: {entry.does} (measured: ")
        assert entry.measured in line
        assert ("; assumed: " + entry.assumed in line) == bool(entry.assumed)
        assert line.endswith(")")
    assert lines[-1].startswith("  not faked yet: ")
    assert "#1070" in lines[-1]


def test_rough_lines_refuse_an_unknown_name_as_the_core_does() -> None:
    with pytest.raises(ProfileError, match="z-lands-of"):
        rough_lines(_section("z-lands-of"))


# --- the open: no adapter, a core of its own at each open -----------------------------


def _no_adapter(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Make ``open_core`` fail the test that reaches it; the cores it was asked for."""
    asked: list[object] = []

    def refuse(*args: object, **kwargs: object) -> object:
        asked.append(args)
        raise CoreError("a device adapter was asked for: the rough stand loads none")

    monkeypatch.setattr(microscope_module, "open_core", refuse)
    return asked


def test_the_rough_profile_opens_with_no_device_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = _no_adapter(monkeypatch)

    first = Microscope.open(ROUGH)
    try:
        assert isinstance(first.core, FakeCore)
        # The camera renders the sample: the origin is plastic and E7 is a well.
        camera = first.require(Camera)
        at_origin = float(camera.snap().mean())
        first.require(XYStage).move_to_um(4500.0, -4500.0)
        assert float(camera.snap().mean()) > max(2500.0, at_origin)
    finally:
        first.close()
    assert first.unload_error is None
    # A Disconnect and a Connect start from the knobs' start: a core of its own.
    second = Microscope.open(ROUGH)
    try:
        assert second.core is not first.core
    finally:
        second.close()
    assert asked == []


def test_the_rough_stand_opens_with_every_misbehaviour_on_and_logs_which(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _no_adapter(monkeypatch)

    with caplog.at_level(logging.INFO, logger="smc.hardware.microscope"):
        microscope = Microscope.open(ROUGH)
    try:
        core = cast("FakeCore", microscope.core)
        assert core.stop_refused == {"XY", "Z"}
        assert core.quirk_z_move_disables_autofocus is True
    finally:
        microscope.close()

    line = next(r.getMessage() for r in caplog.records if "rough stand" in r.message)
    assert line == (
        "demo-sample-rough: rough stand: FakeCore's demo devices, no adapter "
        "loaded; on: " + ", ".join(NAMES)
    )


def test_the_rough_stand_logs_only_the_entries_that_are_on(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _no_adapter(monkeypatch)
    profile = Profile.load(ROUGH).model_copy(update={"rough": _section("stop-refused")})

    with caplog.at_level(logging.INFO, logger="smc.hardware.microscope"):
        microscope = Microscope.open(profile)
    try:
        assert cast("FakeCore", microscope.core).stop_refused == set()
    finally:
        microscope.close()

    line = next(r.getMessage() for r in caplog.records if "rough stand" in r.message)
    assert line.endswith("on: " + ", ".join(n for n in NAMES if n != "stop-refused"))


def test_a_rough_name_that_is_no_entry_is_refused_at_open_before_anything_is_built(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = _no_adapter(monkeypatch)
    profile = Profile.load(ROUGH).model_copy(update={"rough": _section("z-lands-of")})

    with pytest.raises(ProfileError, match="z-lands-of"):
        Microscope.open(profile)
    assert asked == []


def test_a_failed_facade_closes_the_rough_stands_core(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-49: one connection per stand, and a half-built facade must not keep it.
    _no_adapter(monkeypatch)
    closed: list[object] = []
    real_close = microscope_module.close_core

    def spy(core: Any) -> None:
        closed.append(core)
        real_close(core)

    def boom(*args: object, **kwargs: object) -> Microscope:
        raise RuntimeError("the facade could not be built")

    monkeypatch.setattr(microscope_module, "close_core", spy)
    monkeypatch.setattr(Microscope, "from_core", boom)

    with pytest.raises(RuntimeError, match="could not be built"):
        Microscope.open(ROUGH)

    assert len(closed) == 1
    assert isinstance(closed[0], FakeCore)
    assert "unloadAllDevices()" in closed[0].log


def test_a_stand_that_is_not_rough_never_imports_the_catalogue() -> None:
    # The branch is the profile's, imported inside it as the sample's is: in a fresh
    # interpreter, since another test may have imported the module already.
    code = (
        "import sys\n"
        "from smc.hardware.microscope import Microscope\n"
        "from smc.hardware.profile import Profile\n"
        "from smc.testing import FakeCore\n"
        "microscope = Microscope.from_core(FakeCore.demo_like(), Profile.demo())\n"
        "microscope.close()\n"
        "assert 'smc.testing.rough_stand' not in sys.modules, 'imported'\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 0, done.stderr
