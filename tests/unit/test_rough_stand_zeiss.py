"""The rough demo-zeiss stand: the Zeiss's four behaviours on one fake MTB and one profile, at once (m1 §8, #1069).

The fake and the pure parts only: no Micro-Manager adapter is loaded (the stand on the demo
adapters is ``tests/test_rough_zeiss_demo.py``'s). Each catalogue entry is observable as the
design says (two are keys of the shipped profile, two are knobs of the ``FakeMTB`` that
``rough_mtb_session`` serves), and gone as the design says (removing the keys, ``[rough] off``).
The probes below are the one place that says how each is seen.
"""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from typing import Any

import pytest

import smc.testing.fake_mtb as fake_mtb
import smc.testing.rough_stand as rough_stand
from smc.hardware.backends.zeiss_mtb import session as mtb_session
from smc.hardware.backends.zeiss_mtb.session import LOGIN_TIMEOUT_S
from smc.hardware.errors import ProfileError
from smc.hardware.profile import Profile, RoughSection
from smc.testing.fake_mtb import FakeMTB
from smc.testing.rough_stand import (
    CATALOGUES,
    FIRST_TURN_ORIGIN_UM,
    LOGIN_HANGS_EVERY,
    NIKON_TI2,
    XY_RESTART_SHIFT_UM,
    ZEISS_OBSERVER7,
    isolate,
    reset_open_counts,
    rough_core,
    rough_lines,
    rough_mtb_session,
    rough_profile,
)
from smc.testing.sample_stand import centred_a1_um

PROFILES = Path(__file__).resolve().parents[2] / "profiles"
ROUGH = PROFILES / "demo-zeiss-rough.toml"
DEMO_ZEISS = PROFILES / "demo-zeiss.toml"
NAMES = (
    "rows-toward-plus-y",
    "xy-restarts-at-power-on",
    "login-hangs",
    "z-frame-in-doubt",
)
KNOBS = ("login-hangs", "z-frame-in-doubt")
FILE_ENTRIES = ("rows-toward-plus-y", "xy-restarts-at-power-on")
#: The objective changer's position of the 40x: the fake's turret has the 10x at 2.
FORTY_POSITION = 4


def _profile(*off: str) -> Profile:
    """The shipped profile with ``off`` as its ``[rough] off``."""
    profile = Profile.load(ROUGH)
    assert profile.rough is not None
    return profile.model_copy(
        update={"rough": profile.rough.model_copy(update={"off": off})}
    )


def _named(profile: Profile, name: str) -> Profile:
    """``profile`` under another stand's name: another count of opens."""
    return profile.model_copy(
        update={"microscope": profile.microscope.model_copy(update={"name": name})}
    )


def _login_hangs_over(profile: Profile, opens: int) -> list[bool]:
    """Whether the login hangs on each of ``opens`` successive opens of the stand."""
    seen = []
    for _ in range(opens):
        with rough_mtb_session(profile) as fake:
            seen.append(fake.login_hangs)
    return seen


def test_the_zeiss_catalogue_is_the_four_misbehaviours_the_design_lists_in_its_order() -> (
    None
):
    assert tuple(entry.name for entry in ZEISS_OBSERVER7) == NAMES
    assert CATALOGUES["zeiss-observer7"] is ZEISS_OBSERVER7
    # The Ti2's catalogue is another one: the same type, none of the Zeiss's fields set.
    assert all(not e.file_keys and e.apply_mtb is None for e in NIKON_TI2)


#: name -> (the issues its `measured` line names, whether its shape is partly assumed, the
#: issue the entry is about). The catalogue is the one place each entry's source is said, and
#: `smc doctor` prints it: a wrong issue or a lost "assumed" would read as measured at the stand.
SOURCES: dict[str, tuple[set[int], bool, int]] = {
    "rows-toward-plus-y": ({1036, 1037}, False, 1037),
    "xy-restarts-at-power-on": ({1036, 1038}, True, 1038),
    "login-hangs": ({966, 967, 1036, 1039}, True, 1039),
    "z-frame-in-doubt": ({966, 968, 1036}, True, 968),
}


