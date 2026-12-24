"""What ``FakeCore`` does, without Micro-Manager (design §8, #9).

The fake is only useful if it fails the way MMCore fails: the messages
asserted here are the demo's, measured 2026-10-01. ``test_fake_core_demo.py``
keeps its inventory equal to the demo's.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, cast

import numpy as np
import pytest
from pymmcore_plus import DeviceType
from test_mm_channels import ti2_core

from smc.hardware import Microscope
from smc.hardware.backends.mm import as_hardware_errors
from smc.hardware.capabilities import Camera, Shutter, XYStage, ZStage
from smc.hardware.errors import DeviceTimeoutError, HardwareError
from smc.hardware.profile import MicroManagerSection, Profile
from smc.testing import FakeCore, FakeDevice, FakeProperty

if TYPE_CHECKING:
    from pymmcore_plus import CMMCorePlus


@contextmanager
def _facade(core: FakeCore, profile: Profile | None = None) -> Iterator[Microscope]:
    """A facade over ``core``, with the log cleared after building it."""
    microscope = Microscope.from_core(
        cast("CMMCorePlus", core), profile or Profile.demo()
    )
    core.log.clear()
    try:
        yield microscope
    finally:
        microscope.close()


def _raises_exactly(message: str) -> Any:
    """``pytest.raises`` for a ``RuntimeError`` whose whole message is ``message`` (FM-45)."""
    return pytest.raises(RuntimeError, match=f"^{re.escape(message)}$")


def test_fake_core_records_every_mutation() -> None:
    core = FakeCore.demo_like()
    with _facade(core) as microscope:
        microscope.require(XYStage).move_to_um(20, -10)
        microscope.require(Camera).set_exposure_ms(20)
        microscope.require(Shutter).set_open(True)
        assert core.log == [
            "setXYPosition('XY', 20.0, -10.0)",
            "setExposure(20.0)",
            "setShutterOpen('White Light Shutter', True)",
        ]


def test_building_a_facade_logs_the_timeout() -> None:
    core = FakeCore.demo_like()
    Microscope.from_core(cast("CMMCorePlus", core), Profile.demo())
    assert core.log == ["setTimeoutMs(60000)"]


def test_fake_core_does_not_log_reads() -> None:
    core = FakeCore.demo_like()
    with _facade(core) as microscope:
        microscope.state()
        microscope.require(XYStage).position_um()
        microscope.require(XYStage).is_busy()
        microscope.require(ZStage).position_um()
        microscope.require(Camera).pixel_size_um()
        microscope.require(Shutter).is_open()
        core.getLoadedDevices()
        core.getDevicePropertyNames("Camera")
        core.getProperty("Camera", "Binning")
        core.getAllowedPropertyValues("Camera", "Binning")
        core.isPropertyReadOnly("Camera", "Binning")
        core.getStateLabels("Objective")
        core.getStateLabel("Objective")
        core.getState("Objective")
        core.getShutterOpen("White Light Shutter")
        core.isContinuousFocusEnabled()
        core.getTimeoutMs()
        assert core.log == []


def test_fake_busy_device_times_out() -> None:
    # FM-17: a stuck device; the move gives up at the core timeout and stops it.
    core = FakeCore.demo_like()
    core.busy_devices = {"Z"}
    profile = Profile.demo().model_copy(
        update={"micromanager": MicroManagerSection(config="", device_timeout_ms=200)}
    )
    with _facade(core, profile) as microscope:
        with pytest.raises(DeviceTimeoutError):
            microscope.require(ZStage).move_to_um(-1.0)
        assert core.log == ["setPosition('Z', -1.0)", "stop('Z')"]
        # A stuck device stays stuck: stop() does not clear it.
        assert core.deviceBusy("Z")


def test_a_refused_stop_raises_the_ti2_text_and_leaves_the_device_busy() -> None:
    # m2 §11.8: the Ti2-E's answer to every stop of its stages (#208).
    core = FakeCore.demo_like()
    core.stop_refused = {"XY"}
    core.busy_devices = {"XY"}
    with _raises_exactly('Error in device "XY": Unsupported device command (11)'):
        core.stop("XY")
    # Logged before it raised, and the move goes on.
    assert core.log == ["stop('XY')"]
    assert core.deviceBusy("XY")
    # A fresh error each time: one kept would hold the fake's frames (FM-98).
    errors = []
    for _ in range(2):
        with pytest.raises(RuntimeError) as caught:
            core.stop("XY")
        errors.append(caught.value)
    assert errors[0] is not errors[1]
    # Another stage still takes its stop.
    core.stop("Z")
    # Through the layer's translator, the text the Executor sees.
    with pytest.raises(HardwareError) as translated:
        as_hardware_errors(cast("CMMCorePlus", core), "xy_stage").stop("XY")
    assert str(translated.value).startswith(
        "xy_stage: stop('XY') failed (Error in device \"XY\": Unsupported device "
        "command (11))"
    )


def test_fake_failing_device_raises_on_every_call_naming_it() -> None:
    core = FakeCore.demo_like()
    boom = RuntimeError("Z: no answer")
    core.failing["Z"] = boom
    calls = [
        lambda: core.getPosition("Z"),
        lambda: core.setPosition("Z", 1.0),
        lambda: core.deviceBusy("Z"),
        lambda: core.stop("Z"),
        lambda: core.getDeviceType("Z"),
        lambda: core.getDeviceName("Z"),
        lambda: core.getDevicePropertyNames("Z"),
        lambda: core.getProperty("Z", "Name"),
        lambda: core.isPropertyReadOnly("Z", "Name"),
        # The focus slot's device, reached without naming it.
        lambda: core.getPosition(),
    ]
    for call in calls:
        with pytest.raises(RuntimeError) as caught:
            call()
        assert caught.value is boom
    # Another device still answers.
    assert core.getXYPosition("XY") == [0.0, 0.0]


def test_fake_failing_camera_raises_from_the_current_camera_calls() -> None:
    core = FakeCore.demo_like()
    boom = RuntimeError("camera: no answer")
    core.failing["Camera"] = boom
    calls = [
        core.snapImage,
        core.getImage,
        core.getExposure,
        lambda: core.setExposure(5.0),
        core.getImageHeight,
        core.getImageWidth,
        core.getImageBitDepth,
        core.getPixelSizeUm,
    ]
    for call in calls:
        with pytest.raises(RuntimeError) as caught:
            call()
        assert caught.value is boom


def test_fake_unknown_label_raises_like_mmcore() -> None:
    core = FakeCore.demo_like()
    with _raises_exactly('No device with label "Nope"'):
        core.getDeviceType("Nope")
    with _raises_exactly('No device with label "Nope"'):
        core.getPosition("Nope")
    with _raises_exactly('Cannot get value of property "Nope"'):
        core.getProperty("Camera", "Nope")


def test_fake_wrong_device_type_raises_like_mmcore() -> None:
    core = FakeCore.demo_like()
    with _raises_exactly(
        'Device "XY" is of the wrong type for the requested operation'
    ):
        core.getPosition("XY")
    with _raises_exactly('Cannot stop "Camera": not a stage'):
        core.stop("Camera")


def test_fake_read_only_set_is_ignored_like_mmcore() -> None:
    core = FakeCore.demo_like()
    core.setProperty("Camera", "CameraName", "smc-contract")
    assert core.getProperty("Camera", "CameraName") == "DemoCamera-MultiMode"
    assert core.log == ["setProperty('Camera', 'CameraName', 'smc-contract')"]


def test_fake_disallowed_value_raises_like_mmcore() -> None:
    core = FakeCore.demo_like()
    with _raises_exactly('Cannot set property "Binning" to "3"'):
        core.setProperty("Camera", "Binning", "3")
    assert core.getProperty("Camera", "Binning") == "1"
    with _raises_exactly('Cannot set property "Exposure" to "20000"'):
        core.setProperty("Camera", "Exposure", "20000")


def test_fake_z_move_disables_continuous_focus() -> None:
    # FM-12: moving the Z drive switches PFS off on the Nikon stands. On the
    # core directly: the facade's Z move engages it again (m2 §3.4).
    core = FakeCore.demo_like()
    core.enableContinuousFocus(True)
    core.setPosition("Z", -1.0)
    assert core.isContinuousFocusEnabled() is False
    assert core.isContinuousFocusLocked() is False


def test_fake_z_move_keeps_continuous_focus_without_the_quirk() -> None:
    core = FakeCore.demo_like()
    core.quirk_z_move_disables_autofocus = False
    core.enableContinuousFocus(True)
    core.setPosition("Z", -1.0)
    assert core.isContinuousFocusEnabled() is True
    assert core.isContinuousFocusLocked() is True


def test_fake_quirk_applies_only_to_the_focus_device() -> None:
    focus = FakeDevice("Z", DeviceType.Stage)
    other = FakeDevice("Piezo", DeviceType.Stage)
    pfs = FakeDevice("PFS", DeviceType.AutoFocus)
    core = FakeCore([focus, other, pfs], focus="Z", autofocus="PFS")
    core.enableContinuousFocus(True)
    core.setPosition("Piezo", 1.0)
    assert core.isContinuousFocusEnabled() is True
    core.setPosition("Z", 1.0)
    assert core.isContinuousFocusEnabled() is False


def test_fake_frame_source_sees_the_stage_position() -> None:
    core = FakeCore.demo_like()
    seen: list[tuple[float, float, float]] = []
    frame = np.arange(6, dtype=np.uint16).reshape(2, 3)

    def source(x_um: float, y_um: float, z_um: float) -> np.ndarray:
        seen.append((x_um, y_um, z_um))
        return frame

    core.frame_source = source
    with _facade(core) as microscope:
        microscope.require(XYStage).move_to_um(20, -10)
        microscope.require(ZStage).move_to_um(-1)
        snapped = microscope.require(Camera).snap()
    assert seen == [(20.0, -10.0, -1.0)]
    assert snapped is frame


@pytest.mark.parametrize(
    ("bit_depth", "dtype"),
    [(8, np.uint8), (12, np.uint16), (16, np.uint16), (32, np.uint32)],
)
def test_fake_default_frame_matches_image_shape_and_bit_depth(
    bit_depth: int, dtype: type
) -> None:
    core = FakeCore.demo_like()
    core.image_shape = (4, 6)
    core.bit_depth = bit_depth
    core.snapImage()
    frame = core.getImage()
    assert frame.shape == (4, 6)
    assert frame.dtype == dtype
    assert not frame.any()


def test_fake_get_image_before_any_snap_raises_like_mmcore() -> None:
    core = FakeCore.demo_like()
    with _raises_exactly("Issue snapImage before getImage."):
        core.getImage()


def test_fake_state_and_label_properties_agree() -> None:
    core = FakeCore.demo_like()
    assert core.getState("Objective") == 1
    assert core.getStateLabel("Objective") == "Nikon 10X S Fluor"
    core.setState("Objective", 3)
    assert core.getStateLabel("Objective") == "Nikon 20X Plan Fluor ELWD"
    assert core.getProperty("Objective", "State") == "3"
    assert core.getProperty("Objective", "Label") == "Nikon 20X Plan Fluor ELWD"
    core.setProperty("Objective", "Label", "Nikon 40X Plan Fluor ELWD")
    assert core.getState("Objective") == 0
    assert core.getProperty("Objective", "State") == "0"
    core.setProperty("Objective", "State", "2")
    assert core.getStateLabel("Objective") == "Objective-2"


def test_fake_state_out_of_range_raises_and_keeps_the_position() -> None:
    core = FakeCore.demo_like()
    with _raises_exactly(
        'Error in device "Objective": (Error message unavailable) (103)'
    ):
        core.setState("Objective", 99)
    with _raises_exactly('Cannot set property "Label" to "Nope"'):
        core.setProperty("Objective", "Label", "Nope")
    assert core.getState("Objective") == 1


def test_fake_exposure_is_the_camera_exposure_property() -> None:
    core = FakeCore.demo_like()
    core.setExposure(20)
    assert core.getProperty("Camera", "Exposure") == "20.0000"
    core.setProperty("Camera", "Exposure", "12.5")
    assert core.getExposure() == 12.5
    assert core.getProperty("Camera", "Exposure") == "12.5000"


def test_fake_unload_device_clears_its_slot() -> None:
    core = FakeCore.demo_like()
    core.unloadDevice("White Light Shutter")
    assert core.getShutterDevice() == ""
    assert "White Light Shutter" not in core.getLoadedDevices()
    with _raises_exactly('No device with label "White Light Shutter"'):
        core.getShutterOpen("White Light Shutter")
    core.unloadAllDevices()
    core.unloadAllDevices()
    assert core.getLoadedDevices() == ("Core",)
    assert core.getCameraDevice() == core.getXYStageDevice() == ""
    assert core.getFocusDevice() == core.getAutoFocusDevice() == ""


def test_fake_slot_naming_no_device_is_refused() -> None:
    with pytest.raises(ValueError, match="camera='Cam' names no loaded device"):
        FakeCore([], camera="Cam")
    # A device of the wrong type does not fill a slot either.
    with pytest.raises(ValueError, match="focus='XY' names no loaded device"):
        FakeCore([FakeDevice("XY", DeviceType.XYStage)], focus="XY")


def test_fake_slot_setter_refuses_a_device_of_another_type_like_pymmcore() -> None:
    core = FakeCore.demo_like()
    with pytest.raises(
        ValueError, match=r'^Cannot set Core property Camera to invalid value "XY"$'
    ):
        core.setCameraDevice("XY")
    core.setCameraDevice("")
    assert core.getCameraDevice() == ""


def test_fake_device_without_state_properties_gets_them() -> None:
    wheel = FakeDevice("Wheel", DeviceType.State, state_labels=("A", "B"))
    camera = FakeDevice(
        "Cam", DeviceType.Camera, properties={"Gain": FakeProperty("1")}
    )
    core = FakeCore([wheel, camera], camera="Cam")
    assert core.getStateLabel("Wheel") == "A"
    core.setState("Wheel", 1)
    assert core.getProperty("Wheel", "Label") == "B"
    assert core.getExposure() == 10.0


# --- continuous focus (m2 §3.12) ---------------------------------------------


def _two_autofocus_devices() -> FakeCore:
    return FakeCore(
        [
            FakeDevice("Z", DeviceType.Stage),
            FakeDevice("PFS", DeviceType.AutoFocus),
            FakeDevice("PFS2", DeviceType.AutoFocus),
        ],
        focus="Z",
        autofocus="PFS",
    )


def test_autofocus_offset_round_trips_and_is_logged() -> None:
    core = _two_autofocus_devices()
    assert core.getAutoFocusOffset() == 0.0
    core.setAutoFocusOffset(12.5)
    assert core.getAutoFocusOffset() == 12.5
    assert core.log == ["setAutoFocusOffset(12.5)"]
    # It acts on the slot's device: another AutoFocus device keeps its own.
    core.setAutoFocusDevice("PFS2")
    assert core.getAutoFocusOffset() == 0.0
    core.enableContinuousFocus(True)
    core.setAutoFocusDevice("PFS")
    assert core.isContinuousFocusEnabled() is False
    # An offset moves nothing (measured on the demo).
    assert core.getPosition("Z") == 0.0


def test_empty_autofocus_slot_raises_as_measured() -> None:
    core = _two_autofocus_devices()
    core.setAutoFocusDevice("")
    core.log.clear()
    with _raises_exactly("Auto-focus focus device not defined."):
        core.enableContinuousFocus(True)
    core.enableContinuousFocus(False)  # measured: no error
    assert core.isContinuousFocusEnabled() is False
    assert core.isContinuousFocusLocked() is False
    with _raises_exactly("Error (code 43)"):
        core.getAutoFocusOffset()
    with _raises_exactly("Error (code 43)"):
        core.setAutoFocusOffset(1.0)
    # Logged even when it then raises, as every mutation is.
    assert core.log == [
        "enableContinuousFocus(True)",
        "enableContinuousFocus(False)",
        "setAutoFocusOffset(1.0)",
    ]


def test_failing_autofocus_label_reaches_the_continuous_focus_calls() -> None:
    core = _two_autofocus_devices()
    boom = RuntimeError("PFS: no answer")
    core.failing["PFS"] = boom
    calls = [
        lambda: core.enableContinuousFocus(True),
        lambda: core.enableContinuousFocus(False),
        core.isContinuousFocusEnabled,
        core.isContinuousFocusLocked,
        core.getAutoFocusOffset,
        lambda: core.setAutoFocusOffset(1.0),
        lambda: core.deviceBusy("PFS"),
    ]
    for call in calls:
        with pytest.raises(RuntimeError) as caught:
            call()
        assert caught.value is boom
    # The slot's device, not any AutoFocus device: PFS2 answers once named.
    core.setAutoFocusDevice("PFS2")
    assert core.isContinuousFocusEnabled() is False


def test_autofocus_lockable_false_never_locks() -> None:
    core = _two_autofocus_devices()
    core.autofocus_lockable = False
    core.enableContinuousFocus(True)
    assert core.isContinuousFocusEnabled() is True
    assert core.isContinuousFocusLocked() is False
    core.autofocus_lockable = True
    assert core.isContinuousFocusLocked() is True
    core.enableContinuousFocus(False)
    assert core.isContinuousFocusLocked() is False


def test_the_autofocus_drives_the_focus_device_after_the_reads_set() -> None:
    # Run 1 (#205): locked read True, then Z jumped to the offset's plane.
    core = _two_autofocus_devices()
    core.setPosition("Z", 10.0)
    core.autofocus_target_um = lambda: 245.0
    core.autofocus_drive_after_reads = 2
    core.enableContinuousFocus(True)
    assert [core.isContinuousFocusLocked() for _ in range(2)] == [True, True]
    assert core.getPosition("Z") == 10.0
    assert core.isContinuousFocusLocked() is True
    assert core.getPosition("Z") == 245.0
    # The count restarts at each switch-on from off, not at one sent while on.
    core.setPosition("Z", 10.0)  # the quirk switches it off
    core.enableContinuousFocus(True)
    core.isContinuousFocusLocked()
    core.enableContinuousFocus(True)
    core.isContinuousFocusLocked()
    assert core.getPosition("Z") == 10.0
    core.isContinuousFocusLocked()
    assert core.getPosition("Z") == 245.0
    # Off, or on and not locked, it moves nothing.
    core.setPosition("Z", 10.0)
    core.isContinuousFocusLocked()
    core.autofocus_lockable = False
    core.enableContinuousFocus(True)
    for _ in range(4):
        core.isContinuousFocusLocked()
    assert core.getPosition("Z") == 10.0


def test_the_autofocus_drive_leaves_the_autofocus_on() -> None:
    # Set on the store: a setPosition would trip the quirk and switch it off.
    core = _two_autofocus_devices()
    core.autofocus_target_um = lambda: 245.0
    core.enableContinuousFocus(True)
    core.log.clear()
    assert core.isContinuousFocusLocked() is True
    assert core.getPosition("Z") == 245.0
    assert core.isContinuousFocusEnabled() is True
    assert core.log == []


def test_unloading_the_autofocus_empties_its_slot() -> None:
    core = _two_autofocus_devices()
    core.enableContinuousFocus(True)
    core.unloadDevice("PFS")
    assert core.getAutoFocusDevice() == ""
    assert core.isContinuousFocusEnabled() is False


# --- a device that holds whole units (m2 §3.12, FM-119) ----------------------


def _core_with_offset_devices() -> FakeCore:
    return FakeCore(
        [
            FakeDevice("Z", DeviceType.Stage),
            FakeDevice("Off", DeviceType.Stage),
            FakeDevice("PFS", DeviceType.AutoFocus),
        ],
        focus="Z",
        autofocus="PFS",
    )


def test_hold_whole_units_truncates_a_stage_and_an_autofocus_offset() -> None:
    # The Ti2-E's PFSOffset (#207): 7927.5 reads 7927, 7925.75 lands on 7925.
    core = _core_with_offset_devices()
    core.hold_whole_units("Off")
    core.hold_whole_units("PFS")
    core.setPosition("Off", 7925.75)
    core.setAutoFocusOffset(7927.5)
    assert core.getPosition("Off") == 7925.0
    assert core.getAutoFocusOffset() == 7927.0
    # A float still, as MMCore's reads are: 7925 == 7925.0 would pass an int.
    assert isinstance(core.getPosition("Off"), float)
    assert isinstance(core.getAutoFocusOffset(), float)
    # The log keeps what the caller sent: the layer's call, not the device's reading.
    assert core.log == ["setPosition('Off', 7925.75)", "setAutoFocusOffset(7927.5)"]
    # A device that was not asked keeps its fraction.
    core.setPosition("Z", 12.5)
    assert core.getPosition("Z") == 12.5


def test_hold_whole_units_truncates_towards_zero_and_stores_what_is_not_finite() -> (
    None
):
    core = _core_with_offset_devices()
    core.hold_whole_units("Off")
    for sent, held in [(-0.75, 0.0), (-7925.75, -7925.0), (3.0, 3.0), (0.99, 0.0)]:
        core.setPosition("Off", sent)
        assert core.getPosition("Off") == held
    core.setPosition("Off", float("inf"))
    assert core.getPosition("Off") == float("inf")
    core.setPosition("Off", float("nan"))
    assert math.isnan(core.getPosition("Off"))


def test_hold_whole_units_names_a_missing_or_mistyped_device() -> None:
    # A misspelled label must fail the test, not build a stand that holds fractions.
    core = FakeCore.demo_like()
    for label in ("Zed", "Camera"):
        with pytest.raises(
            ValueError, match=f"{label!r} names no loaded Stage or AutoFocus"
        ):
            core.hold_whole_units(label)
    core.hold_whole_units("Z")  # a loaded Stage is accepted


# --- State labels and config groups (m2 §8.8) -------------------------------


def test_set_state_label_moves_the_turret_and_refuses_an_unknown_label() -> None:
    core = FakeCore.demo_like()
    core.setStateLabel("Objective", "Nikon 20X Plan Fluor ELWD")
    assert (core.getState("Objective"), core.getStateLabel("Objective")) == (
        3,
        "Nikon 20X Plan Fluor ELWD",
    )
    with _raises_exactly(
        'Error in device "Objective": Label not defined (10).  Available Labels: '
        "('Nikon 40X Plan Fluor ELWD', 'Nikon 10X S Fluor', 'Objective-2', "
        "'Nikon 20X Plan Fluor ELWD', 'Objective-4', 'Objective-5')"
    ):
        core.setStateLabel("Objective", "Nope")
    assert core.getState("Objective") == 3
    assert core.log == [
        "setStateLabel('Objective', 'Nikon 20X Plan Fluor ELWD')",
        "setStateLabel('Objective', 'Nope')",
    ]


def test_define_config_merges_into_a_preset_and_creates_the_group() -> None:
    # Measured: a redefinition keeps the settings it does not name, so a
    # replacement must delete first (m2 §8.1).
    core = FakeCore.demo_like()
    core.defineConfig("Channel", "DAPI", "Excitation", "Label", "Chroma-HQ480")
    core.defineConfig("Channel", "DAPI", "Ghost", "Prop", 1)
    assert core.getConfigData("Channel", "DAPI") == (
        ("Dichroic", "Label", "400DCLP"),
        ("Emission", "Label", "Chroma-HQ620"),
        ("Excitation", "Label", "Chroma-HQ480"),
        ("Core", "Shutter", "White Light Shutter"),
        ("Ghost", "Prop", "1"),
    )
    core.defineConfig("New", "a", "Camera", "Exposure", "10")
    assert "New" in core.getAvailableConfigGroups()
    assert core.getAvailableConfigs("New") == ("a",)


def test_delete_config_names_the_group_and_leaves_it_in_place() -> None:
    core = FakeCore.demo_like()
    with pytest.raises(
        ValueError, match=r'^Configuration group "Channel" does not exist$'
    ):
        core.deleteConfig("Channel", "Nope")
    for name in core.getAvailableConfigs("Objective"):
        core.deleteConfig("Objective", name)
    assert "Objective" in core.getAvailableConfigGroups()
    assert core.getAvailableConfigs("Objective") == ()
    assert core.getAvailableConfigs("Nope") == ()


def test_set_config_applies_each_setting_and_moves_the_shutter_slot() -> None:
    core = FakeCore.demo_like()
    core.setConfig("Channel-Multiband", "FITC")
    assert core.getStateLabel("LED") == "470nm"
    assert core.getStateLabel("Excitation") == "Empty"
    assert core.getShutterDevice() == "LED Shutter"
    assert core.log == ["setConfig('Channel-Multiband', 'FITC')"]
    with pytest.raises(
        ValueError,
        match=r'^Preset "Nope" of configuration group "Channel" does not exist$',
    ):
        core.setConfig("Channel", "Nope")
    core.defineConfig("Channel", "Ghosted", "Ghost", "Prop", "1")
    with _raises_exactly('No device with label "Ghost"'):
        core.setConfig("Channel", "Ghosted")


def test_get_config_data_of_a_missing_preset_raises_the_measured_error() -> None:
    core = FakeCore.demo_like()
    with pytest.raises(
        ValueError,
        match=r'^Configuration group "Channel" or its preset "Nope" does not exist$',
    ):
        core.getConfigData("Channel", "Nope")


def test_the_channel_group_takes_only_an_existing_group() -> None:
    core = FakeCore.demo_like()
    assert core.getChannelGroup() == "Channel"
    with pytest.raises(
        ValueError,
        match=r'^Cannot set Core property ChannelGroup to invalid value "Nope"$',
    ):
        core.setChannelGroup("Nope")
    core.setChannelGroup("")
    assert core.getChannelGroup() == ""
    core.setChannelGroup("Channel-Multiband")
    assert core.getChannelGroup() == "Channel-Multiband"


# --- The magnification factor (m2 §8.10) ------------------------------------


def _magnifier(label: str) -> FakeDevice:
    return FakeDevice(label, DeviceType.Magnifier, library="FakeCore", name=label)


def test_magnification_factor_is_the_product_of_the_magnifiers() -> None:
    assert FakeCore.demo_like().getMagnificationFactor() == 1.0
    core = FakeCore.demo_like(extra_devices=[_magnifier("A"), _magnifier("B")])
    # A magnifier with no entry reads 1.0, as the product of none does.
    assert core.getMagnificationFactor() == 1.0
    core.magnification = {"A": 1.5, "B": 2.0}
    assert core.getMagnificationFactor() == 3.0
    # Only a Magnifier counts: an entry for the camera is ignored.
    core.magnification["Camera"] = 7.0
    assert core.getMagnificationFactor() == 3.0
    # An entry for a label that is not loaded is ignored as well.
    core.magnification["Nowhere"] = 7.0
    assert core.getMagnificationFactor() == 3.0


@pytest.mark.parametrize(
    "label", ["Camera", "Z", "XY", "Objective", "White Light Shutter"]
)
def test_only_a_magnifier_counts_in_the_factor(label: str) -> None:
    # One device of every other type the demo has: a magnification entry for it
    # does not scale the factor, and its failing entry does not reach the call.
    core = FakeCore.demo_like(extra_devices=[_magnifier("A")])
    core.magnification = {"A": 1.5, label: 7.0}
    core.failing[label] = RuntimeError(f"{label}: no answer")
    assert core.getMagnificationFactor() == 1.5


def test_demo_like_appends_its_extra_devices_after_the_demos_own() -> None:
    plain = FakeCore.demo_like().getLoadedDevices()
    core = FakeCore.demo_like(extra_devices=[_magnifier("A")])
    assert core.getLoadedDevices() == (*plain[:-1], "A", "Core")
    assert core.getDeviceType("A") == DeviceType.Magnifier


def test_a_failing_magnifier_raises_its_entry_from_the_factor_call() -> None:
    core = FakeCore.demo_like(extra_devices=[_magnifier("A"), _magnifier("B")])
    boom = RuntimeError("A: no answer")
    core.failing["A"] = boom
    with pytest.raises(RuntimeError) as caught:
        core.getMagnificationFactor()
    assert caught.value is boom
    # The entry of a device that is not a Magnifier does not reach the call.
    del core.failing["A"]
    core.failing["Camera"] = boom
    assert core.getMagnificationFactor() == 1.0


# --- the two quirks of the Ti2-E (m2 §8.11 D6, #330) ---------------------------

FOUR, TEN = "1-Plan Fluor 4x", "2-Plan Fluor 10x"


def _lamp_reads(core: FakeCore, count: int) -> list[str]:
    return [core.getProperty("DiaLamp", "Intensity") for _ in range(count)]


def test_make_reads_stale_returns_the_previous_value_for_that_many_reads_then_the_new_one() -> (
    None
):
    # The Ti2-E's DiaLamp read 210 nine milliseconds after a set of 501 (#330).
    core = ti2_core()
    core.make_reads_stale("DiaLamp", "Intensity", reads=3)
    core.setProperty("DiaLamp", "Intensity", 210)
    assert _lamp_reads(core, 5) == ["501", "501", "501", "210", "210"]


def test_a_write_of_the_value_already_held_leaves_nothing_stale() -> None:
    core = ti2_core()
    core.make_reads_stale("DiaLamp", "Intensity", reads=3)
    core.setProperty("DiaLamp", "Intensity", 501)
    assert _lamp_reads(core, 2) == ["501", "501"]
    # A write of the value it holds also ends what an earlier write left stale.
    core.setProperty("DiaLamp", "Intensity", 210)
    assert _lamp_reads(core, 1) == ["501"]
    core.setProperty("DiaLamp", "Intensity", 210)
    assert _lamp_reads(core, 2) == ["210", "210"]


def test_each_write_restarts_the_stale_count() -> None:
    core = ti2_core()
    core.make_reads_stale("DiaLamp", "Intensity", reads=3)
    core.setProperty("DiaLamp", "Intensity", 210)
    assert _lamp_reads(core, 1) == ["501"]
    core.setProperty("DiaLamp", "Intensity", 300)
    # What was held before the second write is 210, not the 501 of the first.
    assert _lamp_reads(core, 5) == ["210", "210", "210", "300", "300"]


@pytest.mark.parametrize(
    ("device", "prop", "write", "read", "before", "after"),
    [
        pytest.param(
            "Nosepiece",
            "Label",
            lambda core: core.setStateLabel("Nosepiece", FOUR),
            lambda core: core.getStateLabel("Nosepiece"),
            TEN,
            FOUR,
            id="Label",
        ),
        pytest.param(
            "Nosepiece",
            "State",
            lambda core: core.setState("Nosepiece", 0),
            lambda core: core.getState("Nosepiece"),
            1,
            0,
            id="State",
        ),
        pytest.param(
            "Camera-1",
            "Exposure",
            lambda core: core.setExposure(20.0),
            lambda core: core.getExposure(),
            10.0,
            20.0,
            id="Exposure",
        ),
    ],
)
def test_stale_reads_cover_the_dedicated_calls_of_the_same_store(
    device: str,
    prop: str,
    write: Callable[[FakeCore], None],
    read: Callable[[FakeCore], object],
    before: object,
    after: object,
) -> None:
    core = ti2_core()
    core.make_reads_stale(device, prop, reads=2)
    write(core)
    assert [read(core) for _ in range(4)] == [before, before, after, after]


@pytest.mark.parametrize(
    ("device", "prop", "write", "before", "after"),
    [
        pytest.param(
            "DiaLamp",
            "Intensity",
            lambda core: core.setProperty("DiaLamp", "Intensity", 210),
            "501",
            "210",
            id="setProperty",
        ),
        pytest.param(
            "DiaLamp",
            "Intensity",
            lambda core: core.setConfig("Channel", "BF"),
            "501",
            "210",
            id="setConfig",
        ),
        pytest.param(
            "Nosepiece",
            "State",
            lambda core: core.setState("Nosepiece", 0),
            "1",
            "0",
            id="setState",
        ),
        pytest.param(
            "Nosepiece",
            "Label",
            lambda core: core.setStateLabel("Nosepiece", FOUR),
            TEN,
            FOUR,
            id="setStateLabel",
        ),
        pytest.param(
            "Nosepiece",
            "Label",
            lambda core: core.setProperty("Nosepiece", "Label", FOUR),
            TEN,
            FOUR,
            id="setProperty-on-a-State-device",
        ),
        pytest.param(
            "Camera-1",
            "Exposure",
            lambda core: core.setExposure(20.0),
            "10.0000",
            "20.0000",
            id="setExposure",
        ),
    ],
)
def test_every_path_that_writes_a_property_restarts_the_stale_count(
    device: str,
    prop: str,
    write: Callable[[FakeCore], None],
    before: str,
    after: str,
) -> None:
    core = ti2_core()
    core.make_reads_stale(device, prop, reads=1)
    write(core)
    assert [core.getProperty(device, prop) for _ in range(3)] == [before, after, after]


def test_a_property_that_was_not_made_stale_reads_fresh() -> None:
    core = ti2_core()
    core.make_reads_stale("Nosepiece", "Label", reads=3)
    core.setProperty("DiaLamp", "Intensity", 210)
    assert _lamp_reads(core, 1) == ["210"]


def test_make_reads_stale_refuses_a_misspelt_device_a_missing_or_read_only_property_and_zero_reads() -> (
    None
):
    # FM-119: a misspelt label would build a stand that reads fresh, and a test
    # that passes whatever the layer does.
    core = FakeCore.demo_like()
    refusals = [
        ("Camera", "Exposure", 0, "make_reads_stale: reads must be at least 1, got 0"),
        (
            "Camera",
            "Exposure",
            -2,
            "make_reads_stale: reads must be at least 1, got -2",
        ),
        ("Camra", "Exposure", 1, "make_reads_stale: no device 'Camra' is loaded"),
        ("Core", "Camera", 1, "make_reads_stale: no device 'Core' is loaded"),
        (
            "Camera",
            "Exposur",
            1,
            "make_reads_stale: device 'Camera' has no property 'Exposur'",
        ),
        (
            "Camera",
            "CameraName",
            1,
            "make_reads_stale: 'Camera' 'CameraName' is read-only, so a write never "
            "changes it and it is never stale",
        ),
    ]
    for device, prop, reads, message in refusals:
        with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
            core.make_reads_stale(device, prop, reads=reads)
    # None of the refusals registered anything.
    core.setExposure(20.0)
    assert core.getExposure() == 20.0


def test_a_stale_read_of_a_failing_device_raises_its_failure() -> None:
    core = ti2_core()
    core.make_reads_stale("DiaLamp", "Intensity", reads=2)
    core.setProperty("DiaLamp", "Intensity", 210)
    boom = RuntimeError("DiaLamp: no answer")
    core.failing["DiaLamp"] = boom
    with pytest.raises(RuntimeError) as caught:
        core.getProperty("DiaLamp", "Intensity")
    assert caught.value is boom
    core.failing.clear()
    # The failed read was no read of the lamp: both stale reads are still owed.
    assert _lamp_reads(core, 3) == ["501", "501", "210"]


# --- a stage's position read stale (session 6, F17, #622) ----------------------


def test_make_positions_stale_returns_the_previous_position_for_that_many_reads_then_the_new_one() -> (
    None
):
    # The Ti2-E's Z drive read the plane before once in 504 moves (F17).
    core = FakeCore.demo_like()
    core.make_positions_stale("Z", reads=2)
    core.setPosition("Z", 5.0)
    assert core.getPosition("Z") == 0.0
    assert core.getPosition() == 0.0  # the focus slot's device, named or not
    assert core.getPosition("Z") == 5.0
    assert core.getPosition() == 5.0
    # A set to the position already held leaves nothing stale.
    core.setPosition("Z", 5.0)
    assert [core.getPosition("Z"), core.getPosition()] == [5.0, 5.0]
    # A set to a new one is stale again, with the position held before it.
    core.setPosition("Z", 7.0)
    assert [core.getPosition("Z"), core.getPosition(), core.getPosition("Z")] == [
        5.0,
        5.0,
        7.0,
    ]


def test_each_stage_set_restarts_the_stale_position_count() -> None:
    core = FakeCore.demo_like()
    core.make_positions_stale("Z", reads=3)
    core.setPosition("Z", 5.0)
    assert core.getPosition("Z") == 0.0
    core.setPosition("Z", 9.0)
    # What was held before the second set is 5.0, not the 0.0 of the first.
    assert [core.getPosition("Z") for _ in range(4)] == [5.0, 5.0, 5.0, 9.0]
    # A set of the value it holds ends what an earlier set left stale.
    core.setPosition("Z", 1.0)
    assert core.getPosition("Z") == 9.0
    core.setPosition("Z", 1.0)
    assert core.getPosition("Z") == 1.0


def test_a_stage_not_made_stale_and_an_xy_stage_read_fresh() -> None:
    core = FakeCore.demo_like(
        [FakeDevice("Aux", DeviceType.Stage), FakeDevice("Other", DeviceType.Stage)]
    )
    core.make_positions_stale("Aux", reads=2)
    core.setPosition("Other", 3.0)
    core.setPosition("Z", 4.0)
    core.setXYPosition("XY", 1.0, 2.0)
    assert (core.getPosition("Other"), core.getPosition("Z")) == (3.0, 4.0)
    assert core.getXYPosition("XY") == [1.0, 2.0]
    core.setPosition("Aux", 6.0)
    assert core.getPosition("Aux") == 0.0


def test_a_stale_position_obeys_a_whole_unit_hold_and_a_turns_escape_first() -> None:
    core = FakeCore.demo_like(
        [FakeDevice("Turret", DeviceType.State, state_labels=("A", "B"), properties={})]
    )
    core.hold_whole_units("Z")
    core.make_positions_stale("Z", reads=1)
    # 0.4 is stored as 0, the position it already held: nothing is stale.
    core.setPosition("Z", 0.4)
    assert core.getPosition("Z") == 0.0
    core.setPosition("Z", 7.9)
    assert core.getPosition("Z") == 0.0
    assert core.getPosition("Z") == 7.0
    # A turn's escape is served before the stale read and costs none of them.
    core.move_z_on_turn("B", 2.0, escape_um=99.0, escape_reads=1)
    core.setPosition("Z", 9.0)
    core.setStateLabel("Turret", "B")
    assert [core.getPosition("Z") for _ in range(3)] == [99.0, 7.0, 11.0]


def test_a_stale_position_read_of_a_failing_device_raises_its_failure() -> None:
    core = FakeCore.demo_like()
    core.make_positions_stale("Z", reads=1)
    core.setPosition("Z", 5.0)
    boom = RuntimeError("Z: no answer")
    core.failing["Z"] = boom
    with pytest.raises(RuntimeError) as caught:
        core.getPosition("Z")
    assert caught.value is boom
    core.failing.clear()
    # The failed read was no read of the drive: its stale read is still owed.
    assert [core.getPosition("Z"), core.getPosition("Z")] == [0.0, 5.0]


def test_make_positions_stale_refuses_a_misspelt_label_an_xy_stage_and_zero_reads() -> (
    None
):
    core = FakeCore.demo_like()
    refusals = [
        ("Z", 0, "make_positions_stale: reads must be at least 1, got 0"),
        ("Z", -2, "make_positions_stale: reads must be at least 1, got -2"),
        ("ZZ", 1, "make_positions_stale: 'ZZ' names no loaded Stage device"),
        ("XY", 1, "make_positions_stale: 'XY' names no loaded Stage device"),
        ("Core", 1, "make_positions_stale: 'Core' names no loaded Stage device"),
    ]
    for label, reads, message in refusals:
        with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
            core.make_positions_stale(label, reads=reads)
    # None of the refusals registered anything.
    core.setPosition("Z", 5.0)
    assert core.getPosition("Z") == 5.0


# --- a stage's end read off its target (session 8, F5, F6, F21, #838) ------------


def test_make_landings_off_reads_off_for_its_reads_then_the_target() -> None:
    # The Ti2-E's end read lay 8 µm from the target and reached it later.
    core = FakeCore.demo_like()
    core.make_landings_off("Z", 8.0, reads=2)
    core.setPosition("Z", 100.0)
    assert core.getPosition("Z") == 108.0
    assert core.getPosition() == 108.0  # the focus slot's device, named or not
    assert core.getPosition("Z") == 100.0
    assert core.getPosition() == 100.0
    # Each set restarts the count, a set to the position already held included.
    core.setPosition("Z", 100.0)
    assert [core.getPosition("Z"), core.getPosition("Z"), core.getPosition("Z")] == [
        108.0,
        108.0,
        100.0,
    ]
    # A set that comes while reads are still owed starts the count again, with the
    # new target: one of the two owed reads was served (58), then 60 is set.
    core.setPosition("Z", 50.0)
    assert core.getPosition("Z") == 58.0
    core.setPosition("Z", 60.0)
    assert [core.getPosition("Z"), core.getPosition("Z"), core.getPosition("Z")] == [
        68.0,
        68.0,
        60.0,
    ]


def test_make_landings_off_with_no_count_reads_off_until_the_next_set() -> None:
    core = FakeCore.demo_like()
    core.make_landings_off("Z", -8.0, reads=None)
    core.setPosition("Z", 100.0)
    assert [core.getPosition("Z") for _ in range(50)] == [92.0] * 50
    # Only the next set restarts the offset, with the new target.
    core.setPosition("Z", 40.0)
    assert [core.getPosition("Z"), core.getPosition("Z")] == [32.0, 32.0]


def test_a_stage_not_made_off_and_an_xy_stage_read_on_target() -> None:
    core = FakeCore.demo_like([FakeDevice("Aux", DeviceType.Stage)])
    core.make_landings_off("Aux", 8.0, reads=1)
    core.setPosition("Z", 4.0)
    core.setXYPosition("XY", 1.0, 2.0)
    assert core.getPosition("Z") == 4.0
    assert core.getXYPosition("XY") == [1.0, 2.0]
    # Nothing is owed before the stage's first set.
    assert core.getPosition("Aux") == 0.0
    core.setPosition("Aux", 6.0)
    assert core.getPosition("Aux") == 14.0


def test_an_escape_and_a_stale_read_are_served_before_the_offset() -> None:
    core = FakeCore.demo_like(
        [FakeDevice("Turret", DeviceType.State, state_labels=("A", "B"), properties={})]
    )
    core.make_positions_stale("Z", reads=1)
    core.make_landings_off("Z", 8.0, reads=1)
    core.move_z_on_turn("B", 2.0, escape_um=99.0, escape_reads=1)
    core.setPosition("Z", 10.0)
    core.setStateLabel("Turret", "B")
    # The escape (99), the stale read (the 0.0 held before the set), the offset
    # read on the stored 12.0 (10 plus the turn's 2), then the stored position.
    assert [core.getPosition("Z") for _ in range(4)] == [99.0, 0.0, 20.0, 12.0]


def test_make_landings_off_obeys_a_whole_unit_hold_and_a_failing_read() -> None:
    core = FakeCore.demo_like()
    core.hold_whole_units("Z")
    core.make_landings_off("Z", 8.0, reads=1)
    core.setPosition("Z", 7.9)
    boom = RuntimeError("Z: no answer")
    core.failing["Z"] = boom
    with pytest.raises(RuntimeError) as caught:
        core.getPosition("Z")
    assert caught.value is boom
    core.failing.clear()
    # The failed read was no read of the drive: its off read is still owed, on
    # the stored 7.0.
    assert [core.getPosition("Z"), core.getPosition("Z")] == [15.0, 7.0]


def test_make_landings_off_refuses_a_label_that_is_no_stage() -> None:
    core = FakeCore.demo_like()
    refusals: list[tuple[str, float, int | None, str]] = [
        ("Z", 8.0, 0, "make_landings_off: reads must be at least 1 or None, got 0"),
        ("Z", 8.0, -1, "make_landings_off: reads must be at least 1 or None, got -1"),
        ("Z", math.nan, 1, "make_landings_off: offset_um must be a finite number"),
        ("Z", math.inf, 1, "make_landings_off: offset_um must be a finite number"),
        ("ZZ", 8.0, 1, "make_landings_off: 'ZZ' names no loaded Stage device"),
        ("XY", 8.0, 1, "make_landings_off: 'XY' names no loaded Stage device"),
        ("Core", 8.0, 1, "make_landings_off: 'Core' names no loaded Stage device"),
    ]
    for label, offset, reads, message in refusals:
        with pytest.raises(ValueError, match=re.escape(message)):
            core.make_landings_off(label, offset, reads=reads)
    # None of the refusals registered anything.
    core.setPosition("Z", 5.0)
    assert core.getPosition("Z") == 5.0


def test_make_landings_off_with_sets_reads_off_only_after_that_many_sets() -> None:
    # #1044: a test names the one move that misses; the moves after it land.
    core = FakeCore.demo_like()
    core.make_landings_off("Z", 8.0, reads=2, sets=2)
    core.setPosition("Z", 10.0)
    assert [core.getPosition("Z") for _ in range(3)] == [18.0, 18.0, 10.0]
    # The second set owes its reads too; one is served, then a third set comes.
    core.setPosition("Z", 20.0)
    assert core.getPosition("Z") == 28.0
    # The third set owes nothing, and the read still owed by the second is gone:
    # the device reads its target.
    core.setPosition("Z", 30.0)
    assert [core.getPosition("Z") for _ in range(3)] == [30.0, 30.0, 30.0]
    core.setPosition("Z", 40.0)
    assert core.getPosition("Z") == 40.0
    # Three sets owe them, each counted once: the fourth reads its target.
    core.make_landings_off("Z", -8.0, reads=1, sets=3)
    reads = []
    for target in (1.0, 2.0, 3.0, 4.0):
        core.setPosition("Z", target)
        reads.append(core.getPosition("Z"))
    assert reads == [-7.0, -6.0, -5.0, 4.0]


def test_make_landings_off_with_one_set_and_no_count_reads_off_until_the_next_set() -> (
    None
):
    core = FakeCore.demo_like()
    core.make_landings_off("Z", -8.0, reads=None, sets=1)
    core.setPosition("Z", 100.0)
    assert [core.getPosition("Z") for _ in range(5)] == [92.0] * 5
    core.setPosition("Z", 40.0)
    assert [core.getPosition("Z"), core.getPosition()] == [40.0, 40.0]


def test_make_landings_off_refuses_sets_below_one() -> None:
    core = FakeCore.demo_like()
    for sets in (0, -1, True, False):
        with pytest.raises(
            ValueError,
            match=re.escape(
                f"make_landings_off: sets must be at least 1 or None, got {sets!r}"
            ),
        ):
            core.make_landings_off("Z", 8.0, reads=1, sets=sets)
    # None of the refusals registered anything.
    core.setPosition("Z", 5.0)
    assert core.getPosition("Z") == 5.0


# --- how often: ``every`` on the two Z knobs (m1 §8, D4, #1066) ----------------------


def test_landings_off_every_third_set_reads_off_and_the_sets_between_read_their_target() -> (
    None
):
    # The Ti2-E's Z read off at the end of 19 moves of 163 (#838): one move in a few,
    # not every move (kept on every move, a sweep lands on no plane at all).
    core = FakeCore.demo_like()
    core.make_landings_off("Z", 8.0, reads=2, every=3)
    reads = []
    for target in range(1, 8):
        core.setPosition("Z", float(target))
        reads.append([core.getPosition("Z") for _ in range(3)])
    assert reads == [
        [1.0, 1.0, 1.0],
        [2.0, 2.0, 2.0],
        [11.0, 11.0, 3.0],  # the third set owes two off reads, then the target
        [4.0, 4.0, 4.0],
        [5.0, 5.0, 5.0],
        [14.0, 14.0, 6.0],  # the sixth set, again
        [7.0, 7.0, 7.0],
    ]


def test_landings_off_every_set_that_does_not_owe_clears_what_the_last_one_owed() -> (
    None
):
    core = FakeCore.demo_like()
    core.make_landings_off("Z", 8.0, reads=3, every=2)
    core.setPosition("Z", 10.0)
    core.setPosition("Z", 20.0)  # the second set owes three off reads
    assert core.getPosition("Z") == 28.0
    core.setPosition("Z", 30.0)  # the third owes none, and the two left are gone
    assert [core.getPosition("Z") for _ in range(3)] == [30.0, 30.0, 30.0]


def test_landings_off_every_counts_from_the_call_and_a_new_call_replaces_the_old() -> (
    None
):
    core = FakeCore.demo_like()
    core.setPosition("Z", 1.0)  # before the call: not counted
    core.setPosition("Z", 2.0)
    core.make_landings_off("Z", 8.0, reads=1, every=2)
    core.setPosition("Z", 3.0)
    assert core.getPosition("Z") == 3.0
    core.setPosition("Z", 4.0)
    assert core.getPosition("Z") == 12.0
    # A new call counts from itself, and one without ``every`` owes every set again.
    core.make_landings_off("Z", 8.0, reads=1, every=2)
    core.setPosition("Z", 5.0)
    assert core.getPosition("Z") == 5.0
    core.make_landings_off("Z", 8.0, reads=1)
    core.setPosition("Z", 6.0)
    assert core.getPosition("Z") == 14.0
    core.setPosition("Z", 7.0)
    assert core.getPosition("Z") == 15.0


def test_landings_off_every_one_owes_every_set_as_no_every_does() -> None:
    core = FakeCore.demo_like()
    core.make_landings_off("Z", 8.0, reads=1, every=1)
    for target in (1.0, 2.0, 3.0):
        core.setPosition("Z", target)
        assert [core.getPosition("Z"), core.getPosition("Z")] == [
            target + 8.0,
            target,
        ]


def test_positions_stale_every_second_set_reads_the_position_before_only_after_that_set() -> (
    None
):
    # One Z read in 504 moves gave the plane before (#622, F17).
    core = FakeCore.demo_like()
    core.make_positions_stale("Z", reads=1, every=2)
    core.setPosition("Z", 5.0)
    assert [core.getPosition("Z"), core.getPosition("Z")] == [5.0, 5.0]
    core.setPosition("Z", 9.0)  # the second set owes one stale read
    assert [core.getPosition("Z"), core.getPosition("Z")] == [5.0, 9.0]
    core.setPosition("Z", 11.0)
    assert [core.getPosition("Z"), core.getPosition("Z")] == [11.0, 11.0]
    core.setPosition("Z", 13.0)  # the fourth
    assert [core.getPosition("Z"), core.getPosition()] == [11.0, 13.0]


def test_positions_stale_every_set_that_does_not_owe_clears_what_the_last_one_owed() -> (
    None
):
    core = FakeCore.demo_like()
    core.make_positions_stale("Z", reads=3, every=2)
    core.setPosition("Z", 5.0)
    core.setPosition("Z", 9.0)  # owes three stale reads of 5.0
    assert core.getPosition("Z") == 5.0
    core.setPosition("Z", 1.0)  # owes none, and the two stale reads left are gone
    assert [core.getPosition("Z") for _ in range(3)] == [1.0, 1.0, 1.0]


def test_positions_stale_every_counts_a_set_that_changes_nothing() -> None:
    core = FakeCore.demo_like()
    core.make_positions_stale("Z", reads=1, every=2)
    core.setPosition("Z", 0.0)  # the first set: counted, and the position is the same
    core.setPosition("Z", 4.0)  # the second owes the plane before
    assert [core.getPosition("Z"), core.getPosition("Z")] == [0.0, 4.0]


def test_positions_stale_every_counts_from_the_call_and_a_new_call_replaces_the_old() -> (
    None
):
    core = FakeCore.demo_like()
    core.make_positions_stale("Z", reads=1, every=2)
    core.setPosition("Z", 5.0)
    core.setPosition("Z", 9.0)  # the second set owes one stale read
    assert [core.getPosition("Z"), core.getPosition("Z")] == [5.0, 9.0]
    # A new call counts from itself, and one without ``every`` owes every set again.
    core.make_positions_stale("Z", reads=1, every=2)
    core.setPosition("Z", 11.0)  # the first set since the call owes none
    assert [core.getPosition("Z"), core.getPosition("Z")] == [11.0, 11.0]
    core.make_positions_stale("Z", reads=1)
    core.setPosition("Z", 13.0)
    assert [core.getPosition("Z"), core.getPosition("Z")] == [11.0, 13.0]
    core.setPosition("Z", 15.0)
    assert [core.getPosition("Z"), core.getPosition("Z")] == [13.0, 15.0]


@pytest.mark.parametrize("every", [0, -1, True, False])
@pytest.mark.parametrize("knob", ["make_landings_off", "make_positions_stale"])
def test_every_below_one_or_a_bool_is_refused(knob: str, every: object) -> None:
    core = FakeCore.demo_like()
    calls: dict[str, Callable[[], None]] = {
        "make_landings_off": lambda: core.make_landings_off(
            "Z",
            8.0,
            reads=1,
            every=every,  # type: ignore[arg-type]
        ),
        "make_positions_stale": lambda: core.make_positions_stale(
            "Z",
            reads=1,
            every=every,  # type: ignore[arg-type]
        ),
    }
    message = f"{knob}: every must be at least 1 or None, got {every!r}"
    with pytest.raises(ValueError, match=re.escape(message)):
        calls[knob]()
    # Nothing was registered: every set reads its target.
    core.setPosition("Z", 5.0)
    assert core.getPosition("Z") == 5.0


def test_landings_off_refuses_every_with_sets() -> None:
    core = FakeCore.demo_like()
    with pytest.raises(
        ValueError, match=re.escape("make_landings_off: every and sets both bound")
    ):
        core.make_landings_off("Z", 8.0, reads=1, sets=2, every=3)
    core.setPosition("Z", 5.0)
    assert core.getPosition("Z") == 5.0


def _ti2_at(z_um: float) -> FakeCore:
    core = ti2_core()
    core.setPosition("ZDrive", z_um)
    core.log.clear()
    return core


def test_move_z_on_turn_adds_the_delta_and_serves_the_escape_for_that_many_reads() -> (
    None
):
    # Session 2: Z read 500.0 µm at the return of the turn, then 570.26, and
    # settled 8.7 µm above where it was (m2 §8.9).
    core = _ti2_at(561.52)
    core.move_z_on_turn(FOUR, 8.70, escape_um=500.0, escape_reads=3)
    assert core.getPosition("ZDrive") == 561.52  # nothing happens before the turn
    core.setStateLabel("Nosepiece", FOUR)
    assert core.getPosition("ZDrive") == 500.0
    assert core.getPosition() == 500.0  # the focus slot's device, named or not
    assert core.getPosition("ZDrive") == 500.0
    assert core.getPosition("ZDrive") == pytest.approx(570.22)
    assert core.getPosition("ZDrive") == pytest.approx(570.22)
    # The turn is no Z move that the layer sent: only the turn is logged.
    assert core.log == [f"setStateLabel('Nosepiece', {FOUR!r})"]


def test_the_escape_is_served_again_by_each_turn_that_moves_z() -> None:
    core = _ti2_at(561.52)
    core.move_z_on_turn(FOUR, 8.70, escape_um=500.0, escape_reads=2)
    core.move_z_on_turn(TEN, -8.70)
    core.setStateLabel("Nosepiece", FOUR)
    assert core.getPosition("ZDrive") == 500.0
    core.setStateLabel("Nosepiece", TEN)  # the escape of the 4x is dropped
    assert core.getPosition("ZDrive") == pytest.approx(561.52)
    core.setStateLabel("Nosepiece", FOUR)
    assert [core.getPosition("ZDrive") for _ in range(3)] == [
        500.0,
        500.0,
        pytest.approx(570.22),
    ]


def test_the_escape_is_served_for_the_focus_device_only() -> None:
    core = FakeCore(
        [
            FakeDevice("Z", DeviceType.Stage),
            FakeDevice("Piezo", DeviceType.Stage),
            FakeDevice("Nose", DeviceType.State, state_labels=("A", "B")),
        ],
        focus="Z",
    )
    core.move_z_on_turn("B", 1.0, escape_um=500.0, escape_reads=2)
    core.setStateLabel("Nose", "B")
    # Another stage reads its own position, and costs the focus device no escape.
    assert core.getPosition("Piezo") == 0.0
    assert core.getPosition("Z") == 500.0
    assert core.getPosition("Z") == 500.0
    assert core.getPosition("Z") == 1.0


def test_a_turn_to_the_position_it_is_at_moves_no_z_and_serves_no_escape() -> None:
    core = _ti2_at(561.52)  # the nosepiece starts at the 10x
    core.move_z_on_turn(TEN, -8.70, escape_um=500.0, escape_reads=2)
    core.setStateLabel("Nosepiece", TEN)
    core.setState("Nosepiece", 1)
    assert core.getPosition("ZDrive") == 561.52
    # A turn to a label nobody registered moves nothing either.
    core.setStateLabel("Nosepiece", FOUR)
    assert core.getPosition("ZDrive") == 561.52


def test_a_turn_moves_z_without_the_nikon_quirk_switching_the_autofocus_off() -> None:
    # FM-12: the stand switches PFS off itself in a real turn, and the layer's
    # own switch-off is what a test of it must see; the fake's Z move on a
    # turn is not a setPosition.
    core = _ti2_at(561.52)
    core.move_z_on_turn(FOUR, 8.70)
    core.enableContinuousFocus(True)
    core.setStateLabel("Nosepiece", FOUR)
    assert core.isContinuousFocusEnabled() is True
    assert core.getPosition("ZDrive") == pytest.approx(570.22)
    # A real Z move still trips the quirk.
    core.setPosition("ZDrive", 561.52)
    assert core.isContinuousFocusEnabled() is False


def test_move_z_on_turn_takes_the_turn_of_any_state_device_and_several_labels() -> None:
    core = _ti2_at(100.0)
    core.move_z_on_turn("2-Ph1", 1.5)
    core.move_z_on_turn(FOUR, 8.0)
    core.setStateLabel("CondenserTurret", "2-Ph1")
    assert core.getPosition("ZDrive") == 101.5
    core.setStateLabel("Nosepiece", FOUR)
    assert core.getPosition("ZDrive") == 109.5


def test_move_z_on_turn_refuses_an_unknown_label_no_focus_slot_and_an_inconsistent_escape() -> (
    None
):
    core = ti2_core()
    refusals: list[tuple[str, dict[str, Any], str]] = [
        (
            "Nope",
            {},
            "move_z_on_turn: 'Nope' is no position label of a loaded State device",
        ),
        (
            "Intensity",
            {},
            "move_z_on_turn: 'Intensity' is no position label of a loaded State device",
        ),
        (
            FOUR,
            {"escape_um": 500.0, "escape_reads": -1},
            "move_z_on_turn: escape_reads must not be negative, got -1",
        ),
        (
            FOUR,
            {"escape_um": 500.0},
            "move_z_on_turn: escape_um is given with escape_reads 0, which serves "
            "none of it",
        ),
        (
            FOUR,
            {"escape_reads": 2},
            "move_z_on_turn: escape_reads is 2 but escape_um is missing",
        ),
    ]
    for label, options, message in refusals:
        with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
            core.move_z_on_turn(label, 8.70, **options)
    # None of them registered anything.
    core.setStateLabel("Nosepiece", FOUR)
    assert core.getPosition("ZDrive") == 0.0
    no_focus = FakeCore(
        [FakeDevice("Nosepiece", DeviceType.State, state_labels=(TEN, FOUR))]
    )
    with pytest.raises(
        ValueError,
        match=f"^{re.escape('move_z_on_turn: no focus device is in the Focus slot')}$",
    ):
        no_focus.move_z_on_turn(FOUR, 8.70)


# --- the stand's own offset on a turn (m2 §8.11 D8, #407) ----------------------

FORTY = "3-Plan Apo LmbdD0.25 40x"


def test_set_offset_on_turn_sets_the_autofocus_slots_own_offset_when_the_turn_moves() -> (
    None
):
    # Session 3: the turn to the 10x read 9370 where it had read 0, and smc had
    # written nothing (m2 §8.9).
    core = FakeCore.demo_like()
    core.set_offset_on_turn("Nikon 20X Plan Fluor ELWD", 9370.0)
    assert core.getAutoFocusOffset() == 0.0  # nothing happens before the turn
    core.setStateLabel("Objective", "Nikon 20X Plan Fluor ELWD")
    assert core.getAutoFocusOffset() == 9370.0
    # The turn back, to a label nobody registered, leaves the offset where it
    # is, as the stand's turn to the 4x leaves 0.
    core.setStateLabel("Objective", "Nikon 10X S Fluor")
    assert core.getAutoFocusOffset() == 9370.0
    # The stand's own doing is no call of smc: only the turns are logged.
    assert core.log == [
        "setStateLabel('Objective', 'Nikon 20X Plan Fluor ELWD')",
        "setStateLabel('Objective', 'Nikon 10X S Fluor')",
    ]


def test_set_offset_on_turn_sets_a_stage_offset_device_in_whole_units() -> None:
    # The Ti2-E's offset device is the Stage PFSOffset, which holds whole units.
    core = ti2_core()
    core.hold_whole_units("PFSOffset")
    core.set_offset_on_turn(FORTY, 9370.5, device="PFSOffset")
    core.setStateLabel("Nosepiece", FORTY)
    assert core.getPosition("PFSOffset") == 9370.0
    # Neither the focus drive nor the AutoFocus slot's own offset is touched.
    assert core.getPosition("ZDrive") == 0.0
    assert core.getAutoFocusOffset() == 0.0
    assert core.log == [f"setStateLabel('Nosepiece', {FORTY!r})"]


def test_set_offset_on_turn_holds_the_autofocus_slots_offset_in_whole_units_too() -> (
    None
):
    core = FakeCore.demo_like()
    core.hold_whole_units("Autofocus")
    core.set_offset_on_turn("Nikon 20X Plan Fluor ELWD", 9370.5)
    core.setStateLabel("Objective", "Nikon 20X Plan Fluor ELWD")
    assert core.getAutoFocusOffset() == 9370.0


def test_set_offset_on_turn_needs_no_focus_device() -> None:
    # move_z_on_turn needs a focus slot and returns early without one; the
    # offset is the AutoFocus slot's, or a Stage's, whatever the Focus slot holds.
    core = FakeCore(
        [
            FakeDevice("Nose", DeviceType.State, state_labels=("A", "B")),
            FakeDevice("AF", DeviceType.AutoFocus),
            FakeDevice("PFSOffset", DeviceType.Stage),
        ],
        autofocus="AF",
    )
    core.set_offset_on_turn("B", 12.5)
    core.set_offset_on_turn("A", 7.0, device="PFSOffset")
    core.setStateLabel("Nose", "B")
    assert core.getAutoFocusOffset() == 12.5
    core.setStateLabel("Nose", "A")
    assert core.getPosition("PFSOffset") == 7.0


def test_a_turn_to_the_position_it_is_at_leaves_the_offset_and_logs_nothing() -> None:
    core = ti2_core()  # the nosepiece starts at the 10x
    core.set_offset_on_turn(TEN, 9370.0, device="PFSOffset")
    core.setStateLabel("Nosepiece", TEN)
    core.setState("Nosepiece", 1)
    assert core.getPosition("PFSOffset") == 0.0
    # Only the two calls of the test are in the log: the knob logs nothing.
    assert core.log == [
        f"setStateLabel('Nosepiece', {TEN!r})",
        "setState('Nosepiece', 1)",
    ]
    # A turn away to a label nobody registered changes nothing either.
    core.setStateLabel("Nosepiece", FOUR)
    assert core.getPosition("PFSOffset") == 0.0


def test_set_offset_on_turn_serves_several_labels_and_the_latest_registration_wins() -> (
    None
):
    core = ti2_core()
    core.set_offset_on_turn(TEN, 9370.0, device="PFSOffset")
    core.set_offset_on_turn(FORTY, 17794.0, device="PFSOffset")
    core.setStateLabel("Nosepiece", FORTY)
    assert core.getPosition("PFSOffset") == 17794.0
    core.setStateLabel("Nosepiece", TEN)
    assert core.getPosition("PFSOffset") == 9370.0
    # Registered again, a label serves its latest value and its latest device:
    # the first registration is gone, not added to.
    core.set_offset_on_turn(FORTY, 1.0)
    core.set_offset_on_turn(FORTY, 2.0, device="PFSOffset")
    core.setStateLabel("Nosepiece", FORTY)
    assert core.getPosition("PFSOffset") == 2.0
    assert core.getAutoFocusOffset() == 0.0


def test_set_offset_on_turn_refuses_an_unknown_label_a_missing_device_and_no_autofocus_slot() -> (
    None
):
    core = ti2_core()
    refusals: list[tuple[str, dict[str, Any], str]] = [
        (
            "Nope",
            {},
            "set_offset_on_turn: 'Nope' is no position label of a loaded State device",
        ),
        (
            "Intensity",
            {},
            "set_offset_on_turn: 'Intensity' is no position label of a loaded State "
            "device",
        ),
        (
            FOUR,
            {"device": "Nope"},
            "set_offset_on_turn: 'Nope' is no loaded Stage device",
        ),
        (
            FOUR,
            {"device": "Nosepiece"},  # loaded, but a State device
            "set_offset_on_turn: 'Nosepiece' is no loaded Stage device",
        ),
        (
            FOUR,
            {"device": "Core"},
            "set_offset_on_turn: 'Core' is no loaded Stage device",
        ),
    ]
    for label, options, message in refusals:
        with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
            core.set_offset_on_turn(label, 9370.0, **options)
    # None of them registered anything. A half-registration is invisible from the
    # outside (it sits under a bad label, or points at a device that is no Stage),
    # so the store is read: a refused call must leave it empty.
    core.setStateLabel("Nosepiece", FOUR)
    assert core.getPosition("PFSOffset") == 0.0
    assert core.getAutoFocusOffset() == 0.0
    assert core._turn_offset == {}
    no_autofocus = FakeCore(
        [FakeDevice("Nosepiece", DeviceType.State, state_labels=(TEN, FOUR))]
    )
    with pytest.raises(
        ValueError,
        match=f"^{re.escape('set_offset_on_turn: no device is in the AutoFocus slot')}$",
    ):
        no_autofocus.set_offset_on_turn(FOUR, 9370.0)
    assert no_autofocus._turn_offset == {}


# --- the scale that follows the turret (m1 §8 D8, #1070) ----------------------

DEMO_FORTY = "Nikon 40X Plan Fluor ELWD"
DEMO_TEN = "Nikon 10X S Fluor"
DEMO_TWENTY = "Nikon 20X Plan Fluor ELWD"
DEMO_SIZES = {DEMO_FORTY: 0.25, DEMO_TEN: 1.0, DEMO_TWENTY: 0.5}


def test_pixel_size_follows_the_turret_and_reads_zero_for_a_label_not_listed() -> None:
    core = FakeCore.demo_like()
    # Off at construction: the one float, whatever the turret says.
    core.setStateLabel("Objective", DEMO_FORTY)
    assert core.getPixelSizeUm() == 1.0
    core.make_pixel_size_follow("Objective", DEMO_SIZES)
    reads = {}
    for label in core.getStateLabels("Objective"):
        core.setStateLabel("Objective", label)
        reads[label] = core.getPixelSizeUm()
    assert reads == {
        DEMO_FORTY: 0.25,
        DEMO_TEN: 1.0,
        "Objective-2": 0.0,
        DEMO_TWENTY: 0.5,
        "Objective-4": 0.0,
        "Objective-5": 0.0,
    }


def test_pixel_size_follow_reads_the_turret_live_and_the_single_float_is_not_used() -> (
    None
):
    core = FakeCore.demo_like()
    core.make_pixel_size_follow("Objective", {DEMO_TEN: 1.0})
    core.pixel_size_um = 7.0
    core.setStateLabel("Objective", DEMO_TEN)
    assert core.getPixelSizeUm() == 1.0
    core.setStateLabel("Objective", DEMO_FORTY)
    assert core.getPixelSizeUm() == 0.0
    # A table replaced by a second call, not merged with the first.
    core.make_pixel_size_follow("Objective", {DEMO_FORTY: 0.25})
    assert core.getPixelSizeUm() == 0.25
    core.setStateLabel("Objective", DEMO_TEN)
    assert core.getPixelSizeUm() == 0.0


def test_pixel_size_follow_still_raises_a_failing_cameras_entry_and_a_gone_turret_reads_zero() -> (
    None
):
    core = FakeCore.demo_like()
    core.make_pixel_size_follow("Objective", DEMO_SIZES)
    core.failing["Camera"] = RuntimeError("the camera is gone")
    with pytest.raises(RuntimeError, match="the camera is gone"):
        core.getPixelSizeUm()
    del core.failing["Camera"]
    core.setStateLabel("Objective", DEMO_FORTY)
    assert core.getPixelSizeUm() == 0.25
    # A turret that is unloaded has no position: unknown, never a guess.
    core.unloadDevice("Objective")
    assert core.getPixelSizeUm() == 0.0


def test_pixel_size_table_refuses_a_negative_a_nan_and_a_bool_size() -> None:
    core = FakeCore.demo_like()
    for bad in (-0.25, math.nan, math.inf, -math.inf, True, False, "0.25"):
        with pytest.raises(ValueError, match="size"):
            core.make_pixel_size_follow("Objective", {DEMO_FORTY: bad})  # type: ignore[dict-item]
    # A refused call leaves the single float in charge.
    core.setStateLabel("Objective", DEMO_FORTY)
    assert core.getPixelSizeUm() == 1.0
    # Zero is MMCore's "no calibration", and is allowed.
    core.make_pixel_size_follow("Objective", {DEMO_FORTY: 0.0})
    assert core.getPixelSizeUm() == 0.0


def test_pixel_size_table_refuses_a_misspelt_device_and_a_label_the_device_lacks() -> (
    None
):
    core = FakeCore.demo_like()
    for device in ("Nope", "Z", "Core"):
        with pytest.raises(ValueError, match="State device"):
            core.make_pixel_size_follow(device, DEMO_SIZES)
    with pytest.raises(ValueError, match="no position label"):
        core.make_pixel_size_follow("Objective", {"Nikon 40x": 0.25})
    core.setStateLabel("Objective", DEMO_TEN)
    assert core.getPixelSizeUm() == 1.0
    assert core.pixel_size_um == 1.0


# --- the lock that follows a law (m1 §8 D11, #1070) ---------------------------

LAW_INTERCEPT, LAW_SLOPE = -1179.7, 0.1575


def test_autofocus_follows_the_law_and_a_plates_shift_moves_the_constant_by_that_shift() -> (
    None
):
    reached = {}
    for shift in (0.0, 57.0, -66.0):
        core = FakeCore.demo_like()
        core.make_autofocus_follow_a_law(LAW_INTERCEPT, LAW_SLOPE, shift_um=shift)
        core.setAutoFocusOffset(7845.0)
        core.enableContinuousFocus(True)
        assert core.isContinuousFocusLocked() is True
        reached[shift] = core.getPosition("Z")
    assert reached[0.0] == pytest.approx(LAW_INTERCEPT + LAW_SLOPE * 7845.0, abs=0.01)
    assert reached[57.0] - reached[0.0] == pytest.approx(57.0, abs=0.01)
    assert reached[-66.0] - reached[0.0] == pytest.approx(-66.0, abs=0.01)


def test_the_law_is_read_live_so_an_offset_set_moves_where_the_lock_drives_z() -> None:
    core = FakeCore.demo_like()
    core.make_autofocus_follow_a_law(LAW_INTERCEPT, LAW_SLOPE)
    core.enableContinuousFocus(True)
    core.setAutoFocusOffset(7845.0)
    assert core.isContinuousFocusLocked() is True
    first = core.getPosition("Z")
    core.setAutoFocusOffset(7064.0)
    assert core.isContinuousFocusLocked() is True
    assert core.getPosition("Z") - first == pytest.approx(LAW_SLOPE * (7064 - 7845))
    # The drive is set on the store: it never trips the Nikon quirk (FM-12), and
    # it logs nothing of its own.
    assert core.isContinuousFocusEnabled() is True
    assert not any(line.startswith("setPosition") for line in core.log)


def test_an_autofocus_that_is_off_follows_no_law() -> None:
    core = FakeCore.demo_like()
    core.make_autofocus_follow_a_law(LAW_INTERCEPT, LAW_SLOPE)
    core.setAutoFocusOffset(7845.0)
    assert core.isContinuousFocusLocked() is False
    assert core.getPosition("Z") == 0.0


def test_autofocus_law_refuses_a_zero_slope_and_a_non_finite_number() -> None:
    core = FakeCore.demo_like()
    for intercept, slope, shift in (
        (LAW_INTERCEPT, 0.0, 0.0),
        (math.nan, LAW_SLOPE, 0.0),
        (math.inf, LAW_SLOPE, 0.0),
        (LAW_INTERCEPT, math.nan, 0.0),
        (LAW_INTERCEPT, -math.inf, 0.0),
        (LAW_INTERCEPT, LAW_SLOPE, math.nan),
        (LAW_INTERCEPT, LAW_SLOPE, math.inf),
        (True, LAW_SLOPE, 0.0),
        (LAW_INTERCEPT, True, 0.0),
        (LAW_INTERCEPT, LAW_SLOPE, True),
    ):
        with pytest.raises(ValueError, match="make_autofocus_follow_a_law"):
            core.make_autofocus_follow_a_law(
                intercept,  # type: ignore[arg-type]
                slope,  # type: ignore[arg-type]
                shift_um=shift,  # type: ignore[arg-type]
            )
    # None of them registered a law.
    assert core.autofocus_target_um is None
    # A negative slope is a law (a drive that goes the other way); only 0 is not.
    core.make_autofocus_follow_a_law(LAW_INTERCEPT, -LAW_SLOPE)
    assert core.autofocus_target_um is not None


def test_autofocus_law_needs_an_autofocus_in_its_slot() -> None:
    core = FakeCore(
        [FakeDevice("Z", DeviceType.Stage)],
        focus="Z",
    )
    with pytest.raises(ValueError, match="AutoFocus slot"):
        core.make_autofocus_follow_a_law(LAW_INTERCEPT, LAW_SLOPE)
    assert core.autofocus_target_um is None


# --- a lock that does not come (m1 §8 D12, #1070) -----------------------------


def test_refuse_locks_refuses_the_next_n_switch_ons_from_off_and_the_one_after_locks() -> (
    None
):
    core = FakeCore.demo_like()
    core.refuse_locks(2)
    for _ in range(2):
        core.enableContinuousFocus(True)
        # Enabled, and never locked however often it is read.
        assert core.isContinuousFocusEnabled() is True
        assert [core.isContinuousFocusLocked() for _ in range(3)] == [False] * 3
        core.enableContinuousFocus(False)
        assert core.isContinuousFocusEnabled() is False
    core.enableContinuousFocus(True)
    assert core.isContinuousFocusLocked() is True
    # And as ever after: a later switch-on locks too.
    core.enableContinuousFocus(False)
    core.enableContinuousFocus(True)
    assert core.isContinuousFocusLocked() is True


def test_refuse_locks_counts_switch_ons_not_calls() -> None:
    core = FakeCore.demo_like()
    core.refuse_locks(1)
    # A switch-off of what is off counts nothing: the first switch-on is refused.
    core.enableContinuousFocus(False)
    core.enableContinuousFocus(True)
    # A call that finds it on counts nothing either, and does not lock it.
    core.enableContinuousFocus(True)
    core.enableContinuousFocus(True)
    assert core.isContinuousFocusLocked() is False
    # Until it is switched off, then the next switch-on locks.
    core.enableContinuousFocus(False)
    core.enableContinuousFocus(True)
    assert core.isContinuousFocusLocked() is True


def test_a_refused_lock_drives_nothing_and_a_z_move_ends_it() -> None:
    core = FakeCore.demo_like()
    core.make_autofocus_follow_a_law(LAW_INTERCEPT, LAW_SLOPE)
    core.setAutoFocusOffset(7845.0)
    core.refuse_locks(1)
    core.setPosition("Z", 3.0)
    core.enableContinuousFocus(True)
    assert core.isContinuousFocusLocked() is False
    assert core.getPosition("Z") == 3.0
    # The Nikon quirk (FM-12) switches the autofocus off on a Z move: that ends
    # the refused one, and the count of refusals is spent.
    core.setPosition("Z", 4.0)
    assert core.isContinuousFocusEnabled() is False
    core.enableContinuousFocus(True)
    assert core.isContinuousFocusLocked() is True
    assert core.getPosition("Z") == pytest.approx(LAW_INTERCEPT + LAW_SLOPE * 7845.0)


def test_refuse_locks_zero_is_the_default_and_a_new_call_replaces_the_count() -> None:
    core = FakeCore.demo_like()
    core.enableContinuousFocus(True)
    assert core.isContinuousFocusLocked() is True
    core.enableContinuousFocus(False)
    core.refuse_locks(3)
    core.refuse_locks(1)
    core.enableContinuousFocus(True)
    assert core.isContinuousFocusLocked() is False
    core.enableContinuousFocus(False)
    core.enableContinuousFocus(True)
    assert core.isContinuousFocusLocked() is True
    core.enableContinuousFocus(False)
    core.refuse_locks(0)
    core.enableContinuousFocus(True)
    assert core.isContinuousFocusLocked() is True


def test_refuse_locks_refuses_a_bool_and_a_negative_count() -> None:
    core = FakeCore.demo_like()
    for bad in (True, False, -1, 1.0, "1"):
        with pytest.raises(ValueError, match="refuse_locks"):
            core.refuse_locks(bad)  # type: ignore[arg-type]
    core.enableContinuousFocus(True)
    assert core.isContinuousFocusLocked() is True


def test_unloading_the_autofocus_forgets_a_refused_lock() -> None:
    core = FakeCore.demo_like()
    core.refuse_locks(1)
    core.enableContinuousFocus(True)
    core.unloadDevice("Autofocus")
    assert core.isContinuousFocusLocked() is False
    assert core._refused_on == set()


# --- an XY that takes time to travel (m1 §8 D23, #1156) -----------------------


class _Seconds:
    """The clock a travelling XY reads: the test moves it, no test waits (FM-197)."""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def _travelling(clock: _Seconds) -> FakeCore:
    """``demo_like()`` whose XY crosses at the demo's 10 mm/s on ``clock``."""
    core = FakeCore.demo_like()
    core.make_xy_travel("XY", clock=clock)
    return core


