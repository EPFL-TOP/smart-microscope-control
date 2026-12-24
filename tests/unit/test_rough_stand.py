"""The rough demo-sample stand: the Ti2-E's measured misbehaviours on one fake, at once (m1 §8, #1066, #1070).

Each catalogue entry is observable on ``rough_core``'s core or in ``rough_profile``'s
``[sample]``, with the value the stand gave, and gone when ``[rough] off`` names it. The
probes below are the one place that says how each is seen; a new entry without a probe
fails here. No Micro-Manager is loaded.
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
from smc.hardware.capabilities import Autofocus, Camera, XYStage, ZStage
from smc.hardware.errors import CoreError, ProfileError
from smc.hardware.microscope import Microscope
from smc.hardware.profile import Profile, RoughSection, SampleSection
from smc.testing.fakes import FakeCore
from smc.testing.rough_stand import (
    CATALOGUES,
    LAW_INTERCEPT_UM,
    LAW_UM_PER_UNIT,
    NIKON_TI2,
    NIKON_TI2_PLATES,
    PLATES,
    ZEISS_OBSERVER7,
    Misbehaviour,
    Plate,
    rough_core,
    rough_lines,
    rough_profile,
)

ROUGH = Path(__file__).resolve().parents[2] / "profiles" / "demo-sample-rough.toml"
TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
OLD_NAMES = (
    "z-move-unlocks",
    "z-lands-off",
    "z-read-stale",
    "turn-reads-500",
    "turn-sets-offset",
    "offset-whole-units",
    "stop-refused",
    "property-read-stale",
)
NEW_NAMES = (
    "forty-sharp-near-plane",
    "offset-constant-per-plate",
    "lock-refused-once",
)
NAMES = (*OLD_NAMES, *NEW_NAMES)


def _section(*off: str, plate: int = 1) -> RoughSection:
    return RoughSection(like="nikon-ti2", off=off, plate=plate)


def _rough_profile_of(
    section: RoughSection, depths: dict[str, float] | None = None
) -> Profile:
    """The shipped profile under ``section``, with the file's own ``[sample] depth_of_field_um``."""
    profile = Profile.load(ROUGH)
    assert profile.sample is not None
    sample = profile.sample
    if depths is not None:
        sample = SampleSection(
            **{**sample.model_dump(exclude_unset=True), "depth_of_field_um": depths}
        )
    return profile.model_copy(update={"rough": section, "sample": sample})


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


def _lock_after_up_to_two_tries(core: FakeCore) -> bool:
    """Switch the autofocus on, once more if the first did not lock (the stand's lock that does not come)."""
    for _ in range(2):
        core.enableContinuousFocus(True)
        if core.isContinuousFocusLocked():
            return True
        core.enableContinuousFocus(False)
    return False


def _the_lock_by_the_law(core: FakeCore) -> object:
    # The offset the layer's first lock sends under the 10x, the lock put on, and where Z is
    # driven to: the kept law's plane at that offset is 55.89 um, the plate's shift moves it.
    core.setAutoFocusOffset(7845.0)
    locked = _lock_after_up_to_two_tries(core)
    return (locked, round(core.getPosition("Z"), 2))


def _lock_refused_once(core: FakeCore) -> object:
    core.enableContinuousFocus(True)
    first = core.isContinuousFocusLocked()
    core.enableContinuousFocus(False)
    core.enableContinuousFocus(True)
    return (first, core.isContinuousFocusLocked())


def _on_core(probe: Callable[[FakeCore], object]) -> Callable[[RoughSection], object]:
    """A probe of the core, as one that is given the section and builds the stand itself."""
    return lambda section: probe(rough_core(section))


def _depth_of_field_in_the_profile(section: RoughSection) -> object:
    # The entry has nothing on the core: its value is the [sample] the stand has.
    sample = rough_profile(_rough_profile_of(section)).sample
    assert sample is not None
    return sample.depth_of_field_um


