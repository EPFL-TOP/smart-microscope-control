"""The Zeiss profile, its ``.cfg`` and the roles it resolves on the fake stand (m4 §9, §10)."""

from __future__ import annotations

import re
from pathlib import Path

from smc.hardware import Microscope
from smc.hardware.capabilities import (
    Autofocus,
    LightSource,
    ObjectiveTurret,
    Shutter,
    XYStage,
    ZStage,
)
from smc.hardware.profile import Profile
from smc.hardware.roles import Role
from smc.testing.fake_mtb import fake_stand_config

PROFILES = Path(__file__).resolve().parents[2] / "profiles"
CFG = PROFILES / "zeiss-observer7.cfg"

#: m4 §7.1: label, class, role (None when the stand assigns it none).
DEVICES = (
    ("XYStage", "MTBXYStage", Role.xy_stage),
    ("Focus", "MTBFocus", Role.focus),
    ("Piezo", "MTBPiezo", None),
    ("Objective", "MTBObjectiveChanger", Role.objective_turret),
    ("Reflector", "MTBReflectorChanger", Role.filter_turret),
    ("Sideport", "MTBSideportChanger", Role.light_path),
    ("Condenser", "MTBCondenserChanger", Role.condenser),
    ("TLShutter", "MTBTLShutter", None),
    ("Colibri", "MTBColibri", Role.shutter),
    ("DefiniteFocus", "MTBDefiniteFocus", Role.autofocus),
)


def test_zeiss_cfg_is_ascii() -> None:
    # UniMMCore reads the file without an encoding: cp1252 on Windows (m4 §1.2).
    CFG.read_bytes().decode("ascii")


def test_zeiss_cfg_declares_the_ten_mtb_devices() -> None:
    lines = CFG.read_text(encoding="utf-8").splitlines()
    declared = [
        tuple(line.removeprefix("#py ").split(",")[1:])
        for line in lines
        if line.startswith("#py pyDevice,")
    ]
    module = "smc.hardware.backends.zeiss_mtb.devices"
    assert declared == [(label, module, cls) for label, cls, _ in DEVICES]
    assert "Device,Camera-1,PVCAM,Camera-1" in lines
    # The slot at open is the TL shutter (m4 §13.4): a snap of the stand as it
    # opens is a brightfield frame, and the Colibri in the slot with no LED
    # chosen would be refused by the gate.
    assert "#py Property,Core,Shutter,TLShutter" in lines
    assert "#py Property,Core,Shutter,Colibri" not in lines


def test_the_fake_stand_config_keeps_only_the_py_lines_and_initialize(
    tmp_path: Path,
) -> None:
    out = fake_stand_config(CFG, tmp_path)
    kept = out.read_text(encoding="utf-8").splitlines()
    assert "Device,Camera-1,PVCAM,Camera-1" not in kept
    assert "Property,Core,Camera,Camera-1" not in kept
    assert not any(line.startswith("# ") for line in kept)
    assert kept[0] == "Property,Core,Initialize,0"
    assert "Property,Core,Initialize,1" in kept
    # The stand's Channel presets name the stand's own labels, which FakeMTB
    # lacks: the contract stand drops them (m4 §13.4).
    py_lines = [
        line
        for line in CFG.read_text(encoding="utf-8").splitlines()
        if line.startswith("#py ") and not line.startswith("#py ConfigGroup,")
    ]
    assert [line for line in kept if line.startswith("#py ")] == py_lines
    assert not any("ConfigGroup" in line for line in kept)
    assert len(kept) == len(py_lines) + 2


def test_zeiss_profile_loads_with_the_stop_refused_and_the_segments() -> None:
    profile = Profile.load(PROFILES / "zeiss-observer7.toml")
    assert profile.config_path() == CFG
    assert set(profile.safety.stop_refused_by) == {"xy_stage", "focus"}
    assert profile.safety.max_segment_um == 5000.0
    assert profile.light_source.intensity_property == "Intensity"


