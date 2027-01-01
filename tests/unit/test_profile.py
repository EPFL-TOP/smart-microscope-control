from __future__ import annotations

import errno
import os
import re
from pathlib import Path

import pytest

import smc.hardware.backends.mm as mm
import smc.hardware.profile as profile_module
from smc.hardware.errors import HardwareError, ProfileError
from smc.hardware.profile import (
    Profile,
    SampleSection,
    check_pairs,
    list_profiles,
    search_paths,
)
from smc.hardware.roles import Role
from smc.testing.demo_condenser import DEMO_CONDENSER_LABELS

REPO_ROOT = Path(__file__).resolve().parents[2]
DEMO_TOML = REPO_ROOT / "profiles" / "demo.toml"


def write_profile(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('[microscope]\nname = "t"\n' + body, encoding="utf-8")
    return path


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty working directory with no SMC_PROFILES, so the repo's profiles/ is not seen."""
    monkeypatch.delenv("SMC_PROFILES", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


# -- demo ---------------------------------------------------------------------


def test_demo_toml_equals_profile_demo() -> None:
    loaded = Profile.load(DEMO_TOML)
    assert loaded.model_dump() == Profile.demo().model_dump()
    assert loaded.source == DEMO_TOML.resolve()


def test_load_demo_by_name_finds_the_repo_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SMC_PROFILES", raising=False)
    monkeypatch.chdir(REPO_ROOT)
    loaded = Profile.load("demo")
    assert loaded.source == DEMO_TOML.resolve()
    assert loaded.model_dump() == Profile.demo().model_dump()


def test_demo_name_without_file_falls_back_to_code(isolated: Path) -> None:
    loaded = Profile.load("demo")
    assert loaded.source is None
    assert loaded.model_dump() == Profile.demo().model_dump()


def test_demo_uses_the_shipped_demo_configuration() -> None:
    assert Profile.demo().config_path() is None


def test_source_is_not_serialised() -> None:
    assert "source" not in Profile.load(DEMO_TOML).model_dump()


def test_role_keys_dump_as_their_string_values(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path / "p.toml",
        '[roles.assign]\nxy_stage = "XY"\n[roles.exclude]\nfocus = ["piezo"]\n',
    )
    profile = Profile.load(path)
    assert profile.roles.assign == {Role.xy_stage: "XY"}
    dumped = profile.model_dump(mode="json")
    assert dumped["roles"] == {
        "assign": {"xy_stage": "XY"},
        "exclude": {"focus": ["piezo"]},
    }


# -- validation ---------------------------------------------------------------


def test_profile_error_is_a_hardware_error() -> None:
    assert issubclass(ProfileError, HardwareError)


def test_unknown_role_key_lists_allowed_roles(tmp_path: Path) -> None:
    path = write_profile(tmp_path / "p.toml", '[roles.assign]\nxy_stag = "XY"\n')
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    msg = str(info.value)
    assert str(path) in msg
    assert "roles.assign.xy_stag" in msg
    for role in Role:
        assert role.value in msg


def test_unknown_section_key_is_an_error(tmp_path: Path) -> None:
    path = write_profile(tmp_path / "p.toml", "[safety]\nmax_jog = 10.0\n")
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    msg = str(info.value)
    assert str(path) in msg
    assert "safety.max_jog" in msg
    assert "max_jog_um" in msg  # the fix: the keys that do exist


def test_unknown_top_level_section_is_an_error(tmp_path: Path) -> None:
    path = write_profile(tmp_path / "p.toml", "[saftey]\nmax_jog_um = 10.0\n")
    with pytest.raises(ProfileError, match=r"saftey[\s\S]*safety"):
        Profile.load(path)


def test_source_cannot_be_set_from_the_file(tmp_path: Path) -> None:
    path = write_profile(tmp_path / "p.toml", "")
    path.write_text(
        'source = "elsewhere"\n' + path.read_text(encoding="utf-8"), encoding="utf-8"
    )
    with pytest.raises(ProfileError, match="source"):
        Profile.load(path)


def test_missing_microscope_section_says_what_to_add(tmp_path: Path) -> None:
    path = tmp_path / "p.toml"
    path.write_text("[safety]\nmax_jog_um = 10.0\n", encoding="utf-8")
    with pytest.raises(ProfileError, match=r"microscope[\s\S]*add"):
        Profile.load(path)


@pytest.mark.parametrize(
    ("body", "key"),
    [
        ("[safety]\nz_soft_limits_um = [10.0, -10.0]\n", "safety.z_soft_limits_um"),
        ("[safety]\nz_soft_limits_um = [5.0, 5.0]\n", "safety.z_soft_limits_um"),
        (
            "[safety]\nxy_soft_limits_um = [[-1.0, 1.0], [3.0, 2.0]]\n",
            "safety.xy_soft_limits_um",
        ),
    ],
)
def test_unordered_limits_are_rejected(tmp_path: Path, body: str, key: str) -> None:
    path = write_profile(tmp_path / "p.toml", body)
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    msg = str(info.value)
    assert str(path) in msg
    assert key in msg
    assert "low < high" in msg


def test_ordered_limits_are_accepted(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path / "p.toml",
        "[safety]\nz_soft_limits_um = [-5.0, 5.0]\n"
        "xy_soft_limits_um = [[-1.0, 1.0], [-2.0, 2.0]]\n",
    )
    safety = Profile.load(path).safety
    assert safety.z_soft_limits_um == (-5.0, 5.0)
    assert safety.xy_soft_limits_um == ((-1.0, 1.0), (-2.0, 2.0))


@pytest.mark.parametrize(
    ("body", "key"),
    [
        ("[safety]\nz_soft_limits_um = [nan, 1000.0]\n", "safety.z_soft_limits_um"),
        (
            "[safety]\nxy_soft_limits_um = [[-1.0, inf], [-2.0, 2.0]]\n",
            "safety.xy_soft_limits_um",
        ),
    ],
)
def test_non_finite_soft_limits_are_rejected(
    tmp_path: Path, body: str, key: str
) -> None:
    # inf passes "low < high" outright; nan is only rejected today because a
    # nan comparison is always False, which makes the message blame ordering
    # instead of the real problem. Either way this must name the real problem.
    path = write_profile(tmp_path / "p.toml", body)
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    msg = str(info.value)
    assert str(path) in msg
    assert key in msg
    # The exact phrase from _check_ordered's finite check, not a bare "finite":
    # tmp_path itself contains "non_finite" (this test's own name), so a lone
    # "finite" substring would pass even if the isfinite check were removed.
    assert "must be finite numbers" in msg


@pytest.mark.parametrize("value", ["nan", "inf", "0", "-5"])
def test_profile_rejects_non_finite_or_non_positive_jog_limit(
    tmp_path: Path, value: str
) -> None:
    path = write_profile(tmp_path / "p.toml", f"[safety]\nmax_jog_um = {value}\n")
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    msg = str(info.value)
    assert str(path) in msg
    assert "safety.max_jog_um" in msg


@pytest.mark.parametrize("value", ["0.0", "-1.0", "nan", "inf"])
def test_max_z_jog_um_must_be_positive_and_finite(tmp_path: Path, value: str) -> None:
    path = write_profile(tmp_path / "p.toml", f"[safety]\nmax_z_jog_um = {value}\n")
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    msg = str(info.value)
    assert str(path) in msg
    assert "safety.max_z_jog_um" in msg
    # The exact phrase and the value, not a bare "finite" (FM-45).
    assert f"max_z_jog_um must be a positive, finite number of µm, got {value}" in msg


def test_omitted_max_z_jog_um_loads_as_none(tmp_path: Path) -> None:
    # "Omitted" stays visible in the profile; Safety alone applies the default.
    path = write_profile(tmp_path / "p.toml", "[safety]\nmax_jog_um = 10.0\n")
    assert Profile.load(path).safety.max_z_jog_um is None


def test_max_z_jog_um_is_read_from_the_profile(tmp_path: Path) -> None:
    path = write_profile(tmp_path / "p.toml", "[safety]\nmax_z_jog_um = 25.0\n")
    assert Profile.load(path).safety.max_z_jog_um == 25.0


def test_demo_profile_sets_max_z_jog_um() -> None:
    assert Profile.demo().safety.max_z_jog_um == 100.0


def test_wrong_type_names_the_key(tmp_path: Path) -> None:
    path = write_profile(tmp_path / "p.toml", '[safety]\nmax_jog_um = "far"\n')
    with pytest.raises(ProfileError, match=r"safety\.max_jog_um"):
        Profile.load(path)


def test_invalid_toml_names_the_file(tmp_path: Path) -> None:
    path = tmp_path / "p.toml"
    path.write_text("[microscope\nname = 1\n", encoding="utf-8")
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    assert str(path) in str(info.value)
    assert "TOML" in str(info.value)


def test_missing_file_is_a_profile_error(tmp_path: Path) -> None:
    path = tmp_path / "nope.toml"
    with pytest.raises(ProfileError, match=r"nope\.toml"):
        Profile.load(path)


def test_quirks_are_free_form(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path / "p.toml", '[quirks]\npfs_settle_ms = 300\nnested = { a = "b" }\n'
    )
    assert Profile.load(path).quirks == {"pfs_settle_ms": 300, "nested": {"a": "b"}}


@pytest.mark.parametrize("value", ["nan", "inf", "0.0", "-1.0"])
def test_profile_rejects_non_positive_pixel_size(tmp_path: Path, value: str) -> None:
    path = write_profile(
        tmp_path / "p.toml",
        f'[camera]\npixel_size_um = {{ "Nikon 10X S Fluor" = {value} }}\n',
    )
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    msg = str(info.value)
    assert str(path) in msg
    assert "pixel_size_um" in msg
    assert "Nikon 10X S Fluor" in msg


@pytest.mark.parametrize("value", ["0", "-1"])
def test_device_timeout_must_be_positive(tmp_path: Path, value: str) -> None:
    path = write_profile(
        tmp_path / "p.toml", f"[micromanager]\ndevice_timeout_ms = {value}\n"
    )
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    msg = str(info.value)
    assert str(path) in msg
    assert "micromanager.device_timeout_ms" in msg


def test_device_timeout_must_fit_mmcore_on_windows(tmp_path: Path) -> None:
    # MMCore's setTimeoutMs takes a C long, which is 32-bit on Windows: a
    # larger value passes on Linux and macOS and overflows on the stand's PC.
    fits = write_profile(
        tmp_path / "fits.toml", "[micromanager]\ndevice_timeout_ms = 2147483647\n"
    )
    assert Profile.load(fits).micromanager.device_timeout_ms == 2_147_483_647
    path = write_profile(
        tmp_path / "p.toml", "[micromanager]\ndevice_timeout_ms = 2147483648\n"
    )
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    msg = str(info.value)
    assert "micromanager.device_timeout_ms: device_timeout_ms must be at most " in msg
    assert "2147483647 ms" in msg


# -- micromanager.config ------------------------------------------------------


def test_relative_config_resolves_against_the_profile_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand = tmp_path / "stand"
    (stand / "cfg").mkdir(parents=True)
    (stand / "cfg" / "scope.cfg").write_text("# cfg\n", encoding="utf-8")
    path = write_profile(stand / "p.toml", '[micromanager]\nconfig = "cfg/scope.cfg"\n')
    monkeypatch.chdir(tmp_path)  # a different directory than the profile's
    profile = Profile.load(path)
    assert profile.config_path() == (stand / "cfg" / "scope.cfg").resolve()


def test_absolute_config_is_kept(tmp_path: Path) -> None:
    cfg = tmp_path / "abs.cfg"
    cfg.write_text("# cfg\n", encoding="utf-8")
    path = write_profile(
        tmp_path / "sub" / "p.toml", f"[micromanager]\nconfig = '{cfg.as_posix()}'\n"
    )
    assert Profile.load(path).config_path() == cfg


def test_missing_config_names_the_path(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path / "p.toml", '[micromanager]\nconfig = "missing.cfg"\n'
    )
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    msg = str(info.value)
    assert str(path) in msg
    assert "micromanager.config" in msg
    assert str(tmp_path / "missing.cfg") in msg


@pytest.mark.parametrize(
    ("key", "line", "entry"),
    [
        ("config", 'config = "~nosuchuser/stand.cfg"', "~nosuchuser/stand.cfg"),
        (
            "adapter_search_paths",
            'adapter_search_paths = ["~nosuchuser/mm"]',
            "~nosuchuser/mm",
        ),
    ],
)
def test_a_home_directory_that_cannot_be_expanded_is_a_profile_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str, line: str, entry: str
) -> None:
    path = write_profile(tmp_path / "p.toml", f"[micromanager]\n{line}\n")

    def no_home(self: Path) -> Path:
        raise RuntimeError("Could not determine home directory.")

    # "~nosuchuser" does this on POSIX; Windows has no such failure to provoke.
    # A bare RuntimeError would end `smc profiles` at the first such file.
    monkeypatch.setattr(Path, "expanduser", no_home)
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    msg = str(info.value)
    assert f"{path}: micromanager.{key}: cannot expand '~' in {entry} " in msg
    assert "Could not determine home directory." in msg


# -- micromanager.adapter_search_paths (#77) ------------------------------------


def test_adapter_search_dirs_resolve_against_the_profile_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand = tmp_path / "stand"
    (stand / "adapters").mkdir(parents=True)
    absolute = tmp_path / "mm-2.0"
    absolute.mkdir()
    path = write_profile(
        stand / "p.toml",
        "[micromanager]\n"
        f"adapter_search_paths = ['{absolute.as_posix()}', 'adapters', "
        f"'{absolute.as_posix()}']\n",
    )
    monkeypatch.chdir(tmp_path)  # a different directory than the profile's
    dirs = Profile.load(path).adapter_search_dirs()
    # The file's order is kept and nothing is de-duplicated here: that is
    # open_core's job, once it knows what the core already has.
    assert dirs == [absolute, (stand / "adapters").resolve(), absolute]


def test_adapter_search_dirs_expand_the_home_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    (home / "mm").mkdir(parents=True)
    # expanduser reads HOME on POSIX and USERPROFILE on Windows.
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    path = write_profile(
        tmp_path / "p.toml", "[micromanager]\nadapter_search_paths = ['~/mm']\n"
    )
    assert Profile.load(path).adapter_search_dirs() == [home / "mm"]


def test_no_adapter_search_paths_means_no_dirs() -> None:
    assert Profile.demo().adapter_search_dirs() == []


def test_missing_adapter_search_path_is_refused_at_load(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path / "p.toml", '[micromanager]\nadapter_search_paths = ["nowhere"]\n'
    )
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    msg = str(info.value)
    assert f"{path}: micromanager.adapter_search_paths lists nowhere, " in msg
    assert "which is not a directory" in msg
    # A relative entry also says where it was looked for.
    assert str(tmp_path / "nowhere") in msg


def test_the_first_bad_adapter_search_path_is_the_one_reported(
    tmp_path: Path,
) -> None:
    (tmp_path / "fine").mkdir()
    path = write_profile(
        tmp_path / "p.toml",
        '[micromanager]\nadapter_search_paths = ["fine", "first-bad", "second-bad"]\n',
    )
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    msg = str(info.value)
    assert "micromanager.adapter_search_paths lists first-bad, " in msg
    assert "second-bad" not in msg


def test_adapter_search_path_that_is_a_file_is_refused(tmp_path: Path) -> None:
    (tmp_path / "mmgr_dal_DemoCamera.dll").write_text("not a dll\n", encoding="utf-8")
    path = write_profile(
        tmp_path / "p.toml",
        '[micromanager]\nadapter_search_paths = ["mmgr_dal_DemoCamera.dll"]\n',
    )
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    msg = str(info.value)
    assert "micromanager.adapter_search_paths lists mmgr_dal_DemoCamera.dll, " in msg
    assert "which is not a directory" in msg


@pytest.mark.parametrize("entry", ["", "   "])
def test_empty_adapter_search_path_entry_is_refused(tmp_path: Path, entry: str) -> None:
    # Path("") is ".", which would silently mean "the profile's own folder".
    path = write_profile(
        tmp_path / "p.toml", f'[micromanager]\nadapter_search_paths = ["{entry}"]\n'
    )
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    assert (
        'micromanager.adapter_search_paths: adapter_search_paths entries must not be empty; remove the "" entry'
        in str(info.value)
    )


def test_empty_adapter_search_path_entry_is_refused_in_code() -> None:
    from pydantic import ValidationError

    from smc.hardware.profile import MicroManagerSection

    with pytest.raises(ValidationError, match="entries must not be empty"):
        MicroManagerSection(adapter_search_paths=["C:/mm", ""])


# -- light source and channels (m2 §8.6) ------------------------------------------


def test_light_source_and_channels_default_to_unknown() -> None:
    profile = Profile.demo()
    assert profile.light_source.intensity_property == ""
    assert (profile.channels.group, profile.channels.exclude) == ("", [])


def test_light_source_and_channels_are_read_from_the_profile(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path / "p.toml",
        '[light_source]\nintensity_property = "Intensity"\n\n'
        '[channels]\ngroup = "Channel"\nexclude = ["CondenserTurret"]\n',
    )
    profile = Profile.load(path)
    assert profile.light_source.intensity_property == "Intensity"
    assert (profile.channels.group, profile.channels.exclude) == (
        "Channel",
        ["CondenserTurret"],
    )


@pytest.mark.parametrize("group", ["a,b", " Channel", "Channel ", "Kanäle"])
def test_a_channel_group_that_cannot_go_into_a_cfg_is_refused(
    tmp_path: Path, group: str
) -> None:
    path = write_profile(tmp_path / "p.toml", f'[channels]\ngroup = "{group}"\n')
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    assert (
        f"channels.group: group {group!r} cannot be written to a configuration "
        "file: use printable ASCII with no comma and no leading or trailing space"
    ) in str(info.value)


@pytest.mark.parametrize("entry", ["", "  "])
def test_an_empty_channels_exclude_entry_is_refused(tmp_path: Path, entry: str) -> None:
    path = write_profile(tmp_path / "p.toml", f'[channels]\nexclude = ["{entry}"]\n')
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    assert (
        'channels.exclude: exclude entries must name a device label; remove the "" '
        "entry"
    ) in str(info.value)


def test_an_unknown_key_in_channels_lists_the_allowed_keys(tmp_path: Path) -> None:
    path = write_profile(tmp_path / "p.toml", '[channels]\ngroups = "Channel"\n')
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    assert "allowed keys: group, exclude" in str(info.value)


# -- offsets between objectives (m2 §13) ----------------------------------------

_OFFSETS_TOML = (
    '[objectives]\nreference = "2-Plan Fluor 10x"\n\n'
    '[objectives.offsets."1-Plan Fluor 4x"]\n'
    "xy_offset_um = [12.5, -4.0]\n"
    "z_offset_um = -8.7\n"
    'measured = "2026-11-12, session 3 (#400)"\n\n'
    '[objectives.offsets."3-Plan Apo LmbdD0.25 40x"]\n'
    "xy_offset_um = [-30.0, 9.5]\n"
    'measured = "2026-11-12, session 3 (#400)"\n'
)


def _entry(body: str, label: str = "1-Plan Fluor 4x") -> str:
    """A profile body with the 10x as reference and one entry holding ``body``."""
    return (
        '[objectives]\nreference = "2-Plan Fluor 10x"\n\n'
        f'[objectives.offsets."{label}"]\n{body}'
    )


def test_a_profile_without_objectives_has_no_reference_and_no_offsets() -> None:
    section = Profile.demo().objectives
    assert (section.reference, section.offsets) == ("", {})


def test_objective_offsets_load_from_toml_with_quoted_labels(tmp_path: Path) -> None:
    profile = Profile.load(write_profile(tmp_path / "p.toml", _OFFSETS_TOML))
    assert profile.objectives.reference == "2-Plan Fluor 10x"
    # Labels with spaces, a dot and a leading digit survive as keys.
    assert set(profile.objectives.offsets) == {
        "1-Plan Fluor 4x",
        "3-Plan Apo LmbdD0.25 40x",
    }
    four = profile.objectives.offsets["1-Plan Fluor 4x"]
    assert (four.xy_offset_um, four.z_offset_um) == ((12.5, -4.0), -8.7)
    forty = profile.objectives.offsets["3-Plan Apo LmbdD0.25 40x"]
    assert (forty.xy_offset_um, forty.z_offset_um) == ((-30.0, 9.5), None)


def test_the_bounds_are_the_ones_the_design_chose() -> None:
    assert (profile_module.MAX_XY_OFFSET_UM, profile_module.MAX_Z_OFFSET_UM) == (
        1000.0,
        500.0,
    )


@pytest.mark.parametrize(
    "body",
    ["xy_offset_um = [1.0, 2.0]\n", "z_offset_um = 1.0\n"],
    ids=["xy", "z"],
)
def test_an_offset_without_measured_is_refused(tmp_path: Path, body: str) -> None:
    path = write_profile(tmp_path / "p.toml", _entry(body))
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    message = str(info.value)
    assert "objectives.offsets.1-Plan Fluor 4x" in message
    assert 'needs measured = "<date>, session N (#issue)"' in message
    assert "a guess" in message


@pytest.mark.parametrize("measured", ['""', '"   "'])
def test_a_blank_measured_is_refused(tmp_path: Path, measured: str) -> None:
    path = write_profile(
        tmp_path / "p.toml",
        _entry(f"xy_offset_um = [1.0, 2.0]\nmeasured = {measured}\n"),
    )
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    assert "needs measured" in str(info.value)


@pytest.mark.parametrize(
    ("body", "key"),
    [
        ("xy_offset_um = [1000.5, 0.0]\n", "xy_offset_um"),
        ("xy_offset_um = [0.0, 1000.5]\n", "xy_offset_um"),
        ("xy_offset_um = [-1000.5, 0.0]\n", "xy_offset_um"),
        ("z_offset_um = 500.5\n", "z_offset_um"),
        ("z_offset_um = -500.5\n", "z_offset_um"),
    ],
)
def test_an_offset_beyond_the_bound_is_refused(
    tmp_path: Path, body: str, key: str
) -> None:
    path = write_profile(
        tmp_path / "p.toml", _entry(body + 'measured = "2026-11-12, session 3"\n')
    )
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    assert f"objectives.offsets.1-Plan Fluor 4x.{key}" in str(info.value)
    assert "a unit or sign mistake" in str(info.value)


@pytest.mark.parametrize(
    "body",
    [
        "xy_offset_um = [1000.0, -1000.0]\n",
        "xy_offset_um = [-1000.0, 1000.0]\n",
        "z_offset_um = 500.0\n",
        "z_offset_um = -500.0\n",
    ],
)
def test_an_offset_at_the_bound_is_accepted(tmp_path: Path, body: str) -> None:
    path = write_profile(
        tmp_path / "p.toml", _entry(body + 'measured = "2026-11-12, session 3"\n')
    )
    assert Profile.load(path).objectives.offsets["1-Plan Fluor 4x"].measured != ""


@pytest.mark.parametrize(
    "body",
    [
        "xy_offset_um = [nan, 1.0]\n",
        "xy_offset_um = [1.0, inf]\n",
        "xy_offset_um = [1.0, -inf]\n",
        "xy_offset_um = [true, 1.0]\n",
        "xy_offset_um = [1.0, false]\n",
        "xy_offset_um = [1.0, 2.0, 3.0]\n",
        "xy_offset_um = [1.0]\n",
        "z_offset_um = nan\n",
        "z_offset_um = inf\n",
        "z_offset_um = true\n",
    ],
)
def test_a_non_finite_or_boolean_offset_is_refused(tmp_path: Path, body: str) -> None:
    path = write_profile(
        tmp_path / "p.toml", _entry(body + 'measured = "2026-11-12, session 3"\n')
    )
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    assert "objectives.offsets.1-Plan Fluor 4x" in str(info.value)


def test_a_boolean_offset_says_it_is_not_a_number(tmp_path: Path) -> None:
    # pydantic would read `true` as 1.0 µm, a plausible offset (FM-104).
    path = write_profile(
        tmp_path / "p.toml",
        _entry('z_offset_um = true\nmeasured = "2026-11-12, session 3"\n'),
    )
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    assert "must be a number, not a boolean" in str(info.value)


def test_three_xy_numbers_are_refused_with_the_two_that_are_meant(
    tmp_path: Path,
) -> None:
    path = write_profile(
        tmp_path / "p.toml",
        _entry('xy_offset_um = [1.0, 2.0, 3.0]\nmeasured = "2026-11-12, session 3"\n'),
    )
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    assert "exactly two numbers" in str(info.value)


def test_an_integer_offset_is_a_number(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path / "p.toml",
        _entry('xy_offset_um = [3, -2]\nmeasured = "2026-11-12, session 3"\n'),
    )
    four = Profile.load(path).objectives.offsets["1-Plan Fluor 4x"]
    assert four.xy_offset_um == (3.0, -2.0)


def test_offsets_without_a_reference_are_refused(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path / "p.toml",
        '[objectives.offsets."1-Plan Fluor 4x"]\nxy_offset_um = [1.0, 2.0]\n'
        'measured = "2026-11-12, session 3"\n',
    )
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    assert "objectives.offsets" in str(info.value)
    assert "needs [objectives] reference" in str(info.value)


def test_a_blank_reference_does_not_name_one(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path / "p.toml",
        '[objectives]\nreference = "  "\n\n'
        '[objectives.offsets."1-Plan Fluor 4x"]\nxy_offset_um = [1.0, 2.0]\n'
        'measured = "2026-11-12, session 3"\n',
    )
    with pytest.raises(ProfileError, match=r"needs \[objectives\] reference"):
        Profile.load(path)


def test_an_entry_for_the_reference_is_refused(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path / "p.toml",
        _entry(
            'xy_offset_um = [0.0, 0.0]\nmeasured = "2026-11-12, session 3"\n',
            label="2-Plan Fluor 10x",
        ),
    )
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    assert "objectives.offsets" in str(info.value)
    assert "'2-Plan Fluor 10x'" in str(info.value)
    assert "(0, 0) by definition" in str(info.value)


@pytest.mark.parametrize("label", ["", "   "], ids=["empty", "spaces"])
def test_an_entry_with_a_blank_label_is_refused(tmp_path: Path, label: str) -> None:
    path = write_profile(
        tmp_path / "p.toml",
        _entry('xy_offset_um = [1.0, 2.0]\nmeasured = "x"\n', label=label),
    )
    with pytest.raises(ProfileError, match="must name a turret label"):
        Profile.load(path)


def test_an_unknown_key_in_objectives_lists_the_allowed_keys(tmp_path: Path) -> None:
    path = write_profile(tmp_path / "p.toml", '[objectives]\nreferense = "x"\n')
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    assert "allowed keys: reference, offsets" in str(info.value)


def test_an_unknown_key_in_an_offset_entry_lists_the_allowed_keys(
    tmp_path: Path,
) -> None:
    path = write_profile(tmp_path / "p.toml", _entry("xy_offset = [1.0, 2.0]\n"))
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    assert "allowed keys: xy_offset_um, z_offset_um, measured" in str(info.value)


def test_offset_of_the_reference_is_zero_and_of_an_unknown_label_is_none(
    tmp_path: Path,
) -> None:
    section = Profile.load(write_profile(tmp_path / "p.toml", _OFFSETS_TOML)).objectives
    reference = section.offset("2-Plan Fluor 10x")
    assert (reference.xy_um, reference.z_um, reference.measured) == (
        (0.0, 0.0),
        0.0,
        "",
    )
    assert (reference.objective, reference.reference) == (
        "2-Plan Fluor 10x",
        "2-Plan Fluor 10x",
    )
    four = section.offset("1-Plan Fluor 4x")
    assert four.objective == "1-Plan Fluor 4x"
    assert four.reference == "2-Plan Fluor 10x"
    assert (four.xy_um, four.z_um) == ((12.5, -4.0), -8.7)
    assert four.measured == "2026-11-12, session 3 (#400)"
    # An entry with only XY: the Z stays unknown, never 0.
    forty = section.offset("3-Plan Apo LmbdD0.25 40x")
    assert (forty.xy_um, forty.z_um) == ((-30.0, 9.5), None)
    # A label the profile does not know, and the empty position's label.
    for label in ("Objective-2", ""):
        unknown = section.offset(label)
        assert (unknown.xy_um, unknown.z_um, unknown.measured) == (None, None, "")
        assert (unknown.objective, unknown.reference) == (label, "2-Plan Fluor 10x")


@pytest.mark.parametrize("label", ["2-Plan Fluor 10x", "", "Objective-2"])
def test_with_no_reference_every_offset_is_unknown(label: str) -> None:
    for reference in ("", "   "):
        section = profile_module.ObjectivesSection(reference=reference)
        offset = section.offset(label)
        assert (offset.xy_um, offset.z_um, offset.measured) == (None, None, "")
        assert (offset.objective, offset.reference) == (label, None)


# -- search paths -------------------------------------------------------------


def test_search_paths_default_to_profiles_then_cwd(isolated: Path) -> None:
    assert search_paths() == [isolated / "profiles", isolated]


def test_search_paths_honour_smc_profiles_env(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = isolated / "a", isolated / "b"
    monkeypatch.setenv("SMC_PROFILES", os.pathsep.join([str(first), "", str(second)]))
    assert search_paths() == [first, second, isolated / "profiles", isolated]


def test_bare_name_resolves_over_search_paths(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_dir = isolated / "site"
    write_profile(isolated / "profiles" / "stand.toml", "")
    env_profile = write_profile(env_dir / "stand.toml", "")
    local_only = write_profile(isolated / "profiles" / "local.toml", "")

    assert (
        Profile.load("stand").source == (isolated / "profiles" / "stand.toml").resolve()
    )
    monkeypatch.setenv("SMC_PROFILES", str(env_dir))
    assert Profile.load("stand").source == env_profile.resolve()  # env wins
    assert Profile.load("local").source == local_only.resolve()


def test_demo_toml_on_the_search_path_wins_over_code(isolated: Path) -> None:
    path = write_profile(isolated / "profiles" / "demo.toml", "")
    loaded = Profile.load("demo")
    assert loaded.source == path.resolve()
    assert loaded.microscope.name == "t"


def test_unknown_bare_name_lists_where_it_looked(isolated: Path) -> None:
    write_profile(isolated / "profiles" / "other.toml", "")
    with pytest.raises(ProfileError) as info:
        Profile.load("ghost")
    msg = str(info.value)
    assert "ghost" in msg
    assert str(isolated / "profiles") in msg
    assert "other" in msg
    assert "SMC_PROFILES" in msg


def test_list_profiles_finds_demo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SMC_PROFILES", raising=False)
    monkeypatch.chdir(REPO_ROOT)
    assert ("demo", (REPO_ROOT / "profiles" / "demo.toml").resolve()) in list_profiles()


def test_list_profiles_skips_toml_that_is_not_a_profile(isolated: Path) -> None:
    (isolated / "pyproject.toml").write_text(
        '[project]\nname = "x"\n', encoding="utf-8"
    )
    broken = isolated / "broken.toml"
    broken.write_text("[microscope\n", encoding="utf-8")
    assert list_profiles() == [("broken", broken.resolve())]


def test_list_profiles_first_search_path_wins(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_dir = isolated / "site"
    write_profile(isolated / "profiles" / "stand.toml", "")
    write_profile(isolated / "profiles" / "zeiss.toml", "")
    env_profile = write_profile(env_dir / "stand.toml", "")
    monkeypatch.setenv("SMC_PROFILES", str(env_dir))
    assert list_profiles() == [
        ("stand", env_profile.resolve()),
        ("zeiss", (isolated / "profiles" / "zeiss.toml").resolve()),
    ]


# -- text encoding (#93, FM-80) -----------------------------------------------

_BOM = b"\xef\xbb\xbf"


def test_a_profile_saved_as_cp1252_is_a_profile_error_naming_file_and_line(
    tmp_path: Path,
) -> None:
    # The bad byte is on line 4, so the line number is counted, not a default.
    path = tmp_path / "latin.toml"
    path.write_bytes('[microscope]\nname = "t"\n\n# café\n'.encode("cp1252"))
    with pytest.raises(ProfileError) as caught:
        Profile.load(path)
    message = str(caught.value)
    assert message.startswith(f"{path}: line 4 is not UTF-8 text (")
    assert "Save the file as UTF-8" in message
    assert isinstance(caught.value.__cause__, UnicodeDecodeError)


def test_a_profile_saved_as_utf16_is_a_profile_error(tmp_path: Path) -> None:
    path = tmp_path / "wide.toml"
    path.write_bytes('[microscope]\nname = "t"\n'.encode("utf-16"))
    with pytest.raises(ProfileError, match="line 1 is not UTF-8 text"):
        Profile.load(path)


def test_a_utf8_profile_with_a_byte_order_mark_loads(tmp_path: Path) -> None:
    path = tmp_path / "marked.toml"
    path.write_bytes(_BOM + '[microscope]\nname = "café"\n'.encode())
    assert Profile.load(path).microscope.name == "café"


def test_list_profiles_reads_a_file_with_a_byte_order_mark(isolated: Path) -> None:
    profile = isolated / "stand.toml"
    profile.write_bytes(_BOM + b'[microscope]\nname = "t"\n')
    (isolated / "pyproject.toml").write_bytes(_BOM + b'[project]\nname = "x"\n')
    assert list_profiles() == [("stand", profile.resolve())]


def test_a_marked_profile_that_then_is_not_utf8_names_the_right_byte_and_line(
    tmp_path: Path,
) -> None:
    # utf-8-sig reports the offset after the three bytes of the mark, so the
    # offending byte and its line come from the stripped data, not from the file.
    path = tmp_path / "marked-latin.toml"
    path.write_bytes(_BOM + '[microscope]\nname = "t"\n# café\n'.encode("cp1252"))
    with pytest.raises(ProfileError) as caught:
        Profile.load(path)
    message = str(caught.value)
    assert message.startswith(f"{path}: line 3 is not UTF-8 text (")
    assert "byte 0xe9" in message


# -- a file the profile names that cannot be looked at (#93, FM-77) ---------------


def _refuse_to_look_at(
    monkeypatch: pytest.MonkeyPatch, method: str, name: str, error: Exception
) -> None:
    """Make ``Path.<method>`` raise ``error`` for the path called ``name``.

    A patched method runs on every runner: Windows has no ``chmod 000``, and an
    unreachable network share cannot be built in a test.
    """
    real = getattr(Path, method)

    def refuse(self: Path, *args: object, **kwargs: object) -> object:
        if self.name == name:
            raise error
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, method, refuse)


def test_a_config_that_cannot_be_looked_at_is_a_profile_error_naming_the_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_profile(tmp_path / "p.toml", '[micromanager]\nconfig = "mm.cfg"\n')
    (tmp_path / "mm.cfg").write_text("", encoding="utf-8")
    denied = PermissionError(errno.EACCES, "Permission denied")
    _refuse_to_look_at(monkeypatch, "is_file", "mm.cfg", denied)
    with pytest.raises(ProfileError) as caught:
        Profile.load(path)
    message = str(caught.value)
    assert message.startswith(f"{path}: micromanager.config: cannot look at ")
    assert "Permission denied" in message
    assert caught.value.__cause__ is denied


def test_an_adapter_directory_that_cannot_be_looked_at_is_a_profile_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_profile(
        tmp_path / "p.toml", '[micromanager]\nadapter_search_paths = ["dlls"]\n'
    )
    (tmp_path / "dlls").mkdir()
    denied = PermissionError(errno.EACCES, "Permission denied")
    _refuse_to_look_at(monkeypatch, "is_dir", "dlls", denied)
    with pytest.raises(ProfileError) as caught:
        Profile.load(path)
    assert str(caught.value).startswith(
        f"{path}: micromanager.adapter_search_paths: cannot look at "
    )
    assert caught.value.__cause__ is denied


def test_a_relative_path_the_os_cannot_resolve_is_a_profile_error_naming_the_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An embedded NUL: resolve() raises ValueError, on POSIX; Windows differs.
    path = write_profile(
        tmp_path / "p.toml", '[micromanager]\nconfig = "a\\u0000b.cfg"\n'
    )
    real_resolve = Path.resolve

    def resolve(self: Path, *args: object, **kwargs: object) -> Path:
        if "\x00" in str(self):
            raise ValueError("embedded null character in path")
        return real_resolve(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "resolve", resolve)
    with pytest.raises(ProfileError) as caught:
        Profile.load(path)
    # The profile's resolved path: that is its ``source``, as in the ``~`` error.
    assert str(caught.value).startswith(
        f"{path.resolve()}: micromanager.config: cannot resolve "
    )
    assert isinstance(caught.value.__cause__, ValueError)


def test_a_directory_named_like_a_profile_is_listed_and_is_a_profile_error(
    isolated: Path,
) -> None:
    # Reading a directory is an OSError (IsADirectoryError, or PermissionError on
    # Windows): ``list_profiles`` keeps it listed, as it keeps any file that
    # does not load, and loading it says what is wrong.
    directory = isolated / "dir.toml"
    directory.mkdir()
    good = write_profile(isolated / "ok.toml", "")
    assert list_profiles() == [
        ("dir", directory.resolve()),
        ("ok", good.resolve()),
    ]
    with pytest.raises(ProfileError, match="cannot read profile"):
        Profile.load(directory)


# -- autofocus (m2 §3.9) ------------------------------------------------------


def _load_error(tmp_path: Path, body: str) -> str:
    path = write_profile(tmp_path / "p.toml", body)
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    msg = str(info.value)
    assert str(path) in msg
    return msg


def test_autofocus_section_defaults_to_unknown_everywhere(tmp_path: Path) -> None:
    profile = Profile.load(write_profile(tmp_path / "p.toml", ""))
    af = profile.autofocus
    assert (af.offset_unit, af.lock_timeout_s) == ("", None)
    assert (af.offset_per_um, af.in_range_property, af.in_range_values) == ({}, "", [])
    assert profile.safety.max_autofocus_offset_jog is None
    assert profile.safety.autofocus_offset_soft_limits is None
    # The demo measures nothing either: Profile.demo() sets none of them.
    assert Profile.demo().autofocus == af


@pytest.mark.parametrize("value", ["0", "-1.0", "nan", "inf", "600.5"])
def test_lock_timeout_must_be_positive_finite_and_at_most_600_s(
    tmp_path: Path, value: str
) -> None:
    msg = _load_error(tmp_path, f"[autofocus]\nlock_timeout_s = {value}\n")
    assert "autofocus.lock_timeout_s" in msg
    shown = str(float(value))
    assert (
        f"lock_timeout_s must be a finite number of seconds in (0, 600], got {shown}"
        in msg
    )


def test_lock_timeout_of_600_s_is_accepted(tmp_path: Path) -> None:
    path = write_profile(tmp_path / "p.toml", "[autofocus]\nlock_timeout_s = 600\n")
    assert Profile.load(path).autofocus.lock_timeout_s == 600.0


@pytest.mark.parametrize("value", ["0.0", "nan", "-inf"])
def test_offset_per_um_refuses_zero_and_non_finite_naming_the_objective(
    tmp_path: Path, value: str
) -> None:
    msg = _load_error(
        tmp_path,
        "[autofocus]\noffset_per_um = "
        f'{{ "Nikon 10X S Fluor" = -2.5, "Nikon 40X Plan Fluor ELWD" = {value} }}\n',
    )
    assert "autofocus.offset_per_um" in msg
    assert (
        "offset_per_um for objective 'Nikon 40X Plan Fluor ELWD' must be a finite, "
        "non-zero number (the offset change per µm of focus, measured with the "
        f"autofocus locked), got {value}"
    ) in msg
    assert "'Nikon 10X S Fluor'" not in msg


def test_offset_per_um_keeps_the_sign(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path / "p.toml",
        '[autofocus]\noffset_per_um = { "4x" = -3.0, "40x" = 12 }\n',
    )
    assert Profile.load(path).autofocus.offset_per_um == {"4x": -3.0, "40x": 12.0}


@pytest.mark.parametrize(
    ("body", "phrase"),
    [
        (
            '[autofocus]\nin_range_property = "PFS in Range"\n',
            "in_range_property and in_range_values go together: set both",
        ),
        (
            '[autofocus]\nin_range_values = ["Within Range"]\n',
            "in_range_property and in_range_values go together: set both",
        ),
        (
            '[autofocus]\nin_range_property = "   "\n'
            'in_range_values = ["Within Range"]\n',
            "in_range_property must name a property of the autofocus device, or "
            "be empty; got '   '",
        ),
        (
            '[autofocus]\nin_range_property = "PFS in Range"\n'
            'in_range_values = ["Within Range", ""]\n',
            'in_range_values must not contain an empty value; remove the "" entry',
        ),
    ],
)
def test_in_range_property_and_values_come_together(
    tmp_path: Path, body: str, phrase: str
) -> None:
    msg = _load_error(tmp_path, body)
    assert f"  - autofocus: {phrase}" in msg


def test_in_range_property_and_values_load_together(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path / "p.toml",
        '[autofocus]\nin_range_property = "PFS in Range"\n'
        'in_range_values = ["Within Range"]\noffset_unit = "PFS offset steps"\n',
    )
    af = Profile.load(path).autofocus
    assert (af.in_range_property, af.in_range_values) == (
        "PFS in Range",
        ["Within Range"],
    )
    assert af.offset_unit == "PFS offset steps"


@pytest.mark.parametrize("value", ["0.0", "-1.0", "nan", "inf"])
def test_max_autofocus_offset_jog_must_be_positive_and_finite(
    tmp_path: Path, value: str
) -> None:
    msg = _load_error(tmp_path, f"[safety]\nmax_autofocus_offset_jog = {value}\n")
    assert "safety.max_autofocus_offset_jog" in msg
    assert (
        "max_autofocus_offset_jog must be a positive, finite number in [autofocus] "
        f"offset_unit, got {value}"
    ) in msg


@pytest.mark.parametrize(
    ("limits", "phrase"),
    [
        ("[15000.0, 0.0]", "must be [low, high] with low < high"),
        ("[5.0, 5.0]", "must be [low, high] with low < high"),
        ("[0.0, inf]", "must be finite numbers"),
        ("[nan, 1.0]", "must be finite numbers"),
    ],
)
def test_autofocus_offset_soft_limits_must_be_ordered(
    tmp_path: Path, limits: str, phrase: str
) -> None:
    msg = _load_error(tmp_path, f"[safety]\nautofocus_offset_soft_limits = {limits}\n")
    assert "safety.autofocus_offset_soft_limits" in msg
    assert f"autofocus offset limits {phrase}" in msg


def test_autofocus_offset_soft_limits_load(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path / "p.toml", "[safety]\nautofocus_offset_soft_limits = [0.0, 15000.0]\n"
    )
    assert Profile.load(path).safety.autofocus_offset_soft_limits == (0.0, 15000.0)


# -- stop_refused_by (m2 §11.3) --------------------------------------------------


def test_stop_refused_by_accepts_the_roles_with_a_stop(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path / "p.toml",
        '[safety]\nstop_refused_by = ["focus", "xy_stage", "autofocus_offset"]\n',
    )
    assert Profile.load(path).safety.stop_refused_by == (
        Role.focus,
        Role.xy_stage,
        Role.autofocus_offset,
    )
    # Omitted, nothing is declared: the demo's stages take their stop.
    assert Profile.demo().safety.stop_refused_by == ()


def test_stop_refused_by_refuses_a_role_without_a_stop(tmp_path: Path) -> None:
    # "camera" is a role, so the enum alone would let it through.
    msg = _load_error(tmp_path, '[safety]\nstop_refused_by = ["camera"]\n')
    assert (
        "safety.stop_refused_by: 'camera' is not a role with a stop; stop_refused_by "
        "lists roles among xy_stage, focus, autofocus_offset"
    ) in msg


def test_stop_refused_by_refuses_a_misspelt_role_listing_the_three(
    tmp_path: Path,
) -> None:
    msg = _load_error(tmp_path, '[safety]\nstop_refused_by = ["xy"]\n')
    assert "safety.stop_refused_by: 'xy' is not a role with a stop" in msg
    assert "among xy_stage, focus, autofocus_offset" in msg


@pytest.mark.parametrize(
    ("value", "shown"),
    [('[["xy_stage"]]', "['xy_stage']"), ("[{a = 1}]", "{'a': 1}")],
)
def test_stop_refused_by_refuses_a_nested_array_naming_the_key(
    tmp_path: Path, value: str, shown: str
) -> None:
    # An unhashable entry once raised a bare TypeError out of Profile.load.
    msg = _load_error(tmp_path, f"[safety]\nstop_refused_by = {value}\n")
    assert f"safety.stop_refused_by: {shown} is not a role with a stop" in msg


def test_stop_refused_by_refuses_a_role_named_twice(tmp_path: Path) -> None:
    msg = _load_error(
        tmp_path, '[safety]\nstop_refused_by = ["xy_stage", "focus", "xy_stage"]\n'
    )
    assert (
        "safety.stop_refused_by: stop_refused_by names 'xy_stage' twice; name it once"
    ) in msg


@pytest.mark.parametrize(
    ("body", "key", "name"),
    [
        (
            "[autofocus]\nlock_timeout_s = true\n",
            "autofocus.lock_timeout_s",
            "lock_timeout_s",
        ),
        (
            '[autofocus]\noffset_per_um = { "4x" = true }\n',
            "autofocus.offset_per_um",
            "offset_per_um for objective '4x'",
        ),
        (
            "[safety]\nmax_autofocus_offset_jog = true\n",
            "safety.max_autofocus_offset_jog",
            "max_autofocus_offset_jog",
        ),
        (
            "[safety]\nautofocus_offset_soft_limits = [0.0, true]\n",
            "safety.autofocus_offset_soft_limits",
            "each bound of autofocus_offset_soft_limits",
        ),
    ],
)
def test_new_numeric_keys_refuse_a_toml_boolean_and_accept_an_integer(
    tmp_path: Path, body: str, key: str, name: str
) -> None:
    # pydantic's lax mode would read `true` as 1.0 (#106).
    msg = _load_error(tmp_path, body)
    assert key in msg
    assert f"{name} must be a number, not a boolean (got true)" in msg
    integers = write_profile(
        tmp_path / "ints.toml",
        "[safety]\nmax_autofocus_offset_jog = 50\n"
        "autofocus_offset_soft_limits = [0, 15000]\n"
        '[autofocus]\nlock_timeout_s = 5\noffset_per_um = { "4x" = -3 }\n',
    )
    profile = Profile.load(integers)
    assert profile.safety.max_autofocus_offset_jog == 50.0
    assert profile.safety.autofocus_offset_soft_limits == (0.0, 15000.0)
    assert profile.autofocus.lock_timeout_s == 5.0
    assert profile.autofocus.offset_per_um == {"4x": -3.0}


# -- engaging an autofocus that drives Z (m2 §12.3) --------------------------------


def test_engage_keys_default_to_today_s_behaviour(tmp_path: Path) -> None:
    profile = Profile.load(write_profile(tmp_path / "p.toml", ""))
    af = profile.autofocus
    assert (af.engage_drives_z_to_offset, af.settle_s, af.settle_tolerance_um) == (
        False,
        0.0,
        0.5,
    )
    assert profile.safety.max_engage_excursion_um is None


@pytest.mark.parametrize("value", ["0.0", "-1.0", "inf", "nan"])
def test_max_engage_excursion_um_must_be_positive_and_finite(
    tmp_path: Path, value: str
) -> None:
    msg = _load_error(tmp_path, f"[safety]\nmax_engage_excursion_um = {value}\n")
    assert "safety.max_engage_excursion_um" in msg
    assert (
        f"max_engage_excursion_um must be a positive, finite number of µm, got {value}"
    ) in msg


@pytest.mark.parametrize(
    ("key", "value", "phrase"),
    [
        ("settle_s", "-0.1", "settle_s must be a finite number of seconds in [0, 60]"),
        ("settle_s", "61.0", "settle_s must be a finite number of seconds in [0, 60]"),
        ("settle_s", "nan", "settle_s must be a finite number of seconds in [0, 60]"),
        (
            "settle_tolerance_um",
            "0.0",
            "settle_tolerance_um must be a positive, finite number of µm",
        ),
        (
            "settle_tolerance_um",
            "inf",
            "settle_tolerance_um must be a positive, finite number of µm",
        ),
    ],
)
def test_settle_keys_are_bounded(
    tmp_path: Path, key: str, value: str, phrase: str
) -> None:
    # 61 s is refused by its own bound, not by the lock timeout: set one above it.
    msg = _load_error(tmp_path, f"[autofocus]\nlock_timeout_s = 600\n{key} = {value}\n")
    assert f"autofocus.{key}" in msg
    assert f"{phrase}, got {value}" in msg


@pytest.mark.parametrize(
    ("body", "limit"),
    [
        ("lock_timeout_s = 1.0\nsettle_s = 2.0\n", "1 s"),
        ("settle_s = 5.0\n", "5 s, unset: assumed"),
    ],
)
def test_settle_s_must_be_below_the_lock_timeout(
    tmp_path: Path, body: str, limit: str
) -> None:
    msg = _load_error(tmp_path, f"[autofocus]\n{body}")
    assert (
        f"settle_s must be below lock_timeout_s ({limit}), which bounds the lock "
        "and the settling together"
    ) in msg
    accepted = write_profile(tmp_path / "ok.toml", "[autofocus]\nsettle_s = 4.9\n")
    assert Profile.load(accepted).autofocus.settle_s == 4.9


@pytest.mark.parametrize(
    ("section", "key"),
    [
        ("safety", "max_engage_excursion_um"),
        ("autofocus", "settle_s"),
        ("autofocus", "settle_tolerance_um"),
    ],
)
def test_new_numeric_engage_keys_refuse_a_toml_boolean(
    tmp_path: Path, section: str, key: str
) -> None:
    # pydantic's lax mode would read `true` as 1.0 (#106).
    msg = _load_error(tmp_path, f"[{section}]\n{key} = true\n")
    assert f"{section}.{key}" in msg
    assert f"{key} must be a number, not a boolean (got true)" in msg
    integers = write_profile(tmp_path / "ints.toml", f"[{section}]\n{key} = 1\n")
    loaded = Profile.load(integers)
    assert getattr(getattr(loaded, section), key) == 1.0


# -- a first lock's rise (m2 §12.11 D8) ---------------------------------------------


def test_first_lock_max_rise_um_defaults_to_none(tmp_path: Path) -> None:
    # Unset, a first lock's bound toward the sample is E, as before #402.
    profile = Profile.load(write_profile(tmp_path / "p.toml", ""))
    assert profile.safety.first_lock_max_rise_um is None
    assert Profile.demo().safety.first_lock_max_rise_um is None


@pytest.mark.parametrize("value", ["0.0", "-1.0", "inf", "nan"])
def test_first_lock_max_rise_um_must_be_positive_and_finite(
    tmp_path: Path, value: str
) -> None:
    msg = _load_error(tmp_path, f"[safety]\nfirst_lock_max_rise_um = {value}\n")
    assert "safety.first_lock_max_rise_um" in msg
    assert (
        f"first_lock_max_rise_um must be a positive, finite number of µm, got {value}"
    ) in msg


def test_first_lock_max_rise_um_refuses_a_boolean(tmp_path: Path) -> None:
    # pydantic's lax mode would read `true` as a 1 µm bound (#106).
    msg = _load_error(tmp_path, "[safety]\nfirst_lock_max_rise_um = true\n")
    assert "safety.first_lock_max_rise_um" in msg
    assert "first_lock_max_rise_um must be a number, not a boolean (got true)" in msg
    integers = write_profile(
        tmp_path / "ints.toml", "[safety]\nfirst_lock_max_rise_um = 5\n"
    )
    assert Profile.load(integers).safety.first_lock_max_rise_um == 5.0


def test_first_lock_max_rise_um_above_max_engage_excursion_um_is_refused(
    tmp_path: Path,
) -> None:
    # A first lock bounded more loosely than an engage at a seen offset is a
    # mistake; equal is accepted (the `<` and `<=` mutants die here).
    msg = _load_error(
        tmp_path,
        "[safety]\nmax_engage_excursion_um = 50.0\nfirst_lock_max_rise_um = 50.5\n",
    )
    assert (
        "first_lock_max_rise_um (50.5 µm) must not be above max_engage_excursion_um "
        "(50 µm): a first lock bounded more loosely than an engage at a seen offset "
        "(m2 §12.11 D8)"
    ) in msg
    equal = write_profile(
        tmp_path / "equal.toml",
        "[safety]\nmax_engage_excursion_um = 50.0\nfirst_lock_max_rise_um = 50.0\n",
    )
    assert Profile.load(equal).safety.first_lock_max_rise_um == 50.0
    # Without E, R alone loads: a first lock needs E anyway (m2 §12.10.4).
    alone = write_profile(
        tmp_path / "alone.toml", "[safety]\nfirst_lock_max_rise_um = 80.0\n"
    )
    assert Profile.load(alone).safety.first_lock_max_rise_um == 80.0


# -- a long move cut into segments (m2 §11.12.3) -------------------------------------

_DECLARED_BOTH = 'stop_refused_by = ["xy_stage", "focus"]\n'


def test_max_segment_um_defaults_to_none(tmp_path: Path) -> None:
    # Unset, a move is sent whole, as before #221.
    profile = Profile.load(write_profile(tmp_path / "p.toml", ""))
    assert profile.safety.max_segment_um is None
    assert profile.safety.max_z_segment_um is None
    assert Profile.demo().safety.max_segment_um is None
    assert Profile.demo().safety.max_z_segment_um is None


def test_max_segment_um_loads_on_a_declared_stand(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path / "p.toml",
        f"[safety]\n{_DECLARED_BOTH}max_segment_um = 5000\nmax_z_segment_um = 100.0\n",
    )
    safety = Profile.load(path).safety
    assert (safety.max_segment_um, safety.max_z_segment_um) == (5000.0, 100.0)


@pytest.mark.parametrize("key", ["max_segment_um", "max_z_segment_um"])
@pytest.mark.parametrize("value", ["0.0", "-1.0", "inf", "nan"])
def test_max_segment_um_must_be_positive_and_finite(
    tmp_path: Path, key: str, value: str
) -> None:
    msg = _load_error(tmp_path, f"[safety]\n{_DECLARED_BOTH}{key} = {value}\n")
    assert f"safety.{key}" in msg
    assert f"{key} must be a positive, finite number of µm, got {value}" in msg


@pytest.mark.parametrize("key", ["max_segment_um", "max_z_segment_um"])
def test_max_segment_um_refuses_a_boolean(tmp_path: Path, key: str) -> None:
    # pydantic's lax mode would read `true` as a 1 µm segment (#106).
    msg = _load_error(tmp_path, f"[safety]\n{_DECLARED_BOTH}{key} = true\n")
    assert f"safety.{key}" in msg
    assert f"{key} must be a number, not a boolean (got true)" in msg


def test_max_segment_um_needs_xy_stage_in_stop_refused_by(tmp_path: Path) -> None:
    msg = _load_error(
        tmp_path, '[safety]\nstop_refused_by = ["focus"]\nmax_segment_um = 5000.0\n'
    )
    assert (
        "max_segment_um cuts a move on a stand that refuses its stop, but "
        "stop_refused_by does not name xy_stage, so a stop already ends its moves: "
        "remove max_segment_um, or declare the refusal the stand showed"
    ) in msg
    assert "safety" in msg


def test_max_z_segment_um_needs_focus_in_stop_refused_by(tmp_path: Path) -> None:
    msg = _load_error(tmp_path, "[safety]\nmax_z_segment_um = 100.0\n")
    assert (
        "max_z_segment_um cuts a move on a stand that refuses its stop, but "
        "stop_refused_by does not name focus, so a stop already ends its moves: "
        "remove max_z_segment_um, or declare the refusal the stand showed"
    ) in msg


def test_the_ti2_profile_cuts_its_moves_at_its_jog_limits() -> None:
    # Chosen (m2 §11.12 D1): a stop lets a move run at most as far as a jog may.
    loaded = Profile.load(PROFILES_DIR / "nikon-ti2.toml")
    assert loaded.safety.max_segment_um == loaded.safety.max_jog_um == 5000.0
    assert loaded.safety.max_z_segment_um == loaded.safety.max_z_jog_um == 100.0


@pytest.mark.parametrize("key", ["max_segment_um", "max_z_segment_um"])
@pytest.mark.parametrize("value", ["1.99", "1.0", "0.005"])
def test_max_segment_um_below_the_landing_floor_is_refused(
    tmp_path: Path, key: str, value: str
) -> None:
    # A segment no longer than the 1 µm landing tolerance would read as landed
    # without having moved, so the check that bounds a stop could not fire (m2
    # §11.12.8 D7).
    msg = _load_error(tmp_path, f"[safety]\n{_DECLARED_BOTH}{key} = {value}\n")
    assert f"safety.{key}" in msg
    assert f"{key} must be at least 2 µm, got {value}: a segment no longer than" in msg
    assert f"could not fire; raise {key}, or remove it" in msg


@pytest.mark.parametrize("key", ["max_segment_um", "max_z_segment_um"])
def test_max_segment_um_of_two_loads_on_a_declared_stand(
    tmp_path: Path, key: str
) -> None:
    path = write_profile(tmp_path / "p.toml", f"[safety]\n{_DECLARED_BOTH}{key} = 2\n")
    assert getattr(Profile.load(path).safety, key) == 2.0


def test_max_segment_um_below_the_floor_is_refused_without_a_declared_refusal_too(
    tmp_path: Path,
) -> None:
    # The floor is a field check, so the declared role (a model check, which pydantic
    # runs only once the fields passed) never hides it. The order itself is the
    # framework's here; ``Safety`` has its own test of it.
    msg = _load_error(tmp_path, "[safety]\nmax_segment_um = 1.0\n")
    assert "max_segment_um must be at least 2 µm, got 1.0" in msg


# -- a first lock from below (m2 §12.10.3) ------------------------------------------


@pytest.mark.parametrize("value", ["decreasing", "increasing"])
def test_z_away_from_sample_accepts_its_two_values(tmp_path: Path, value: str) -> None:
    path = write_profile(
        tmp_path / "p.toml", f'[safety]\nz_away_from_sample = "{value}"\n'
    )
    assert Profile.load(path).safety.z_away_from_sample == value
    # Omitted, it is unknown: no first lock runs.
    assert Profile.demo().safety.z_away_from_sample is None


@pytest.mark.parametrize("value", ['"down"', '"Decreasing"', "true"])
def test_z_away_from_sample_refuses_another_value_or_a_boolean(
    tmp_path: Path, value: str
) -> None:
    # A boolean would say nothing of which way; a case variant is refused
    # rather than guessed, since the key names a direction (#98).
    msg = _load_error(tmp_path, f"[safety]\nz_away_from_sample = {value}\n")
    assert "safety.z_away_from_sample" in msg
    assert "'decreasing'" in msg
    assert "'increasing'" in msg


def test_the_default_lock_timeout_mirror_matches_the_backend() -> None:
    # A pure module imports no backend, so it keeps its own copy (m2 §12.3).
    assert profile_module._DEFAULT_LOCK_TIMEOUT_S == mm.DEFAULT_LOCK_TIMEOUT_S


def test_unknown_autofocus_key_is_refused(tmp_path: Path) -> None:
    msg = _load_error(tmp_path, "[autofocus]\nlock_timeout = 5.0\n")
    assert "autofocus.lock_timeout: unknown key in [autofocus]" in msg
    assert (
        "allowed keys: offset_unit, lock_timeout_s, offset_per_um, offset_law, "
        "in_range_property, in_range_values"
    ) in msg


# -- [autofocus.offset_law]: the seed of a first lock (m2 §12.14 D20) ----------

TEN_X_LAW = (
    '[autofocus.offset_law."2-Plan Fluor 10x"]\n'
    "intercept_um = 3020.3\n"
    "um_per_unit = 0.1575\n"
    "z_range_um = [3018.8, 4239.8]\n"
    "below_um = 10.0\n"
    'measured = "Ti2-E session 8 (#839)"\n'
)


def _law(**override: str) -> str:
    """The 10x law's table with some lines replaced (``key = value``, as TOML).

    A key the table does not hold (the optional ``probe_below_um``) is added at its end.
    """
    lines = []
    keys = set()
    for line in TEN_X_LAW.splitlines():
        key = line.split(" = ")[0]
        keys.add(key)
        lines.append(f"{key} = {override[key]}" if key in override else line)
    lines.extend(
        f"{key} = {value}" for key, value in override.items() if key not in keys
    )
    return "\n".join(lines) + "\n"


def test_offset_law_loads_per_objective_from_toml(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path / "p.toml",
        TEN_X_LAW + '[autofocus.offset_law."3-Plan Apo LmbdD0.25 40x"]\n'
        "intercept_um = 3958\n"
        "um_per_unit = 0.0089\n"
        "z_range_um = [3950, 4020]\n"
        "below_um = 2\n"
        'measured = "a guess for this test"\n',
    )

    laws = Profile.load(path).autofocus.offset_law

    assert set(laws) == {"2-Plan Fluor 10x", "3-Plan Apo LmbdD0.25 40x"}
    ten = laws["2-Plan Fluor 10x"]
    assert (ten.intercept_um, ten.um_per_unit) == (3020.3, 0.1575)
    assert (ten.z_range_um, ten.below_um) == ((3018.8, 4239.8), 10.0)
    assert ten.measured == "Ti2-E session 8 (#839)"
    forty = laws["3-Plan Apo LmbdD0.25 40x"]
    # Integers are numbers, as for every numeric key.
    assert (forty.intercept_um, forty.um_per_unit) == (3958.0, 0.0089)
    assert (forty.z_range_um, forty.below_um) == ((3950.0, 4020.0), 2.0)
    assert forty.measured == "a guess for this test"


def test_offset_law_defaults_to_empty(tmp_path: Path) -> None:
    assert (
        Profile.load(write_profile(tmp_path / "p.toml", "")).autofocus.offset_law == {}
    )


@pytest.mark.parametrize(
    ("override", "phrase"),
    [
        (
            {"intercept_um": "true"},
            "intercept_um must be a number, not a boolean (got true)",
        ),
        (
            {"z_range_um": "[3018.8, false]"},
            "each bound of z_range_um must be a number, not a boolean (got false)",
        ),
        ({"um_per_unit": "inf"}, "um_per_unit must be a finite number, got inf"),
        ({"um_per_unit": "0.0"}, "um_per_unit must not be 0"),
        (
            {"z_range_um": "[4000.0, 3000.0]"},
            "z_range_um limits must be [low, high] with low < high",
        ),
        (
            {"z_range_um": "[3000.0, nan]"},
            "z_range_um limits must be finite numbers",
        ),
        ({"below_um": "0.0"}, "below_um must be above 0 µm"),
        ({"measured": '"  "'}, "measured must say where and when the law was measured"),
        (
            {"probe_below_um": "true"},
            "probe_below_um must be a number, not a boolean (got true)",
        ),
        ({"probe_below_um": "nan"}, "probe_below_um must be a finite number, got nan"),
        (
            {"probe_below_um": "10.0"},
            "probe_below_um must be above below_um (10 µm): the first of two locks is "
            "aimed further from the sample than the second; got 10",
        ),
        (
            {"probe_below_um": "5.0"},
            "probe_below_um must be above below_um (10 µm): the first of two locks is "
            "aimed further from the sample than the second; got 5",
        ),
    ],
    ids=[
        "boolean-intercept",
        "boolean-bound",
        "inf-slope",
        "zero-slope",
        "reversed-range",
        "nan-bound",
        "zero-below",
        "blank-measured",
        "boolean-probe",
        "nan-probe",
        "probe-equal-to-below",
        "probe-under-below",
    ],
)
def test_offset_law_refuses_a_value_it_cannot_use(
    tmp_path: Path, override: dict[str, str], phrase: str
) -> None:
    msg = _load_error(tmp_path, _law(**override))

    assert "autofocus.offset_law.2-Plan Fluor 10x" in msg
    assert phrase in msg


def test_offset_law_probe_below_um_is_optional_and_loads(tmp_path: Path) -> None:
    absent = Profile.load(write_profile(tmp_path / "a.toml", TEN_X_LAW))
    present = Profile.load(
        write_profile(tmp_path / "b.toml", _law(probe_below_um="80.0"))
    )

    assert absent.autofocus.offset_law["2-Plan Fluor 10x"].probe_below_um is None
    assert present.autofocus.offset_law["2-Plan Fluor 10x"].probe_below_um == 80.0


@pytest.mark.parametrize(
    "key", ["intercept_um", "um_per_unit", "z_range_um", "below_um", "measured"]
)
def test_offset_law_needs_all_five_keys(tmp_path: Path, key: str) -> None:
    body = "".join(
        f"{line}\n"
        for line in TEN_X_LAW.splitlines()
        if not line.startswith(f"{key} =")
    )

    msg = _load_error(tmp_path, body)

    assert f"autofocus.offset_law.2-Plan Fluor 10x.{key}" in msg


def test_offset_law_whose_sign_puts_a_lower_offset_toward_the_sample_is_refused(
    tmp_path: Path,
) -> None:
    msg = _load_error(
        tmp_path,
        '[safety]\nz_away_from_sample = "decreasing"\n' + _law(um_per_unit="-0.1575"),
    )

    # Located at `autofocus`: the law is checked against [safety] there.
    assert (
        "  - autofocus: offset_law for objective '2-Plan Fluor 10x' has um_per_unit "
        "-0.1575: a larger "
        'offset gives a smaller Z, and [safety] z_away_from_sample is "decreasing", so '
        "a lower offset would name a plane toward the sample (m2 §12.14 D20); one of the "
        "two is wrong for this stand"
    ) in msg


@pytest.mark.parametrize(
    ("direction", "slope"), [("decreasing", "0.1575"), ("increasing", "-0.1575")]
)
def test_offset_law_whose_sign_agrees_with_the_direction_loads(
    tmp_path: Path, direction: str, slope: str
) -> None:
    path = write_profile(
        tmp_path / "p.toml",
        f'[safety]\nz_away_from_sample = "{direction}"\n' + _law(um_per_unit=slope),
    )

    law = Profile.load(path).autofocus.offset_law["2-Plan Fluor 10x"]

    assert law.um_per_unit == float(slope)


def test_offset_law_whose_sign_disagrees_with_the_objectives_factor_is_refused(
    tmp_path: Path,
) -> None:
    msg = _load_error(
        tmp_path,
        '[autofocus.offset_per_um]\n"2-Plan Fluor 10x" = -5.9\n' + TEN_X_LAW,
    )

    assert (
        "offset_law for objective '2-Plan Fluor 10x' has um_per_unit 0.1575, and "
        "[autofocus.offset_per_um] for the same objective is -5.9: their signs "
        "disagree, so one of the two is wrong for this stand (m2 §12.14 D20)"
    ) in msg


def test_offset_law_with_a_factor_of_another_objective_loads(tmp_path: Path) -> None:
    # The factor of the 40x says nothing of the 10x's law.
    path = write_profile(
        tmp_path / "p.toml",
        '[autofocus.offset_per_um]\n"3-Plan Apo LmbdD0.25 40x" = -112.6\n' + TEN_X_LAW,
    )

    assert set(Profile.load(path).autofocus.offset_law) == {"2-Plan Fluor 10x"}


# -- [sample]: the synthetic plate of the demo-sample stand (#260) -------------


def test_a_sample_table_loads_with_its_defaults(tmp_path: Path) -> None:
    profile = Profile.load(write_profile(tmp_path / "p.toml", "[sample]\n"))

    sample = profile.sample
    assert sample is not None
    assert (sample.plate, sample.a1_center_xy_um) == ("96-well", None)
    assert (sample.rotation_deg, sample.camera_rotation_deg) == (0.0, 0.0)
    assert (sample.mirrored, sample.seed) == (False, 0)
    assert (sample.cells_per_well, sample.doublet_fraction) == (40, 0.3)
    assert sample.cell_radius_um == 5.0


def test_a_sample_table_loads_every_key_it_has(tmp_path: Path) -> None:
    body = (
        "[sample]\nplate = '384-well'\na1_center_xy_um = [100, -200.5]\n"
        "rotation_deg = -3.5\ncamera_rotation_deg = 90\nmirrored = true\n"
        "cells_per_well = 10\ndoublet_fraction = 0\ncell_radius_um = 2.5\nseed = 7\n"
    )
    sample = Profile.load(write_profile(tmp_path / "p.toml", body)).sample

    assert sample is not None
    assert sample.plate == "384-well"
    assert sample.a1_center_xy_um == (100.0, -200.5)
    assert (sample.rotation_deg, sample.camera_rotation_deg) == (-3.5, 90.0)
    assert sample.mirrored is True
    assert (sample.cells_per_well, sample.doublet_fraction) == (10, 0.0)
    assert (sample.cell_radius_um, sample.seed) == (2.5, 7)


def test_a_profile_without_a_sample_table_has_none(tmp_path: Path) -> None:
    assert Profile.load(write_profile(tmp_path / "p.toml", "")).sample is None


def test_profile_demo_has_no_sample() -> None:
    assert Profile.demo().sample is None
    assert Profile.load(DEMO_TOML).sample is None


DEMO_SAMPLE_TOML = REPO_ROOT / "profiles" / "demo-sample.toml"
DEMO_ZEISS_TOML = REPO_ROOT / "profiles" / "demo-zeiss.toml"
ZEISS_TOML = REPO_ROOT / "profiles" / "zeiss-observer7.toml"


def test_demo_sample_toml_loads_and_names_its_sample() -> None:
    loaded = Profile.load(DEMO_SAMPLE_TOML)

    assert loaded.microscope.name == "demo-sample"
    assert loaded.source == DEMO_SAMPLE_TOML.resolve()
    # Every key of [sample] is written out at its default, but the demo condenser,
    # which has the Ti2-E's labels (m2 §14.6).
    assert loaded.sample == SampleSection(condenser=DEMO_CONDENSER_LABELS)
    # The rest is the demo's, so a tool behaves as it does on `demo`; the holder is the
    # sample's own: its plate is centred on the stage origin (m5 §15 D2), and so is
    # the condenser's map, for the demo's two objectives (m2 §14.2 D10), and so are the
    # recipe's two objectives (m5 §28.2 D5), which ``test_profile_recipe.py`` names.
    rest = {"microscope", "sample", "suggest", "holder", "condenser", "recipe"}
    assert loaded.model_dump(exclude=rest) == Profile.demo().model_dump(exclude=rest)
    assert loaded.holder.plate_centre_xy_um == (0.0, 0.0)
    assert loaded.condenser.for_objective == {
        "Nikon 10X S Fluor": "2-Ph1",
        "Nikon 40X Plan Fluor ELWD": "7-N2",
    }


def test_demo_sample_toml_writes_every_sample_key() -> None:
    # A key added to SampleSection without a line here would go undocumented. The
    # keys are the file's parsed ones, not a substring search (`rotation_deg` is in
    # `camera_rotation_deg`), and A1's own line, the objectives' shifts and the cells'
    # intensity are commented out on purpose (an empty table is the default, m3 §20.8; a key
    # left out draws the module's bright cells, which the tests that set it rely on, m5 §34 D14),
    # and so are the wells' planes and the lock that follows the offset (every well at Z 0 and a
    # lock that holds Z, the stand the shipped walks run on, m5 §30.13 D66, D67), and the
    # sample's drift (a still sample, timelapse §2.5 D10). ``depth_of_field_um`` is not in the
    # file at all, commented or not: a key written there could not be switched off by
    # ``[rough] off``, so the rough stand's catalogue sets it and ``demo-sample`` has every
    # objective blur as it always did (m1 §8 D10, #1070); ``profiles/README.md`` documents it.
    text = DEMO_SAMPLE_TOML.read_text(encoding="utf-8")
    written = set(profile_module.tomllib.loads(text)["sample"])
    commented = {
        "a1_center_xy_um",
        "objective_shift_um",
        "cell_intensity",
        "well_plane_um",
        "lock_follows_offset",
        "drift_um_per_s",
        # no embryo on the shipped plate: only demo-zeiss draws them (timelapse §4.4 D50)
        "embryos_per_well",
        "embryo_radius_um",
        "embryo_intensity",
    }
    left_out = {"depth_of_field_um"}
    assert written == set(SampleSection.model_fields) - commented - left_out
    for key in sorted(commented):
        assert f"\n# {key} = " in text
    for key in sorted(left_out):
        assert key not in text


def test_a_sample_table_is_refused_with_a_micromanager_config(tmp_path: Path) -> None:
    path = write_profile(
        tmp_path / "p.toml", '[micromanager]\nconfig = "stand.cfg"\n[sample]\n'
    )
    with pytest.raises(ProfileError) as info:
        Profile.load(path)

    lines = str(info.value).splitlines()
    problem = next(line for line in lines if line.startswith("  - sample:"))
    assert "config" in problem
    assert "stand.cfg" in problem


def test_a_sample_with_a_micromanager_that_failed_reports_only_that_error(
    tmp_path: Path,
) -> None:
    # `micromanager` is absent from `info.data` when it failed, so the sample
    # check has nothing to compare with and the real problem stands alone.
    path = write_profile(
        tmp_path / "p.toml", "[micromanager]\ndevice_timeout_ms = -1\n[sample]\n"
    )
    with pytest.raises(ProfileError) as info:
        Profile.load(path)

    msg = str(info.value)
    assert "1 problem(s)" in msg
    assert "micromanager.device_timeout_ms" in msg
    assert "  - sample:" not in msg


@pytest.mark.parametrize("plate", ["glass", "coverslip-22mm-square", "", "96-WELL"])
def test_a_sample_plate_that_is_not_a_well_plate_is_refused(
    tmp_path: Path, plate: str
) -> None:
    msg = _load_error(tmp_path, f'[sample]\nplate = "{plate}"\n')

    assert "  - sample.plate:" in msg
    assert "-well" in msg


def test_a_sample_plate_named_like_a_well_plate_that_useq_does_not_know_is_refused(
    tmp_path: Path,
) -> None:
    msg = _load_error(tmp_path, '[sample]\nplate = "97-well"\n')

    assert "  - sample.plate:" in msg
    assert "97-well" in msg
    assert "useq" in msg


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("rotation_deg", "46"),
        ("camera_rotation_deg", "181"),
        ("cells_per_well", "501"),
        ("cells_per_well", "-1"),
        ("cells_per_well", "true"),
        ("doublet_fraction", "1.5"),
        ("doublet_fraction", "-0.1"),
        ("cell_radius_um", "0"),
        ("cell_radius_um", "nan"),
        ("cell_radius_um", "51"),
        # Under the renderer's own smallest spot: it would load, and fail at open.
        ("cell_radius_um", "1e-9"),
        ("cell_radius_um", "9.9e-7"),
        ("rotation_deg", "inf"),
        ("camera_rotation_deg", "true"),
        ("seed", "-1"),
        ("seed", "true"),
        ("a1_center_xy_um", "[1e7, 0]"),
        ("a1_center_xy_um", "[0, nan]"),
        ("a1_center_xy_um", "[true, 0]"),
        # The other side of every two-sided bound, and the other axis.
        ("rotation_deg", "-46"),
        ("camera_rotation_deg", "-181"),
        ("a1_center_xy_um", "[-1e7, 0]"),
        ("a1_center_xy_um", "[0, 1e7]"),
        ("a1_center_xy_um", "[0, -1e7]"),
        ("drift_um_per_s", "[100.5, 0]"),
        ("drift_um_per_s", "[0, -100.5]"),
        ("drift_um_per_s", "[0, nan]"),
        ("drift_um_per_s", "[true, 0]"),
        ("drift_um_per_s", "[1, 2, 3]"),
    ],
)
def test_sample_numbers_out_of_bounds_or_boolean_are_refused(
    tmp_path: Path, key: str, value: str
) -> None:
    msg = _load_error(tmp_path, f"[sample]\n{key} = {value}\n")

    assert f"  - sample.{key}:" in msg


def test_the_smallest_cell_radius_is_the_renderers_smallest_spot() -> None:
    # The profile cannot import smc.testing, so it keeps its own copy: a radius it
    # lets through that the renderer refuses would fail at open, with no key named.
    from smc.testing.synthetic import _MIN_RADIUS_UM

    assert profile_module._MIN_CELL_RADIUS_UM == _MIN_RADIUS_UM


#: Every number of [sample] and the TOML that is a boolean where it stands.
_BOOLEAN_FOR = {"a1_center_xy_um": "[true, 0]"}
#: ``objective_shift_um`` is a table of pairs: its booleans are refused in a test of
#: its own, below; ``well_plane_um`` is a table of wells, whose booleans are refused in
#: ``test_profile_well_planes.py``, ``depth_of_field_um`` is a table of objectives, whose
#: booleans are refused in ``test_profile_sample_depth.py``, and ``lock_follows_offset`` is a
#: boolean.
_NUMERIC_SAMPLE_KEYS = [
    key
    for key in SampleSection.model_fields
    if key
    not in (
        "plate",
        "mirrored",
        "objective_shift_um",
        "condenser",
        "well_plane_um",
        "depth_of_field_um",
        "lock_follows_offset",
    )
]


@pytest.mark.parametrize("key", _NUMERIC_SAMPLE_KEYS)
def test_every_number_of_a_sample_refuses_a_boolean(tmp_path: Path, key: str) -> None:
    # Built from the model's own fields: a new number that the shared before-validator
    # does not list fails here, instead of loading `true` as 1 (FM-128, FM-43).
    msg = _load_error(tmp_path, f"[sample]\n{key} = {_BOOLEAN_FOR.get(key, 'true')}\n")

    assert f"  - sample.{key}:" in msg
    assert "boolean" in msg


def test_the_numeric_sample_keys_are_the_nine_the_design_names() -> None:
    # The list above is computed: if it shrank, the test it feeds would go quiet.
    assert _NUMERIC_SAMPLE_KEYS == [
        "a1_center_xy_um",
        "rotation_deg",
        "camera_rotation_deg",
        "cells_per_well",
        "doublet_fraction",
        "cell_radius_um",
        "cell_intensity",
        "embryos_per_well",
        "embryo_radius_um",
        "embryo_intensity",
        "seed",
        "drift_um_per_s",
    ]


def test_the_embryo_keys_default_to_no_embryo_and_hold_their_bounds(
    tmp_path: Path,
) -> None:
    # timelapse §4.4 D50: a sample draws no embryo unless it asks, and the three numbers
    # are refused with their key named, a boolean (a TOML `true`) included.
    section = SampleSection()
    assert section.embryos_per_well == 0
    assert section.embryo_radius_um == 350.0
    assert section.embryo_intensity == -2500.0
    for body, field, expected in (
        ("embryos_per_well = 10", "embryos_per_well", 10),
        ("embryos_per_well = 0", "embryos_per_well", 0),
        ("embryo_radius_um = 1000", "embryo_radius_um", 1000.0),
        ("embryo_radius_um = 1e-3", "embryo_radius_um", 1e-3),
        ("embryo_intensity = -30000", "embryo_intensity", -30000.0),
        ("embryo_intensity = 30000", "embryo_intensity", 30000.0),
    ):
        sample = Profile.load(
            write_profile(tmp_path / "p.toml", f"[sample]\n{body}\n")
        ).sample
        assert sample is not None
        assert getattr(sample, field) == expected
    for refused in (
        "embryos_per_well = 11",
        "embryos_per_well = -1",
        "embryos_per_well = 2.5",
        "embryo_radius_um = 0",
        "embryo_radius_um = -5",
        "embryo_radius_um = 1000.5",
        "embryo_radius_um = nan",
        "embryo_intensity = 30001",
        "embryo_intensity = inf",
    ):
        key = refused.split(" ")[0]
        msg = _load_error(tmp_path, f"[sample]\n{refused}\n")
        assert f"  - sample.{key}:" in msg


def test_cell_intensity_defaults_to_the_bright_cells_and_is_bounded(
    tmp_path: Path,
) -> None:
    # m5 §34 D14: the number of counts a cell adds at its centre. The profile cannot import
    # smc.testing, so its default is a literal that the renderer's constant must equal.
    from smc.testing.sample_stand import CELL_INTENSITY

    assert SampleSection().cell_intensity == CELL_INTENSITY == 3000.0
    assert "cell_intensity" not in SampleSection().model_fields_set
    for body, expected in (
        ("cell_intensity = -2500", -2500.0),
        ("cell_intensity = 30000", 30000.0),
        ("cell_intensity = -30000.0", -30000.0),
        ("cell_intensity = 0", 0.0),
    ):
        sample = Profile.load(
            write_profile(tmp_path / "p.toml", f"[sample]\n{body}\n")
        ).sample
        assert sample is not None
        assert sample.cell_intensity == expected
        assert "cell_intensity" in sample.model_fields_set
    for refused in ("30000.5", "-30001", "nan", "inf", "-inf", "1e30"):
        msg = _load_error(tmp_path, f"[sample]\ncell_intensity = {refused}\n")
        assert "  - sample.cell_intensity:" in msg


@pytest.mark.parametrize(
    "body",
    [
        "rotation_deg = 45\ncamera_rotation_deg = -180\ncells_per_well = 500\n"
        "doublet_fraction = 1\ncell_radius_um = 50\nseed = 0\n"
        "a1_center_xy_um = [-1e6, 1e6]\nplate = '6-well'\n",
        "rotation_deg = -45\ncamera_rotation_deg = 180\ncells_per_well = 0\n"
        "doublet_fraction = 0\ncell_radius_um = 1e-6\n"
        "a1_center_xy_um = [1e6, -1e6]\n",
    ],
    ids=["one-end-of-each", "the-other-end"],
)
def test_sample_numbers_at_their_bounds_load(tmp_path: Path, body: str) -> None:
    sample = Profile.load(
        write_profile(tmp_path / "p.toml", "[sample]\n" + body)
    ).sample

    assert sample is not None


def test_an_unknown_sample_key_is_refused_naming_the_allowed_ones(
    tmp_path: Path,
) -> None:
    msg = _load_error(tmp_path, "[sample]\ncells = 3\n")

    assert "unknown key in [sample]" in msg
    assert "allowed keys: plate, a1_center_xy_um" in msg


def test_too_many_cells_for_the_plate_are_refused(tmp_path: Path) -> None:
    # 384 wells x 130 is 49 920 cells; x 131 is 50 304, over the bound.
    msg = _load_error(tmp_path, '[sample]\nplate = "384-well"\ncells_per_well = 131\n')

    assert "  - sample.cells_per_well:" in msg
    assert "50304" in msg
    assert "at most 130" in msg

    loaded = Profile.load(
        write_profile(
            tmp_path / "ok.toml", '[sample]\nplate = "384-well"\ncells_per_well = 130\n'
        )
    )
    assert loaded.sample is not None
    assert loaded.sample.cells_per_well == 130


def test_a_sample_has_no_objective_shift_by_default(tmp_path: Path) -> None:
    sample = Profile.load(write_profile(tmp_path / "p.toml", "[sample]\n")).sample

    assert sample is not None
    assert sample.objective_shift_um == {}
    # Each section holds a table of its own, not one shared by every default.
    assert SampleSection().objective_shift_um is not SampleSection().objective_shift_um


def test_a_sample_loads_a_shift_per_objective_label(tmp_path: Path) -> None:
    body = (
        "[sample]\nobjective_shift_um = { 'Nikon 10X S Fluor' = [5, -2.5], "
        "'Nikon 40X Plan Fluor ELWD' = [-32.5, 9.75] }\n"
    )

    sample = Profile.load(write_profile(tmp_path / "p.toml", body)).sample

    assert sample is not None
    assert sample.objective_shift_um == {
        "Nikon 10X S Fluor": (5.0, -2.5),
        "Nikon 40X Plan Fluor ELWD": (-32.5, 9.75),
    }


def test_a_shift_on_the_profiles_bound_loads_and_a_label_off_the_turret_too(
    tmp_path: Path,
) -> None:
    # The profile cannot know the turret's labels: one it does not have loads
    # and has no effect; the bound is the offsets' own, ±1000 µm, inclusive.
    body = "[sample]\nobjective_shift_um = { 'no such label' = [1000, -1000] }\n"

    sample = Profile.load(write_profile(tmp_path / "p.toml", body)).sample

    assert sample is not None
    assert sample.objective_shift_um == {"no such label": (1000.0, -1000.0)}


@pytest.mark.parametrize(
    ("value", "says"),
    [
        ("{ 'x' = [true, 0] }", "sample.objective_shift_um: each number of"),
        ("{ 'x' = [0, false] }", "sample.objective_shift_um: each number of"),
        ("{ 'x' = [nan, 0] }", "sample.objective_shift_um: objective_shift_um['x']"),
        ("{ 'x' = [0, inf] }", "sample.objective_shift_um: objective_shift_um['x']"),
        ("{ 'x' = [1, 2, 3] }", "sample.objective_shift_um: objective_shift_um['x']"),
        ("{ 'x' = [1] }", "sample.objective_shift_um: objective_shift_um['x']"),
        ("{ 'x' = [1000.5, 0] }", "sample.objective_shift_um: objective_shift_um['x']"),
        (
            "{ 'x' = [0, -1000.5] }",
            "sample.objective_shift_um: objective_shift_um['x']",
        ),
        # pydantic names the label in the place of an entry that is not a pair.
        ("{ 'x' = 5 }", "sample.objective_shift_um.x: Input should be a valid tuple"),
        ("[5, 6]", "sample.objective_shift_um: Input should be a valid dictionary"),
    ],
    ids=[
        "boolean-x",
        "boolean-y",
        "nan",
        "inf",
        "three-numbers",
        "one-number",
        "past-the-bound-x",
        "past-the-bound-y",
        "a-number-for-a-pair",
        "a-list-for-a-table",
    ],
)
def test_sample_objective_shift_refuses_a_boolean_nan_three_numbers_and_the_bound(
    tmp_path: Path, value: str, says: str
) -> None:
    msg = _load_error(tmp_path, f"[sample]\nobjective_shift_um = {value}\n")

    # One problem, at the key (or the label in it), and the words that say what to change.
    assert "1 problem(s)" in msg
    assert f"  - {says}" in msg


@pytest.mark.parametrize("label", ["", " "], ids=["empty", "blank"])
def test_sample_objective_shift_refuses_a_blank_label(
    tmp_path: Path, label: str
) -> None:
    msg = _load_error(
        tmp_path, f"[sample]\nobjective_shift_um = {{ '{label}' = [1, 2] }}\n"
    )

    assert "  - sample.objective_shift_um:" in msg
    assert "must name a turret label" in msg


def test_the_cell_bound_is_the_one_the_stand_imports() -> None:
    assert profile_module.MAX_SAMPLE_CELLS == 50_000


def test_an_unknown_plate_does_not_hide_behind_the_cell_count(tmp_path: Path) -> None:
    # `plate` failed, so it is absent from `info.data` when cells_per_well is
    # checked: the plate's own error is reported, and nothing else is.
    msg = _load_error(tmp_path, '[sample]\nplate = "glass"\ncells_per_well = 500\n')

    assert "1 problem(s)" in msg
    assert "  - sample.plate:" in msg


# -- [suggest]: what a stand suggests for a plugin's run (#293) ----------------

_SUGGEST_TEXT = (
    "each item of params is key=value, as smc run --param takes it; got '{item}'"
)
_WHY_TEXT = (
    "why is one line that the page shows; give a non-empty text without a newline"
)


def test_a_suggestion_takes_key_value_pairs_and_a_one_line_why(
    tmp_path: Path,
) -> None:
    body = (
        '[suggest.scan-plan]\nparams = ["coverage=0.4", "wells=A1,B2"]\nwhy = "fast"\n'
    )
    loaded = Profile.load(write_profile(tmp_path / "p.toml", body))

    entry = loaded.suggest["scan-plan"]
    assert entry.params == ("coverage=0.4", "wells=A1,B2")
    assert entry.why == "fast"


@pytest.mark.parametrize(
    "item", ["coverage", "=0.4", "cover age=1", " coverage=0.4", "coverage =0.4", ""]
)
def test_a_suggestion_item_without_a_clean_key_is_refused_with_its_text(
    tmp_path: Path, item: str
) -> None:
    body = f'[suggest.scan-plan]\nparams = ["{item}"]\nwhy = "x"\n'
    msg = _load_error(tmp_path, body)

    assert f"  - suggest.scan-plan.params: {_SUGGEST_TEXT.format(item=item)}" in msg


def test_check_pairs_refuses_with_the_suggest_texts() -> None:
    # The preset file checks its pairs with the same function and the same texts.
    check_pairs(["coverage=0.4", "a=b=c", "d="])
    check_pairs([])  # a preset may hold an empty list; [suggest] checks its own length

    text = re.escape(_SUGGEST_TEXT.format(item="cover age=1"))
    with pytest.raises(ValueError, match=f"^{text}$"):
        check_pairs(["coverage=0.4", "cover age=1"])

    with pytest.raises(ValueError, match=r"^'a' given twice$"):
        check_pairs(["a=1", "b=2", "a=3"])


def test_a_suggestion_value_may_hold_an_equals_sign_and_be_empty(
    tmp_path: Path,
) -> None:
    # parse_params splits at the first `=`: the value is whatever follows.
    body = '[suggest.x]\nparams = ["a=b=c", "d="]\nwhy = "x"\n'
    loaded = Profile.load(write_profile(tmp_path / "p.toml", body))

    assert loaded.suggest["x"].params == ("a=b=c", "d=")


def test_a_suggestion_needs_at_least_one_item(tmp_path: Path) -> None:
    msg = _load_error(tmp_path, '[suggest.x]\nparams = []\nwhy = "x"\n')

    assert "  - suggest.x.params: params needs at least one key=value item" in msg


@pytest.mark.parametrize("why", ["", "   ", "two\\nlines", "cr\\rhere"])
def test_a_suggestion_why_is_one_non_empty_line(tmp_path: Path, why: str) -> None:
    msg = _load_error(tmp_path, f'[suggest.x]\nparams = ["a=1"]\nwhy = "{why}"\n')

    assert f"  - suggest.x.why: {_WHY_TEXT}" in msg


def test_a_key_given_twice_in_a_suggestion_is_refused(tmp_path: Path) -> None:
    body = '[suggest.x]\nparams = ["a=1", "b=2", "a=3"]\nwhy = "x"\n'
    msg = _load_error(tmp_path, body)

    assert "  - suggest.x.params: 'a' given twice" in msg


def test_a_suggestion_without_params_or_why_is_refused(tmp_path: Path) -> None:
    msg = _load_error(tmp_path, "[suggest.x]\n")

    assert "suggest.x.params: required but missing" in msg
    assert "suggest.x.why: required but missing" in msg


def test_an_unknown_key_in_a_suggestion_lists_params_and_why(tmp_path: Path) -> None:
    msg = _load_error(
        tmp_path, '[suggest.scan-plan]\nparams = ["a=1"]\nwhy = "x"\nreason = "y"\n'
    )

    assert "unknown key in [suggest.scan-plan]" in msg
    assert "allowed keys: params, why" in msg


def test_a_profile_without_a_suggest_table_suggests_nothing(tmp_path: Path) -> None:
    assert Profile.load(write_profile(tmp_path / "p.toml", "")).suggest == {}
    assert Profile.demo().suggest == {}


def test_demo_sample_suggests_a_small_coverage_and_blobs() -> None:
    loaded = Profile.load(DEMO_SAMPLE_TOML)

    assert set(loaded.suggest) == {"scan-plan", "cells", "timelapse"}
    assert loaded.suggest["scan-plan"].params == ("coverage=0.4",)
    assert loaded.suggest["cells"].params == ("detector=blobs",)
    assert "40 %" in loaded.suggest["scan-plan"].why
    assert "blobs are not cells" in loaded.suggest["cells"].why


def test_demo_sample_suggests_a_short_time_lapse_with_the_synthetic_tracker() -> None:
    # The demo's time-lapse is three time points a stack of five planes, tracked by the
    # synthetic tracker (the sample drifts): the walk of the recipe reads these back (#861).
    loaded = Profile.load(DEMO_SAMPLE_TOML)

    pairs = dict(item.split("=", 1) for item in loaded.suggest["timelapse"].params)
    assert pairs == {
        "channels": '["DAPI", "FITC"]',
        "time_points": "3",
        "interval_s": "0",
        "z_planes": "5",
        "z_step_um": "2",
        "tracker": "synthetic",
    }
    # The positions are the marks of the plate in hand, never a profile's.
    assert "positions" not in pairs


def test_demo_zeiss_suggests_a_time_lapse_of_two_channels_with_the_synthetic_tracker() -> (
    None
):
    # timelapse §4.10 D94: the Zeiss-like demo runs the time-lapse the Zeiss is to run one day,
    # brightfield and a Colibri channel, a stack of each, and a tracker named on the page. BF is
    # first, so it is the channel tracked.
    loaded = Profile.load(DEMO_ZEISS_TOML)

    pairs = dict(item.split("=", 1) for item in loaded.suggest["timelapse"].params)
    assert pairs == {
        "channels": '["BF", "GFP"]',
        "time_points": "3",
        "interval_s": "0",
        "z_planes": "5",
        "z_step_um": "2",
        "tracker": "synthetic",
    }
    assert "positions" not in pairs
    # The real stand's channels, stack and dose are the owner's to choose (#969).
    assert "timelapse" not in Profile.load(ZEISS_TOML).suggest


# -- the profiles that ship with the repository ---------------------------------

PROFILES_DIR = REPO_ROOT / "profiles"
SHIPPED = sorted(PROFILES_DIR.glob("*.toml"))


def test_the_profiles_directory_holds_the_profiles_this_repository_ships() -> None:
    # A glob that finds nothing would pass the parametrised test below by not running it.
    assert {path.stem for path in SHIPPED} >= {
        "demo",
        "demo-sample",
        "nikon-ti2",
        "nikon-tie",
        "zeiss-observer7",
    }


@pytest.mark.parametrize("path", SHIPPED, ids=lambda path: path.stem)
def test_every_shipped_profile_loads(path: Path) -> None:
    loaded = Profile.load(path)

    assert loaded.microscope.name == path.stem
    config = loaded.config_path()
    assert config is None or config.is_file()


def test_nikon_ti2_profile_holds_the_owner_limits_and_filter_turret2() -> None:
    loaded = Profile.load(PROFILES_DIR / "nikon-ti2.toml")

    # What session 0 measured, and what the owner decided (design m2 §7.7).
    assert loaded.roles.assign == {Role.filter_turret: "FilterTurret2"}
    assert loaded.safety.z_soft_limits_um == (10.0, 4350.0)
    assert loaded.safety.xy_soft_limits_um == (
        (-49000.0, 49000.0),
        (-29000.0, 29000.0),
    )
    assert loaded.safety.max_z_jog_um == 100.0
    assert loaded.safety.max_jog_um == 5000.0
    assert loaded.safety.turret_requires_confirm is True
    assert loaded.micromanager.device_timeout_ms == 60_000
    assert loaded.config_path() == (PROFILES_DIR / "nikon-ti2.cfg").resolve()
    # What sessions 1-3 measured under lock: the smallest factor per objective is
    # entered (session 3's 10x 6.34 is above the 5.9 of session 1, and its 40x
    # intervals gave 117.8, 116.1 and 112.6), and the offset jog chosen from session 1.
    assert loaded.autofocus.offset_per_um == {
        "2-Plan Fluor 10x": 5.9,
        "3-Plan Apo LmbdD0.25 40x": 112.6,
    }
    assert loaded.autofocus.offset_unit == "PFSOffset units"
    assert loaded.autofocus.in_range_property == "PFS in Range"
    assert loaded.autofocus.in_range_values == ["In Range"]
    assert loaded.safety.max_autofocus_offset_jog == 50.0
    # Every stop refused, still and moving (#208, m2 §11).
    assert loaded.safety.stop_refused_by == (
        Role.xy_stage,
        Role.focus,
        Role.autofocus_offset,
    )
    # What no session has measured stays unknown, never guessed: the lock time is
    # not a settling time. (The pixel sizes and the offset limits session 3 measured
    # are asserted in test_ti2_profile_session3.py.)
    assert loaded.autofocus.lock_timeout_s is None


def test_the_ti2_profile_declares_how_it_engages() -> None:
    # m2 §12.3: measured in run 1 (#208), and chosen for session 2 to confirm.
    loaded = Profile.load(PROFILES_DIR / "nikon-ti2.toml")
    assert loaded.autofocus.engage_drives_z_to_offset is True
    assert loaded.autofocus.settle_s == 1.0
    assert loaded.autofocus.settle_tolerance_um == 0.5
    assert loaded.safety.max_engage_excursion_um == 50.0
    # Chosen (m2 §12.11 D8, #402): a first lock asks for a drop.
    assert loaded.safety.first_lock_max_rise_um == 5.0


def test_nikon_tie_profile_sets_no_limit_beyond_the_layers_defaults() -> None:
    loaded = Profile.load(PROFILES_DIR / "nikon-tie.toml")

    assert loaded.config_path() == (PROFILES_DIR / "nikon-tie.cfg").resolve()
    assert loaded.roles.assign == {}
    assert loaded.safety.max_jog_um == 5000.0
    assert loaded.safety.turret_requires_confirm is True
    # Nothing was measured on a Ti-E: the Z jog default stays "assumed".
    assert loaded.safety.max_z_jog_um is None
    assert loaded.safety.z_soft_limits_um is None
    assert loaded.safety.xy_soft_limits_um is None
    assert loaded.safety.stop_refused_by == ()
    assert loaded.camera.pixel_size_um == {}
    # Nobody has said which condenser module follows which objective there.
    assert loaded.condenser.for_objective == {}


# -- [condenser]: the position that follows each objective (m2 §14.6) -----------

_CONDENSER_TOML = """
[condenser]
for_objective = { "2-Plan Fluor 10x" = "2-Ph1", "3-Plan Apo LmbdD0.25 40x" = "7-N2" }
measured = "2026-11-24, session 6 (#620, F13): the owner at the stand"
"""


def test_condenser_map_loads_with_quoted_labels(tmp_path: Path) -> None:
    profile = Profile.load(write_profile(tmp_path / "p.toml", _CONDENSER_TOML))
    # Labels with spaces, a dot and a leading digit survive as keys and values.
    assert profile.condenser.for_objective == {
        "2-Plan Fluor 10x": "2-Ph1",
        "3-Plan Apo LmbdD0.25 40x": "7-N2",
    }
    assert profile.condenser.measured.startswith("2026-11-24, session 6")
    # The demo sets none, and neither does a profile without the table.
    assert Profile.demo().condenser.for_objective == {}
    assert Profile.load(write_profile(tmp_path / "q.toml", "")).condenser.measured == ""


def test_the_ti2_profile_maps_the_10x_and_the_40x_but_not_the_4x() -> None:
    loaded = Profile.load(PROFILES_DIR / "nikon-ti2.toml")
    assert loaded.condenser.for_objective == {
        "2-Plan Fluor 10x": "2-Ph1",
        "3-Plan Apo LmbdD0.25 40x": "7-N2",
    }
    assert "session 6 (#620, F13)" in loaded.condenser.measured
    # Its keys are the objectives the profile measured a pixel size for.
    assert set(loaded.condenser.for_objective) < set(loaded.camera.pixel_size_um)


@pytest.mark.parametrize(
    "measured", [None, '""', '"   "'], ids=["none", "empty", "blank"]
)
def test_a_condenser_map_without_measured_is_refused(
    tmp_path: Path, measured: str | None
) -> None:
    body = '[condenser]\nfor_objective = { "2-Plan Fluor 10x" = "2-Ph1" }\n'
    if measured is not None:
        body += f"measured = {measured}\n"
    with pytest.raises(ProfileError) as info:
        Profile.load(write_profile(tmp_path / "p.toml", body))
    message = str(info.value)
    assert "condenser" in message
    assert 'for_objective needs measured = "<date>, session N (#issue): who' in message
    assert "a guess" in message


def test_a_measured_without_a_map_is_accepted(tmp_path: Path) -> None:
    body = '[condenser]\nmeasured = "2026-11-24"\n'
    assert Profile.load(write_profile(tmp_path / "p.toml", body)).condenser.measured


@pytest.mark.parametrize(
    ("entry", "words"),
    [
        ('"" = "2-Ph1"', "must name an objective by its turret label"),
        ('"  " = "2-Ph1"', "must name an objective by its turret label"),
        ('"2-Plan Fluor 10x" = ""', "for_objective['2-Plan Fluor 10x'] must name"),
        ('"2-Plan Fluor 10x" = " "', "for_objective['2-Plan Fluor 10x'] must name"),
    ],
    ids=["empty-objective", "blank-objective", "empty-position", "blank-position"],
)
def test_a_blank_objective_or_position_in_the_condenser_map_is_refused(
    tmp_path: Path, entry: str, words: str
) -> None:
    body = f'[condenser]\nfor_objective = {{ {entry} }}\nmeasured = "x"\n'
    with pytest.raises(ProfileError) as info:
        Profile.load(write_profile(tmp_path / "p.toml", body))
    assert "condenser.for_objective" in str(info.value)
    assert words in str(info.value)


def test_an_unknown_key_in_condenser_lists_the_allowed_keys(tmp_path: Path) -> None:
    path = write_profile(tmp_path / "p.toml", "[condenser]\nfor_objectiv = {}\n")
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    assert "allowed keys: for_objective, measured" in str(info.value)


@pytest.mark.parametrize(
    ("labels", "words"),
    [
        ('["1-OPEN", ""]', "none of them empty"),
        ('["1-OPEN", "   "]', "none of them empty"),
        ('["1-OPEN", "2-Ph1", "1-OPEN"]', "lists '1-OPEN' twice"),
    ],
    ids=["empty", "blank", "repeated"],
)
def test_a_blank_or_repeated_sample_condenser_label_is_refused(
    tmp_path: Path, labels: str, words: str
) -> None:
    body = f"[sample]\ncondenser = {labels}\n"
    with pytest.raises(ProfileError) as info:
        Profile.load(write_profile(tmp_path / "p.toml", body))
    assert "sample.condenser" in str(info.value)
    assert words in str(info.value)


def test_a_sample_condenser_loads_its_labels_in_order(tmp_path: Path) -> None:
    body = '[sample]\ncondenser = ["b", "a"]\n'
    sample = Profile.load(write_profile(tmp_path / "p.toml", body)).sample
    assert sample is not None
    assert sample.condenser == ("b", "a")
    assert SampleSection().condenser == ()


# -- [kept]: how long and how far a kept measurement holds (m3 §30.3) -----------


def test_the_kept_section_defaults_to_the_assumed_limits(tmp_path: Path) -> None:
    loaded = Profile.load(write_profile(tmp_path / "p.toml", ""))
    assert loaded.kept.camera_calibration_max_age_days == 14.0
    assert loaded.kept.camera_calibration_max_turn_deg == 0.5
    assert loaded.kept.camera_calibration_max_scale_pct == 1.5
    assert loaded.kept.measured == ""
    assert Profile.demo().kept == loaded.kept


@pytest.mark.parametrize(
    "line",
    [
        "camera_calibration_max_age_days = 0",
        "camera_calibration_max_age_days = -1.0",
        "camera_calibration_max_age_days = 400",
        "camera_calibration_max_turn_deg = 0",
        "camera_calibration_max_turn_deg = -0.5",
        "camera_calibration_max_turn_deg = 11",
        "camera_calibration_max_scale_pct = 0",
        "camera_calibration_max_scale_pct = 51",
    ],
)
def test_a_kept_limit_out_of_its_bounds_is_refused(tmp_path: Path, line: str) -> None:
    with pytest.raises(ProfileError) as info:
        Profile.load(write_profile(tmp_path / "p.toml", f"[kept]\n{line}\n"))
    assert f"kept.{line.split(' ')[0]}" in str(info.value)


def test_an_unknown_kept_key_is_refused(tmp_path: Path) -> None:
    path = write_profile(tmp_path / "p.toml", "[kept]\nmax_age_days = 3\n")
    with pytest.raises(ProfileError) as info:
        Profile.load(path)
    assert "kept" in str(info.value)
    assert "camera_calibration_max_age_days" in str(info.value)


def test_nikon_ti2_names_its_kept_limits() -> None:
    loaded = Profile.load(PROFILES_DIR / "nikon-ti2.toml")
    assert loaded.kept.camera_calibration_max_age_days == 14.0
    assert loaded.kept.camera_calibration_max_turn_deg == 0.5
    assert loaded.kept.camera_calibration_max_scale_pct == 1.5
    # Assumed until a session measures the check at the stand (#773).
    assert loaded.kept.measured == ""
    text = (PROFILES_DIR / "nikon-ti2.toml").read_text(encoding="utf-8")
    kept_table = text.split("[kept]", 1)[1].split("\n[", 1)[0]
    assert "ASSUMED" in kept_table
    assert "camera_calibration_max_age_days = 14.0" in kept_table


# -- zeiss.mtb_api_dll (#873) -------------------------------------------------


def test_zeiss_mtb_api_dll_is_empty_by_default_and_resolves_when_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Empty means the code's default (MTB 2.12's path): nothing changes for a
    # PC that runs MTB 2.12. A set path resolves like every other path key,
    # and the file is not looked for: the profile is read on the laptop and in
    # CI, where no MTB is installed.
    assert Profile.demo().zeiss.mtb_api_dll == ""
    assert Profile.demo().mtb_api_dll() is None
    bare = Profile.load(write_profile(tmp_path / "bare.toml", ""))
    assert bare.mtb_api_dll() is None
    absolute = tmp_path / "MTB 2011 - 3.14.10.0" / "MTB Server Console" / "MTBApi.dll"
    stand = tmp_path / "stand"
    path = write_profile(
        stand / "p.toml", f"[zeiss]\nmtb_api_dll = '{absolute.as_posix()}'\n"
    )
    assert not absolute.exists()
    assert Profile.load(path).mtb_api_dll() == absolute
    relative = write_profile(
        stand / "r.toml", "[zeiss]\nmtb_api_dll = 'mtb/MTBApi.dll'\n"
    )
    monkeypatch.chdir(tmp_path)  # a different directory than the profile's
    assert (
        Profile.load(relative).mtb_api_dll() == (stand / "mtb" / "MTBApi.dll").resolve()
    )


