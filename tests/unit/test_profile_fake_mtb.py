"""The ``[fake_mtb]`` table of a profile: the Zeiss's Python devices over ``FakeMTB`` (m1 §8, #867).

The section is pure data and its rules are the whole of its safety: a profile that
names a stand's MTB and also asks for the fake would show the fake as that stand, and
a ``.cfg``-less (demo) configuration has no Python device for the fake to serve. No
Micro-Manager is loaded here.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from smc.hardware.errors import ProfileError
from smc.hardware.profile import (
    FAKE_MTB_FOCUS_RANGE_UM,
    FakeMtbSection,
    Profile,
)
from smc.testing.fake_mtb import FakeMTB

HEAD = '[microscope]\nname = "t"\n'
CFG = '[micromanager]\nconfig = "stand.cfg"\n'


def _write(tmp_path: Path, body: str) -> Path:
    # The .cfg a profile names must exist for the profile to load (the loader checks).
    (tmp_path / "stand.cfg").write_text(
        "Property,Core,Initialize,0\n", encoding="utf-8"
    )
    path = tmp_path / "p.toml"
    path.write_text(HEAD + body, encoding="utf-8")
    return path


def _error(tmp_path: Path, body: str) -> str:
    with pytest.raises(ProfileError) as info:
        Profile.load(_write(tmp_path, body))
    return str(info.value)


def _problem(message: str, where: str) -> str:
    """The line of the error that is located at ``where`` (``fake_mtb``, ``sample``...)."""
    return next(
        line for line in message.splitlines() if line.startswith(f"  - {where}")
    )


def test_a_profile_without_a_fake_mtb_table_has_none(tmp_path: Path) -> None:
    assert Profile.load(_write(tmp_path, "")).fake_mtb is None
    assert Profile.demo().fake_mtb is None


def test_a_fake_mtb_table_loads_with_the_fakes_own_start(tmp_path: Path) -> None:
    profile = Profile.load(_write(tmp_path, CFG + "[fake_mtb]\n"))

    # FakeMTB's own start (m4 §9.1), which the section keeps as its default.
    assert profile.fake_mtb == FakeMtbSection(focus_um=1000.0)


def test_a_fake_mtb_table_loads_the_focus_it_names(tmp_path: Path) -> None:
    profile = Profile.load(_write(tmp_path, CFG + "[fake_mtb]\nfocus_um = 0\n"))

    assert profile.fake_mtb is not None
    assert profile.fake_mtb.focus_um == 0.0


def test_fake_mtb_with_the_demo_configuration_is_refused(tmp_path: Path) -> None:
    msg = _error(tmp_path, "[fake_mtb]\n")

    problem = _problem(msg, "fake_mtb")
    assert "serves the .cfg's Python devices" in problem
    assert "the demo configuration has none" in problem


def test_fake_mtb_with_a_stands_mtb_api_dll_is_refused(tmp_path: Path) -> None:
    msg = _error(tmp_path, CFG + '[zeiss]\nmtb_api_dll = "MTBApi.dll"\n[fake_mtb]\n')

    problem = _problem(msg, "fake_mtb")
    # It would show the fake as that stand: the message names the key that does.
    assert "mtb_api_dll" in problem


def test_fake_mtb_with_a_stands_runtime_config_is_refused(tmp_path: Path) -> None:
    body = CFG + '[zeiss]\nmtb_runtime_config = "rt.json"\n[fake_mtb]\n'

    problem = _problem(_error(tmp_path, body), "fake_mtb")

    assert "mtb_runtime_config" in problem


@pytest.mark.parametrize("focus", ["14000.5", "-14000.5", "nan", "inf", "1e9"])
def test_a_focus_outside_the_fakes_travel_is_refused(
    tmp_path: Path, focus: str
) -> None:
    msg = _error(tmp_path, CFG + f"[fake_mtb]\nfocus_um = {focus}\n")

    problem = _problem(msg, "fake_mtb.focus_um")
    # The key and the range the number must be in, in the units it is written in.
    assert "focus_um" in problem
    assert "[-14000, 14000]" in problem


def test_a_boolean_is_not_a_focus(tmp_path: Path) -> None:
    # pydantic's lax mode reads `true` as 1.0 um, a plausible start (FM-104).
    msg = _error(tmp_path, CFG + "[fake_mtb]\nfocus_um = true\n")

    assert "focus_um must be a number, not a boolean" in _problem(
        msg, "fake_mtb.focus_um"
    )


@pytest.mark.parametrize("focus", ["14000", "-14000", "0", "-0.5"])
def test_a_focus_on_the_edge_of_the_fakes_travel_is_accepted(
    tmp_path: Path, focus: str
) -> None:
    profile = Profile.load(_write(tmp_path, CFG + f"[fake_mtb]\nfocus_um = {focus}\n"))

    assert profile.fake_mtb is not None
    assert profile.fake_mtb.focus_um == float(focus)


def test_a_fake_mtb_key_that_does_not_exist_names_the_one_that_does(
    tmp_path: Path,
) -> None:
    msg = _error(tmp_path, CFG + "[fake_mtb]\nmove_s = 0.1\n")

    assert "unknown key in [fake_mtb]" in msg
    assert "focus_um" in msg


def test_sample_with_a_cfg_is_accepted_with_fake_mtb_and_refused_without(
    tmp_path: Path,
) -> None:
    with_the_fake = Profile.load(_write(tmp_path, CFG + "[fake_mtb]\n[sample]\n"))
    msg = _error(tmp_path, CFG + "[sample]\n")

    assert with_the_fake.sample is not None
    assert with_the_fake.fake_mtb is not None
    problem = _problem(msg, "sample")
    assert "stand.cfg" in problem
    # The refusal says how to have a sample over a .cfg's devices.
    assert "[fake_mtb]" in problem


def test_replay_with_a_cfg_is_still_refused_with_fake_mtb(tmp_path: Path) -> None:
    # A Zeiss replay is #865's: [replay] keeps the demo configuration.
    msg = _error(tmp_path, CFG + '[fake_mtb]\n[replay]\nruns = ["run.json"]\n')

    problem = _problem(msg, "replay")
    assert "stand.cfg" in problem
    assert "demo configuration" in problem


def test_a_sample_beside_a_fake_mtb_that_failed_is_still_refused(
    tmp_path: Path,
) -> None:
    # `fake_mtb` is absent from `info.data` when it failed: the sample then has no
    # fake to stand on, and both problems are reported rather than one swallowed.
    msg = _error(tmp_path, CFG + "[fake_mtb]\nfocus_um = 1e9\n[sample]\n")

    assert "2 problem(s)" in msg
    assert "  - fake_mtb.focus_um:" in msg
    assert "  - sample:" in msg


def test_the_fakes_focus_range_is_the_profiles() -> None:
    # The profile cannot import smc.testing, so it keeps its own copy of the
    # fake's travel: this is what stops the two from drifting apart.
    info = FakeMTB().axis("MTBFocus").info()

    assert (info.min_um, info.max_um) == FAKE_MTB_FOCUS_RANGE_UM


def test_a_fake_that_starts_where_the_profile_says_reads_it_on_its_focus_axis() -> None:
    fake = FakeMTB(focus_um=0.0)

    assert fake.axis("MTBFocus").position_um() == 0.0
    # DF2 acts on the same axis: it learns the plane the axis is at.
    assert fake.focus_stabilizer(fake.stabilizer.mtb_id).learn(1000) is not None
    assert fake.stabilizer.planes[fake.stabilizer.held or b""] == 0.0


def test_the_fakes_default_start_is_unchanged() -> None:
    assert FakeMTB().axis("MTBFocus").position_um() == 1000.0


@pytest.mark.parametrize("focus", [14_000.5, -14_000.5, float("nan"), float("inf")])
def test_a_fake_refuses_a_start_outside_its_travel(focus: float) -> None:
    with pytest.raises(ValueError, match="focus_um"):
        FakeMTB(focus_um=focus)