def test_the_observer7_profile_names_the_mtb_3_14_dll() -> None:
    # The PC was reinstalled on 2026-12-01 with MTB 3.14, which has no MTBApi\
    # folder; the copy under "MTB Server Console" loaded at session 1 (#873).
    # The parsed string, space and backslashes, is what Windows opens.
    profile = Profile.load(PROFILES / "zeiss-observer7.toml")
    assert profile.zeiss.mtb_api_dll == (
        "C:\\Program Files\\Carl Zeiss\\MTB 2011 - 3.14.10.0\\"
        "MTB Server Console\\MTBApi.dll"
    )


def test_the_observer7_profile_names_mtb_3_14_net8_runtime_config() -> None:
    # MTB 3.14 is a .NET 8 stack (MTBService.runtimeconfig.json: net8.0,
    # Microsoft.NETCore.App 8.0.0) and pythonnet loads .NET Framework by
    # default, which has no System.IAsyncDisposable: every MTB device failed at
    # MTBConnection() at session 1 (#878). The parsed string, space and
    # backslashes, is what Windows opens.
    profile = Profile.load(PROFILES / "zeiss-observer7.toml")
    assert profile.zeiss.mtb_runtime_config == (
        "C:\\Program Files\\Carl Zeiss\\MTB 2011 - 3.14.10.0\\"
        "MTB Server Console\\MTBService.runtimeconfig.json"
    )


def test_zeiss_profile_resolves_every_role_on_the_fake_stand(
    zeiss_fake_microscope: Microscope,
) -> None:
    stand = zeiss_fake_microscope
    expected = {role: label for label, _, role in DEVICES if role is not None}
    expected[Role.light_source] = "Colibri"
    assert dict(stand.roles.assigned) == expected
    assert stand.core.getXYStageDevice() == "XYStage"
    assert stand.core.getFocusDevice() == "Focus"
    # The slot holds the TL shutter at open; the roles stay the Colibri's: the
    # gate reads the slot, never the role (m4 §13.4, §13.2 D1).
    assert stand.core.getShutterDevice() == "TLShutter"
    for capability in (
        XYStage,
        ZStage,
        ObjectiveTurret,
        Shutter,
        LightSource,
        Autofocus,
    ):
        assert stand.has(capability), capability.__name__


def test_definite_focus_is_assigned_with_the_role_maps_note_and_no_slot(
    zeiss_fake_microscope: Microscope,
) -> None:
    # m4 §11.7: the heuristics never pick a Generic device as an autofocus, so
    # the profile assigns it, and the role map says so; the core's AutoFocus
    # slot, which refuses a Generic device, stays empty.
    stand = zeiss_fake_microscope
    assert (
        "autofocus: [roles.assign] names 'DefiniteFocus', a Generic device, but "
        "autofocus is filled by AutoFocus devices; using it as assigned."
    ) in stand.roles.warnings
    assert stand.core.getAutoFocusDevice() == ""
    assert type(stand.require(Autofocus)).__name__ == "MMFocusStabilizer"


# --- the stand's channels and the profile after session 2 (m4 §13.4, §13.6, §13.7) ---
#
# Every constant below is a label or a key that smc read at Zeiss session 2
# (2026-12-10, #966), as `docs/hardware/zeiss-observer7.md` lists them under
# "Labels, as smc reads them". A label that smc never read cannot be written to
# the stand's files: it would be a guess that fails only at the stand.

#: docs/hardware/zeiss-observer7.md, "Labels, as smc reads them", the Colibri `LED` row.
LED_VALUES = ("None", "385nm", "430nm", "475nm", "511nm", "567nm", "630nm")
#: ... the Reflector row.
REFLECTOR_LABELS = (
    "none",
    "38 HE Green Fluorescent Prot",
    "64 HE mPlum",
    "46 HE Yellow Fluoresc. Prot",
    "96 HE BFP",
    "91 HE CFP / YFP / mCherry",
)
#: ... the Sideport row.
SIDEPORT_LABELS = ("100% VIS", "100% L", "100% R")
#: ... the Objective row (the empty positions are `none (2)` and so on).
OBJECTIVE_LABELS = (
    "Fluar 5x/0.25 M27",
    "Fluar 10x/0.50 M27",
    "Plan-Apochromat 40x/0.95 Korr M27",
)
HARDWARE_PAGE = PROFILES.parent / "docs" / "hardware" / "zeiss-observer7.md"
TOML = PROFILES / "zeiss-observer7.toml"


