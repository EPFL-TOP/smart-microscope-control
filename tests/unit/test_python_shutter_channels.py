"""``Channels.select`` for a preset that names a Python shutter (m4 §13.3, #862).

``UniMMCore.setConfig`` raises on a ``Core,Shutter`` that names a Python device
(the Zeiss stand's Colibri or TL shutter) and leaves the preset's Python-device
settings unapplied with it, so ``MMChannels.select`` applies such a preset one
setting at a time. Everything here runs on a ``FakeCore`` that has learnt both
``isPyDevice`` and that refusal; the real ``UniMMCore`` is
``tests/test_lit_snap_demo_zeiss.py``.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

import pytest
from pymmcore_plus import DeviceType

from smc.hardware.backends.mm import MMChannels
from smc.hardware.channels import python_shutter_setting
from smc.hardware.errors import HardwareError, SafetyRefusedError
from smc.hardware.safety import Executor
from smc.testing import FakeCore, FakeDevice, FakeProperty

LOGGER = logging.getLogger("smc.hardware.test")

LABELS_REFLECTOR = ("none", "38 HE Green Fluorescent Prot", "64 HE mPlum")
LABELS_SIDEPORT = ("100% VIS", "100% L", "100% R")

GFP = (
    ("Core", "Shutter", "Colibri"),
    ("Colibri", "LED", "475nm"),
    ("Colibri", "Intensity", "10"),
    ("Reflector", "Label", "38 HE Green Fluorescent Prot"),
    ("Sideport", "Label", "100% L"),
)
BF = (
    ("Core", "Shutter", "TLShutter"),
    ("Colibri", "LED", "None"),
    ("Reflector", "Label", "none"),
    ("Sideport", "Label", "100% L"),
)


class _Core(FakeCore):
    """A ``FakeCore`` whose property writes can fail, and whose Intensity reads as a float.

    ``fail_once`` names ``(device, property)`` pairs whose first write raises,
    ``fail_always`` those whose every write does: the failures a state device
    shows when a label needs a property that another setting sets.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fail_once: set[tuple[str, str]] = set()
        self.fail_always: set[tuple[str, str]] = set()

    def setProperty(  # noqa: N802
        self, label: str, name: str, value: str | float | int
    ) -> None:
        if (label, name) in self.fail_always or (label, name) in self.fail_once:
            self._record("setProperty", label, name, value)
            self.fail_once.discard((label, name))
            raise RuntimeError(f"{label}: {name} refused {value}")
        super().setProperty(label, name, value)

    def getProperty(self, label: str, name: str) -> str:  # noqa: N802
        text = super().getProperty(label, name)
        if (label, name) == ("Colibri", "Intensity"):
            # The adapter formats a number it stores: 10 reads 10.0 (FM-100).
            return f"{float(text):.1f}"
        return text


def _core(
    *, presets: dict[str, tuple[tuple[str, str, str], ...]] | None = None
) -> _Core:
    core = _Core(
        [
            FakeDevice("Cam", DeviceType.Camera),
            FakeDevice(
                "Colibri",
                DeviceType.Shutter,
                properties={
                    "LED": FakeProperty("None", allowed=("None", "385nm", "475nm")),
                    "Intensity": FakeProperty("0"),
                },
            ),
            FakeDevice("TLShutter", DeviceType.Shutter),
            FakeDevice("Lamp", DeviceType.Shutter),
            FakeDevice("Reflector", DeviceType.State, state_labels=LABELS_REFLECTOR),
            FakeDevice("Sideport", DeviceType.State, state_labels=LABELS_SIDEPORT),
            FakeDevice("Nosepiece", DeviceType.State, state_labels=("5x", "10x")),
            FakeDevice("ZDrive", DeviceType.Stage),
        ],
        camera="Cam",
        focus="ZDrive",
        shutter="TLShutter",
    )
    core.python_devices = {"Colibri", "TLShutter"}
    core.config_groups = {
        "Channel": {
            name: list(settings)
            for name, settings in (presets or {"GFP": GFP, "BF": BF}).items()
        }
    }
    return core


def _channels(core: Any, *, dry_run: bool = False) -> MMChannels:
    executor = Executor(dry_run=dry_run, lock=threading.RLock(), logger=LOGGER)
    return MMChannels(core, "Channel", executor, objective_turret="Nosepiece")


