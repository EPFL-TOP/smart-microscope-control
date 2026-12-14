"""Light off and STOP close every shutter a snap may open (m4 §14, #1013).

The snap's gate opens a Python shutter that MMCore cannot (m4 §13.2), so a close
that failed leaves a device lit that the ``light_source`` role does not name: the
TL shutter, whenever a channel put it in the slot. *Light off* and the page's
STOP closed the role they knew. These tests read the facade's
``close_gate_shutters`` and the two texts that use it on ``FakeCore``; the same
paths on the real ``UniMMCore`` over ``FakeMTB`` are
``tests/test_gate_shutters_demo_zeiss.py``.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from pymmcore_plus import CMMCorePlus, DeviceType

import smc.ui.session as session_module
from smc import drive
from smc.drive import DriveResult
from smc.hardware import Microscope
from smc.hardware.capabilities import LightSource
from smc.hardware.channels import gate_shutter_name
from smc.hardware.errors import HardwareError
from smc.hardware.microscope import GateShuttersClosed
from smc.hardware.profile import Profile
from smc.hardware.roles import Role
from smc.testing import FakeCore, FakeDevice
from smc.ui.session import StandSession

MICROSCOPE_LOG = "smc.hardware.microscope"

#: The settings of the two channels, as the Zeiss's ``.cfg`` writes them.
BF = [("Core", "Shutter", "TLShutter"), ("Colibri", "LED", "None")]
GFP = [("Core", "Shutter", "Colibri"), ("Colibri", "LED", "LED-385nm")]


class _Core(FakeCore):
    """A ``FakeCore`` whose shutter closes can raise, or be sent and not obeyed.

    ``FakeCore.failing`` fails every call on a label, the readback too; a
    close that raises and a close that is ignored are two different findings
    (m4 §14.2 D3), so each has its own knob.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.close_faults: dict[str, BaseException] = {}
        self.stuck_open: set[str] = set()
        #: A close of a label here waits for its event first, as a Python shutter's
        #: own device lock holds it while a snap's open is in flight (unicore's
        #: ``with shutter:``); the event is the test's to set.
        self.holds: dict[str, threading.Event] = {}

    def setShutterOpen(self, label: str, open_: bool) -> None:  # noqa: N802
        if not open_ and label in self.holds:
            self.holds[label].wait(10.0)
        if not open_ and label in self.close_faults:
            self._record("setShutterOpen", label, open_)
            raise self.close_faults[label]
        if not open_ and label in self.stuck_open:
            self._record("setShutterOpen", label, open_)
            return
        super().setShutterOpen(label, open_)


def _core(*, python: tuple[str, ...] = ("Colibri", "TLShutter")) -> _Core:
    """A Zeiss-like stand: two Python shutters, one C++ one, the Colibri in the slot, two channels."""
    core = _Core(
        [
            FakeDevice("Cam", DeviceType.Camera),
            FakeDevice("Colibri", DeviceType.Shutter),
            FakeDevice("TLShutter", DeviceType.Shutter),
            FakeDevice("Aux", DeviceType.Shutter),
            FakeDevice("Wheel", DeviceType.State, state_labels=("one", "two")),
        ],
        camera="Cam",
        shutter="Colibri",
    )
    core.python_devices = set(python)
    core.config_groups = {"Channel": {"BF": list(BF), "GFP": list(GFP)}}
    return core


def _open(core: FakeCore, *, dry_run: bool = False) -> Microscope:
    return Microscope.from_core(
        cast("CMMCorePlus", core), Profile.demo(), dry_run=dry_run
    )


def _lit(core: FakeCore, *labels: str) -> None:
    """Leave ``labels`` open, as a snap whose close failed does."""
    for label in labels:
        core.setShutterOpen(label, True)
    core.log.clear()


@pytest.fixture
def stand() -> Iterator[tuple[Microscope, _Core]]:
    core = _core()
    microscope = _open(core)
    try:
        yield microscope, core
    finally:
        microscope.close()


def _closes(core: FakeCore) -> list[str]:
    return [line for line in core.log if line.startswith("setShutterOpen")]


# --- the names (§14.2 D4) -----------------------------------------------------


def test_gate_shutter_name_is_the_roles_it_fills_in_role_order() -> None:
    # The mapping holds the later role first: the name follows ``Role`` order.
    roles = {Role.light_source: "Colibri", Role.shutter: "Colibri", Role.camera: "Cam"}

    assert gate_shutter_name("Colibri", roles, {"GFP": "Colibri"}) == (
        "shutter/light_source"
    )


def test_gate_shutter_name_is_the_channels_that_put_it_in_the_slot_when_it_has_no_role() -> (
    None
):
    roles = {Role.shutter: "Colibri"}

    one = gate_shutter_name("TLShutter", roles, {"BF": "TLShutter", "GFP": "Colibri"})
    two = gate_shutter_name(
        "TLShutter", roles, {"BF": "TLShutter", "GFP": "Colibri", "DIC": "TLShutter"}
    )

    assert one == "the shutter of channel BF"
    assert two == "the shutter of channels BF, DIC"