def test_every_zeiss_entry_has_a_unique_kebab_case_name_and_names_the_issues_that_measured_it() -> (
    None
):
    assert set(SOURCES) == set(NAMES)
    names = [entry.name for entry in ZEISS_OBSERVER7]
    assert len(set(names)) == len(names)
    for entry in ZEISS_OBSERVER7:
        issues, assumes, own = SOURCES[entry.name]
        assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", entry.name), entry.name
        named = {int(number) for number in re.findall(r"#(\d+)", entry.measured)}
        assert named == issues, entry.name
        assert own in named
        assert bool(entry.assumed) is assumes, entry.name
        for line in (entry.does, entry.measured, entry.assumed):
            assert "\n" not in line
        assert entry.does


def test_the_login_entry_says_the_bound_the_session_has() -> None:
    # The text is a literal and the bound a constant: the day #1039's bound moves, this says so.
    entry = next(e for e in ZEISS_OBSERVER7 if e.name == "login-hangs")

    assert f"{LOGIN_TIMEOUT_S:g} s" in entry.does
    assert "MTB STUCK" in entry.does


def test_only_the_two_knobs_have_a_fake_and_only_the_two_keys_have_keys() -> None:
    by_name = {entry.name: entry for entry in ZEISS_OBSERVER7}

    assert {n for n, e in by_name.items() if e.apply_mtb is not None} == set(KNOBS)
    assert {n for n, e in by_name.items() if e.file_keys} == set(FILE_ENTRIES)
    assert by_name["rows-toward-plus-y"].file_keys == {
        "holder": ("back", "right", "directions_measured")
    }
    assert by_name["xy-restarts-at-power-on"].file_keys == {
        "holder": ("xy_restarts_at_power_on",),
        "sample": ("a1_center_xy_um",),
    }


def _differing_keys(rough: Profile, kind: Profile) -> dict[str, set[str]]:
    """Per table, the keys whose value is not ``demo-zeiss``'s: the whole of what the copy changed."""
    own, kept = rough.model_dump(), kind.model_dump()
    differing: dict[str, set[str]] = {}
    for table in own.keys() | kept.keys():
        if own.get(table) == kept.get(table):
            continue
        a, b = own.get(table), kept.get(table)
        assert isinstance(a, dict), table
        differing[table] = {
            key
            for key in a.keys() | (b or {}).keys()
            if a.get(key) != (b or {}).get(key)
        }
    return differing


def test_the_two_file_entries_are_in_the_shipped_profile_and_nothing_else_is() -> None:
    # The guard against drift: a key added to demo-zeiss.toml alone turns this red, which is
    # meant (m1 §8 D15), and so does one added to the copy alone.
    rough = Profile.load(ROUGH)
    kind = Profile.load(DEMO_ZEISS)

    assert _differing_keys(rough, kind) == {
        "microscope": {"name", "description"},
        "holder": {"measured", "xy_restarts_at_power_on"},
        "sample": {"a1_center_xy_um"},
        "rough": {"like", "off", "plate"},
    }
    assert rough.microscope.name == "demo-zeiss-rough"
    assert rough.rough == RoughSection(like="zeiss-observer7")
    assert kind.rough is None
    # Every key of a file entry is set in the shipped profile, with a value that is not the
    # field's default: the entry is on.
    for entry in ZEISS_OBSERVER7:
        for table, keys in entry.file_keys.items():
            held = getattr(rough, table)
            for key in keys:
                assert getattr(held, key) not in (None, "", False), (
                    entry.name,
                    table,
                    key,
                )
    # The rows: the Zeiss's own directions (the file's, as demo-zeiss has them since #1037).
    assert rough.holder.stage_mirrored is True
    assert kind.holder.stage_mirrored is True
    # The holder's centre is the one written before the power-on, and says so.
    assert rough.holder.plate_centre_xy_um == (0.0, 0.0)
    assert "power-on" in rough.holder.measured


def test_the_plate_is_the_centred_a1_moved_by_the_restart_shift() -> None:
    # D18: the centred A1 of the mirrored 24-well plate, and the shift of `-(x0, y0) + (5.1,
    # 26.8)` with (x0, y0) the stage's last position of session 2, read at session 3 (#1036 F8).
    centred = centred_a1_um("24-well", mirrored=True)
    profile = Profile.load(ROUGH)

    assert centred == (-47500.0, -28500.0)
    assert profile.sample is not None
    assert profile.sample.a1_center_xy_um == pytest.approx(
        (centred[0] + XY_RESTART_SHIFT_UM[0], centred[1] + XY_RESTART_SHIFT_UM[1]),
        abs=1e-6,
    )
    first_read_um = (5.1, 26.8)
    last_position_um = (-8683.69, 4179.27)
    assert (
        pytest.approx(
            (
                round(-last_position_um[0] + first_read_um[0], 1),
                round(-last_position_um[1] + first_read_um[1], 1),
            ),
            abs=1e-9,
        )
        == XY_RESTART_SHIFT_UM
    )