#: name -> (what is seen, given the section, the value on the rough stand, the demo's value).
PROBES: dict[str, tuple[Callable[[RoughSection], object], Any, Any]] = {
    "z-move-unlocks": (_on_core(_z_move_unlocks), False, True),
    "z-lands-off": (
        _on_core(_z_lands_off),
        [(float(k),) * 3 for k in range(1, 8)] + [(16.0, 16.0, 8.0)],
        [(float(k),) * 3 for k in range(1, 9)],
    ),
    "z-read-stale": (_on_core(_z_read_stale), (30.0, 31.0), (31.0, 31.0)),
    "turn-reads-500": (
        _on_core(_turn_reads_500),
        ((500.0, 5.0), (500.0, 5.0)),
        ((5.0, 5.0), (5.0, 5.0)),
    ),
    "turn-sets-offset": (_on_core(_turn_sets_offset), (17794.0, 9370.0), (0.0, 0.0)),
    "offset-whole-units": (_on_core(_offset_whole_units), 7927.0, 7927.5),
    "stop-refused": (_on_core(_stop_refused), (True, True), (False, False)),
    "property-read-stale": (
        _on_core(_property_read_stale),
        (10.0, 25.0),
        (25.0, 25.0),
    ),
    "forty-sharp-near-plane": (_depth_of_field_in_the_profile, {FORTY: 3.0}, {}),
    # The plate's shift is the first plate's, -66 um: -1179.7 + 0.1575 * 7845 - 66 = -10.11.
    "offset-constant-per-plate": (
        _on_core(_the_lock_by_the_law),
        (True, -10.11),
        (True, 0.0),
    ),
    "lock-refused-once": (_on_core(_lock_refused_once), (False, True), (True, True)),
}


def test_the_catalogue_is_the_eleven_misbehaviours_the_design_lists_in_its_order() -> (
    None
):
    assert tuple(entry.name for entry in NIKON_TI2) == NAMES
    assert len(NAMES) == 11
    # The Zeiss's catalogue is `tests/unit/test_rough_stand_zeiss.py`'s (#1069).
    assert CATALOGUES == {"nikon-ti2": NIKON_TI2, "zeiss-observer7": ZEISS_OBSERVER7}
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
    "forty-sharp-near-plane": ({1049, 1046}, True),
    "offset-constant-per-plate": ({1047}, True),
    "lock-refused-once": ({1045}, True),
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


def test_no_entry_still_points_at_the_issue_that_built_the_three_new_ones() -> None:
    # #1070 is what built them: a line that says "(#1070)" as where something is yet to come
    # would be read as still to do. The ones that remain are #988, #926 and #1049.
    for entry in NIKON_TI2:
        assert "#1070" not in " ".join((entry.does, entry.measured, entry.assumed))


@pytest.mark.parametrize("name", NAMES)
def test_each_misbehaviour_is_on_in_the_rough_core(name: str) -> None:
    probe, on, _ = PROBES[name]

    assert probe(_section()) == on


@pytest.mark.parametrize("name", NEW_NAMES)
def test_each_new_entry_shows_alone_with_the_other_ten_off(name: str) -> None:
    probe, on, demo = PROBES[name]
    others = tuple(other for other in NAMES if other != name)

    assert probe(_section(*others)) == on
    # And it is the only one on: with it off too, the demo's value.
    assert probe(_section(*NAMES)) == demo


def test_the_pixel_size_follows_the_turret_and_no_name_in_off_switches_it_off() -> None:
    # D8: the demo's own scale, not an entry. Every entry off still has it.
    for section in (_section(), _section(*NAMES)):
        core = rough_core(section)
        reads = {}
        for label in core.getStateLabels("Objective"):
            core.setStateLabel("Objective", label)
            reads[label] = core.getPixelSizeUm()
        assert reads[FORTY] == 0.25
        assert reads[TEN] == 1.0
        assert reads["Nikon 20X Plan Fluor ELWD"] == 0.5
        assert reads["Objective-2"] == reads["Objective-4"] == 0.0
    # It is no entry, so a name for it is refused like any that the catalogue lacks.
    with pytest.raises(ProfileError, match="'pixel-size'"):
        rough_core(_section("pixel-size"))
    assert "pixel-size" not in NAMES
    # The kind copy is not changed: tests read its 1.0 (D8).
    assert FakeCore.demo_like().getPixelSizeUm() == 1.0