def test_gate_shutter_name_falls_back_to_the_label_with_no_role_and_no_channel() -> (
    None
):
    name = gate_shutter_name("TLShutter", {Role.shutter: "Colibri"}, {"GFP": "Colibri"})

    assert name == "the shutter TLShutter (no role, no channel)"


# --- the facade (§14.2 D1 to D3) ---------------------------------------------


def test_close_gate_shutters_closes_every_python_shutter_and_no_other_device(
    stand: tuple[Microscope, _Core],
) -> None:
    microscope, core = stand
    _lit(core, "Colibri", "TLShutter", "Aux")
    # A Python device that is no shutter (a wheel) is sent no close either.
    core.python_devices.add("Wheel")

    result = microscope.close_gate_shutters()

    assert result == GateShuttersClosed(
        closed=("shutter/light_source", "the shutter of channel BF")
    )
    assert core.getShutterOpen("Colibri") is False
    assert core.getShutterOpen("TLShutter") is False
    # A C++ shutter is MMCore's own to open and close around an exposure.
    assert core.getShutterOpen("Aux") is True
    assert _closes(core) == [
        "setShutterOpen('Colibri', False)",
        "setShutterOpen('TLShutter', False)",
    ]


def test_a_core_without_python_devices_gets_an_empty_result_and_sends_nothing() -> None:
    core = _core(python=())
    microscope = _open(core)
    try:
        _lit(core, "Colibri", "TLShutter")

        result = microscope.close_gate_shutters()

        assert result == GateShuttersClosed()
        assert not result
        assert _closes(core) == []
        assert core.getShutterOpen("TLShutter") is True
    finally:
        microscope.close()


class _NoPyDevice:
    """A forwarding wrapper of a core that lacks ``isPyDevice``, as ``CMMCorePlus`` does."""

    def __init__(self, core: FakeCore) -> None:
        self._core = core

    def __getattr__(self, name: str) -> Any:
        if name == "isPyDevice":
            raise AttributeError(name)
        return getattr(self._core, name)


def test_a_core_that_has_no_ispydevice_is_sent_nothing() -> None:
    core = _core()
    microscope = Microscope.from_core(
        cast("CMMCorePlus", _NoPyDevice(core)), Profile.demo()
    )
    try:
        _lit(core, "TLShutter")
        # The TL shutter is a Python device: only the missing call keeps it shut.
        assert core.isPyDevice("TLShutter") is True

        assert microscope.close_gate_shutters() == GateShuttersClosed()
        assert _closes(core) == []
    finally:
        microscope.close()


def test_an_offline_facade_gets_an_empty_result() -> None:
    offline = Microscope.offline(Profile.demo())

    assert offline.close_gate_shutters() == GateShuttersClosed()
    assert not offline.close_gate_shutters(besides=Role.light_source)


def test_besides_skips_the_device_that_fills_the_role(
    stand: tuple[Microscope, _Core],
) -> None:
    microscope, core = stand
    _lit(core, "Colibri", "TLShutter")

    result = microscope.close_gate_shutters(besides=Role.light_source)

    assert result == GateShuttersClosed(closed=("the shutter of channel BF",))
    assert _closes(core) == ["setShutterOpen('TLShutter', False)"]
    # The caller closes that one through its own capability.
    assert core.getShutterOpen("Colibri") is True


def test_a_besides_role_nothing_fills_skips_nothing(
    stand: tuple[Microscope, _Core],
) -> None:
    microscope, _ = stand
    assert microscope.roles.get(Role.condenser) is None

    result = microscope.close_gate_shutters(besides=Role.condenser)

    assert len(result.closed) == 2


def test_a_close_that_fails_does_not_keep_the_next_one_from_being_sent(
    stand: tuple[Microscope, _Core],
) -> None:
    microscope, core = stand
    _lit(core, "Colibri", "TLShutter")
    core.close_faults["Colibri"] = RuntimeError("the LED driver does not answer")

    result = microscope.close_gate_shutters()

    # The first device failed, the second was closed all the same; nothing raised.
    assert core.getShutterOpen("TLShutter") is False
    assert result.closed == ("the shutter of channel BF",)
    assert len(result.failed) == 1
    name, cause = result.failed[0]
    assert name == "shutter/light_source"
    assert "the LED driver does not answer" in cause
    assert "\n" not in cause
    assert bool(result)


