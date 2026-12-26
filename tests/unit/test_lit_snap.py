"""A snap under a Python-device shutter is lit by the layer (m4 §13.2, #862).

MMCore's auto-shutter lives in the C++ ``snapImage`` and reaches C++ devices
only; the Zeiss stand's Colibri and TL shutter are Python devices, so a snap
with one of them in the shutter slot was dark with every device healthy
(session 2, P2: mean 105.8 against 105.8). ``MMCamera.snap`` therefore opens
and closes the slot's device itself, when it is a Python one. These tests read
the order of the calls in ``FakeCore.log``; the same sequence on the real
``UniMMCore`` is ``tests/test_lit_snap_demo_zeiss.py``.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

import numpy as np
import pytest
from pymmcore_plus import DeviceType

from log_lines import records_of
from smc.hardware.backends.mm import MMCamera
from smc.hardware.errors import HardwareError, MicroscopeHaltedError
from smc.hardware.safety import Executor
from smc.testing import FakeCore, FakeDevice

LOGGER = logging.getLogger("smc.hardware.test")
MM_LOGGER = "smc.hardware.backends.mm"

OPEN = "setShutterOpen('Colibri', True)"
CLOSE = "setShutterOpen('Colibri', False)"
SNAP = "snapImage()"


class _Core(FakeCore):
    """A ``FakeCore`` whose open, close and exposure can be made to fail on their own.

    ``FakeCore.failing`` is per label and would fail the open and the close
    alike; the gate's failure modes (m4 §13.2 D3) need them apart.
    """

    open_fault: BaseException | None = None
    close_fault: BaseException | None = None
    exposure_fault: BaseException | None = None

    def setShutterOpen(self, label: str, open_: bool) -> None:  # noqa: N802
        fault = self.open_fault if open_ else self.close_fault
        if fault is not None:
            self._record("setShutterOpen", label, open_)
            raise fault
        super().setShutterOpen(label, open_)

    def snapImage(self) -> None:  # noqa: N802
        if self.exposure_fault is not None:
            self._record("snapImage")
            raise self.exposure_fault
        super().snapImage()


def _core(*, slot: str = "Colibri", python: tuple[str, ...] = ("Colibri",)) -> _Core:
    core = _Core(
        [
            FakeDevice("Cam", DeviceType.Camera),
            FakeDevice("Colibri", DeviceType.Shutter),
            FakeDevice("TLShutter", DeviceType.Shutter),
            FakeDevice("Lamp", DeviceType.Shutter),
        ],
        camera="Cam",
        shutter=slot,
    )
    core.python_devices = set(python)
    core.image_shape = (4, 4)
    return core


def _executor(*, dry_run: bool = False) -> Executor:
    return Executor(dry_run=dry_run, lock=threading.RLock(), logger=LOGGER)


def _camera(core: Any, executor: Executor | None = None) -> MMCamera:
    return MMCamera(core, "Cam", executor or _executor(), {}, lambda: None)


def _shutter_calls(core: FakeCore) -> list[str]:
    return [line for line in core.log if line.startswith("setShutterOpen")]


def test_a_snap_opens_a_python_shutter_before_the_exposure_and_closes_it_after() -> (
    None
):
    core = _core()
    frame = _camera(core).snap()
    assert frame.shape == (4, 4)
    assert core.log == [OPEN, SNAP, CLOSE]
    assert core.getShutterOpen("Colibri") is False


def test_a_snap_sends_no_shutter_command_when_the_slot_holds_a_cpp_device() -> None:
    # The Ti2-E's case: MMCore's own auto-shutter opens a C++ shutter.
    core = _core(slot="Lamp")
    _camera(core).snap()
    assert core.log == [SNAP]


def test_a_snap_sends_no_shutter_command_with_auto_shutter_off() -> None:
    core = _core()
    core.setAutoShutter(False)
    core.log.clear()
    _camera(core).snap()
    assert core.log == [SNAP]


def test_a_snap_sends_no_shutter_command_with_an_empty_slot() -> None:
    core = _core(slot="")
    assert core.getShutterDevice() == ""
    # A core that called the empty label a Python device would be sent a
    # shutter command for it: only the gate's own check keeps it shut.
    core.isPyDevice = lambda _label: True  # type: ignore[method-assign]
    _camera(core).snap()
    assert core.log == [SNAP]


class _NoPyDevice:
    """A thin forwarding wrapper of a core that lacks ``isPyDevice``, as ``CMMCorePlus`` does."""

    def __init__(self, core: FakeCore) -> None:
        self._core = core

    def __getattr__(self, name: str) -> Any:
        if name == "isPyDevice":
            raise AttributeError(name)
        return getattr(self._core, name)


def test_a_core_without_isPyDevice_gates_nothing() -> None:  # noqa: N802
    core = _core()
    wrapper = _NoPyDevice(core)
    assert getattr(wrapper, "isPyDevice", None) is None
    # The Colibri is a Python device and is in the slot: only the missing call
    # keeps the gate shut.
    assert core.isPyDevice("Colibri") is True
    _camera(wrapper).snap()
    assert core.log == [SNAP]


def test_the_slot_is_read_at_each_snap() -> None:
    # FM-180: a channel changes the slot between two snaps.
    core = _core(python=("Colibri", "TLShutter"))
    camera = _camera(core)
    camera.snap()
    core.setShutterDevice("TLShutter")
    core.log.clear()
    camera.snap()
    assert core.log == [
        "setShutterOpen('TLShutter', True)",
        SNAP,
        "setShutterOpen('TLShutter', False)",
    ]


def test_a_failed_open_skips_the_exposure_tries_the_close_and_raises_the_open_error() -> (
    None
):
    core = _core()
    core.open_fault = RuntimeError("Colibri: no LED is selected")
    with pytest.raises(HardwareError, match="no LED is selected"):
        _camera(core).snap()
    assert core.log == [OPEN, CLOSE]


def test_a_failed_exposure_closes_the_shutter_and_raises_the_exposure_error() -> None:
    core = _core()
    core.exposure_fault = RuntimeError("the camera timed out")
    with pytest.raises(HardwareError, match="camera timed out") as info:
        _camera(core).snap()
    assert core.log == [OPEN, SNAP, CLOSE]
    assert "light may still be on" not in str(info.value)


def test_a_failed_exposure_and_a_failed_close_are_both_in_the_error() -> None:
    # FM-49: the close's failure does not replace the exposure's.
    core = _core()
    core.exposure_fault = RuntimeError("the camera timed out")
    core.close_fault = RuntimeError("the shutter did not move")
    with pytest.raises(HardwareError) as info:
        _camera(core).snap()
    text = str(info.value)
    assert "camera timed out" in text
    assert "shutter did not move" in text
    assert "light may still be on" in text
    assert isinstance(info.value.__cause__, HardwareError)


def test_a_failed_open_and_a_failed_close_are_both_in_the_error() -> None:
    core = _core()
    core.open_fault = RuntimeError("Colibri: no LED is selected")
    core.close_fault = RuntimeError("the shutter did not move")
    with pytest.raises(HardwareError) as info:
        _camera(core).snap()
    text = str(info.value)
    assert "no LED is selected" in text
    assert "shutter did not move" in text
    assert core.log == [OPEN, CLOSE]


def test_a_failed_close_says_the_light_may_still_be_on_and_returns_no_frame(
    caplog: pytest.LogCaptureFixture,
) -> None:
    core = _core()
    core.close_fault = RuntimeError("the shutter did not move")
    caplog.set_level(logging.INFO, logger=MM_LOGGER)
    with pytest.raises(HardwareError) as info:
        _camera(core).snap()
    assert "Colibri" in str(info.value)
    assert "light may still be on" in str(info.value)
    assert "the shutter did not move" in str(info.value)
    # The exposure ran: the frame existed, and is not handed to the caller.
    assert core.log == [OPEN, SNAP, CLOSE]
    errors = [r for r in records_of(caplog, "smc") if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert errors[0].getMessage().startswith("LIGHT MAY STILL BE ON: Colibri: ")
    assert "the shutter did not move" in errors[0].getMessage()


def test_the_gate_fault_is_reported_under_the_shutter_role_not_the_camera() -> None:
    core = _core()
    core.open_fault = RuntimeError("Colibri: no LED is selected")
    with pytest.raises(HardwareError) as info:
        _camera(core).snap()
    assert str(info.value).startswith("shutter: setShutterOpen('Colibri', True)")
    assert "camera:" not in str(info.value)


def test_an_interrupt_during_the_exposure_still_closes_the_shutter() -> None:
    # Ctrl-C while an LED opens or the exposure runs must not leave it lit.
    core = _core()
    core.exposure_fault = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        _camera(core).snap()
    assert core.log == [OPEN, SNAP, CLOSE]


def test_an_interrupt_during_the_open_still_closes_the_shutter() -> None:
    core = _core()
    core.open_fault = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        _camera(core).snap()
    assert core.log == [OPEN, CLOSE]


def test_an_interrupt_is_not_turned_into_a_failure_by_a_close_that_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The operator's stop is kept, and the line that says the light may be on
    # is still written (FM-49, FM-71).
    core = _core()
    core.exposure_fault = KeyboardInterrupt()
    core.close_fault = RuntimeError("the shutter did not move")
    with pytest.raises(KeyboardInterrupt):
        _camera(core).snap()
    assert core.log == [OPEN, SNAP, CLOSE]
    errors = [
        r.getMessage() for r in records_of(caplog, "smc") if r.levelno == logging.ERROR
    ]
    assert len(errors) == 1
    assert errors[0].startswith("LIGHT MAY STILL BE ON: Colibri: ")


def test_a_second_interrupt_during_the_close_says_the_light_may_be_on_and_is_raised(
    caplog: pytest.LogCaptureFixture,
) -> None:
    core = _core()
    core.exposure_fault = KeyboardInterrupt()
    core.close_fault = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        _camera(core).snap()
    assert core.log == [OPEN, SNAP, CLOSE]
    errors = [
        r.getMessage() for r in records_of(caplog, "smc") if r.levelno == logging.ERROR
    ]
    assert len(errors) == 1
    assert errors[0].startswith("LIGHT MAY STILL BE ON: Colibri: ")


def test_the_advice_for_a_light_that_may_be_on_says_what_smc_light_off_reaches() -> (
    None
):
    # `smc light off` and the page's Light off close every shutter a snap may
    # open (m4 §14.3 D8, #1013), the TL shutter in the slot included: the text
    # says so, and no longer says that they reach the light-source role only.
    core = _core(slot="TLShutter", python=("TLShutter",))
    core.close_fault = RuntimeError("the shutter did not move")
    with pytest.raises(HardwareError) as info:
        _camera(core).snap()
    text = str(info.value)
    assert "TLShutter" in text
    assert "closes every shutter a snap may open" in text
    assert "light-source role only" not in text
    assert "stand's own software" in text


def test_a_dry_run_snap_sends_no_shutter_command_and_logs_what_it_would_do(
    caplog: pytest.LogCaptureFixture,
) -> None:
    core = _core()
    caplog.set_level(logging.INFO, logger=MM_LOGGER)
    frame = _camera(core, _executor(dry_run=True)).snap()
    assert frame.shape == (4, 4)
    assert _shutter_calls(core) == []
    assert any(
        r.getMessage() == "[dry-run] would open Colibri for the exposure"
        for r in caplog.records
    )


def test_the_first_gate_logs_its_cost_at_info_and_the_next_at_debug(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # FM-178: a live view snaps every frame; the cost is said once.
    core = _core()
    caplog.set_level(logging.DEBUG, logger=MM_LOGGER)
    camera = _camera(core)
    camera.snap()
    camera.snap()
    camera.snap()
    lines = [r for r in caplog.records if "snaps open Colibri" in r.getMessage()]
    assert [r.levelno for r in lines] == [logging.INFO, logging.DEBUG, logging.DEBUG]
    assert "cannot reach a Python device" in lines[0].getMessage()


def test_a_stopped_microscope_refuses_the_snap_before_any_shutter_command() -> None:
    core = _core()
    executor = _executor()
    camera = _camera(core, executor)
    executor.halt()
    with pytest.raises(MicroscopeHaltedError):
        camera.snap()
    assert core.log == []


def test_the_snap_returns_the_frame_the_exposure_made() -> None:
    core = _core()
    core.frame_source = lambda _x, _y, _z: np.full((4, 4), 7, dtype=np.uint16)
    frame = _camera(core).snap()
    assert int(frame.mean()) == 7