def test_the_rough_stands_xy_takes_time_to_travel_and_the_demo_copys_does_not() -> None:
    # D23: the demo's own XY, not an entry, so every entry off still travels, and no name
    # in ``off`` can switch it off. 50 mm at 10 mm/s is 5 s: busy right after the set.
    for section in (_section(), _section(*NAMES)):
        rough = rough_core(section)
        assert rough.getProperty("XY", "Velocity") == "10.0000"
        rough.setXYPosition("XY", 50000.0, 0.0)
        assert rough.deviceBusy("XY") is True
    plain = FakeCore.demo_like()
    assert not plain.hasProperty("XY", "Velocity")
    plain.setXYPosition("XY", 50000.0, 0.0)
    assert plain.deviceBusy("XY") is False
    assert plain.getXYPosition("XY") == [50000.0, 0.0]
    with pytest.raises(ProfileError, match="'xy-travels'"):
        rough_core(_section("xy-travels"))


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

    assert probe(_section(name)) == demo
    # The others are still on: one name leaves one entry, not the stand.
    for other in NAMES:
        if other != name:
            other_probe, other_on, _ = PROBES[other]
            assert other_probe(_section(name)) == other_on, other


def test_with_every_misbehaviour_off_the_core_behaves_as_the_demo() -> None:
    for name in NAMES:
        probe, _, demo = PROBES[name]
        assert probe(_section(*NAMES)) == demo, name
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
        assert line.startswith(f"  on   {entry.name}: {entry.does}")
        assert "(measured: " in line
        assert entry.measured in line
        assert ("; assumed: " + entry.assumed in line) == bool(entry.assumed)
        assert line.endswith(")")
    assert lines[-1].startswith("  not faked yet: ")


def test_rough_lines_name_the_plate_on_the_offset_constant_line_and_only_there() -> (
    None
):
    on_the_stage = "is on the stage"
    first = {line for line in rough_lines(_section(plate=1)) if on_the_stage in line}
    second = {line for line in rough_lines(_section(plate=2)) if on_the_stage in line}

    assert len(first) == len(second) == 1
    (line1,), (line2,) = first, second
    assert line1.startswith("  on   offset-constant-per-plate: ")
    assert "plate 1 is on the stage: 2026-12-15 C3, shift -66 µm" in line1
    assert "plate 2 is on the stage: 2026-12-10 B3, shift +57 µm" in line2
    # With the entry off there is no shift to name: the line says it is off, nothing more.
    off = rough_lines(_section("offset-constant-per-plate", plate=2))
    assert "  off  offset-constant-per-plate: named in [rough] off" in off
    assert not any("2026-12-10" in line for line in off)


def test_rough_lines_say_what_is_not_faked_with_the_issues_that_measured_it() -> None:
    last = rough_lines(_section())[-1]

    assert last.startswith("  not faked yet: ")
    # The three that stay named, each by the issue that measured it; #1070 built the others.
    for issue in ("#988", "#926", "#1049"):
        assert issue in last
    assert "47.5" in last
    assert "#1070" not in last
    # ASCII but µ, whose cp1252 has: a redirected doctor on Windows prints it (FM-20).
    for line in rough_lines(_section()):
        line.encode("cp1252")


def test_rough_lines_refuse_an_unknown_name_as_the_core_does() -> None:
    with pytest.raises(ProfileError, match="z-lands-of"):
        rough_lines(_section("z-lands-of"))


# --- the plates (D11) --------------------------------------------------------------------


def test_the_catalogues_plates_are_the_extremes_of_the_four_reads_of_1047() -> None:
    assert PLATES == {"nikon-ti2": NIKON_TI2_PLATES}
    assert (
        Plate("2026-12-15 C3", -66.0),
        Plate("2026-12-10 B3", 57.0),
    ) == NIKON_TI2_PLATES
    # The kept law, the Ti2-E's moved into the demo's Z (D11).
    assert (LAW_INTERCEPT_UM, LAW_UM_PER_UNIT) == (-1179.7, 0.1575)


def _the_first_lock_z(plate: int) -> float:
    """Where the lock by the law drives Z at offset 7845, on ``plate``, with the others off."""
    others = tuple(n for n in NAMES if n != "offset-constant-per-plate")
    core = rough_core(_section(*others, plate=plate))
    core.setAutoFocusOffset(7845.0)
    core.enableContinuousFocus(True)
    assert core.isContinuousFocusLocked()
    return core.getPosition("Z")