def _sent(core: FakeCore) -> list[str]:
    return [line for line in core.log if not line.startswith("setTimeoutMs")]


# --- the pure helper --------------------------------------------------------------


def _is_colibri(label: str) -> bool:
    return label == "Colibri"


def test_python_shutter_setting_names_the_python_device_of_core_shutter() -> None:
    assert python_shutter_setting(GFP, _is_colibri) == "Colibri"
    # The label is asked of the core, not guessed from the preset.
    asked: list[str] = []

    def is_python(label: str) -> bool:
        asked.append(label)
        return True

    assert python_shutter_setting(BF, is_python) == "TLShutter"
    assert asked == ["TLShutter"]


@pytest.mark.parametrize(
    ("settings", "is_python"),
    [
        pytest.param((("Core", "Shutter", "Lamp"),), _is_colibri, id="a-cpp-device"),
        pytest.param((("Colibri", "LED", "475nm"),), _is_colibri, id="no-core-shutter"),
        pytest.param(
            (("Core", "AutoShutter", "Colibri"),), _is_colibri, id="core-autoshutter"
        ),
        pytest.param(
            (("Colibri", "Shutter", "Colibri"),), _is_colibri, id="not-core-device"
        ),
        pytest.param((("Core", "Shutter", ""),), lambda _l: True, id="empty-value"),
        pytest.param((), _is_colibri, id="no-settings"),
    ],
)
def test_python_shutter_setting_returns_none_for_a_cpp_device_for_no_core_shutter_and_for_core_autoshutter(
    settings: tuple[tuple[str, str, str], ...], is_python: Callable[[str], bool]
) -> None:
    assert python_shutter_setting(settings, is_python) is None


# --- the fake learns what unicore does --------------------------------------------


def test_fakecore_set_config_refuses_a_python_shutter_like_unicore() -> None:
    core = _core()
    with pytest.raises(
        ValueError,
        match=r'^Cannot set Core property Shutter to invalid value "Colibri"$',
    ):
        core.setConfig("Channel", "GFP")
    assert core.log == ["setConfig('Channel', 'GFP')"]
    # The Python devices' part was not applied either (fact 2).
    assert core.getProperty("Colibri", "LED") == "None"
    assert core.getStateLabel("Reflector") == "none"
    assert core.getShutterDevice() == "TLShutter"


def test_fakecore_applies_a_preset_with_no_python_shutter_whole() -> None:
    core = _core(presets={"Mixed": (("Core", "Shutter", "Lamp"), *GFP[1:])})
    core.setConfig("Channel", "Mixed")
    assert core.getShutterDevice() == "Lamp"
    assert core.getProperty("Colibri", "LED") == "475nm"
    assert core.getStateLabel("Reflector") == "38 HE Green Fluorescent Prot"


# --- select -----------------------------------------------------------------------


def test_select_of_a_preset_naming_a_python_shutter_applies_setting_by_setting_in_order() -> (
    None
):
    core = _core()
    assert _channels(core).select("GFP") == "GFP"
    assert _sent(core) == [
        "setShutterDevice('Colibri')",
        "setProperty('Colibri', 'LED', '475nm')",
        "setProperty('Colibri', 'Intensity', '10')",
        "setProperty('Reflector', 'Label', '38 HE Green Fluorescent Prot')",
        "setProperty('Sideport', 'Label', '100% L')",
    ]
    assert core.getShutterDevice() == "Colibri"
    assert core.getProperty("Colibri", "LED") == "475nm"
    assert core.getStateLabel("Reflector") == "38 HE Green Fluorescent Prot"


def test_going_from_gfp_back_to_bf_leaves_no_led_chosen_and_the_tl_shutter_in_the_slot() -> (
    None
):
    core = _core()
    channels = _channels(core)
    channels.select("GFP")
    assert channels.select("BF") == "BF"
    assert core.getShutterDevice() == "TLShutter"
    assert core.getProperty("Colibri", "LED") == "None"
    assert core.getStateLabel("Reflector") == "none"
    assert channels.current() == "BF"


def test_select_of_a_preset_without_a_python_shutter_still_sends_set_config() -> None:
    core = _core(
        presets={
            "Cpp": (("Core", "Shutter", "Lamp"), ("Reflector", "Label", "64 HE mPlum")),
            "NoShutter": (("Sideport", "Label", "100% R"),),
        }
    )
    channels = _channels(core)
    assert channels.select("Cpp") == "Cpp"
    assert channels.select("NoShutter") == "NoShutter"
    assert _sent(core) == [
        "setConfig('Channel', 'Cpp')",
        "setConfig('Channel', 'NoShutter')",
    ]