def test_a_fake_xy_moves_at_once_until_a_travel_is_asked_for() -> None:
    core = FakeCore.demo_like()
    assert not core.hasProperty("XY", "Velocity")
    core.setXYPosition("XY", 50000.0, -20000.0)
    assert core.getXYPosition("XY") == [50000.0, -20000.0]
    assert core.deviceBusy("XY") is False


def test_a_travelling_xy_reads_the_point_on_its_line_and_is_busy_until_it_arrives() -> (
    None
):
    clock = _Seconds()
    core = _travelling(clock)
    assert core.getProperty("XY", "Velocity") == "10.0000"
    # 50 000 um at 10 mm/s: 5 s, on a diagonal.
    core.setXYPosition("XY", 30000.0, 40000.0)
    assert core.getXYPosition("XY") == [0.0, 0.0]
    assert core.deviceBusy("XY") is True

    clock.now = 101.0
    assert core.getXYPosition("XY") == pytest.approx([6000.0, 8000.0])
    assert core.getXPosition() == pytest.approx(6000.0)
    assert core.getYPosition("XY") == pytest.approx(8000.0)
    assert core.deviceBusy("XY") is True
    clock.now = 104.9
    assert core.deviceBusy("XY") is True

    clock.now = 105.0
    assert core.deviceBusy("XY") is False
    assert core.getXYPosition("XY") == [30000.0, 40000.0]
    clock.now = 500.0
    assert core.getXYPosition("XY") == [30000.0, 40000.0]
    # The target is what the store holds (a test writes and reads it).
    assert core._xy["XY"] == (30000.0, 40000.0)