def test_the_two_plates_differ_in_where_the_lock_lands_by_the_shifts_difference() -> (
    None
):
    first, second = _the_first_lock_z(1), _the_first_lock_z(2)

    # Each is the kept law's plane moved by the plate's own shift (-66 and +57 um)...
    kept = LAW_INTERCEPT_UM + LAW_UM_PER_UNIT * 7845.0
    assert first - kept == pytest.approx(-66.0, abs=0.01)
    assert second - kept == pytest.approx(57.0, abs=0.01)
    # ...so the constant differs between the two plates by 123 um, the size of #1047's reads.
    assert second - first == pytest.approx(123.0, abs=0.5)


def test_a_plate_beyond_the_catalogue_is_refused_with_the_plates_listed_before_a_core_is_built(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*_: object, **__: object) -> FakeCore:
        raise AssertionError("a core was built before the plate was refused")

    monkeypatch.setattr(FakeCore, "demo_like", boom)

    for call in (
        rough_core,
        rough_lines,
        lambda s: rough_profile(_rough_profile_of(s)),
    ):
        with pytest.raises(ProfileError) as caught:
            call(_section(plate=3))
        message = str(caught.value)
        assert "[rough] plate is 3" in message
        assert "2 plates" in message
        assert "1 (2026-12-15 C3, -66 µm)" in message
        assert "2 (2026-12-10 B3, +57 µm)" in message
    # The last plate of the catalogue is taken.
    assert rough_lines(_section(plate=2))


# --- the [sample] the stand has (D10) ------------------------------------------------------


def test_forty_sharp_near_plane_is_dropped_by_off_and_the_files_own_table_is_kept() -> (
    None
):
    profile = _rough_profile_of(
        _section("forty-sharp-near-plane"), depths={FORTY: 7.5, TEN: 12.0}
    )

    sample = rough_profile(profile).sample

    assert sample is not None
    assert sample.depth_of_field_um == {FORTY: 7.5, TEN: 12.0}


def test_rough_profile_merges_the_entries_samples_per_objective_and_the_catalogue_wins() -> (
    None
):
    # Three different numbers: the file's 7.5 for the 40x, the entry's 3.0, and a 10x value
    # the file has and the entry does not name: the 40x's is the catalogue's, the 10x's stays.
    profile = _rough_profile_of(_section(), depths={FORTY: 7.5, TEN: 12.0})

    sample = rough_profile(profile).sample

    assert sample is not None
    assert sample.depth_of_field_um == {FORTY: 3.0, TEN: 12.0}


def test_rough_profile_leaves_the_files_other_keys_as_written_and_does_not_change_its_input() -> (
    None
):
    profile = _rough_profile_of(_section(), depths={TEN: 12.0})
    assert profile.sample is not None
    before = profile.sample.model_dump(), profile.sample.model_fields_set

    result = rough_profile(profile)

    assert result is not profile
    assert result.sample is not None
    assert (profile.sample.model_dump(), profile.sample.model_fields_set) == before
    # Everything but the table that the catalogue sets is the file's, and a key the file
    # did not name is still not named: cell_intensity reads sample_stand.CELL_INTENSITY.
    own = {"depth_of_field_um"}
    assert result.sample.model_dump(exclude=own) == profile.sample.model_dump(
        exclude=own
    )
    assert result.sample.model_fields_set == profile.sample.model_fields_set | own
    assert "cell_intensity" not in result.sample.model_fields_set
    # The rest of the profile is the same object's content, its source included.
    assert result.source == profile.source
    assert result.model_dump(exclude={"sample"}) == profile.model_dump(
        exclude={"sample"}
    )


def test_rough_profile_with_every_entry_off_or_no_rough_table_is_the_profile_as_it_is() -> (
    None
):
    off = _rough_profile_of(_section(*NAMES))
    assert rough_profile(off).sample == off.sample
    plain = Profile.load(ROUGH.with_name("demo-sample.toml"))
    assert rough_profile(plain) is plain


def test_a_catalogue_value_the_sample_table_refuses_is_a_profile_error_naming_the_catalogue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bad = Misbehaviour(
        name="forty-sharp-near-plane",
        does="x",
        measured="#1",
        assumed="",
        apply=lambda core, section: None,
        sample={"depth_of_field_um": {FORTY: -3.0}},
    )
    monkeypatch.setitem(
        CATALOGUES, "nikon-ti2", (*NIKON_TI2[:-3], bad, *NIKON_TI2[-2:])
    )

    with pytest.raises(ProfileError, match="do not validate") as caught:
        rough_profile(_rough_profile_of(_section("lock-refused-once")))
    assert "nikon-ti2" in str(caught.value)
    assert "depth_of_field_um" in str(caught.value)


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
        "loaded; plate 1 (2026-12-15 C3, -66 µm); on: " + ", ".join(NAMES)
    )