def test_the_login_hangs_on_every_second_open_of_a_stand_and_each_stand_counts_its_own() -> (
    None
):
    profile = _profile()

    assert _login_hangs_over(profile, 3) == [False, True, False]
    # Another stand name starts at its first open, and the first stand's count goes on.
    assert _login_hangs_over(_named(profile, "demo-zeiss-rough-2"), 2) == [False, True]
    assert _login_hangs_over(profile, 1) == [True]
    reset_open_counts()
    assert _login_hangs_over(profile, 2) == [False, True]


def test_the_hang_period_is_read_at_the_call(monkeypatch: pytest.MonkeyPatch) -> None:
    # The period is a layer the open crosses (D19): a test that patches the module's constant
    # reaches the stand, which a default captured at import would not.
    assert LOGIN_HANGS_EVERY == 2
    monkeypatch.setattr(rough_stand, "LOGIN_HANGS_EVERY", 3)

    assert _login_hangs_over(_profile(), 3) == [False, False, True]


def test_the_login_is_released_when_the_block_ends() -> None:
    # FM-44: a hung login is a daemon thread blocked on `login_released`; nothing may outlive the
    # open that made it, so the block's exit sets the event, and a login still waiting ends.
    profile = _profile()
    with rough_mtb_session(profile) as first:
        assert not first.login_released.is_set()
    assert first.login_released.is_set()
    with rough_mtb_session(profile) as hanging:
        assert hanging.login_hangs is True
        thread = threading.Thread(target=hanging.login, name="test-login", daemon=True)
        thread.start()
        thread.join(0.2)
        assert thread.is_alive(), "the login did not hang"
    thread.join(5.0)
    assert not thread.is_alive(), "the hung login outlived the block"
    assert hanging.logins == 1


def test_the_login_is_released_after_a_block_that_raised() -> None:
    fakes: list[FakeMTB] = []

    def fail_inside() -> None:
        with rough_mtb_session(_profile()) as fake:
            fakes.append(fake)
            raise RuntimeError("the open failed")

    with pytest.raises(RuntimeError, match="the open failed"):
        fail_inside()

    assert fakes[0].login_released.is_set()


def test_the_z_frame_is_in_doubt_and_the_next_process_reads_the_absolute_frame() -> (
    None
):
    with rough_mtb_session(_profile()) as fake:
        focus = fake.axes["MTBFocus"]
        assert focus.origin_um == 0.0
        before_um = focus.position_um()
        # The stand's first objective turn since its power-on: a hand on the stand, or smc's
        # own, with nothing on the stage. Only the next process sees the new frame.
        fake.changers["MTBObjectiveChanger"].move(FORTY_POSITION, 1000)
        assert focus.origin_um == 0.0
        nxt = fake.next_process()

    assert nxt.axes["MTBFocus"].origin_um == FIRST_TURN_ORIGIN_UM == 6251.949
    assert nxt.axes["MTBFocus"].position_um() == pytest.approx(
        before_um + FIRST_TURN_ORIGIN_UM
    )


def test_the_stand_starts_where_fake_mtb_says_and_each_open_is_a_new_fake() -> None:
    profile = _profile()
    assert profile.fake_mtb is not None
    moved = profile.model_copy(
        update={"fake_mtb": profile.fake_mtb.model_copy(update={"focus_um": 12.5})}
    )

    with rough_mtb_session(moved) as first:
        assert first.axes["MTBFocus"].position_um() == 12.5
        first.axes["MTBFocus"].set_position_um(99.0)
    with rough_mtb_session(moved) as second:
        assert second is not first
        assert second.axes["MTBFocus"].position_um() == 12.5