def test_a_stop_holds_a_travelling_xy_where_it_reads() -> None:
    clock = _Seconds()
    core = _travelling(clock)
    core.setXYPosition("XY", 50000.0, 0.0)
    clock.now = 101.0

    core.stop("XY")

    assert core.log[-1] == "stop('XY')"
    assert core.getXYPosition("XY") == pytest.approx([10000.0, 0.0])
    assert core.deviceBusy("XY") is False
    clock.now = 200.0
    assert core.getXYPosition("XY") == pytest.approx([10000.0, 0.0])


def test_a_refused_stop_lets_the_travelling_xy_arrive() -> None:
    # The Ti2-E's XY refuses its stop (#208): the move goes on to its target.
    clock = _Seconds()
    core = _travelling(clock)
    core.stop_refused = {"XY"}
    core.setXYPosition("XY", 50000.0, 0.0)
    clock.now = 101.0

    with _raises_exactly('Error in device "XY": Unsupported device command (11)'):
        core.stop("XY")

    assert core.deviceBusy("XY") is True
    assert core.getXYPosition("XY") == pytest.approx([10000.0, 0.0])
    clock.now = 105.0
    assert core.getXYPosition("XY") == [50000.0, 0.0]
    assert core.deviceBusy("XY") is False


def test_a_set_during_a_travel_starts_from_where_the_xy_reads() -> None:
    clock = _Seconds()
    core = _travelling(clock)
    core.setXYPosition("XY", 50000.0, 0.0)
    clock.now = 101.0

    core.setXYPosition("XY", 10000.0, 20000.0)  # from (10 000, 0): 2 s

    assert core.getXYPosition("XY") == pytest.approx([10000.0, 0.0])
    clock.now = 102.0
    assert core.getXYPosition("XY") == pytest.approx([10000.0, 10000.0])
    clock.now = 102.9
    assert core.deviceBusy("XY") is True
    clock.now = 103.0
    assert core.deviceBusy("XY") is False
    assert core.getXYPosition("XY") == [10000.0, 20000.0]
    # A move to where it is arrives at once.
    core.setXYPosition("XY", 10000.0, 20000.0)
    assert core.deviceBusy("XY") is False