def test_an_unknown_key_in_the_zeiss_section_is_refused(tmp_path: Path) -> None:
    msg = _load_error(tmp_path, "[zeiss]\nmtb_api = 'C:/MTBApi.dll'\n")
    assert "unknown key in [zeiss]" in msg
    assert "allowed keys: mtb_api_dll, mtb_runtime_config" in msg


def test_a_blank_zeiss_mtb_api_dll_is_refused(tmp_path: Path) -> None:
    # "  " would resolve to a file named by spaces next to the profile, and the
    # stand would say "not found" for a path nobody wrote.
    msg = _load_error(tmp_path, "[zeiss]\nmtb_api_dll = '  '\n")
    assert "zeiss.mtb_api_dll" in msg
    assert 'leave it out, or set "" for the default' in msg


# -- zeiss.mtb_runtime_config (#878) -------------------------------------------


def test_zeiss_mtb_runtime_config_is_empty_by_default_and_resolves_when_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Empty means .NET Framework, the runtime of MTB 2.12: nothing changes for
    # a PC that runs it. A set path resolves like every other path key and is
    # not looked for: the profile is read on the laptop and in CI, where no
    # MTB is installed.
    assert Profile.demo().zeiss.mtb_runtime_config == ""
    assert Profile.demo().mtb_runtime_config() is None
    bare = Profile.load(write_profile(tmp_path / "bare.toml", ""))
    assert bare.mtb_runtime_config() is None
    absolute = (
        tmp_path
        / "MTB 2011 - 3.14.10.0"
        / "MTB Server Console"
        / "MTBService.runtimeconfig.json"
    )
    stand = tmp_path / "stand"
    path = write_profile(
        stand / "p.toml", f"[zeiss]\nmtb_runtime_config = '{absolute.as_posix()}'\n"
    )
    assert not absolute.exists()
    assert Profile.load(path).mtb_runtime_config() == absolute
    relative = write_profile(
        stand / "r.toml", "[zeiss]\nmtb_runtime_config = 'mtb/MTBService.json'\n"
    )
    monkeypatch.chdir(tmp_path)  # a different directory than the profile's
    assert (
        Profile.load(relative).mtb_runtime_config()
        == (stand / "mtb" / "MTBService.json").resolve()
    )


