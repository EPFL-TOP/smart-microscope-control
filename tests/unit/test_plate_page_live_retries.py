"""Live tries a snap that failed again, a bounded number of times, before it ends (m5 §5.1, #843).

At the Ti2-E (session 8) the camera's snap failed five times in about two minutes on a
device fault of the lamp (``DiaLamp`` error -9), each ended live at its first frame, and
the next snap worked. The camera here is scripted: each snap does what the next word of
its script says, so a test names the failures it wants and where. Texts are asserted whole
(FM-45), threads meet on ``Event`` and every wait is bounded (FM-44), and no test depends
on how many frames a loop managed in a time (FM-96).
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import cast

import numpy as np
import pytest

import smc.ui.session as session_module
from smc.hardware import Microscope
from smc.hardware.capabilities import XY, Camera
from smc.hardware.errors import (
    CapabilityMissingError,
    DeviceTimeoutError,
    HardwareError,
    MicroscopeBusyError,
    MicroscopeHaltedError,
    MotionInProgressError,
    SafetyRefusedError,
)
from smc.hardware.roles import Role
from smc.ui.controller import PlatePage
from smc.ui.frames import Frame

#: Seconds a test waits for the other thread before it gives up: a bound, never a timing (FM-44).
BOUND_S = 10.0

TIMED_OUT = "the camera timed out"


def _device_fault() -> Exception:
    """What the fault translator raises for a core's ``RuntimeError``: a bare ``HardwareError``."""
    return HardwareError(TIMED_OUT)


class ScriptedCamera:
    """The six methods of ``Camera``; snap number ``n`` does what word ``n`` of the script says.

    ``"ok"`` gives the frame, ``"fail"`` raises what ``fail_with`` builds, ``"block"`` waits for
    ``release`` and then gives the frame, and ``"block-fail"`` waits and then fails. After the
    script, ``then`` says what every further snap does. Every wait is bounded (FM-44).
    """

    def __init__(
        self,
        script: tuple[str, ...] = (),
        *,
        then: str = "ok",
        fail_with: Callable[[], Exception] = _device_fault,
    ) -> None:
        self.frame = np.arange(60, dtype=np.uint16).reshape(6, 10)
        self._script = script
        self._then = then
        self._fail_with = fail_with
        self._lock = threading.Lock()
        self.snaps = 0
        self.release = threading.Event()

    def snap(self) -> np.ndarray:
        with self._lock:
            self.snaps += 1
            word = (
                self._script[self.snaps - 1]
                if self.snaps <= len(self._script)
                else self._then
            )
        if word.startswith("block"):
            assert self.release.wait(BOUND_S), "the test never released the snap"
        if word in ("fail", "block-fail"):
            # Built here, so that nothing the camera holds keeps the error (FM-98).
            raise self._fail_with()
        return self.frame

    def exposure_ms(self) -> float:
        return 5.0

    def set_exposure_ms(self, value_ms: float) -> float:
        return value_ms

    def image_shape(self) -> tuple[int, int]:
        return (6, 10)

    def bit_depth(self) -> int:
        return 16

    def pixel_size_um(self) -> float:
        return 0.65


@pytest.fixture(autouse=True)
def _no_wait_between_tries(monkeypatch: pytest.MonkeyPatch) -> None:
    """The retries come at once: a test that is about the wait sets its own (FM-96)."""
    monkeypatch.setattr(session_module, "LIVE_RETRY_WAIT_S", 0.0)


@pytest.fixture
def page(fake_microscope: Microscope, tmp_path: Path) -> Iterator[PlatePage]:
    controller = PlatePage(fake_microscope, tmp_path / "run.json", entry_points=[])
    try:
        yield controller
    finally:
        controller.close()


@pytest.fixture
def taken(monkeypatch: pytest.MonkeyPatch) -> list[Frame | str]:
    """Everything ``_take_frame`` returns, in order: a frame, or the text of a failure."""
    returned: list[Frame | str] = []
    original = session_module.StandSession._take_frame

    def recording(self: PlatePage, series: int | None = None) -> Frame | str:
        result = original(self, series=series)
        returned.append(result)
        return result

    monkeypatch.setattr(session_module.StandSession, "_take_frame", recording)
    return returned


def _wait_for(predicate: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + BOUND_S
    while not predicate():
        assert time.monotonic() < deadline, f"{what} not seen within {BOUND_S} s"
        time.sleep(0.005)


def _wait_for_snaps(camera: ScriptedCamera, count: int) -> None:
    _wait_for(lambda: camera.snaps >= count, f"snap number {count}")


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "smc.ui.session" and record.levelno == logging.WARNING
    ]