def test_a_snap_during_a_travel_sees_the_point_on_the_line() -> None:
    clock = _Seconds()
    core = _travelling(clock)
    seen: list[tuple[float, float, float]] = []

    def frame(x_um: float, y_um: float, z_um: float) -> np.ndarray:
        seen.append((x_um, y_um, z_um))
        return np.zeros((4, 4), dtype=np.uint16)

    core.frame_source = frame
    core.setXYPosition("XY", 50000.0, 0.0)
    clock.now = 101.0
    core.snapImage()
    clock.now = 200.0
    core.snapImage()

    assert seen == [(pytest.approx(10000.0), 0.0, 0.0), (50000.0, 0.0, 0.0)]


def test_the_velocity_property_hurries_a_travel_and_is_held_at_least_0_1() -> None:
    clock = _Seconds()
    core = _travelling(clock)
    core.setProperty("XY", "Velocity", "100000")
    assert core.getProperty("XY", "Velocity") == "100000.0000"
    core.setXYPosition("XY", 50000.0, 0.0)
    clock.now = 100.001  # 50 000 um at 100 m/s: 0.5 ms
    assert core.deviceBusy("XY") is False
    assert core.getXYPosition("XY") == [50000.0, 0.0]
    # The demo holds at least 0.1 mm/s, and 0.1 for a text that is no number
    # (measured 2026-12-24).
    for value in ("0", "-1", "abc"):
        core.setProperty("XY", "Velocity", value)
        assert core.getProperty("XY", "Velocity") == "0.1000"
    clock.now = 200.0
    core.setXYPosition("XY", 49000.0, 0.0)  # 1000 um at 0.1 mm/s: 10 s
    # The speed is the one at the set: a new one leaves the move under way alone.
    core.setProperty("XY", "Velocity", "100000")
    clock.now = 205.0
    assert core.getXYPosition("XY") == pytest.approx([49500.0, 0.0])
    assert core.deviceBusy("XY") is True


def test_a_travel_refuses_a_speed_not_above_zero_and_a_device_that_is_no_xy() -> None:
    core = FakeCore.demo_like()
    for bad in (0, -1.0, math.nan, math.inf, -math.inf, True):
        with pytest.raises(ValueError, match="make_xy_travel: velocity_mm_s"):
            core.make_xy_travel("XY", velocity_mm_s=bad)
    with _raises_exactly('Device "Z" is of the wrong type for the requested operation'):
        core.make_xy_travel("Z")
    with _raises_exactly('No device with label "Nope"'):
        core.make_xy_travel("Nope")
    assert not core.hasProperty("XY", "Velocity")
    # A speed under the demo's least is held at it, and an unloaded stage is forgotten.
    core.make_xy_travel("XY", velocity_mm_s=0.05)
    assert core.getProperty("XY", "Velocity") == "0.1000"
    core.unloadDevice("XY")
    assert core._travel == {}