def test_the_fake_is_the_class_looked_up_at_the_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # As `fake_mtb_session` does: a test's patch of `FakeMTB` reaches the rough stand.
    made: list[Any] = []

    class Spy(FakeMTB):
        def __init__(self, **kwargs: Any) -> None:
            made.append(kwargs)
            super().__init__(**kwargs)

    monkeypatch.setattr(fake_mtb, "FakeMTB", Spy)

    with rough_mtb_session(_profile()) as fake:
        assert isinstance(fake, Spy)
    assert made == [{"focus_um": 0.0, "first_turn_origin_um": FIRST_TURN_ORIGIN_UM}]


def test_the_session_is_the_one_the_unicore_devices_log_in_to() -> None:
    # The block serves the fake through `session.use_api_factory`: the session's own factory
    # yields it while the block runs, and the next block starts clean.
    with rough_mtb_session(_profile()) as fake:
        assert mtb_session._factory is not None
        assert mtb_session._factory() is fake
    assert mtb_session._factory is None


@pytest.mark.parametrize("name", KNOBS)
def test_a_misbehaviour_named_off_is_left_off(name: str) -> None:
    profile = _profile(name)

    with rough_mtb_session(profile) as first:
        pass
    with rough_mtb_session(profile) as second:
        hangs = (first.login_hangs, second.login_hangs)
        origin = second.axes["MTBFocus"].origin_um

    if name == "login-hangs":
        # The second open does not hang, and the frame is still in doubt.
        assert hangs == (False, False)
        assert origin == 0.0
    else:
        # The frame is the absolute one the fake starts in, and the second open still hangs.
        assert hangs == (False, True)
        assert origin == FIRST_TURN_ORIGIN_UM


@pytest.mark.parametrize(
    ("name", "keys"),
    [
        (
            "rows-toward-plus-y",
            "[holder] back, [holder] right, [holder] directions_measured",
        ),
        (
            "xy-restarts-at-power-on",
            "[holder] xy_restarts_at_power_on, [sample] a1_center_xy_um",
        ),
    ],
)
def test_off_naming_a_file_entry_is_refused_with_its_keys_named(
    name: str, keys: str
) -> None:
    profile = _profile(name)

    with pytest.raises(ProfileError) as refused, rough_mtb_session(profile):
        raise AssertionError("the block must not be entered")

    text = str(refused.value)
    assert "[rough] off" in text
    assert repr(name) in text
    assert keys in text
    assert "isolate" in text
    # Nothing was counted: the next open is the first, and the one after it hangs.
    assert _login_hangs_over(_profile(), 2) == [False, True]
    # The doctor refuses it with the same words, before it prints a line.
    assert profile.rough is not None
    with pytest.raises(ProfileError, match="isolate"):
        rough_lines(profile.rough, profile)


def test_an_unknown_name_in_off_is_refused_with_the_four_names_before_anything_is_entered() -> (
    None
):
    profile = _profile("login-hang")

    with pytest.raises(ProfileError) as refused, rough_mtb_session(profile):
        raise AssertionError("the block must not be entered")

    text = str(refused.value)
    assert "'login-hang'" in text
    for name in NAMES:
        assert name in text
    # No session was left: the next block enters, and the open was not counted.
    assert _login_hangs_over(_profile(), 2) == [False, True]


def test_a_plate_above_one_is_refused_for_a_catalogue_without_plates() -> None:
    profile = _profile()
    assert profile.rough is not None
    second = profile.model_copy(
        update={"rough": profile.rough.model_copy(update={"plate": 2})}
    )

    with pytest.raises(ProfileError) as refused, rough_mtb_session(second):
        raise AssertionError("the block must not be entered")

    assert "[rough] plate is 2, and 'zeiss-observer7' has no plates" in str(
        refused.value
    )
    assert second.rough is not None
    with pytest.raises(ProfileError, match="has no plates"):
        rough_lines(second.rough, second)
    assert _login_hangs_over(profile, 2) == [False, True]


def test_rough_profile_takes_the_zeiss_catalogue_and_leaves_the_profile_as_it_is() -> (
    None
):
    # `rough_profile` reads the plate of a catalogue; the Zeiss's has none (`_check_plate`), and
    # no entry of it merges a key into `[sample]` (the file's two are in the file): the
    # function must not raise a KeyError on it, and must hand the profile back unchanged.
    profile = _profile()

    merged = rough_profile(profile)

    assert merged.sample == profile.sample
    assert merged.holder == profile.holder
    assert profile.rough is not None
    second = profile.model_copy(
        update={"rough": profile.rough.model_copy(update={"plate": 2})}
    )
    with pytest.raises(ProfileError, match="has no plates"):
        rough_profile(second)