def test_the_rough_stand_logs_the_plate_that_is_on_the_stage(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _no_adapter(monkeypatch)
    profile = _rough_profile_of(_section(plate=2))

    with caplog.at_level(logging.INFO, logger="smc.hardware.microscope"):
        microscope = Microscope.open(profile)
    microscope.close()

    line = next(r.getMessage() for r in caplog.records if "rough stand" in r.message)
    assert "plate 2 (2026-12-10 B3, +57 µm)" in line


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


def test_a_plate_beyond_the_catalogue_is_refused_at_open_with_the_plates_listed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = _no_adapter(monkeypatch)

    with pytest.raises(ProfileError) as caught:
        Microscope.open(_rough_profile_of(_section(plate=3)))

    message = str(caught.value)
    assert "[rough] plate is 3" in message
    assert "1 (2026-12-15 C3, -66 µm)" in message
    assert "2 (2026-12-10 B3, +57 µm)" in message
    assert asked == []


def test_the_stand_has_the_sample_the_catalogue_says_and_the_camera_blurs_by_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The depth of field is read at each hop, with a different number at each, so that a hop
    # that is dropped or a merge that is swapped fails: the file's 7.5 for the 40x, the
    # catalogue's 3.0 (what Microscope.profile.sample must say), and the camera's
    # um_per_blur_px: 3.0 / 2.0 = 1.5 at the 40x, the file's own 12.0 / 2.0 = 6.0 at the 10x,
    # and the 10 that every frame had at the 20x, which the table does not name.
    from smc.testing.synthetic import PlateSample

    _no_adapter(monkeypatch)
    seen: list[float] = []
    render = PlateSample.render

    def spy(self: PlateSample, *args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs["um_per_blur_px"])
        return render(self, *args, **kwargs)

    monkeypatch.setattr(PlateSample, "render", spy)
    profile = _rough_profile_of(_section(), depths={FORTY: 7.5, TEN: 12.0})
    assert profile.sample is not None
    assert profile.sample.depth_of_field_um == {FORTY: 7.5, TEN: 12.0}

    microscope = Microscope.open(profile)
    try:
        stated = microscope.profile.sample
        assert stated is not None
        assert stated.depth_of_field_um == {FORTY: 3.0, TEN: 12.0}
        camera = microscope.require(Camera)
        core = cast("FakeCore", microscope.core)
        core.setStateLabel("Objective", FORTY)
        camera.snap()
        core.setStateLabel("Objective", TEN)
        camera.snap()
        core.setStateLabel("Objective", "Nikon 20X Plan Fluor ELWD")
        camera.snap()
    finally:
        microscope.close()

    assert seen == [1.5, 6.0, 10.0]


def test_a_failure_of_rough_profile_closes_the_core_that_rough_core_built(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-49: the core is built before the profile is merged, and a merge that fails must
    # not leave it open. The error in flight is the merge's own.
    import smc.testing.rough_stand as rough_stand_module

    _no_adapter(monkeypatch)
    closed: list[object] = []
    real_close = microscope_module.close_core

    def spy(core: Any) -> None:
        closed.append(core)
        real_close(core)

    def boom(profile: Profile) -> Profile:
        raise ProfileError("the catalogue's [sample] keys do not validate")

    monkeypatch.setattr(microscope_module, "close_core", spy)
    monkeypatch.setattr(rough_stand_module, "rough_profile", boom)

    with pytest.raises(ProfileError, match="do not validate"):
        Microscope.open(ROUGH)

    assert len(closed) == 1
    assert isinstance(closed[0], FakeCore)
    assert "unloadAllDevices()" in closed[0].log


def test_a_second_error_in_that_cleanup_is_logged_and_never_raised_over_the_first(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import smc.testing.rough_stand as rough_stand_module

    _no_adapter(monkeypatch)

    def refuse_to_close(core: Any) -> None:
        raise RuntimeError("the unload failed too")

    def boom(profile: Profile) -> Profile:
        raise ProfileError("the first error")

    monkeypatch.setattr(microscope_module, "close_core", refuse_to_close)
    monkeypatch.setattr(rough_stand_module, "rough_profile", boom)

    with (
        caplog.at_level(logging.WARNING, logger="smc.hardware.microscope"),
        pytest.raises(ProfileError, match="the first error"),
    ):
        Microscope.open(ROUGH)

    assert any("the unload failed too" in r.getMessage() for r in caplog.records)


def test_a_core_of_the_callers_own_keeps_the_profiles_sample_as_written() -> None:
    # D2, D10: only open builds the rough stand; from_core takes what it is given, so a test's
    # own core gets no depth of field from the catalogue.
    profile = _rough_profile_of(_section(), depths={TEN: 12.0})

    microscope = Microscope.from_core(cast("Any", FakeCore.demo_like()), profile)
    try:
        assert microscope.profile.sample is not None
        assert microscope.profile.sample.depth_of_field_um == {TEN: 12.0}
    finally:
        microscope.close()


# --- the lock through the layer (D11 to D13) ------------------------------------------------


def test_the_profiles_law_equals_the_catalogues() -> None:
    # The pin of D13: the kept law the profile declares is the one the fake's law is moved
    # from, so that the layer's seed and the stand's lock are one line, `plate` apart.
    law = Profile.load(ROUGH).autofocus.offset_law[TEN]

    assert law.intercept_um == LAW_INTERCEPT_UM
    assert law.um_per_unit == LAW_UM_PER_UNIT


def _first_lock_on(plate: int, *off: str) -> tuple[float, float]:
    """Open the shipped profile on ``plate``, lock the autofocus once, and say where Z and the offset ended."""
    microscope = Microscope.open(_rough_profile_of(_section(*off, plate=plate)))
    try:
        autofocus = microscope.require(Autofocus)
        assert autofocus.engage() is True
        return microscope.require(ZStage).position_um(), autofocus.offset_native()
    finally:
        microscope.close()


def test_the_first_lock_ends_about_below_um_under_the_focus_on_each_plate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The layer seeds a first lock from the profile's kept law and makes two locks (m2
    # 12.14.4): the first aimed probe_below_um (80 um) under Z by eye, whose Z read gives the
    # plate's constant; the second below_um (10 um) under from it. Measured 2026-12-21: Z ends
    # -10.11 at offset 7845 on plate 1 and -10.12 at 7064 on plate 2, the constants -1245.70
    # and -1122.70. The lock that does not come is left off here: it has a test of its own.
    _no_adapter(monkeypatch)
    ended = {plate: _first_lock_on(plate, "lock-refused-once") for plate in (1, 2)}

    constants = {}
    for plate, (z_um, offset) in ended.items():
        assert z_um == pytest.approx(-10.0, abs=0.5), plate
        constants[plate] = z_um - LAW_UM_PER_UNIT * offset
    assert constants[1] == pytest.approx(-1245.70, abs=0.5)
    assert constants[2] == pytest.approx(-1122.70, abs=0.5)
    # The plates differ by 123 um, the size of #1047's reads, and the offsets by what that is.
    assert constants[2] - constants[1] == pytest.approx(123.0, abs=0.5)
    assert ended[1][1] - ended[2][1] == pytest.approx(123.0 / LAW_UM_PER_UNIT, abs=3.0)


def test_the_first_lock_is_refused_once_then_comes_with_the_autofocus_off_and_z_unmoved(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Measured 2026-12-21: the first engage() ends False after lock_timeout_s with the
    # autofocus off and Z where it was; the second ends locked about below_um under.
    _no_adapter(monkeypatch)
    microscope = Microscope.open(ROUGH)
    try:
        autofocus = microscope.require(Autofocus)
        z = microscope.require(ZStage)
        with caplog.at_level(logging.WARNING):
            assert autofocus.engage() is False
        assert autofocus.is_engaged() is False
        assert z.position_um() == 0.0
        # The profile's own 2 s, not the layer's 5 s default.
        assert any("no lock within 2 s" in r.getMessage() for r in caplog.records)

        assert autofocus.engage() is True
        assert autofocus.is_locked() is True
        assert z.position_um() == pytest.approx(-10.0, abs=0.5)
    finally:
        microscope.close()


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