def test_a_shutter_that_still_reads_open_after_its_close_is_failed_not_closed(
    stand: tuple[Microscope, _Core],
) -> None:
    microscope, core = stand
    _lit(core, "TLShutter")
    core.stuck_open.add("TLShutter")

    result = microscope.close_gate_shutters()

    assert result.failed == (("the shutter of channel BF", "still reads open"),)
    # The Colibri was open or closed already and reads closed.
    assert result.closed == ("shutter/light_source",)


def test_a_preset_read_that_fails_still_closes_every_shutter_and_names_by_role_or_label(
    stand: tuple[Microscope, _Core], caplog: pytest.LogCaptureFixture
) -> None:
    microscope, core = stand
    _lit(core, "Colibri", "TLShutter")

    closes_when_read: list[list[str]] = []

    def broken(group: str, name: str) -> Any:
        closes_when_read.append(_closes(core))
        raise RuntimeError("config data cannot be read")

    core.getConfigData = broken  # type: ignore[method-assign]
    caplog.set_level(logging.WARNING, logger=MICROSCOPE_LOG)

    result = microscope.close_gate_shutters()

    # Every close was sent before the names were read: the cut comes first (FM-62).
    assert closes_when_read == [
        [
            "setShutterOpen('Colibri', False)",
            "setShutterOpen('TLShutter', False)",
        ]
    ]
    assert core.getShutterOpen("Colibri") is False
    assert core.getShutterOpen("TLShutter") is False
    assert result.closed == (
        "shutter/light_source",
        "the shutter TLShutter (no role, no channel)",
    )
    assert any("config data cannot be read" in r.getMessage() for r in caplog.records)


class _BlockingConsole(logging.Handler):
    """A handler whose first line (the first that holds ``on``) never returns until released: a QuickEdit selection on Windows (FM-62)."""

    def __init__(self, on: str = "") -> None:
        super().__init__(level=logging.INFO)
        self.reached = threading.Event()
        # Not ``release``: that is ``logging.Handler``'s own method.
        self.let_go = threading.Event()
        self._on = on
        self._first = True

    def emit(self, record: logging.LogRecord) -> None:
        if self._first and self._on in record.getMessage():
            self._first = False
            self.reached.set()
            self.let_go.wait(10.0)


def test_a_console_that_blocks_on_a_close_line_does_not_hold_the_next_shutter_open(
    stand: tuple[Microscope, _Core],
) -> None:
    # The closes' own lines are written once all are sent, as the stops' are: a
    # blocked console holds the lines back, never a shutter open (FM-62).
    microscope, core = stand
    _lit(core, "Colibri", "TLShutter")
    console = _BlockingConsole()
    logger = logging.getLogger(MICROSCOPE_LOG)
    level = logger.level
    logger.addHandler(console)
    logger.setLevel(logging.INFO)
    results: list[GateShuttersClosed] = []
    closer = threading.Thread(
        target=lambda: results.append(microscope.close_gate_shutters()),
        name="gate-closer",
        daemon=True,
    )
    try:
        closer.start()
        assert console.reached.wait(5.0)

        # The thread is blocked inside a log line: both shutters already read closed.
        assert core.getShutterOpen("Colibri") is False
        assert core.getShutterOpen("TLShutter") is False
        assert closer.is_alive()
    finally:
        console.let_go.set()
        closer.join(5.0)
        logger.removeHandler(console)
        logger.setLevel(level)
    assert not closer.is_alive()
    assert len(results[0].closed) == 2


def test_a_list_of_devices_that_cannot_be_read_is_a_finding_and_not_an_exception(
    stand: tuple[Microscope, _Core],
) -> None:
    microscope, core = stand

    def broken() -> Any:
        raise RuntimeError("the core does not answer")

    core.getLoadedDevices = broken  # type: ignore[method-assign]

    result = microscope.close_gate_shutters()

    assert result.closed == ()
    assert len(result.failed) == 1
    assert result.failed[0][0] == "the stand's shutters"
    assert "the core does not answer" in result.failed[0][1]


def test_gate_shutter_names_are_the_names_close_gate_shutters_gives_and_send_nothing(
    stand: tuple[Microscope, _Core],
) -> None:
    microscope, core = stand
    _lit(core, "Colibri", "TLShutter")

    names = microscope.gate_shutter_names()

    assert names == ("shutter/light_source", "the shutter of channel BF")
    assert names == microscope.close_gate_shutters().closed
    # The names were read before anything was closed: nothing was sent for them.
    assert core.getShutterOpen("Colibri") is False  # by the call just above
    core.log.clear()
    assert microscope.gate_shutter_names() == names
    assert _closes(core) == []


def test_gate_shutter_names_are_empty_on_a_stand_with_no_python_shutter() -> None:
    core = _core(python=())
    microscope = _open(core)
    try:
        assert microscope.gate_shutter_names() == ()
    finally:
        microscope.close()


def test_gate_shutter_names_are_empty_for_an_offline_facade() -> None:
    microscope = Microscope.offline(Profile.demo())

    assert microscope.gate_shutter_names() == ()