def _channel_presets() -> dict[str, list[tuple[str, str, str]]]:
    """The stand's ``#py ConfigGroup,Channel,...`` lines, per preset, in file order."""
    presets: dict[str, list[tuple[str, str, str]]] = {}
    for line in CFG.read_text(encoding="utf-8").splitlines():
        if not line.startswith("#py ConfigGroup,"):
            continue
        fields = line.removeprefix("#py ").split(",")
        # ConfigGroup, group, preset, device, property, value: a value with a
        # comma would make seven fields, and the preset would load wrong.
        assert len(fields) == 6, line
        _, group, preset, device, prop, value = fields
        assert group == "Channel", line
        presets.setdefault(preset, []).append((device, prop, value))
    return presets


def _uncommented(path: Path) -> list[str]:
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def _comments(path: Path) -> list[str]:
    return [
        line.lstrip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.lstrip().startswith("#")
    ]


def _comment_block(path: Path, key: str) -> str:
    """The comment that says why ``key`` is unset: its ``# <key>:`` line and the ``#   `` lines after it."""
    lines = path.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        # ``# <key>:`` or ``# <key> and <other key>:``, a colon after the name.
        if line.startswith("#") and re.search(rf"\b{key}\b[^:]*:", line):
            block = [line]
            for follow in lines[index + 1 :]:
                if not follow.startswith("#   "):
                    break
                block.append(follow)
            return "\n".join(block)
    raise AssertionError(f"{path.name} has no comment block for {key}")


def test_the_labels_the_tests_trust_are_the_ones_the_hardware_page_lists() -> None:
    page = HARDWARE_PAGE.read_text(encoding="utf-8")
    for label in (
        *LED_VALUES,
        *REFLECTOR_LABELS,
        *SIDEPORT_LABELS,
        *OBJECTIVE_LABELS,
    ):
        assert f"`{label}`" in page, label


def test_the_stands_channels_are_the_ones_the_design_decided() -> None:
    # m4 §13.4's table, decided at /plan 862: every cell of it, since a cube or a
    # port that is a label session 2 read but the wrong one would pass the
    # membership checks below and send a wrong frame at the stand. A change of
    # a cell is the owner's, with the table.
    assert _channel_presets() == {
        "BF": [
            ("Core", "Shutter", "TLShutter"),
            ("Colibri", "LED", "None"),
            ("Reflector", "Label", "none"),
            ("Sideport", "Label", "100% L"),
        ],
        "GFP": [
            ("Core", "Shutter", "Colibri"),
            ("Colibri", "LED", "475nm"),
            ("Colibri", "Intensity", "10"),
            ("Reflector", "Label", "38 HE Green Fluorescent Prot"),
            ("Sideport", "Label", "100% L"),
        ],
    }


def test_the_stands_channel_lines_name_labels_session_2_read() -> None:
    declared = {label for label, _, _ in DEVICES}
    presets = _channel_presets()
    assert set(presets) == {"BF", "GFP"}
    for name, settings in presets.items():
        keys = [(device, prop) for device, prop, _ in settings]
        assert len(set(keys)) == len(keys), f"{name} sets a property twice"
        # Core,Shutter first: the slot is set before the Colibri's own settings.
        assert keys[0] == ("Core", "Shutter"), name
        for key in (
            ("Core", "Shutter"),
            ("Colibri", "LED"),
            ("Reflector", "Label"),
            ("Sideport", "Label"),
        ):
            assert key in keys, (name, key)
        for device, prop, value in settings:
            assert device == "Core" or device in declared, (name, device)
            assert value.isascii(), (name, value)
            assert "," not in value, (name, value)
            if (device, prop) == ("Core", "Shutter"):
                assert value in ("TLShutter", "Colibri"), name
            elif (device, prop) == ("Colibri", "LED"):
                assert value in LED_VALUES, (name, value)
            elif (device, prop) == ("Reflector", "Label"):
                assert value in REFLECTOR_LABELS, (name, value)
            elif (device, prop) == ("Sideport", "Label"):
                assert value in SIDEPORT_LABELS, (name, value)
        by_key = {(device, prop): value for device, prop, value in settings}
        # A preset that lights the Colibri names an LED (the gate refuses the
        # open of a Colibri with none), and one that does not, chooses none.
        lit = by_key[("Core", "Shutter")] == "Colibri"
        assert (by_key[("Colibri", "LED")] != "None") is lit, name
    # BF is a brightfield frame: no LED, so no intensity to set (m4 §13.4).
    assert ("Colibri", "Intensity") not in [(d, p) for d, p, _ in presets["BF"]]
    # GFP: chosen, not measured for a sample (the line's comment says so).
    assert ("Colibri", "Intensity", "10") in presets["GFP"]
    assert ("Colibri", "LED", "475nm") in presets["GFP"]


