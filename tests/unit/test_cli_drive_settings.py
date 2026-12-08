"""``smc doctor`` prints the focus drive's and the XY stage's ``Speed`` and ``Tolerance`` (m2 §16 D8, #838).

At Ti2-E session 8 the focus drive's end reads lay 8 µm from their targets, and its
``Speed`` and ``Tolerance`` were last read on 2026-10-14. The helper takes the
devices from the role map, so a stand whose focus drive is not called ``ZDrive``
gets its own line; a property the device lacks is ``not reported``, and a read
that fails is a question mark with its cause. Lines are compared whole (FM-45).
"""

from __future__ import annotations

from test_mm_channels import ti2, ti2_core

from smc.cli import _drive_settings_lines
from smc.testing import FakeCore, FakeProperty


def _with_drive_settings(core: FakeCore) -> FakeCore:
    """The Ti2-E's own values, last read on 2026-10-14: ZDrive 2.50 mm/s and 0 µm."""
    zdrive = core._devices["ZDrive"].properties
    zdrive["Speed"], zdrive["Tolerance"] = FakeProperty("2.50"), FakeProperty("0.000")
    xy = core._devices["XYStage"].properties
    xy["Speed"], xy["Tolerance"] = FakeProperty("25.00"), FakeProperty("0.000")
    return core


def test_doctor_lines_give_speed_and_tolerance_of_focus_and_xy() -> None:
    with ti2(core=_with_drive_settings(ti2_core())) as (_, microscope):
        assert _drive_settings_lines(microscope) == [
            "focus ZDrive: Speed 2.50, Tolerance 0.000",
            "xy stage XYStage: Speed 25.00, Tolerance 0.000",
        ]


def test_a_property_the_device_lacks_is_not_reported() -> None:
    core = _with_drive_settings(ti2_core())
    del core._devices["ZDrive"].properties["Tolerance"]
    del core._devices["XYStage"].properties["Speed"]
    del core._devices["XYStage"].properties["Tolerance"]
    with ti2(core=core) as (_, microscope):
        assert _drive_settings_lines(microscope) == [
            "focus ZDrive: Speed 2.50, Tolerance not reported",
            "xy stage XYStage: Speed not reported, Tolerance not reported",
        ]


def test_the_lines_name_the_device_the_role_map_names() -> None:
    # No label is written in the code: the focus drive here is called Piezo.
    core = _with_drive_settings(ti2_core())
    core._devices["Piezo"] = core._devices.pop("ZDrive")
    core._devices["Piezo"].label = "Piezo"
    core._z["Piezo"] = core._z.pop("ZDrive")
    core._slots["focus"] = "Piezo"
    with ti2(core=core) as (_, microscope):
        lines = _drive_settings_lines(microscope)
    assert lines[0] == "focus Piezo: Speed 2.50, Tolerance 0.000"


def test_a_failing_listing_is_a_question_mark_and_its_cause() -> None:
    core = _with_drive_settings(ti2_core())
    with ti2(core=core) as (_, microscope):
        core.failing["ZDrive"] = RuntimeError("ZDrive: no answer")
        lines = _drive_settings_lines(microscope)
        core.failing.clear()
    focus, xy = lines
    assert focus.startswith("focus ZDrive: Speed ? (")
    assert focus.count("\n") == 0
    assert ", Tolerance ? (" in focus
    assert "ZDrive: no answer" in focus
    # The XY stage is read on its own: one device's failure is not the other's.
    assert xy == "xy stage XYStage: Speed 25.00, Tolerance 0.000"


def test_a_failing_read_is_a_question_mark_and_its_cause() -> None:
    core = _with_drive_settings(ti2_core())
    with ti2(core=core) as (_, microscope):
        real = core.getProperty
        listed: set[tuple[str, str]] = set()

        def fails_the_second_read_of_tolerance(device: str, name: str) -> str:
            # The listing reads every property once, the line reads Tolerance again.
            if (device, name) == ("ZDrive", "Tolerance"):
                if (device, name) in listed:
                    raise RuntimeError("ZDrive: Tolerance is busy\nsecond line")
                listed.add((device, name))
            return real(device, name)

        core.getProperty = fails_the_second_read_of_tolerance  # type: ignore[method-assign]
        try:
            lines = _drive_settings_lines(microscope)
        finally:
            del core.getProperty
    assert lines[0].startswith("focus ZDrive: Speed 2.50, Tolerance ? (")
    assert "Tolerance is busy" in lines[0]
    assert "second line" not in lines[0]  # one line, whatever the adapter wrote
    assert lines[1] == "xy stage XYStage: Speed 25.00, Tolerance 0.000"


def test_a_stand_without_a_xy_stage_prints_only_the_focus_line() -> None:
    core = _with_drive_settings(ti2_core())
    core._slots["xy_stage"] = ""
    del core._xy["XYStage"]
    del core._devices["XYStage"]
    with ti2(core=core) as (_, microscope):
        assert _drive_settings_lines(microscope) == [
            "focus ZDrive: Speed 2.50, Tolerance 0.000"
        ]