def test_gate_shutter_names_are_empty_and_one_warning_when_the_list_cannot_be_read(
    stand: tuple[Microscope, _Core], caplog: pytest.LogCaptureFixture
) -> None:
    microscope, core = stand

    def broken() -> Any:
        raise RuntimeError("the core does not answer")

    core.getLoadedDevices = broken  # type: ignore[method-assign]
    caplog.set_level(logging.WARNING, logger=MICROSCOPE_LOG)

    assert microscope.gate_shutter_names() == ()
    assert any("could not be listed" in r.getMessage() for r in caplog.records)


def test_an_interrupt_during_a_close_is_raised(
    stand: tuple[Microscope, _Core],
) -> None:
    microscope, core = stand
    core.close_faults["Colibri"] = KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        microscope.close_gate_shutters()


def test_gate_shutters_are_closed_while_halted_and_in_dry_run() -> None:
    core = _core()
    microscope = _open(core, dry_run=True)
    try:
        _lit(core, "Colibri", "TLShutter")
        microscope.stop()  # no stage on this stand: nothing refuses, and it stays halted
        assert microscope.state().halted

        result = microscope.close_gate_shutters()

        assert len(result.closed) == 2
        assert core.getShutterOpen("Colibri") is False
        assert core.getShutterOpen("TLShutter") is False
    finally:
        microscope.close()


# --- Light off (§14.3 D5) -----------------------------------------------------


def _demo_with_a_shutter_light(*, dry_run: bool) -> Microscope:
    """The demo stand (no Python device) with its White Light Shutter as the light source, which switches."""
    profile = Profile.demo().model_copy(deep=True)
    profile.roles.assign[Role.light_source] = "White Light Shutter"
    return Microscope.from_core(
        cast("CMMCorePlus", FakeCore.demo_like()), profile, dry_run=dry_run
    )


def test_light_off_text_is_unchanged_on_a_stand_with_no_gate_shutter() -> None:
    microscope = _demo_with_a_shutter_light(dry_run=False)
    try:
        assert drive.switch_light(microscope, False) == DriveResult("light off")
    finally:
        microscope.close()


def test_light_off_text_in_dry_run_is_unchanged_on_a_stand_with_no_gate_shutter() -> (
    None
):
    microscope = _demo_with_a_shutter_light(dry_run=True)
    try:
        assert drive.switch_light(microscope, False) == DriveResult(
            "light off (dry run: switching off is sent all the same)"
        )
    finally:
        microscope.close()


def test_light_off_names_the_gate_shutters_it_closed_too_before_the_dry_run_suffix() -> (
    None
):
    core = _core()
    microscope = _open(core, dry_run=True)
    try:
        _lit(core, "Colibri", "TLShutter")

        result = drive.switch_light(microscope, False)

        assert result == DriveResult(
            "light off; closed too: the shutter of channel BF "
            "(dry run: switching off is sent all the same)"
        )
        assert core.getShutterOpen("TLShutter") is False
    finally:
        microscope.close()


def test_light_off_closes_the_light_source_first_then_the_other_gate_shutters(
    stand: tuple[Microscope, _Core],
) -> None:
    microscope, core = stand
    _lit(core, "Colibri", "TLShutter")

    result = drive.switch_light(microscope, False)

    assert result == DriveResult("light off; closed too: the shutter of channel BF")
    assert _closes(core) == [
        "setShutterOpen('Colibri', False)",
        "setShutterOpen('TLShutter', False)",
    ]


def test_light_off_that_leaves_a_gate_shutter_open_is_not_reached(
    stand: tuple[Microscope, _Core],
) -> None:
    microscope, core = stand
    _lit(core, "Colibri", "TLShutter")
    core.stuck_open.add("TLShutter")

    result = drive.switch_light(microscope, False)

    assert result == DriveResult(
        "light off; the shutter of channel BF did not close (still reads open): "
        "the light may still be on",
        reached=False,
    )


def test_light_off_closes_the_gate_shutters_when_the_light_sources_off_raises(
    stand: tuple[Microscope, _Core], caplog: pytest.LogCaptureFixture
) -> None:
    # The Zeiss's Colibri is the light source and a Python shutter: an LED that
    # does not switch off raises, and the TL shutter a failed snap left open must
    # still be closed (fix round of #1013, plan amendment A2).
    microscope, core = stand
    _lit(core, "Colibri", "TLShutter")
    core.close_faults["Colibri"] = RuntimeError("the LED does not switch off")
    caplog.set_level(logging.WARNING, logger="smc.drive")

    with pytest.raises(HardwareError, match="the LED does not switch off"):
        drive.switch_light(microscope, False)

    assert core.getShutterOpen("TLShutter") is False
    # No `besides`: the light source's shutter close is tried a second time, and
    # a close that fails is a WARNING, never a replacement of the error raised.
    assert _closes(core) == [
        "setShutterOpen('Colibri', False)",
        "setShutterOpen('Colibri', False)",
        "setShutterOpen('TLShutter', False)",
    ]
    assert any(
        "shutter/light_source did not close" in r.getMessage()
        and "the LED does not switch off" in r.getMessage()
        for r in caplog.records
    )