def test_select_on_a_core_without_isPyDevice_sends_set_config() -> None:  # noqa: N802
    class NoPyDevice:
        def __init__(self, core: FakeCore) -> None:
            self._core = core

        def __getattr__(self, name: str) -> Any:
            if name == "isPyDevice":
                raise AttributeError(name)
            return getattr(self._core, name)

    core = _core(presets={"Lamp": (("Core", "Shutter", "Lamp"),)})
    assert _channels(NoPyDevice(core)).select("Lamp") == "Lamp"
    assert _sent(core) == ["setConfig('Channel', 'Lamp')"]


@pytest.mark.parametrize(("value", "on"), [("0", False), ("1", True)])
def test_select_applies_core_autoshutter_through_setAutoShutter(  # noqa: N802
    value: str, on: bool
) -> None:
    core = _core(
        presets={
            "Lit": (("Core", "Shutter", "Colibri"), ("Core", "AutoShutter", value)),
        }
    )
    _channels(core).select("Lit")
    assert _sent(core) == ["setShutterDevice('Colibri')", f"setAutoShutter({on})"]
    assert core.getAutoShutter() is on


def test_select_retries_a_failed_setting_once_after_the_others() -> None:
    core = _core()
    core.fail_once = {("Colibri", "LED")}
    assert _channels(core).select("GFP") == "GFP"
    assert _sent(core) == [
        "setShutterDevice('Colibri')",
        "setProperty('Colibri', 'LED', '475nm')",  # raises
        "setProperty('Colibri', 'Intensity', '10')",
        "setProperty('Reflector', 'Label', '38 HE Green Fluorescent Prot')",
        "setProperty('Sideport', 'Label', '100% L')",
        "setProperty('Colibri', 'LED', '475nm')",  # again, after the others
    ]
    assert core.getProperty("Colibri", "LED") == "475nm"


def test_select_names_every_setting_that_still_fails_in_one_error_with_the_applied_ones() -> (
    None
):
    core = _core()
    core.fail_always = {("Colibri", "LED"), ("Reflector", "Label")}
    with pytest.raises(HardwareError) as info:
        _channels(core).select("GFP")
    text = str(info.value)
    # Both failures, and what they were refused with, in one error (FM-49).
    assert "Colibri,LED='475nm'" in text
    assert "Reflector,Label='38 HE Green Fluorescent Prot'" in text
    assert "Colibri: LED refused 475nm" in text
    # What was applied is said, so that a half-applied channel is known to be one.
    applied = text.split("Applied: ", 1)[1].split(".", 1)[0]
    assert applied == "Core,Shutter, Colibri,Intensity, Sideport,Label"
    # Each failed setting was tried exactly twice.
    sent = _sent(core)
    assert sent.count("setProperty('Colibri', 'LED', '475nm')") == 2
    assert (
        sent.count("setProperty('Reflector', 'Label', '38 HE Green Fluorescent Prot')")
        == 2
    )


@pytest.mark.parametrize(
    "refused",
    [("Nosepiece", "Label", "10x"), ("ZDrive", "Position", "0")],
    ids=["the-objective-turret", "a-stage"],
)
def test_select_still_refuses_a_stage_or_an_objective_setting_before_anything_is_sent(
    refused: tuple[str, str, str],
) -> None:
    core = _core(presets={"Bad": (("Core", "Shutter", "Colibri"), refused)})
    with pytest.raises(SafetyRefusedError) as info:
        _channels(core).select("Bad")
    assert info.value.how_to_force == ""
    assert _sent(core) == []
    assert core.getShutterDevice() == "TLShutter"


def test_select_in_dry_run_sends_nothing() -> None:
    core = _core()
    assert _channels(core, dry_run=True).select("GFP") == "GFP"
    assert _sent(core) == []
    assert core.getShutterDevice() == "TLShutter"


def test_select_reads_current_back_with_ten_and_ten_point_zero_equal() -> None:
    # FM-100: the Colibri reads "10.0" for the "10" the preset holds.
    core = _core()
    channels = _channels(core)
    channels.select("GFP")
    assert core.getProperty("Colibri", "Intensity") == "10.0"
    assert channels.current() == "GFP"