def test_the_ti2s_plate_message_is_still_the_ti2s() -> None:
    # `_check_plate` keeps the Ti2's message: its catalogue has plates, and a third is beyond.
    section = RoughSection(like="nikon-ti2", plate=3)

    with pytest.raises(ProfileError, match=r"beyond the 2 plates of 'nikon-ti2'"):
        rough_lines(section)


def test_a_session_needs_a_rough_table_and_a_fake_mtb() -> None:
    with (
        pytest.raises(ProfileError, match="needs a profile with a"),
        rough_mtb_session(Profile.load(DEMO_ZEISS)),
    ):
        raise AssertionError("the block must not be entered")


def test_rough_core_refuses_the_zeiss_catalogue() -> None:
    # `rough_core` builds FakeCore's copy of the demo, which is not this stand: a plain demo
    # core under a name that says the Zeiss misbehaves would show a kind stand as a rough one.
    with pytest.raises(ProfileError, match="not a FakeCore stand"):
        rough_core(RoughSection(like="zeiss-observer7"))


def test_a_failed_block_leaves_no_mtb_session_behind() -> None:
    # FM-46: an open that fails after the block was entered leaves nothing for the next stand.
    with pytest.raises(RuntimeError), rough_mtb_session(_profile()):
        raise RuntimeError("boom")

    other = FakeMTB()
    with mtb_session.use_api_factory(lambda: other):
        pass


def test_a_session_refused_because_another_holds_the_process_is_not_counted() -> None:
    # The count is of opens, and a refused open is none: the first open that gets through is the
    # first, and a page that was refused once does not meet the hang on its first success.
    holder = FakeMTB()
    with (
        mtb_session.use_api_factory(lambda: holder),
        pytest.raises(mtb_session.MTBSessionError),
        rough_mtb_session(_profile()),
    ):
        raise AssertionError("the block must not be entered")

    assert _login_hangs_over(_profile(), 2) == [False, True]


def test_the_open_logs_the_stand_its_number_and_the_entries_that_are_on(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="smc.testing.rough_stand")
    profile = _profile("z-frame-in-doubt")
    with rough_mtb_session(profile):
        pass

    [line] = [r.getMessage() for r in caplog.records if "rough stand" in r.getMessage()]
    assert line.startswith("demo-zeiss-rough: rough stand: Zeiss-shaped demo devices")
    assert "open 1" in line
    assert line.endswith("on: rows-toward-plus-y, xy-restarts-at-power-on, login-hangs")


def test_the_log_does_not_say_a_file_entry_is_on_when_its_keys_are_not_in_the_profile(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="smc.testing.rough_stand")
    with rough_mtb_session(isolate(_profile(), "z-frame-in-doubt")):
        pass

    [line] = [r.getMessage() for r in caplog.records if "rough stand" in r.getMessage()]
    assert line.endswith("on: z-frame-in-doubt")


#: name -> (the `[rough] off` and the table keys `isolate` leaves, in the other tables).
_EXPECTED_ISOLATION: dict[str, tuple[tuple[str, ...], bool, bool]] = {
    # name: (off, holder keys kept, sample key kept)
    "rows-toward-plus-y": (("login-hangs", "z-frame-in-doubt"), True, False),
    "xy-restarts-at-power-on": (("login-hangs", "z-frame-in-doubt"), False, True),
    "login-hangs": (("z-frame-in-doubt",), False, False),
    "z-frame-in-doubt": (("login-hangs",), False, False),
}


@pytest.mark.parametrize("name", NAMES)
def test_isolate_keeps_one_entry_on_and_every_other_off(name: str) -> None:
    profile = Profile.load(ROUGH)
    off, holder_kept, sample_kept = _EXPECTED_ISOLATION[name]

    isolated = isolate(profile, name)

    assert isolated.rough is not None
    assert isolated.rough.off == off
    assert (isolated.holder.back is not None) is holder_kept
    assert (isolated.holder.right is not None) is holder_kept
    assert bool(isolated.holder.directions_measured) is holder_kept
    assert isolated.sample is not None
    assert (isolated.sample.a1_center_xy_um is not None) is sample_kept
    # The rest of the file is the file's, and the input is not touched.
    assert isolated.holder.plate_centre_xy_um == (0.0, 0.0)
    assert isolated.microscope == profile.microscope
    assert profile.rough == RoughSection(like="zeiss-observer7")
    assert profile.holder.back == "-Y"
    # The result is a profile the page's own validation accepts.
    assert Profile.model_validate(isolated.model_dump()).rough == isolated.rough
    # And the doctor's lines see exactly the one entry on.
    on = [
        line
        for line in rough_lines(isolated.rough, isolated)
        if line.startswith("  on   ")
    ]
    assert [line.split(":")[0].split()[-1] for line in on] == [name]