def test_light_off_whose_read_back_raises_still_closes_the_gate_shutters(
    stand: tuple[Microscope, _Core], monkeypatch: pytest.MonkeyPatch
) -> None:
    microscope, core = stand
    _lit(core, "Colibri", "TLShutter")
    light = microscope.require(LightSource)

    def unreadable() -> bool | None:
        raise HardwareError("light_source: the switch does not answer")

    monkeypatch.setattr(light, "is_on", unreadable)

    with pytest.raises(HardwareError, match="the switch does not answer"):
        drive.switch_light(microscope, False)

    assert core.getShutterOpen("TLShutter") is False
    assert core.getShutterOpen("Colibri") is False


def test_light_off_that_raises_is_not_replaced_by_a_failure_of_the_closes(
    stand: tuple[Microscope, _Core], caplog: pytest.LogCaptureFixture
) -> None:
    microscope, core = stand
    core.close_faults["Colibri"] = RuntimeError("the LED does not switch off")

    def broken(*, besides: Role | None = None) -> GateShuttersClosed:
        raise RuntimeError("the closes failed too")

    microscope.close_gate_shutters = broken  # type: ignore[method-assign]
    caplog.set_level(logging.WARNING, logger="smc.drive")

    with pytest.raises(HardwareError, match="the LED does not switch off"):
        drive.switch_light(microscope, False)

    assert any("the closes failed too" in r.getMessage() for r in caplog.records)


def test_light_off_that_raises_does_not_swallow_an_interrupt_of_the_closes(
    stand: tuple[Microscope, _Core],
) -> None:
    microscope, core = stand
    core.close_faults["Colibri"] = RuntimeError("the LED does not switch off")

    def interrupted(*, besides: Role | None = None) -> GateShuttersClosed:
        raise KeyboardInterrupt

    microscope.close_gate_shutters = interrupted  # type: ignore[method-assign]

    with pytest.raises(KeyboardInterrupt):
        drive.switch_light(microscope, False)


def test_light_off_interrupted_in_the_light_source_is_raised_and_closes_nothing_else(
    stand: tuple[Microscope, _Core],
) -> None:
    # Only an `Exception` of the light source's off sends the closes (plan A2): an
    # operator's Ctrl-C is raised at once and is not turned into more hardware calls.
    microscope, core = stand
    _lit(core, "Colibri", "TLShutter")
    core.close_faults["Colibri"] = KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        drive.switch_light(microscope, False)

    assert _closes(core) == ["setShutterOpen('Colibri', False)"]
    assert core.getShutterOpen("TLShutter") is True


def test_light_on_that_raises_closes_nothing(
    stand: tuple[Microscope, _Core],
) -> None:
    # Only an off is a cut: an on that fails leaves the gate's shutters as they are.
    microscope, core = stand
    _lit(core, "TLShutter")
    microscope.stop()

    with pytest.raises(HardwareError):
        drive.switch_light(microscope, True)

    assert core.getShutterOpen("TLShutter") is True


def test_light_on_is_unchanged_and_closes_nothing(
    stand: tuple[Microscope, _Core],
) -> None:
    microscope, core = stand
    _lit(core, "TLShutter")

    result = drive.switch_light(microscope, True)

    assert result == DriveResult("light on")
    assert core.getShutterOpen("TLShutter") is True


# --- the page's STOP (§14.3 D6) -----------------------------------------------


@pytest.fixture
def session(stand: tuple[Microscope, _Core], tmp_path: Path) -> Iterator[StandSession]:
    microscope, _ = stand
    held = StandSession(microscope, tmp_path / "run.json", entry_points=[])
    try:
        yield held
    finally:
        held.close()


def _stop_note(session: StandSession) -> str:
    note = session.status().stop_note
    assert note is not None
    return note