def test_a_snap_that_fails_once_is_tried_again_and_live_goes_on(
    page: PlatePage,
    fake_microscope: Microscope,
    taken: list[Frame | str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    camera = ScriptedCamera(("ok", "ok", "fail"))
    fake_microscope.override(Camera, camera)
    with caplog.at_level(logging.WARNING, logger="smc.ui.session"):
        page.live(True)
        _wait_for_snaps(camera, 6)
        assert page.is_live
        page.live(False)
        assert page.join(BOUND_S)
    assert page.status().outcome is not None
    assert re.fullmatch(
        r"live ended: \d+ frames in \d+\.\d s", page.status().outcome or ""
    )
    assert isinstance(taken[2], str)
    frames = [item for item in taken if isinstance(item, Frame)]
    assert [f.number for f in frames[:3]] == [1, 2, 3]
    # Nothing moved: the frames on both sides of the failure are one series (m5 §24.4).
    assert frames[1].series == frames[2].series
    assert _warnings(caplog) == [
        f"live: the snap failed after 2 frames (try 1 of 3): HardwareError: {TIMED_OUT}"
    ]


def test_a_live_ends_after_three_retries_and_says_so(
    page: PlatePage,
    fake_microscope: Microscope,
    caplog: pytest.LogCaptureFixture,
) -> None:
    camera = ScriptedCamera(("ok", "ok"), then="fail")
    fake_microscope.override(Camera, camera)
    with caplog.at_level(logging.WARNING, logger="smc.ui.session"):
        page.live(True)
        assert page.join(BOUND_S)
    assert camera.snaps == 2 + 4
    assert page.status().outcome == (
        f"live ended after 2 frames: HardwareError: {TIMED_OUT} "
        "(the snap failed 4 times in a row)"
    )
    assert _warnings(caplog) == [
        f"live: the snap failed after 2 frames (try {k} of 3): HardwareError: {TIMED_OUT}"
        for k in (1, 2, 3)
    ]
    kept = page.frame()
    assert kept is not None
    assert kept.number == 2


def test_a_good_frame_between_failures_resets_the_count(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # Three failures, a frame, three failures, a frame: six failures, never four in a row.
    camera = ScriptedCamera(
        ("fail", "fail", "fail", "ok", "fail", "fail", "fail", "ok", "ok")
    )
    fake_microscope.override(Camera, camera)
    page.live(True)
    _wait_for_snaps(camera, 12)
    assert page.is_live
    page.live(False)
    assert page.join(BOUND_S)
    assert re.fullmatch(
        r"live ended: \d+ frames in \d+\.\d s", page.status().outcome or ""
    )


def test_a_failure_that_is_not_a_device_fault_ends_live_at_once(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # A frame of the wrong shape is no fault a second snap can mend.
    camera = ScriptedCamera()
    camera.frame = np.zeros((2, 3, 4), dtype=np.uint16)
    fake_microscope.override(Camera, camera)
    page.live(True)
    assert page.join(BOUND_S)
    assert camera.snaps == 1
    assert page.status().outcome == (
        "live ended after 0 frames: the camera returned a uint16 frame of shape "
        "(2, 3, 4); the page shows 2-D uint8 or uint16 frames"
    )


@pytest.mark.parametrize(
    ("make", "said"),
    [
        pytest.param(
            MicroscopeHaltedError,
            "MicroscopeHaltedError: the microscope was stopped; press Resume to continue",
            id="halted",
        ),
        pytest.param(
            lambda: MicroscopeBusyError("camera: snap", 5.0),
            "MicroscopeBusyError: camera: snap has held the microscope for 5.0 s; the "
            "device driver may be hung. If the call is legitimately long, raise "
            "[micromanager] device_timeout_ms in the profile; otherwise restart the "
            "device or the program.",
            id="busy",
        ),
        pytest.param(
            lambda: MotionInProgressError(("XY",)),
            "MotionInProgressError: `XY` is still moving; wait for it or press STOP; "
            "if it never settles, press STOP, check the stand, then press Resume",
            id="motion",
        ),
        pytest.param(
            lambda: SafetyRefusedError("the jog is longer than the limit"),
            "SafetyRefusedError: the jog is longer than the limit",
            id="safety-refused",
        ),
        pytest.param(
            lambda: CapabilityMissingError("Camera", Role.camera, ("xy_stage",)),
            "CapabilityMissingError: Camera needs the 'camera' role, which no loaded "
            "device fills (available roles: xy_stage). Assign one in the profile under "
            "[roles.assign], or check `smc devices` for candidates.",
            id="no-camera",
        ),
        pytest.param(
            lambda: DeviceTimeoutError("the camera stayed busy for 5 s"),
            "DeviceTimeoutError: the camera stayed busy for 5 s",
            id="device-timeout",
        ),
        pytest.param(
            lambda: ValueError("the exposure is not a number"),
            "ValueError: the exposure is not a number",
            id="value-error",
        ),
        pytest.param(
            lambda: RuntimeError("an adapter's own error"),
            "RuntimeError: an adapter's own error",
            id="plain-runtime-error",
        ),
    ],
)
def test_a_refusal_is_not_tried_again(
    page: PlatePage,
    fake_microscope: Microscope,
    make: Callable[[], Exception],
    said: str,
) -> None:
    # A halt, a lock held by a hung driver (FM-15), a stage still moving, a missing camera and
    # any error that is not the translator's bare HardwareError are no device fault: a second
    # snap in half a second says the same, and a halt must stay a halt. An allow list: a deny
    # list of these classes would pass the first three and retry the rest.
    camera = ScriptedCamera(then="fail", fail_with=make)
    fake_microscope.override(Camera, camera)
    page.live(True)
    assert page.join(BOUND_S)
    assert camera.snaps == 1
    assert page.status().outcome == f"live ended after 0 frames: {said}"


def test_end_live_during_the_wait_before_a_retry_ends_it_at_once(
    page: PlatePage,
    fake_microscope: Microscope,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The wait is 30 s: only an event that ends it can make the join (FM-83).
    monkeypatch.setattr(session_module, "LIVE_RETRY_WAIT_S", 30.0)
    camera = ScriptedCamera(("fail",))
    fake_microscope.override(Camera, camera)
    page.live(True)
    _wait_for_snaps(camera, 1)
    _wait_for(lambda: _says_trying_again(page), "the run line's note")
    page.live(False)
    assert page.join(BOUND_S)
    assert camera.snaps == 1
    assert (page.status().outcome or "").startswith("live ended: 0 frames in ")


def test_stop_during_the_wait_before_a_retry_ends_live_and_halts_the_stand(
    page: PlatePage,
    fake_microscope: Microscope,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(session_module, "LIVE_RETRY_WAIT_S", 30.0)
    camera = ScriptedCamera(("fail",))
    fake_microscope.override(Camera, camera)
    page.live(True)
    _wait_for(lambda: _says_trying_again(page), "the run line's note")
    page.stop()
    assert page.join(BOUND_S)
    assert camera.snaps == 1, "a snap was sent after STOP"
    status = page.status()
    assert status.halted
    assert (status.outcome or "").startswith("live ended: 0 frames in ")


def _says_trying_again(page: PlatePage) -> bool:
    progress = page.status().progress
    return progress is not None and "trying again" in progress.message


def test_the_run_line_says_the_camera_failed_while_live_waits_to_try_again(
    page: PlatePage,
    fake_microscope: Microscope,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(session_module, "LIVE_RETRY_WAIT_S", 30.0)
    camera = ScriptedCamera(("ok", "fail"))
    fake_microscope.override(Camera, camera)
    try:
        page.live(True)
        _wait_for(lambda: _says_trying_again(page), "the run line's note")
        progress = page.status().progress
        assert progress is not None
        assert (progress.done, progress.message) == (
            1,
            "frames; the camera failed, trying again (1 of 3)",
        )
    finally:
        page.live(False)
        assert page.join(BOUND_S)


def test_the_run_line_goes_back_to_frames_after_a_good_frame(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # The fourth snap is held, so the line is read after the good frame and before the next.
    camera = ScriptedCamera(("ok", "fail", "ok", "block"))
    fake_microscope.override(Camera, camera)
    try:
        page.live(True)
        _wait_for_snaps(camera, 4)
        progress = page.status().progress
        assert progress is not None
        assert (progress.done, progress.message) == (2, "frames")
    finally:
        camera.release.set()
        page.live(False)
        assert page.join(BOUND_S)


def test_a_drive_action_waiting_when_a_snap_fails_is_run_between_the_retries(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # Live goes on through the failure, so what the operator asked of the stage goes on too
    # (m5 §6.3); it is dropped only when live ends (the drive module's tests).
    camera = ScriptedCamera(("ok", "block-fail"))
    fake_microscope.override(Camera, camera)
    try:
        page.live(True)
        _wait_for_snaps(camera, 2)
        page.jog_xy(10.0, 0.0)
        camera.release.set()
        _wait_for(
            lambda: page.status().outcome == "stage jog: XY (10.00, 0.00) µm",
            f"the jog's outcome (last: {page.status().outcome!r})",
        )
        assert fake_microscope.state().xy == XY(10.0, 0.0)
        assert page.is_live
    finally:
        camera.release.set()
        page.live(False)
        assert page.join(BOUND_S)
    assert re.fullmatch(
        r"live ended: \d+ frames in \d+\.\d s; stage jog: XY \(10\.00, 0\.00\) µm",
        page.status().outcome or "",
    )


def test_a_refusal_after_a_device_fault_ends_live_without_a_count(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # The count belongs to device faults in a row: a halt that follows one is a halt.
    calls = iter([_device_fault, MicroscopeHaltedError])
    camera = ScriptedCamera(("ok", "fail", "fail"), fail_with=lambda: next(calls)())
    fake_microscope.override(Camera, camera)
    page.live(True)
    assert page.join(BOUND_S)
    assert camera.snaps == 3
    assert page.status().outcome == (
        "live ended after 1 frames: MicroscopeHaltedError: "
        "the microscope was stopped; press Resume to continue"
    )


def test_end_live_while_a_snap_is_in_flight_and_fails_ends_live_with_its_error(
    page: PlatePage,
    fake_microscope: Microscope,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The operator ended live and the snap in flight then failed: nothing is tried again, and
    # the fault is live's end as before (a retry would be logged and never made).
    camera = ScriptedCamera(("ok", "block-fail"))
    fake_microscope.override(Camera, camera)
    with caplog.at_level(logging.WARNING, logger="smc.ui.session"):
        try:
            page.live(True)
            _wait_for_snaps(camera, 2)
            page.live(False)
        finally:
            camera.release.set()
        assert page.join(BOUND_S)
    assert (
        page.status().outcome
        == f"live ended after 1 frames: HardwareError: {TIMED_OUT}"
    )
    assert _warnings(caplog) == []


class _RecordingEvent:
    """A live's event that records what it is waited for, and is set by its first wait."""

    def __init__(self) -> None:
        self.waited: list[float] = []
        self._set = False

    def is_set(self) -> bool:
        return self._set

    def set(self) -> None:
        self._set = True

    def wait(self, timeout: float | None = None) -> bool:
        assert timeout is not None
        self.waited.append(timeout)
        self._set = True
        return True


def test_the_wait_before_a_retry_is_the_retry_wait_not_the_frame_period(
    page: PlatePage,
    fake_microscope: Microscope,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The sentinel differs from every other figure of the loop, so that a wait on the frame's
    # period, or none, fails here and not at the stand.
    monkeypatch.setattr(session_module, "LIVE_RETRY_WAIT_S", 7.0)
    fake_microscope.override(Camera, ScriptedCamera(("fail",)))
    event = _RecordingEvent()
    outcome = page.session._live_frames(cast("threading.Event", event))
    assert event.waited == [7.0]
    assert re.fullmatch(r"live ended: 0 frames in \d+\.\d s", outcome), outcome


def test_the_figures_the_docs_quote_are_the_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # m5 §5.1 and docs/ui/plate-page.md say three tries, half a second apart (assumed).
    monkeypatch.undo()  # the module's autouse fixture set the wait to 0
    assert session_module.LIVE_SNAP_RETRIES == 3
    assert session_module.LIVE_RETRY_WAIT_S == 0.5


def test_a_failed_snap_is_kept_on_the_run_line_before_it_is_logged(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # A console that blocks (a selection in a Windows window) holds the worker inside the
    # log call: what the strip says must be kept first (FM-62, FM-148).
    seen: list[str] = []

    class Spy(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if record.levelno == logging.WARNING:
                with page.session._lock:
                    progress = page.session._progress
                seen.append("" if progress is None else progress.message)

    spy = Spy()
    logger = logging.getLogger("smc.ui.session")
    logger.addHandler(spy)
    try:
        camera = ScriptedCamera(("ok", "fail"))
        fake_microscope.override(Camera, camera)
        page.live(True)
        _wait_for_snaps(camera, 4)
        page.live(False)
        assert page.join(BOUND_S)
    finally:
        logger.removeHandler(spy)
    assert seen == ["frames; the camera failed, trying again (1 of 3)"]