def test_the_stands_channels_say_what_is_chosen_and_what_it_costs() -> None:
    text = "\n".join(_comments(CFG))
    assert "CHOSEN, NOT MEASURED" in text
    assert "10.22 s" in text


def test_the_cfg_chooses_no_led_at_startup() -> None:
    # m4 §13.1 fact 4: a `#py Property` line on a Python device fails at that
    # line when MTB accepts no client, and hides the diagnosis of the ten
    # devices that did not initialise (#967).
    lines = CFG.read_text(encoding="utf-8").splitlines()
    assert not [line for line in lines if line.startswith("#py Property,Colibri,")]
    assert not [line for line in lines if line.startswith("Property,Colibri,")]


def test_the_profile_keeps_the_unmeasured_safety_keys_unset() -> None:
    # m4 §13.6: unknown, not assumed. Each key is absent from the profile and
    # a comment says why, so that the next reader does not "complete" it.
    profile = Profile.load(TOML)
    assert profile.safety.z_soft_limits_um is None
    assert profile.safety.xy_soft_limits_um is None
    assert profile.safety.max_engage_excursion_um is None
    assert profile.safety.turret_turn_z_um is None
    assert profile.safety.turn_z_step_um == {}
    # The holder says the stand's sides (#1037), never a plate position (#1038).
    assert profile.holder.plate_centre_xy_um is None
    code = " ".join(_uncommented(TOML))
    comments = "\n".join(_comments(TOML))
    for unset, reason in (
        # #968 is closed: the layer knows the frame (m4 §15); the clearance is the reason.
        ("z_soft_limits_um", "clearance measured with a plate on"),
        ("xy_soft_limits_um", "not measured"),
        ("max_engage_excursion_um", "#970"),
        ("turret_turn_z_um", "clearance"),
        ("turn_z_step_um", "clearance"),
        ("plate_centre_xy_um", "#1038"),
    ):
        assert unset not in code, unset
        # The reason is in the key's own comment, not in a neighbour's.
        assert reason in _comment_block(TOML, unset), (unset, reason)
    for table in ("[condenser", "[focus_plane", "[kept"):
        assert table not in code, table
        assert f"{table}]" in comments, table


def test_the_profile_holds_what_the_sessions_measured_and_nothing_else() -> None:
    profile = Profile.load(TOML)
    assert profile.safety.z_away_from_sample == "decreasing"
    assert profile.recipe.map_objective == "Fluar 5x/0.25 M27"
    assert profile.recipe.scan_objective == "Fluar 10x/0.50 M27"
    # Session 3's calibrations (#1036). The 40x is unknown, never guessed.
    assert profile.camera.pixel_size_um == {
        "Fluar 5x/0.25 M27": 2.127,
        "Fluar 10x/0.50 M27": 1.073,
    }
    for label in (
        profile.recipe.map_objective,
        profile.recipe.scan_objective,
        *profile.camera.pixel_size_um,
    ):
        assert label in OBJECTIVE_LABELS


def test_the_pixel_sizes_say_where_they_were_measured() -> None:
    # Session 2's estimate was 3 % low and was used like a measured size: the
    # comment names the measurement, and the 40x stays said to be unknown.
    comments = "\n".join(_comments(TOML))
    assert "ESTIMATED" not in comments
    assert "MEASURED with smc's camera-calibration" in comments
    assert "#1036" in comments
    assert "the 40x is not measured" in comments