def test_isolate_refuses_a_profile_with_no_rough_table_and_an_unknown_name() -> None:
    with pytest.raises(ProfileError, match="needs a profile with a"):
        isolate(Profile.load(DEMO_ZEISS), "login-hangs")
    with pytest.raises(ProfileError) as refused:
        isolate(Profile.load(ROUGH), "login-hang")
    for name in NAMES:
        assert name in str(refused.value)


def test_isolate_on_the_ti2_leaves_the_named_entry_the_only_one_on() -> None:
    # The same function serves both catalogues: no Ti2 entry is a key of the file, so every
    # other one goes in `off`.
    profile = Profile.load(PROFILES / "demo-sample-rough.toml")

    isolated = isolate(profile, "stop-refused")

    assert isolated.rough is not None
    assert set(isolated.rough.off) == {e.name for e in NIKON_TI2} - {"stop-refused"}


def test_rough_lines_name_each_entry_its_source_and_what_is_off_and_what_is_not_faked() -> (
    None
):
    profile = Profile.load(ROUGH)
    assert profile.rough is not None

    lines = rough_lines(profile.rough, profile)

    assert lines[0].startswith("Rough: the Zeiss-shaped demo stand")
    assert "zeiss-observer7's misbehaviours that have a fake on at once:" in lines[0]
    assert len(lines) == 6
    for entry, line in zip(ZEISS_OBSERVER7, lines[1:5], strict=True):
        assert line.startswith(f"  on   {entry.name}: {entry.does} (measured: ")
        assert entry.measured in line
        assert (f"assumed: {entry.assumed}" in line) is bool(entry.assumed)
    assert lines[5].startswith("  not faked yet: ")
    for issue in ("#1038", "#967", "#1039", "#968"):
        assert issue in lines[5]


def test_rough_lines_say_off_for_a_name_in_off() -> None:
    profile = _profile("login-hangs", "z-frame-in-doubt")
    assert profile.rough is not None

    lines = rough_lines(profile.rough, profile)

    assert "  off  login-hangs: named in [rough] off" in lines
    assert "  off  z-frame-in-doubt: named in [rough] off" in lines
    assert sum(line.startswith("  on   ") for line in lines) == 2


def test_rough_lines_read_a_file_entry_whose_keys_are_not_in_the_profile_as_off() -> (
    None
):
    profile = isolate(Profile.load(ROUGH), "login-hangs")
    assert profile.rough is not None

    lines = rough_lines(profile.rough, profile)

    assert (
        "  off  rows-toward-plus-y: its keys are not in the profile "
        "([holder] back, [holder] right, [holder] directions_measured)"
    ) in lines
    assert (
        "  off  xy-restarts-at-power-on: its keys are not in the profile "
        "([holder] xy_restarts_at_power_on, [sample] a1_center_xy_um)"
    ) in lines
    # With no profile given the doctor cannot tell, and says the catalogue's own.
    bare = rough_lines(profile.rough)
    assert sum(line.startswith("  on   ") for line in bare) == 3


def test_the_ti2_lines_are_unchanged_by_the_profile_argument() -> None:
    profile = Profile.load(PROFILES / "demo-sample-rough.toml")
    assert profile.rough is not None

    assert rough_lines(profile.rough, profile) == rough_lines(profile.rough)
    assert rough_lines(profile.rough)[0].startswith(
        "Rough: FakeCore's copy of the demo devices (no adapter is loaded)"
    )


def test_the_zeiss_lines_encode_in_cp1252() -> None:
    # FM-20: a redirected `smc doctor` on Windows prints with cp1252, which has the micro sign.
    profile = Profile.load(ROUGH)
    assert profile.rough is not None

    for line in rough_lines(profile.rough, profile):
        line.encode("cp1252")
        assert all(ord(char) < 128 or char == "µ" for char in line), line