def test_stop_note_is_unchanged_on_a_stand_with_no_gate_shutter(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    held = StandSession(fake_microscope, tmp_path / "run.json", entry_points=[])
    try:
        held.stop()

        assert _stop_note(held) == (
            "stopped: the stand is halted (Resume clears the halt)"
        )
    finally:
        held.close()


def test_stop_note_ends_with_the_gate_shutters_closed(
    stand: tuple[Microscope, _Core], session: StandSession
) -> None:
    _, core = stand
    _lit(core, "Colibri", "TLShutter")

    session.stop()

    assert _stop_note(session) == (
        "stopped: the stand is halted (Resume clears the halt). "
        "Closed: shutter/light_source, the shutter of channel BF."
    )
    assert core.getShutterOpen("Colibri") is False
    assert core.getShutterOpen("TLShutter") is False
    assert "TLShutter" not in _stop_note(session)


def test_stop_starts_the_closes_before_it_sends_the_stand_stop(
    stand: tuple[Microscope, _Core], session: StandSession
) -> None:
    # Beside the stops, and before them (m4 §14.3 D6, the lead's option A of the
    # Plan deviation on #1013): a close that waits for a shutter's device lock, or
    # the stops' last line blocking a console, must not hold a shutter open.
    microscope, core = stand
    _lit(core, "TLShutter")
    close_begun = threading.Event()
    begun_when_the_stop_was_sent: list[bool] = []
    real_stop = microscope.stop
    real_close = microscope.close_gate_shutters

    def stop() -> None:
        # Waits for the closes' start: a closes' thread started after this call
        # would never set it, and the wait would run out.
        begun_when_the_stop_was_sent.append(close_begun.wait(5.0))
        real_stop()

    def close(*, besides: Role | None = None) -> GateShuttersClosed:
        close_begun.set()
        return real_close(besides=besides)

    microscope.stop = stop  # type: ignore[method-assign]
    microscope.close_gate_shutters = close  # type: ignore[method-assign]

    session.stop()

    assert begun_when_the_stop_was_sent == [True]
    assert core.getShutterOpen("TLShutter") is False


def _closer_thread() -> threading.Thread | None:
    """The thread STOP's closes run on, while it is alive."""
    return next(
        (t for t in threading.enumerate() if t.name == "stop-gate-shutters"), None
    )


def test_a_console_blocked_on_the_halt_line_does_not_hold_the_gate_shutters_open(
    stand: tuple[Microscope, _Core], session: StandSession
) -> None:
    # `Microscope.stop()` writes `microscope: halted` once its stops are sent; a
    # console blocked on it (a QuickEdit selection) held back the closes, which
    # came after it, and both shutters stayed open (the Plan deviation on #1013).
    _, core = stand
    _lit(core, "Colibri", "TLShutter")
    console = _BlockingConsole(on="microscope: halted")
    logger = logging.getLogger(MICROSCOPE_LOG)
    level = logger.level
    logger.addHandler(console)
    logger.setLevel(logging.INFO)
    stopper = threading.Thread(target=session.stop, name="stopper", daemon=True)
    try:
        stopper.start()
        assert console.reached.wait(5.0)

        # The stop is blocked on its own last line: the closes do not wait for it.
        assert stopper.is_alive()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and (
            core.getShutterOpen("Colibri") or core.getShutterOpen("TLShutter")
        ):
            time.sleep(0.01)
        assert core.getShutterOpen("Colibri") is False
        assert core.getShutterOpen("TLShutter") is False
    finally:
        console.let_go.set()
        stopper.join(5.0)
        logger.removeHandler(console)
        logger.setLevel(level)
    assert not stopper.is_alive()


def test_stop_returns_within_the_bound_when_a_close_waits_for_a_shutters_open(
    stand: tuple[Microscope, _Core],
    session: StandSession,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A close waits for the device lock a snap's open holds (unicore's `with
    # shutter:`): the page's STOP says so after the bound and goes on, and the
    # close says how it ended in the log once the open has returned.
    _, core = stand
    _lit(core, "Colibri", "TLShutter")
    release = threading.Event()
    core.holds["TLShutter"] = release
    monkeypatch.setattr(session_module, "_GATE_CLOSE_WAIT_S", 0.2)
    caplog.set_level(logging.INFO, logger="smc.ui.session")
    stopper = threading.Thread(target=session.stop, name="stopper", daemon=True)
    daemon = False
    try:
        stopper.start()
        # Not a measure of time: an unbounded wait would stay here until `release`.
        stopper.join(5.0)
        returned = not stopper.is_alive()
        # A close stuck behind a vendor call must never keep the process alive.
        waiting = _closer_thread()
        daemon = waiting is not None and waiting.daemon
    finally:
        release.set()
        stopper.join(5.0)
    assert returned
    assert daemon
    note = _stop_note(session)
    assert note == (
        "stopped: the stand is halted (Resume clears the halt). "
        "closing shutter/light_source, the shutter of channel BF is still waiting "
        "(a shutter's open has not returned): the light may still be on."
    )
    assert "TLShutter" not in note
    # The close that was still waiting ended after the note: said in the log, and
    # the shutter reads closed.
    _join_the_closer()
    assert core.getShutterOpen("TLShutter") is False
    ended = [r for r in caplog.records if "have ended" in r.getMessage()]
    assert len(ended) == 1
    assert (
        "Closed: shutter/light_source, the shutter of channel BF."
        in ended[0].getMessage()
    )
    assert ended[0].levelno == logging.INFO


def test_a_close_that_ended_after_the_note_without_closing_is_a_warning_in_the_log(
    stand: tuple[Microscope, _Core],
    session: StandSession,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The note said the close was still waiting and is never updated: a verdict
    # that says the light may be on is not an INFO line (FM-49).
    _, core = stand
    _lit(core, "Colibri", "TLShutter")
    release = threading.Event()
    core.holds["TLShutter"] = release
    core.stuck_open.add("TLShutter")
    monkeypatch.setattr(session_module, "_GATE_CLOSE_WAIT_S", 0.2)
    caplog.set_level(logging.INFO, logger="smc.ui.session")
    stopper = threading.Thread(target=session.stop, name="stopper", daemon=True)
    try:
        stopper.start()
        stopper.join(5.0)
    finally:
        release.set()
        stopper.join(5.0)
    _join_the_closer()

    ended = [r for r in caplog.records if "have ended" in r.getMessage()]
    assert len(ended) == 1
    assert "the shutter of channel BF did not close (still reads open)" in (
        ended[0].getMessage()
    )
    assert ended[0].levelno == logging.WARNING


def _join_the_closer() -> None:
    """Wait for the thread STOP's closes ran on, if it is still there, and say so when it does not end."""
    closer = _closer_thread()
    if closer is not None:
        closer.join(5.0)
        assert not closer.is_alive()


def test_the_still_waiting_sentence_says_the_shutters_when_they_cannot_be_named(
    stand: tuple[Microscope, _Core],
    session: StandSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, core = stand
    _lit(core, "TLShutter")
    release = threading.Event()
    core.holds["TLShutter"] = release
    monkeypatch.setattr(session_module, "_GATE_CLOSE_WAIT_S", 0.2)
    # The names are read after the bound, by the stop's thread, from the core's
    # lists: they fail there, and the closes' own thread lists the shutters as
    # usual, however late a loaded runner starts it (FM-44).
    real_listing = core.getLoadedDevices

    def listing() -> Any:
        if threading.current_thread().name != "stop-gate-shutters":
            raise RuntimeError("the core does not answer")
        return real_listing()

    core.getLoadedDevices = listing  # type: ignore[method-assign]
    stopper = threading.Thread(target=session.stop, name="stopper", daemon=True)
    try:
        stopper.start()
        stopper.join(5.0)
        returned = not stopper.is_alive()
    finally:
        release.set()
        stopper.join(5.0)
    _join_the_closer()
    assert returned
    assert _stop_note(session).endswith(
        "closing the shutters a snap may open is still waiting "
        "(a shutter's open has not returned): the light may still be on."
    )
    assert core.getShutterOpen("TLShutter") is False


class _SimulatedClock:
    """``session_module``'s ``time``, whose ``monotonic`` moves only by the waits a ``_RecordingEvent`` records.

    The count of a wait's slices then does not depend on how long a slice lasts on
    the runner: a loaded macOS runner made two ``wait(0.1)`` outlast a budget of
    0.35 s, and the count read 2 where it reads 4 (#1021). Every other name is the
    real ``time``'s.
    """

    def __init__(self) -> None:
        self.now_s = 0.0

    def monotonic(self) -> float:
        return self.now_s

    def __getattr__(self, name: str) -> object:
        return getattr(time, name)


class _RecordingEvent(threading.Event):
    """An ``Event`` that keeps the timeout of every ``wait`` and moves ``clock`` by it."""

    def __init__(self, clock: _SimulatedClock | None = None) -> None:
        super().__init__()
        self.timeouts: list[float | None] = []
        self._clock = clock

    def wait(self, timeout: float | None = None) -> bool:
        self.timeouts.append(timeout)
        ended = super().wait(timeout)
        if self._clock is not None and timeout is not None:
            self._clock.now_s += timeout
        return ended


def test_the_wait_for_the_closes_is_made_of_short_slices_so_that_ctrl_c_is_heard_on_windows(
    stand: tuple[Microscope, _Core], monkeypatch: pytest.MonkeyPatch
) -> None:
    # One long wait is not interrupted by Ctrl-C on Windows (FM-83).
    microscope, core = stand
    _lit(core, "TLShutter")
    release = threading.Event()
    core.holds["TLShutter"] = release
    monkeypatch.setattr(session_module, "_GATE_CLOSE_WAIT_S", 0.35)
    clock = _SimulatedClock()
    monkeypatch.setattr(session_module, "time", clock)
    closing = session_module._GateShuttersClosing(microscope)
    recorded = _RecordingEvent(clock)
    closing._ended = recorded
    closing.start()
    try:
        closing.sentences()
    finally:
        release.set()
    _join_the_closer()

    # Slices of 0.1 s that together make the whole budget: not one wait of 0.35 s,
    # and not a wait that gives up after its first slice.
    slice_s = session_module._WAIT_SLICE_S
    assert slice_s <= 0.1
    assert recorded.timeouts[:-1] == [slice_s] * (len(recorded.timeouts) - 1)
    assert all(
        timeout is not None and 0 < timeout <= slice_s for timeout in recorded.timeouts
    )
    assert sum(t for t in recorded.timeouts if t is not None) == pytest.approx(0.35)


def test_an_interrupt_inside_the_closes_is_said_in_the_note_and_not_waited_for(
    stand: tuple[Microscope, _Core],
    session: StandSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A BaseException that is not an Exception ends the closes' thread: it must
    # still say how, and STOP must not wait out its bound for a close that ended.
    _, core = stand
    _lit(core, "Colibri", "TLShutter")
    core.close_faults["TLShutter"] = KeyboardInterrupt()
    monkeypatch.setattr(session_module, "_GATE_CLOSE_WAIT_S", 0.3)

    session.stop()

    note = _stop_note(session)
    assert note.endswith(
        "the shutters a snap may open could not be closed: KeyboardInterrupt."
    )
    assert "still waiting" not in note


def test_stop_closes_after_the_stops_when_the_interpreter_refuses_a_thread(
    stand: tuple[Microscope, _Core],
    session: StandSession,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    microscope, core = stand
    _lit(core, "Colibri", "TLShutter")
    real_start = threading.Thread.start

    def start(self: threading.Thread) -> None:
        if self.name == "stop-gate-shutters":
            raise RuntimeError("can't start new thread")
        real_start(self)

    monkeypatch.setattr(threading.Thread, "start", start)
    caplog.set_level(logging.WARNING, logger="smc.ui.session")
    # The refusal is said after the stops, never before them: a line written first
    # is one a blocked console holds the stops behind (FM-62).
    said_before_the_stop: list[bool] = []
    real_stop = microscope.stop

    def stop() -> None:
        said_before_the_stop.append(
            any("no thread for the closes" in r.getMessage() for r in caplog.records)
        )
        real_stop()

    microscope.stop = stop  # type: ignore[method-assign]

    session.stop()

    assert _stop_note(session) == (
        "stopped: the stand is halted (Resume clears the halt). "
        "Closed: shutter/light_source, the shutter of channel BF."
    )
    assert core.getShutterOpen("TLShutter") is False
    assert said_before_the_stop == [False]
    assert any("no thread for the closes" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("ending", ["", "."], ids=["no full stop", "full stop"])
def test_stop_closes_the_shutters_after_a_stop_that_failed(
    stand: tuple[Microscope, _Core], session: StandSession, ending: str
) -> None:
    # The sentences join the note by ". ", or by one space when it ends with a
    # full stop already (D6): never a doubled one.
    microscope, core = stand
    _lit(core, "TLShutter")

    def failing() -> None:
        raise HardwareError(f"the emergency stop failed for z{ending}")

    microscope.stop = failing  # type: ignore[method-assign]

    session.stop()

    note = _stop_note(session)
    assert note == (
        "the stop failed: the emergency stop failed for z. "
        "Closed: shutter/light_source, the shutter of channel BF."
    )
    assert core.getShutterOpen("TLShutter") is False


def test_stop_note_says_which_shutter_did_not_close(
    stand: tuple[Microscope, _Core], session: StandSession
) -> None:
    _, core = stand
    _lit(core, "Colibri", "TLShutter")
    core.stuck_open.add("TLShutter")

    session.stop()

    assert _stop_note(session) == (
        "stopped: the stand is halted (Resume clears the halt). "
        "Closed: shutter/light_source. "
        "the shutter of channel BF did not close (still reads open): "
        "the light may still be on."
    )


def test_stop_never_raises_when_the_shutters_cannot_be_closed(
    stand: tuple[Microscope, _Core], session: StandSession
) -> None:
    microscope, _ = stand

    def broken(*, besides: Role | None = None) -> GateShuttersClosed:
        raise RuntimeError("unexpected\nfailure")

    microscope.close_gate_shutters = broken  # type: ignore[method-assign]

    session.stop()

    assert _stop_note(session) == (
        "stopped: the stand is halted (Resume clears the halt). "
        "the shutters a snap may open could not be closed: unexpected failure."
    )


def test_stop_with_the_stand_closed_closes_nothing(
    stand: tuple[Microscope, _Core], session: StandSession
) -> None:
    _, core = stand
    _lit(core, "TLShutter")
    session.disconnect()
    assert session.join(5)

    session.stop()

    note = _stop_note(session)
    assert "nothing to stop" in note
    assert "Closed" not in note
    # No false alarm either: nothing was asked of a stand that is not there.
    assert "could not be closed" not in note
    # Disconnect releases the stand and switches nothing off (§14.3 D6): with the
    # stand closed STOP calls no device.
    assert _closes(core) == []