def test_a_blank_zeiss_mtb_runtime_config_is_refused(tmp_path: Path) -> None:
    # "  " would resolve to a file named by spaces next to the profile, and the
    # stand would say "not found" for a path nobody wrote; and a blank key
    # must not read as "load .NET Framework" when the operator meant a file.
    msg = _load_error(tmp_path, "[zeiss]\nmtb_runtime_config = '  '\n")
    assert "zeiss.mtb_runtime_config" in msg
    assert 'leave it out, or set "" for .NET Framework' in msg


@pytest.mark.parametrize("key", ["mtb_api_dll", "mtb_runtime_config"])
def test_a_zeiss_path_whose_home_cannot_be_expanded_names_its_own_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    # The two Zeiss keys resolve through one rule; the message must name the
    # key the operator wrote, not its neighbour (#878). Resolved when asked,
    # not at load, so the profile still loads on a laptop.
    path = write_profile(tmp_path / "p.toml", f"[zeiss]\n{key} = '~nosuchuser/x'\n")
    profile = Profile.load(path)

    def no_home(self: Path) -> Path:
        raise RuntimeError("Could not determine home directory.")

    # "~nosuchuser" does this on POSIX; Windows has no such failure to provoke.
    monkeypatch.setattr(Path, "expanduser", no_home)
    with pytest.raises(ProfileError) as info:
        getattr(profile, key)()
    assert f"{path}: zeiss.{key}: cannot expand '~' in ~nosuchuser/x " in str(
        info.value
    )
