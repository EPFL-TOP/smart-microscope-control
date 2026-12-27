"""The plate page's drive actions on ``fake_microscope``, with and without live (m5 §6.3, #263).

No Panel here. A drive action is the same ``smc.drive`` call as its command,
run as an activity of its own, or handed to the live worker and run between two
frames. Texts are asserted whole (FM-45); threads meet on ``Event`` and every
wait is bounded (FM-44); a frame is asserted by what one taken *after* the
outcome shows, never by a number fixed in advance (FM-96), and a blocked snap is
released in a ``finally``.
"""

from __future__ import annotations

import gc
import re
import threading
import time
import weakref
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar, cast

import numpy as np
import pytest
from pymmcore_plus import CMMCorePlus

import smc.drive as drive_module
import smc.ui.session as session_module
from smc.hardware import Microscope
from smc.hardware.capabilities import (
    XY,
    Autofocus,
    Camera,
    LightSource,
    ObjectiveTurret,
    XYStage,
    ZStage,
)
from smc.hardware.errors import HardwareError, SafetyRefusedError
from smc.hardware.profile import Profile
from smc.hardware.roles import Role
from smc.hardware.safety import DEFAULT_MAX_Z_JOG_UM
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.registry import GROUP
from smc.testing import FakeCore
from smc.ui.controller import PlatePage
from smc.ui.session import EngageAnswer

TEN_X = "Nikon 10X S Fluor"
TWENTY_X = "Nikon 20X Plan Fluor ELWD"
SHUTTER_LIGHT = "White Light Shutter"


class NoParams(PluginParams):
    pass


class NoResult(PluginResult):
    pass


class Slow:
    """Runs until released or stopped."""

    name = provides = "slow"
    summary = "A test plugin that waits."
    Params = NoParams
    Result = NoResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    started: ClassVar[threading.Event] = threading.Event()
    release: ClassVar[threading.Event] = threading.Event()

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        Slow.started.set()
        while not Slow.release.is_set():
            ctx.wait_s(0.05)
        return NoResult()


class FrameCamera:
    """The six methods of ``Camera``, giving one frame; every wait is bounded (FM-44).

    ``entered`` is set when a snap starts; with ``block`` the snap waits for
    ``release``, as a driver in the middle of an exposure does.
    """

    def __init__(
        self,
        *,
        block: bool = False,
        fail_with: Callable[[], Exception] | None = None,
    ) -> None:
        self.frame = np.arange(60, dtype=np.uint16).reshape(6, 10)
        self._block = block
        self._fail_with = fail_with
        self.entered = threading.Event()
        self.release = threading.Event()

    def snap(self) -> np.ndarray:
        self.entered.set()
        if self._block:
            assert self.release.wait(10), "the test never released the snap"
        if self._fail_with is not None:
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
def _fresh_state() -> Iterator[None]:
    Slow.started = threading.Event()
    Slow.release = threading.Event()
    try:
        yield
    finally:
        Slow.release.set()


@pytest.fixture(autouse=True)
def _live_without_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed frame ends live at once here: these tests are about how live *ends*.

    Their camera fails with a bare ``HardwareError``, which live now tries again three times
    (m5 §5.1, #843), and a drive action handed to live is then run between the tries, not
    dropped. The retries have their own tests (``test_plate_page_live_retries.py``).
    """
    monkeypatch.setattr(session_module, "LIVE_SNAP_RETRIES", 0)


@pytest.fixture
def run_doc(tmp_path: Path) -> Path:
    return tmp_path / "run.json"


def _page(microscope: Microscope, run_doc: Path) -> PlatePage:
    slow = EntryPoint(name="slow", value=f"{__name__}:Slow", group=GROUP)
    return PlatePage(microscope, run_doc, entry_points=[slow])


@pytest.fixture
def page(fake_microscope: Microscope, run_doc: Path) -> Iterator[PlatePage]:
    controller = _page(fake_microscope, run_doc)
    try:
        yield controller
    finally:
        controller.close()


@pytest.fixture
def shutter_light() -> Iterator[Microscope]:
    """The fake demo stand with the White Light Shutter as its light source: one that switches."""
    profile = Profile.demo().model_copy(deep=True)
    profile.roles.assign[Role.light_source] = SHUTTER_LIGHT
    microscope = Microscope.from_core(
        cast("CMMCorePlus", FakeCore.demo_like()), profile
    )
    try:
        yield microscope
    finally:
        microscope.close()


@pytest.fixture
def light_page(shutter_light: Microscope, run_doc: Path) -> Iterator[PlatePage]:
    controller = _page(shutter_light, run_doc)
    try:
        yield controller
    finally:
        controller.close()


def _fake(microscope: Microscope) -> FakeCore:
    return cast("FakeCore", microscope.core)


def _refuses(error: type[Exception], text: str) -> AbstractContextManager[Any]:
    """``pytest.raises`` that insists on the whole message (FM-45)."""
    return pytest.raises(error, match=f"^{re.escape(text)}$")


@contextmanager
def _replaced(obj: object, name: str, replacement: object) -> Iterator[None]:
    """An instance attribute for the length of the block, then as it was (FM-92).

    An attribute the instance already had (``_lock``) is put back, never removed: ``close()``
    takes the lock even when nothing ran last.
    """
    own = dict(vars(obj))
    setattr(obj, name, replacement)
    try:
        yield
    finally:
        if name in own:
            setattr(obj, name, own[name])
        else:
            delattr(obj, name)


def _without(missing: type) -> Callable[[type], bool]:
    def has(capability: type) -> bool:
        return capability is not missing

    return has


def _wait_for(predicate: Callable[[], bool], what: str, timeout_s: float = 5.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not predicate():
        assert time.monotonic() < deadline, f"{what} not seen within {timeout_s} s"
        time.sleep(0.005)


def _wait_for_outcome(page: PlatePage, outcome: str) -> None:
    _wait_for(
        lambda: page.status().outcome == outcome,
        f"the outcome {outcome!r} (last: {page.status().outcome!r})",
    )


def _wait_for_frame_after(page: PlatePage, number: int) -> Any:
    _wait_for(
        lambda: (frame := page.frame()) is not None and frame.number > number,
        f"a frame after {number}",
    )
    return page.frame()


def _refusal(call: Callable[[], object]) -> str:
    """``<Type>: <message on one line>`` of what ``call`` raises: the facade's own words."""
    with pytest.raises(HardwareError) as raised:
        call()
    text = f"{type(raised.value).__name__}: {' '.join(str(raised.value).split())}"
    del raised
    return text


def _on_thread(
    monkeypatch: pytest.MonkeyPatch, name: str, page: PlatePage
) -> list[tuple[str, bool]]:
    """Wrap ``smc.drive.<name>``: each call records its thread and whether it could take ``_lock``.

    ``Lock.locked()`` does not say which thread holds it (the thread that starts an
    activity holds it while the worker starts): the action takes it with a bound,
    which it can only fail to do when its own thread holds it across the call.
    """
    seen: list[tuple[str, bool]] = []
    original = getattr(drive_module, name)

    def recording(*args: Any, **kwargs: Any) -> Any:
        took = page.session._lock.acquire(timeout=2.0)
        if took:
            page.session._lock.release()
        seen.append((threading.current_thread().name, took))
        return original(*args, **kwargs)

    monkeypatch.setattr(drive_module, name, recording)
    return seen


# --- without live ------------------------------------------------------------------

_ACTIONS: list[tuple[str, str, Callable[[PlatePage], None], str]] = [
    ("stage jog", "jog_xy", lambda p: p.jog_xy(10.0, -20.0), "XY (10.00, -20.00) µm"),
    ("z jog", "jog_z", lambda p: p.jog_z(2.5), "Z 2.50 µm"),
    (
        "objective set",
        "set_objective",
        lambda p: p.objective(TWENTY_X, confirm=True),
        f"objective '{TWENTY_X}'",
    ),
    (
        "autofocus engage",
        "engage_autofocus",
        lambda p: p.autofocus(True),
        "autofocus locked",
    ),
    (
        "autofocus disengage",
        "disengage_autofocus",
        lambda p: p.autofocus(False),
        "autofocus off",
    ),
    ("light on", "switch_light", lambda p: p.light(True), "light on"),
    ("light off", "switch_light", lambda p: p.light(False), "light off"),
]


@pytest.mark.parametrize(
    ("name", "function", "act", "text"), _ACTIONS, ids=[a[0] for a in _ACTIONS]
)
def test_each_drive_action_runs_its_commands_call_on_the_worker(
    light_page: PlatePage,
    shutter_light: Microscope,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    function: str,
    act: Callable[[PlatePage], None],
    text: str,
) -> None:
    if name == "light off":
        _fake(shutter_light).setShutterOpen(SHUTTER_LIGHT, True)
    else:
        # FM-47: the state a light test starts from is set, never assumed.
        _fake(shutter_light).setShutterOpen(SHUTTER_LIGHT, False)
    seen = _on_thread(monkeypatch, function, light_page)

    act(light_page)
    assert light_page.join(10.0)

    assert light_page.status().outcome == f"{name}: {text}"
    # The same smc.drive function as the command's, once, on the activity's worker,
    # and with no lock held across it (FM-70).
    assert seen == [(f"smc-ui-{name}", True)]


def test_a_drive_action_is_refused_while_a_run_or_a_snap_goes(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    calls: list[Callable[[], None]] = [
        lambda: page.jog_xy(10.0, 0.0),
        lambda: page.jog_z(1.0),
        lambda: page.objective(TWENTY_X, confirm=True),
        lambda: page.autofocus(True),
        lambda: page.autofocus(False),
        lambda: page.light(True),
        lambda: page.light(False),
    ]
    page.run("slow", [])
    try:
        assert Slow.started.wait(5)
        for call in calls:
            with _refuses(RuntimeError, "slow is running"):
                call()
    finally:
        Slow.release.set()
    assert page.join(10.0)
    camera = FrameCamera(block=True)
    fake_microscope.override(Camera, camera)
    page.snap()
    try:
        assert camera.entered.wait(5)
        for call in calls:
            with _refuses(RuntimeError, "snap is running"):
                call()
    finally:
        camera.release.set()
    assert page.join(10.0)
    state = fake_microscope.state()
    assert state.xy == XY(0.0, 0.0)
    assert state.z_um == 0.0
    assert state.objective == TEN_X


@pytest.mark.parametrize(
    ("capability", "act", "outcome"),
    [
        (XYStage, lambda p: p.jog_xy(1.0, 0.0), "stage jog: this stand has no XYStage"),
        (ZStage, lambda p: p.jog_z(1.0), "z jog: this stand has no ZStage"),
        (
            ObjectiveTurret,
            lambda p: p.objective(TWENTY_X, confirm=True),
            "objective set: this stand has no ObjectiveTurret",
        ),
        (
            Autofocus,
            lambda p: p.autofocus(True),
            "autofocus engage: this stand has no Autofocus",
        ),
        (
            LightSource,
            lambda p: p.light(False),
            "light off: this stand has no LightSource",
        ),
    ],
    ids=["xy", "z", "turret", "autofocus", "light"],
)
def test_a_drive_action_on_a_stand_without_its_capability_is_an_outcome_and_starts_no_thread(
    page: PlatePage,
    fake_microscope: Microscope,
    capability: type,
    act: Callable[[PlatePage], None],
    outcome: str,
) -> None:
    threads = threading.active_count()
    before = page.activities_ended
    with _replaced(fake_microscope, "has", _without(capability)):
        act(page)
    status = page.status()
    assert status.outcome == outcome
    assert status.running is None
    assert page.activities_ended == before
    assert threading.active_count() == threads


def test_light_lacks_names_a_light_source_without_on_off(
    page: PlatePage, fake_microscope: Microscope, light_page: PlatePage
) -> None:
    # The demo's LED is a State device: no on/off that smc knows.
    lack = "the light source LED has no on/off that smc knows"
    assert page.light_lacks() == lack
    threads = threading.active_count()
    page.light(True)
    assert page.status().outcome == f"light on: {lack}"
    assert threading.active_count() == threads
    # Off is never held back: the facade's own error says to use the shutter.
    page.light(False)
    assert page.join(10.0)
    assert page.status().outcome == (
        "light off: HardwareError: light_source 'LED' (a State device) has no on/off "
        "that smc knows; switch the light with its shutter (Shutter)"
    )
    assert light_page.light_lacks() is None
    with _replaced(fake_microscope, "has", _without(LightSource)):
        assert _page(fake_microscope, page.session._run_doc).light_lacks() == (
            "this stand has no LightSource"
        )


def test_light_lacks_is_none_when_the_read_fails_and_is_read_again(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    light = fake_microscope.require(LightSource)
    reads: list[int] = []

    def failing() -> bool | None:
        reads.append(1)
        raise HardwareError("the light did not answer")

    with _replaced(light, "is_on", failing):
        assert page.light_lacks() is None
    # Not kept: a read that raised is no answer.
    assert page.light_lacks() == "the light source LED has no on/off that smc knows"
    with _replaced(light, "is_on", failing):
        # Kept now: the device's type does not change while the stand is held.
        assert page.light_lacks() == "the light source LED has no on/off that smc knows"
    assert len(reads) == 1


def test_a_failing_light_read_is_made_once_a_tick(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # The tick reads the light in status() and asks light_lacks() right after: a
    # light that fails was read twice a tick (m5 §6.3, #295).
    light = fake_microscope.require(LightSource)
    reads: list[int] = []

    def failing() -> bool | None:
        reads.append(1)
        raise HardwareError("the light did not answer")

    with _replaced(light, "is_on", failing):
        status = page.status()
        assert page.light_lacks() is None
        assert len(reads) == 1
        # The next tick reads once more, and only once.
        page.status()
        assert page.light_lacks() is None
        assert len(reads) == 2
    assert [p for p in status.problems if p.startswith("light:")] == [
        "light: HardwareError: the light did not answer"
    ]
    # The failure was no answer: the light is read again once it answers.
    page.status()
    assert page.light_lacks() == "the light source LED has no on/off that smc knows"


def _release_after_a_failed_light_read(
    run_doc: Path,
) -> tuple[PlatePage, weakref.ref[Microscope]]:
    """A page whose last ``status()`` had a failing light read, closed and released; and the facade, weakly.

    The page is returned, alive: what it still holds after ``release()`` is the
    question, so it must not die with this frame.
    """
    microscope = Microscope.from_core(
        cast("CMMCorePlus", FakeCore.demo_like()), Profile.demo()
    )
    page = _page(microscope, run_doc)

    def failing() -> bool | None:
        raise HardwareError("the light did not answer")

    microscope.require(LightSource).is_on = failing  # type: ignore[method-assign]
    page.status()
    page.close()
    page.release()
    return page, weakref.ref(microscope)


def test_a_failed_light_read_does_not_keep_the_released_facade_alive(
    run_doc: Path,
) -> None:
    # The page remembers that a read raised for the facade it read, and that note
    # must not be a reference to it: a released facade held by the page keeps its
    # core alive until the page itself dies (FM-92).
    gc.disable()
    try:
        page, facade = _release_after_a_failed_light_read(run_doc)
        assert facade() is None
        assert page.session._microscope is None
    finally:
        gc.enable()


def test_light_lacks_keeps_the_answer_status_read(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    light = fake_microscope.require(LightSource)
    reads: list[int] = []

    def no_on_off() -> bool | None:
        reads.append(1)
        return None

    with _replaced(light, "is_on", no_on_off):
        page.status()
        assert page.light_lacks() == "the light source LED has no on/off that smc knows"
        assert page.light_lacks() == "the light source LED has no on/off that smc knows"
    assert len(reads) == 1


def test_light_lacks_called_before_any_status_reads_for_itself(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    light = fake_microscope.require(LightSource)
    reads: list[int] = []

    def no_on_off() -> bool | None:
        reads.append(1)
        return None

    with _replaced(light, "is_on", no_on_off):
        assert page.light_lacks() == "the light source LED has no on/off that smc knows"
    assert len(reads) == 1


def test_objective_without_confirm_is_refused_by_the_layer(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    refusal = _refusal(
        lambda: fake_microscope.require(ObjectiveTurret).select(TWENTY_X)
    )

    page.objective(TWENTY_X, confirm=False)
    assert page.join(10.0)

    assert page.status().outcome == f"objective set: {refusal}"
    assert refusal.startswith("SafetyRefusedError: turning the objective turret")
    assert fake_microscope.require(ObjectiveTurret).current() == TEN_X


def test_objective_labels_are_the_turrets_and_empty_without_one(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    assert page.objective_labels() == tuple(
        fake_microscope.require(ObjectiveTurret).labels()
    )
    assert TWENTY_X in page.objective_labels()
    with _replaced(fake_microscope, "get", lambda capability: None):
        assert page.objective_labels() == ()


def test_objective_labels_that_cannot_be_read_are_empty_and_logged(
    page: PlatePage, fake_microscope: Microscope, caplog: pytest.LogCaptureFixture
) -> None:
    turret = fake_microscope.require(ObjectiveTurret)

    def failing() -> list[str]:
        raise HardwareError("the turret did not answer")

    with _replaced(turret, "labels", failing):
        assert page.objective_labels() == ()
    assert (
        "smc.ui.session",
        "objective: its positions could not be read: HardwareError: the turret did "
        "not answer",
    ) in [(r.name, r.getMessage()) for r in caplog.records]


def test_objective_labels_logs_a_failing_read_once_until_it_succeeds(
    page: PlatePage, fake_microscope: Microscope, caplog: pytest.LogCaptureFixture
) -> None:
    # Measured before #295: five failing reads logged five lines. The tick reads
    # again while the choices are empty, and a line a tick would fill the log (FM-148).
    turret = fake_microscope.require(ObjectiveTurret)

    def failing() -> list[str]:
        raise HardwareError("the turret did not answer")

    def lines() -> list[str]:
        return [
            r.getMessage()
            for r in caplog.records
            if r.name in ("smc.ui", "smc.ui.session")
            and "its positions could not be read" in r.getMessage()
        ]

    with (
        caplog.at_level("WARNING", logger="smc.ui"),
        _replaced(turret, "labels", failing),
    ):
        for _ in range(5):
            assert page.objective_labels() == ()
        assert len(lines()) == 1
    # A read that succeeds ends the streak: the next failure is news again.
    assert TWENTY_X in page.objective_labels()
    with (
        caplog.at_level("WARNING", logger="smc.ui"),
        _replaced(turret, "labels", failing),
    ):
        assert page.objective_labels() == ()
        assert page.objective_labels() == ()
    assert len(lines()) == 2


def test_a_drive_action_without_live_counts_as_an_ended_activity(
    page: PlatePage,
) -> None:
    before = page.activities_ended

    page.jog_xy(10.0, 0.0)
    assert page.join(10.0)

    assert page.activities_ended == before + 1
    assert page.status().outcome == "stage jog: XY (10.00, 0.00) µm"


def test_a_closed_page_refuses_a_drive_action(page: PlatePage) -> None:
    page.close()
    with _refuses(RuntimeError, "the page is closed"):
        page.jog_xy(10.0, 0.0)


def test_while_halted_moves_are_refused_and_switching_off_runs(
    light_page: PlatePage, shutter_light: Microscope
) -> None:
    _fake(shutter_light).setShutterOpen(SHUTTER_LIGHT, True)
    light_page.stop()
    halted = _refusal(lambda: shutter_light.require(XYStage).move_by_um(1.0, 0.0))
    assert halted.startswith("MicroscopeHaltedError: ")
    # The facade's refusal ends on a call of the API; the page says Resume (FM-254, #544).
    assert "call `resume()`" in halted
    said = "MicroscopeHaltedError: the microscope was stopped; press Resume to continue"

    for act, name in (
        (lambda: light_page.jog_xy(10.0, 0.0), "stage jog"),
        (lambda: light_page.jog_z(1.0), "z jog"),
        (lambda: light_page.objective(TWENTY_X, confirm=True), "objective set"),
        (lambda: light_page.autofocus(True), "autofocus engage"),
        (lambda: light_page.light(True), "light on"),
    ):
        act()
        assert light_page.join(10.0)
        assert light_page.status().outcome == f"{name}: {said}"
    light_page.autofocus(False)
    assert light_page.join(10.0)
    assert light_page.status().outcome == "autofocus disengage: autofocus off"
    light_page.light(False)
    assert light_page.join(10.0)
    assert light_page.status().outcome == "light off: light off"
    state = shutter_light.state()
    assert state.xy == XY(0.0, 0.0)
    assert state.objective == TEN_X


def test_jog_limits_follow_the_profile_and_the_assumed_z_default(
    run_doc: Path,
) -> None:
    for max_z, expected_z in ((20.0, 20.0), (None, DEFAULT_MAX_Z_JOG_UM)):
        profile = Profile.demo().model_copy(deep=True)
        profile.safety.max_jog_um = 250.0
        profile.safety.max_z_jog_um = max_z
        microscope = Microscope.from_core(
            cast("CMMCorePlus", FakeCore.demo_like()), profile
        )
        try:
            assert _page(microscope, run_doc).jog_limits_um() == (250.0, expected_z)
        finally:
            microscope.close()


@pytest.mark.parametrize("max_z", [None, 20.0], ids=["z-limit-assumed", "z-limit-set"])
def test_jog_limits_are_what_the_facade_accepts(
    run_doc: Path, max_z: float | None
) -> None:
    # The limits the page offers its steps from must be the ones the facade holds
    # a jog to: two copies of the rule would drift (m5 §6.3). XY is per axis.
    profile = Profile.demo().model_copy(deep=True)
    profile.safety.max_jog_um = 250.0
    profile.safety.max_z_jog_um = max_z
    microscope = Microscope.from_core(
        cast("CMMCorePlus", FakeCore.demo_like()), profile
    )
    try:
        xy_limit, z_limit = _page(microscope, run_doc).jog_limits_um()
        stage = microscope.require(XYStage)
        focus = microscope.require(ZStage)
        for dx, dy in ((xy_limit, 0.0), (0.0, xy_limit), (xy_limit, xy_limit)):
            drive_module.jog_xy(microscope, dx, dy)
            stage.move_to_um(0.0, 0.0)
        for dx, dy in ((xy_limit + 0.01, 0.0), (0.0, xy_limit + 0.01)):
            with pytest.raises(SafetyRefusedError):
                drive_module.jog_xy(microscope, dx, dy)
        drive_module.jog_z(microscope, z_limit)
        focus.move_to_um(0.0)
        with pytest.raises(SafetyRefusedError):
            drive_module.jog_z(microscope, z_limit + 0.01)
    finally:
        microscope.close()


# --- during live ---------------------------------------------------------------------


def test_a_drive_action_during_live_runs_between_two_frames_and_live_goes_on(
    page: PlatePage, fake_microscope: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_microscope.override(Camera, FrameCamera())
    seen = _on_thread(monkeypatch, "jog_xy", page)
    page.live(True)
    try:
        _wait_for_frame_after(page, 1)
        before = page.activities_ended

        page.jog_xy(100.0, -50.0)
        _wait_for_outcome(page, "stage jog: XY (100.00, -50.00) µm")
        at_outcome = page.frame()
        assert at_outcome is not None
        after = _wait_for_frame_after(page, at_outcome.number)

        # A frame taken after the outcome shows where the stage went (FM-96).
        assert after.xy_um == (100.0, -50.0)
        assert page.is_live
        assert page.status().running == "live"
        # Handed to the live worker: not an activity of its own.
        assert page.activities_ended == before
        assert seen == [("smc-ui-live", True)]
    finally:
        page.live(False)
    assert page.join(10.0)
    outcome = page.status().outcome
    assert outcome is not None
    # live's own line keeps the last action's outcome (m5 §6.3, #295).
    assert re.fullmatch(
        r"live ended: \d+ frames in \d+\.\d s; stage jog: XY \(100\.00, -50\.00\) µm",
        outcome,
    ), outcome


def test_a_drive_action_during_live_starts_a_new_series(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # A view's mean is of one series (m5 §24.4): the frame after a move must not be
    # averaged with the frames from before it. Every frame is asserted by what one
    # taken after the outcome shows (FM-96), and every wait is bounded (FM-44).
    fake_microscope.override(Camera, FrameCamera())
    page.live(True)
    try:
        first = _wait_for_frame_after(page, 1)
        series = first.series
        assert series is not None
        # Frames between two actions share one series.
        assert _wait_for_frame_after(page, first.number).series == series

        page.jog_xy(100.0, -50.0)
        _wait_for_outcome(page, "stage jog: XY (100.00, -50.00) µm")
        at_outcome = page.frame()
        assert at_outcome is not None
        after = _wait_for_frame_after(page, at_outcome.number)
        assert after.xy_um == (100.0, -50.0)
        assert after.series == series + 1
        assert _wait_for_frame_after(page, after.number).series == series + 1

        page.jog_xy(10.0, 0.0)
        _wait_for_outcome(page, "stage jog: XY (110.00, -50.00) µm")
        at_second = page.frame()
        assert at_second is not None
        assert _wait_for_frame_after(page, at_second.number).series == series + 2
    finally:
        page.live(False)
    assert page.join(10.0)


def test_a_drive_action_that_failed_still_starts_a_new_series(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # Conservative: whatever the action's outcome text says, the stand may have moved
    # (an objective change, a half-done jog), so the view starts its mean again.
    refusal = _refusal(lambda: fake_microscope.require(ZStage).move_by_um(500.0))
    fake_microscope.override(Camera, FrameCamera())
    page.live(True)
    try:
        first = _wait_for_frame_after(page, 1)
        assert first.series is not None
        page.jog_z(500.0)
        _wait_for_outcome(page, f"z jog: {refusal}")
        at_outcome = page.frame()
        assert at_outcome is not None
        after = _wait_for_frame_after(page, at_outcome.number)
        assert after.series == first.series + 1
    finally:
        page.live(False)
    assert page.join(10.0)


def test_the_switch_off_run_when_live_ends_takes_no_series(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # No frame follows the switch-off ``_live`` runs in its ``finally``: the next
    # Live's series is the one after the last Live's, not two after.
    autofocus = fake_microscope.require(Autofocus)
    autofocus.engage()
    camera = FrameCamera(block=True)
    fake_microscope.override(Camera, camera)
    page.live(True)
    try:
        assert camera.entered.wait(5)
        page.autofocus(False)
        page.live(False)
    finally:
        camera.release.set()
    assert page.join(10.0)
    assert not autofocus.is_engaged()
    ended = page.frame()
    assert ended is not None
    assert ended.series is not None
    page.live(True)
    try:
        again = _wait_for_frame_after(page, ended.number)
        assert again.series == ended.series + 1
    finally:
        page.live(False)
    assert page.join(10.0)


def test_live_keeps_the_last_drive_actions_outcome_when_it_ends(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # Before #295 the end of live replaced the last action's outcome with its own,
    # and only the log kept it.
    fake_microscope.override(Camera, FrameCamera())
    page.live(True)
    try:
        _wait_for_frame_after(page, 1)
        page.jog_xy(100.0, -50.0)
        _wait_for_outcome(page, "stage jog: XY (100.00, -50.00) µm")
    finally:
        page.live(False)
    assert page.join(10.0)
    assert re.fullmatch(
        r"live ended: \d+ frames in \d+\.\d s; stage jog: XY \(100\.00, -50\.00\) µm",
        page.status().outcome or "",
    )


def test_a_failed_frame_keeps_the_last_drive_actions_outcome(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # The `live ended after <n> frames: <why>` ending is live's text too, and the
    # jog before the failure is still in it (m5 §6.3).
    fake_microscope.override(Camera, FrameCamera())
    page.live(True)
    _wait_for_frame_after(page, 1)
    page.jog_xy(100.0, -50.0)
    _wait_for_outcome(page, "stage jog: XY (100.00, -50.00) µm")
    fake_microscope.override(
        Camera, FrameCamera(fail_with=lambda: HardwareError("the camera timed out"))
    )
    assert page.join(10.0)
    assert re.fullmatch(
        r"live ended after \d+ frames: HardwareError: the camera timed out; "
        r"stage jog: XY \(100\.00, -50\.00\) µm",
        page.status().outcome or "",
    )


def test_live_keeps_only_the_last_of_several_drive_outcomes(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    fake_microscope.override(Camera, FrameCamera())
    page.live(True)
    try:
        _wait_for_frame_after(page, 1)
        page.jog_xy(100.0, -50.0)
        _wait_for_outcome(page, "stage jog: XY (100.00, -50.00) µm")
        page.jog_xy(10.0, 0.0)
        _wait_for_outcome(page, "stage jog: XY (110.00, -50.00) µm")
    finally:
        page.live(False)
    assert page.join(10.0)
    assert re.fullmatch(
        r"live ended: \d+ frames in \d+\.\d s; stage jog: XY \(110\.00, -50\.00\) µm",
        page.status().outcome or "",
    )


def test_a_drive_action_during_live_is_logged(
    page: PlatePage, fake_microscope: Microscope, caplog: pytest.LogCaptureFixture
) -> None:
    fake_microscope.override(Camera, FrameCamera())
    page.live(True)
    try:
        _wait_for_frame_after(page, 1)
        with caplog.at_level("INFO", logger="smc.ui"):
            page.jog_z(1.0)
            _wait_for_outcome(page, "z jog: Z 1.00 µm")
    finally:
        page.live(False)
    assert page.join(10.0)
    assert ("smc.ui.session", "z jog: Z 1.00 µm") in [
        (r.name, r.getMessage()) for r in caplog.records
    ]


def test_a_second_drive_action_while_one_waits_is_refused(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    camera = FrameCamera(block=True)
    fake_microscope.override(Camera, camera)
    page.live(True)
    try:
        assert camera.entered.wait(5)
        page.jog_xy(10.0, 0.0)
        with _refuses(RuntimeError, "stage jog is waiting"):
            page.jog_z(1.0)
        with _refuses(RuntimeError, "stage jog is waiting"):
            page.jog_xy(10.0, 0.0)
    finally:
        camera.release.set()
    try:
        _wait_for_outcome(page, "stage jog: XY (10.00, 0.00) µm")
    finally:
        page.live(False)
    assert page.join(10.0)
    state = fake_microscope.state()
    # One jog, not two, and no Z jog: a refused click is never queued.
    assert state.xy == XY(10.0, 0.0)
    assert state.z_um == 0.0


def test_stop_drops_a_waiting_drive_action_and_sends_nothing(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    camera = FrameCamera(block=True)
    fake_microscope.override(Camera, camera)
    page.live(True)
    try:
        assert camera.entered.wait(5)
        _fake(fake_microscope).log.clear()
        page.jog_xy(10.0, 0.0)
        page.stop()
    finally:
        camera.release.set()
    assert page.join(10.0)
    status = page.status()
    assert status.outcome is not None
    assert re.fullmatch(
        r"live ended: \d+ frames in \d+\.\d s; stage jog was not run", status.outcome
    ), status.outcome
    assert status.halted
    assert fake_microscope.state().xy == XY(0.0, 0.0)
    assert not [
        line for line in _fake(fake_microscope).log if line.startswith("setXYPosition")
    ]
    assert page.session._drive_waiting is None


def test_end_live_drops_a_waiting_drive_action_and_says_so(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    camera = FrameCamera(block=True)
    fake_microscope.override(Camera, camera)
    page.live(True)
    try:
        assert camera.entered.wait(5)
        page.jog_z(1.0)
        page.live(False)
    finally:
        camera.release.set()
    assert page.join(10.0)
    status = page.status()
    assert status.outcome is not None
    assert re.fullmatch(
        r"live ended: \d+ frames in \d+\.\d s; z jog was not run", status.outcome
    ), status.outcome
    assert not status.halted
    assert fake_microscope.state().z_um == 0.0
    # A dropped jog is no engage's end (#1134).
    assert page.engage_answer is None


def test_an_engage_that_locked_is_kept_as_reached_and_numbered(
    page: PlatePage,
) -> None:
    # #1134: the tool reads this answer, since its focus screen draws no outcome.
    assert page.engage_answer is None
    page.autofocus(True)
    assert page.join(10.0)
    page.autofocus(True)
    assert page.join(10.0)
    assert page.engage_answer == EngageAnswer(2, True, "autofocus locked")
    # A switch-off is no engage: the answer stands.
    page.autofocus(False)
    assert page.join(10.0)
    assert page.engage_answer == EngageAnswer(2, True, "autofocus locked")


class Interrupted(BaseException):
    """A way out of an engage that no ``except Exception`` catches."""


def test_an_engage_that_raised_past_exception_is_still_answered(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #1169: an engage asked and never answered left every later failed lock unsaid, since
    # ``engage_answer`` waits for as many answers as were asked.
    def interrupted(stand: object) -> None:
        raise Interrupted

    monkeypatch.setattr(drive_module, "engage_autofocus", interrupted)
    with pytest.raises(Interrupted):
        page.session._engage_and_keep()

    assert page.session.engage_answer == EngageAnswer(
        1, False, "autofocus engage did not end"
    )


def test_an_engage_that_live_dropped_is_kept_as_not_run(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    camera = FrameCamera(block=True)
    fake_microscope.override(Camera, camera)
    page.live(True)
    try:
        assert camera.entered.wait(5)
        page.autofocus(True)
        page.live(False)
    finally:
        camera.release.set()
    assert page.join(10.0)
    assert page.engage_answer == EngageAnswer(1, False, "autofocus engage was not run")
    assert not fake_microscope.require(Autofocus).is_locked()


def test_close_drops_a_waiting_drive_action_and_says_so(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    camera = FrameCamera(block=True)
    fake_microscope.override(Camera, camera)
    page.live(True)
    assert camera.entered.wait(5)
    page.jog_xy(10.0, 0.0)
    closer = threading.Thread(target=page.close, daemon=True)
    closer.start()
    try:
        _wait_for(lambda: page.status().halted, "the halt of close()")
    finally:
        camera.release.set()
    closer.join(15.0)
    assert not closer.is_alive()
    assert page.close_ended
    assert re.fullmatch(
        r"live ended: \d+ frames in \d+\.\d s; stage jog was not run",
        page.close_lines[-1],
    ), page.close_lines
    assert fake_microscope.state().xy == XY(0.0, 0.0)


def test_a_failed_frame_drops_a_waiting_drive_action(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    camera = FrameCamera(
        block=True, fail_with=lambda: HardwareError("the camera timed out")
    )
    fake_microscope.override(Camera, camera)
    page.live(True)
    try:
        assert camera.entered.wait(5)
        page.jog_xy(10.0, 0.0)
    finally:
        camera.release.set()
    assert page.join(10.0)
    assert page.status().outcome == (
        "live ended after 0 frames: HardwareError: the camera timed out; "
        "stage jog was not run"
    )
    assert fake_microscope.state().xy == XY(0.0, 0.0)
    # Live is over: a jog now is an activity of its own, and runs.
    before = page.activities_ended
    page.jog_xy(10.0, 0.0)
    assert page.join(10.0)
    assert page.status().outcome == "stage jog: XY (10.00, 0.00) µm"
    assert page.activities_ended == before + 1


# --- a switch-off waiting when live ends is run (m5 §6.3, #295) -----------------------

_LIVE_THEN_LIGHT_OFF = r"live ended: \d+ frames in \d+\.\d s; light off: light off"
_MOVES = ("setXYPosition", "setPosition", "setRelative")


def _light_on(microscope: Microscope) -> None:
    """The shutter light open, as an operator at the stand's own controls would leave it."""
    _fake(microscope).setShutterOpen(SHUTTER_LIGHT, True)
    assert microscope.require(LightSource).is_on() is True


def test_a_switch_off_waiting_at_stop_is_run_and_the_light_goes_off(
    light_page: PlatePage, shutter_light: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Measured before #295: `light off` clicked behind a frame, then STOP, ended live
    # as "...; light off was not run" and the light still read on.
    _light_on(shutter_light)
    camera = FrameCamera(block=True)
    shutter_light.override(Camera, camera)
    seen = _on_thread(monkeypatch, "switch_light", light_page)
    light_page.live(True)
    try:
        assert camera.entered.wait(5)
        light_page.light(False)
        light_page.stop()
    finally:
        camera.release.set()
    assert light_page.join(10.0)
    status = light_page.status()
    assert status.outcome is not None
    assert re.fullmatch(_LIVE_THEN_LIGHT_OFF, status.outcome), status.outcome
    assert shutter_light.require(LightSource).is_on() is False
    assert status.halted
    # Run on the live worker, with `_lock` free (a held lock would have failed the
    # bounded acquire of the recorder), and nothing is left waiting or running.
    assert seen == [("smc-ui-live", True)]
    assert light_page.session._drive_waiting is None
    assert light_page.session._drive_running is None


def test_a_switch_off_run_at_stop_sends_no_move(
    light_page: PlatePage, shutter_light: Microscope
) -> None:
    # FM-88: what was dropped at STOP was dropped because it could move the stage
    # after the halt; a switch-off is no restore step and moves nothing.
    _light_on(shutter_light)
    camera = FrameCamera(block=True)
    shutter_light.override(Camera, camera)
    light_page.live(True)
    try:
        assert camera.entered.wait(5)
        _fake(shutter_light).log.clear()
        light_page.light(False)
        light_page.stop()
    finally:
        camera.release.set()
    assert light_page.join(10.0)
    log = _fake(shutter_light).log
    assert [line for line in log if line.startswith("setShutterOpen")], log
    assert not [line for line in log if line.startswith(_MOVES)], log
    assert shutter_light.state().xy == XY(0.0, 0.0)


def test_an_autofocus_off_waiting_when_live_ends_is_run(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    autofocus = fake_microscope.require(Autofocus)
    autofocus.engage()
    assert autofocus.is_engaged()
    camera = FrameCamera(block=True)
    fake_microscope.override(Camera, camera)
    page.live(True)
    try:
        assert camera.entered.wait(5)
        page.autofocus(False)
        page.live(False)
    finally:
        camera.release.set()
    assert page.join(10.0)
    status = page.status()
    assert status.outcome is not None
    assert re.fullmatch(
        r"live ended: \d+ frames in \d+\.\d s; autofocus disengage: autofocus off",
        status.outcome,
    ), status.outcome
    assert not autofocus.is_engaged()
    assert not status.halted


_DROPPED: list[
    tuple[str, Callable[[PlatePage], None], Callable[[Microscope], bool]]
] = [
    (
        "stage jog",
        lambda p: p.jog_xy(10.0, 0.0),
        lambda m: m.state().xy == XY(0.0, 0.0),
    ),
    ("z jog", lambda p: p.jog_z(1.0), lambda m: m.state().z_um == 0.0),
    (
        "objective set",
        lambda p: p.objective(TWENTY_X, confirm=True),
        lambda m: m.state().objective == TEN_X,
    ),
    (
        "autofocus engage",
        lambda p: p.autofocus(True),
        lambda m: m.state().autofocus_engaged is False,
    ),
    (
        "light on",
        lambda p: p.light(True),
        lambda m: m.require(LightSource).is_on() is False,
    ),
]


@pytest.mark.parametrize("ending", ["end-live", "stop", "failed-frame"])
@pytest.mark.parametrize(
    ("name", "act", "untouched"), _DROPPED, ids=[case[0] for case in _DROPPED]
)
def test_every_action_but_a_switch_off_is_dropped_when_live_ends(
    light_page: PlatePage,
    shutter_light: Microscope,
    name: str,
    act: Callable[[PlatePage], None],
    untouched: Callable[[Microscope], bool],
    ending: str,
) -> None:
    # Only `light off` and `autofocus disengage` are run at the end (FM-180): a
    # jog, a turn, an engage and *Light on* are never sent after live ends, and
    # the dropped one leaves nothing "running" that would refuse a capture for
    # ever (FM-181).
    _fake(shutter_light).setShutterOpen(SHUTTER_LIGHT, False)
    camera = FrameCamera(
        block=True,
        fail_with=(lambda: HardwareError("the camera timed out"))
        if ending == "failed-frame"
        else None,
    )
    shutter_light.override(Camera, camera)
    light_page.live(True)
    try:
        assert camera.entered.wait(5)
        act(light_page)
        assert light_page.session._drive_waiting is not None
        if ending == "end-live":
            light_page.live(False)
        elif ending == "stop":
            light_page.stop()
    finally:
        camera.release.set()
    assert light_page.join(10.0)
    outcome = light_page.status().outcome
    assert outcome is not None
    assert outcome.endswith(f"; {name} was not run"), outcome
    assert untouched(shutter_light)
    assert light_page.session._drive_waiting is None
    assert light_page.session._drive_running is None
    # Nothing waits or runs any more: a capture records the stage.
    assert light_page.capture_centre("A1").x_um == 0.0


def test_a_switch_off_waiting_when_a_frame_fails_is_run(
    light_page: PlatePage, shutter_light: Microscope
) -> None:
    _light_on(shutter_light)
    camera = FrameCamera(
        block=True, fail_with=lambda: HardwareError("the camera timed out")
    )
    shutter_light.override(Camera, camera)
    light_page.live(True)
    try:
        assert camera.entered.wait(5)
        light_page.light(False)
    finally:
        camera.release.set()
    assert light_page.join(10.0)
    assert light_page.status().outcome == (
        "live ended after 0 frames: HardwareError: the camera timed out; "
        "light off: light off"
    )
    assert shutter_light.require(LightSource).is_on() is False


def test_a_switch_off_that_fails_at_the_end_is_its_outcome_and_live_ends(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # The demo's LED is a State device: the facade's own error says to use the
    # shutter. It is the end's outcome as text, and nothing is raised (FM-98).
    refusal = _refusal(lambda: fake_microscope.require(LightSource).set_on(False))
    camera = FrameCamera(block=True)
    fake_microscope.override(Camera, camera)
    page.live(True)
    try:
        assert camera.entered.wait(5)
        page.light(False)
        page.live(False)
    finally:
        camera.release.set()
    assert page.join(10.0)
    outcome = page.status().outcome
    assert outcome is not None
    assert re.fullmatch(
        r"live ended: \d+ frames in \d+\.\d s; light off: " + re.escape(refusal),
        outcome,
    ), outcome
    assert not page.is_live
    assert page.session._drive_running is None


def test_close_runs_a_waiting_switch_off_and_says_so(
    light_page: PlatePage, shutter_light: Microscope
) -> None:
    _light_on(shutter_light)
    camera = FrameCamera(block=True)
    shutter_light.override(Camera, camera)
    light_page.live(True)
    assert camera.entered.wait(5)
    light_page.light(False)
    closer = threading.Thread(target=light_page.close, daemon=True)
    closer.start()
    try:
        _wait_for(lambda: light_page.status().halted, "the halt of close()")
    finally:
        camera.release.set()
    closer.join(15.0)
    assert not closer.is_alive()
    assert light_page.close_ended
    assert re.fullmatch(_LIVE_THEN_LIGHT_OFF, light_page.close_lines[-1]), (
        light_page.close_lines
    )
    assert shutter_light.require(LightSource).is_on() is False


def test_live_ends_with_the_last_actions_outcome_then_the_switch_off(
    light_page: PlatePage, shutter_light: Microscope
) -> None:
    # The order m5 §6.3 gives: live's text, the last action the loop ran, then what
    # the end did with the switch-off still waiting.
    _light_on(shutter_light)
    shutter_light.override(Camera, FrameCamera())
    light_page.live(True)
    blocking = FrameCamera(block=True)
    try:
        _wait_for_frame_after(light_page, 1)
        light_page.jog_xy(100.0, -50.0)
        _wait_for_outcome(light_page, "stage jog: XY (100.00, -50.00) µm")
        shutter_light.override(Camera, blocking)
        assert blocking.entered.wait(5)
        light_page.light(False)
        light_page.live(False)
    finally:
        blocking.release.set()
    assert light_page.join(10.0)
    assert re.fullmatch(
        r"live ended: \d+ frames in \d+\.\d s; stage jog: XY \(100\.00, -50\.00\) µm; "
        r"light off: light off",
        light_page.status().outcome or "",
    )


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_drive_running_is_cleared_when_an_action_escapes_with_a_base_exception(
    page: PlatePage, fake_microscope: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An escaping BaseException ends the worker whatever it was running, and must
    # not leave a capture refused for ever: `_drive_running` is cleared around the
    # action. (The thread's traceback is the point of the test, not a finding.)
    class Escape(BaseException):
        pass

    def escaping(*args: Any, **kwargs: Any) -> Any:
        raise Escape

    monkeypatch.setattr(drive_module, "jog_xy", escaping)
    fake_microscope.override(Camera, FrameCamera())
    page.live(True)
    _wait_for_frame_after(page, 1)
    page.jog_xy(10.0, 0.0)
    assert page.join(10.0)
    assert page.session._drive_running is None
    assert page.session._drive_waiting is None


def test_a_drive_action_once_live_is_ending_is_refused(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    camera = FrameCamera(block=True)
    fake_microscope.override(Camera, camera)
    page.live(True)
    try:
        assert camera.entered.wait(5)
        page.live(False)
        # The event is set and the frame in flight still holds the activity.
        assert page.is_live
        with _refuses(RuntimeError, "live is ending"):
            page.jog_xy(10.0, 0.0)
    finally:
        camera.release.set()
    assert page.join(10.0)
    outcome = page.status().outcome
    assert outcome is not None
    assert "was not run" not in outcome
    assert fake_microscope.state().xy == XY(0.0, 0.0)


def test_a_failed_drive_action_does_not_end_live(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # 500 µm against the demo's 100 µm Z jog limit: the facade refuses it.
    refusal = _refusal(lambda: fake_microscope.require(ZStage).move_by_um(500.0))
    fake_microscope.override(Camera, FrameCamera())
    page.live(True)
    try:
        _wait_for_frame_after(page, 1)
        page.jog_z(500.0)
        _wait_for_outcome(page, f"z jog: {refusal}")
        at_outcome = page.frame()
        assert at_outcome is not None
        _wait_for_frame_after(page, at_outcome.number)
        assert page.is_live
    finally:
        page.live(False)
    assert page.join(10.0)
    assert fake_microscope.state().z_um == 0.0


def test_a_click_after_a_failed_frame_and_before_live_ends_is_refused(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # A failed frame ends the loop without the event. Between the drop and the end of
    # the activity, live is still the activity going: a click kept then would be taken
    # by no loop, run by nobody and reported by nobody. The live's event is set first,
    # so it is refused. The click is made at that very point, from the worker.
    fake_microscope.override(
        Camera, FrameCamera(fail_with=lambda: HardwareError("the camera timed out"))
    )
    original = page.session._live
    said: list[str] = []

    def live_then_click(event: threading.Event) -> str:
        outcome = original(event)
        try:
            page.jog_xy(10.0, 0.0)
        except RuntimeError as exc:
            said.append(str(exc))
        return outcome

    with _replaced(page.session, "_live", live_then_click):
        page.live(True)
        assert page.join(10.0)
    assert said == ["live is ending"]
    assert page.session._drive_waiting is None
    assert fake_microscope.state().xy == XY(0.0, 0.0)


def test_stop_during_a_drive_action_ends_live_as_a_stop(
    page: PlatePage, fake_microscope: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The fake core's own camera, not an override: an override bypasses the halt. A
    # frame after STOP would end live with the halt's refusal, not as the stop it is.
    original = drive_module.jog_xy

    def stopped_while_moving(*args: Any, **kwargs: Any) -> Any:
        page.stop()
        return original(*args, **kwargs)

    monkeypatch.setattr(drive_module, "jog_xy", stopped_while_moving)
    page.live(True)
    try:
        _wait_for_frame_after(page, 1)
        page.jog_xy(10.0, 0.0)
    except BaseException:
        page.live(False)
        raise
    assert page.join(10.0)
    outcome = page.status().outcome
    assert outcome is not None
    # Live ends as the stop it is (no frame after the halt), and keeps the last
    # action's outcome: the jog the halt refused (m5 §6.3, #295).
    assert re.fullmatch(
        r"live ended: \d+ frames in \d+\.\d s; stage jog: MicroscopeHaltedError: .*",
        outcome,
    ), outcome
    assert "ended after" not in outcome
    assert page.status().halted


@pytest.mark.parametrize("live", [False, True], ids=["alone", "during-live"])
def test_an_xy_jog_over_the_limit_is_refused_by_the_layer_from_the_page(
    page: PlatePage, fake_microscope: Microscope, live: bool
) -> None:
    # The page never passes force=True: the jog limit holds for a click as for a
    # command, and a disabled button is no guard (FM-169).
    over_um = fake_microscope.profile.safety.max_jog_um + 1.0
    refusal = _refusal(
        lambda: fake_microscope.require(XYStage).move_by_um(over_um, 0.0)
    )
    assert refusal.startswith("SafetyRefusedError: ")
    if live:
        fake_microscope.override(Camera, FrameCamera())
        page.live(True)
    try:
        if live:
            _wait_for_frame_after(page, 1)
        page.jog_xy(over_um, 0.0)
        if live:
            _wait_for_outcome(page, f"stage jog: {refusal}")
            assert page.is_live
        else:
            assert page.join(10.0)
            assert page.status().outcome == f"stage jog: {refusal}"
    finally:
        page.live(False)
    assert page.join(10.0)
    assert fake_microscope.state().xy == XY(0.0, 0.0)


class _ClickAfterRelease:
    """``_lock``, with a hook run once, on the thread that releases it, after the next release.

    Armed when the live loop has returned: the next release on the live worker is
    the drop's, and the hook clicks right after it, before the activity ends.
    """

    def __init__(self, lock: Any, on_release: Callable[[], None]) -> None:
        self._inner = lock
        self._on_release = on_release
        self.armed_on: threading.Thread | None = None

    def acquire(self, *args: Any, **kwargs: Any) -> bool:
        return bool(self._inner.acquire(*args, **kwargs))

    def release(self) -> None:
        self._inner.release()
        if self.armed_on is threading.current_thread():
            self.armed_on = None
            self._on_release()

    def locked(self) -> bool:
        return bool(self._inner.locked())

    def __enter__(self) -> _ClickAfterRelease:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


def test_a_click_right_after_the_drop_is_refused_because_the_event_is_set_first(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # The order the plan names (FM-88): the live's event is set, then the waiting
    # action is dropped. Dropped first, a click between the drop and the event would
    # be kept with no loop to take it, and run by the next live, long after.
    fake_microscope.override(
        Camera, FrameCamera(fail_with=lambda: HardwareError("the camera timed out"))
    )
    said: list[str] = []

    def click() -> None:
        try:
            page.jog_xy(10.0, 0.0)
            said.append("kept")
        except RuntimeError as exc:
            said.append(str(exc))

    spy = _ClickAfterRelease(page.session._lock, click)
    original = page.session._live_frames

    def frames_then_arm(event: threading.Event) -> str:
        outcome = original(event)
        spy.armed_on = threading.current_thread()
        return outcome

    with (
        _replaced(page.session, "_lock", spy),
        _replaced(page.session, "_live_frames", frames_then_arm),
    ):
        page.live(True)
        assert page.join(10.0)
    assert said == ["live is ending"]
    assert page.session._drive_waiting is None
    assert fake_microscope.state().xy == XY(0.0, 0.0)


def test_a_click_that_finds_another_activity_once_it_holds_the_lock_is_refused(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # `_drive` reads the activity without the lock, then keeps the action under it.
    # Live ends and a run starts in between: the action must not be kept under the
    # run's event, which is not set, for a live that no longer goes.
    fake_microscope.override(Camera, FrameCamera())
    page.live(True)
    _wait_for_frame_after(page, 1)
    real_lacks = page.session.lacks
    raced: list[bool] = []

    def end_live_and_start_a_run(capability: type) -> str | None:
        if not raced:
            raced.append(True)
            page.live(False)
            assert page.join(10.0)
            page.run("slow", [])
            assert Slow.started.wait(5)
        return real_lacks(capability)

    try:
        with (
            _replaced(page.session, "lacks", end_live_and_start_a_run),
            _refuses(RuntimeError, "live is ending"),
        ):
            page.jog_xy(10.0, 0.0)
        assert page.session._drive_waiting is None
    finally:
        Slow.release.set()
        page.live(False)
    assert page.join(10.0)
    assert fake_microscope.state().xy == XY(0.0, 0.0)


# --- a capture reads the stage: refused while it is about to move or moves (#295) -------


def test_a_capture_behind_a_waiting_jog_is_refused(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # Measured before #295: `capture_centre("A1")` behind a waiting jog of 500 µm
    # returned (0, 0), and the stage then went to (500, 0).
    camera = FrameCamera(block=True)
    fake_microscope.override(Camera, camera)
    page.live(True)
    try:
        assert camera.entered.wait(5)
        page.jog_xy(500.0, 0.0)
        with _refuses(RuntimeError, "stage jog is waiting"):
            page.capture_centre("A1")
        with _refuses(RuntimeError, "stage jog is waiting"):
            page.capture_wall("A1", "left")
        assert page.refs == ()
        assert page.walls == ()
    finally:
        camera.release.set()
    try:
        _wait_for_outcome(page, "stage jog: XY (500.00, 0.00) µm")
        # The jog has landed: the capture records where the stage is.
        assert page.capture_centre("A1").x_um == 500.0
    finally:
        page.live(False)
    assert page.join(10.0)


def test_a_capture_during_a_jog_that_runs_on_the_live_worker_is_refused(
    page: PlatePage, fake_microscope: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `_drive_waiting` is empty from the moment the loop takes the jog, so the
    # waiting slot alone cannot tell a jog that runs from none (measured).
    original = drive_module.jog_xy
    entered = threading.Event()
    release = threading.Event()

    def waits(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        assert release.wait(10), "the test never released the jog"
        return original(*args, **kwargs)

    monkeypatch.setattr(drive_module, "jog_xy", waits)
    fake_microscope.override(Camera, FrameCamera())
    page.live(True)
    try:
        _wait_for_frame_after(page, 1)
        page.jog_xy(500.0, 0.0)
        assert entered.wait(5)
        assert page.session._drive_waiting is None
        with _refuses(RuntimeError, "stage jog is running"):
            page.capture_centre("A1")
        with _refuses(RuntimeError, "stage jog is running"):
            page.capture_wall("A1", "left")
        assert page.refs == ()
    finally:
        release.set()
    try:
        _wait_for_outcome(page, "stage jog: XY (500.00, 0.00) µm")
        assert page.session._drive_running is None
        assert page.capture_centre("A1").x_um == 500.0
    finally:
        page.live(False)
    assert page.join(10.0)


def test_a_capture_while_the_end_of_live_runs_a_switch_off_is_refused(
    light_page: PlatePage, shutter_light: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The tail of live is a drive action running on the live worker too: it holds
    # `_drive_running` from the moment it is taken, so a capture never finds it
    # neither waiting nor running.
    _light_on(shutter_light)
    camera = FrameCamera(block=True)
    shutter_light.override(Camera, camera)
    original = drive_module.switch_light
    entered = threading.Event()
    release = threading.Event()

    def waits(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        assert release.wait(10), "the test never released the switch-off"
        return original(*args, **kwargs)

    monkeypatch.setattr(drive_module, "switch_light", waits)
    light_page.live(True)
    try:
        assert camera.entered.wait(5)
        light_page.light(False)
        light_page.live(False)
        camera.release.set()
        assert entered.wait(5)
        assert light_page.session._drive_waiting is None
        with _refuses(RuntimeError, "light off is running"):
            light_page.capture_centre("A1")
    finally:
        camera.release.set()
        release.set()
    assert light_page.join(10.0)
    assert light_page.session._drive_running is None
    assert light_page.refs == ()


def test_a_capture_during_a_run_or_a_snap_is_refused(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    # A run's stage is read mid-route by the same code (a goto-well run moves it).
    page.run("slow", [])
    try:
        assert Slow.started.wait(5)
        with _refuses(RuntimeError, "slow is running"):
            page.capture_centre("A1")
        with _refuses(RuntimeError, "slow is running"):
            page.capture_wall("A1", "left")
    finally:
        Slow.release.set()
    assert page.join(10.0)

    camera = FrameCamera(block=True)
    fake_microscope.override(Camera, camera)
    page.snap()
    try:
        assert camera.entered.wait(5)
        with _refuses(RuntimeError, "snap is running"):
            page.capture_centre("A1")
        with _refuses(RuntimeError, "snap is running"):
            page.capture_wall("A1", "left")
    finally:
        camera.release.set()
    assert page.join(10.0)
    assert page.refs == ()
    assert page.walls == ()
    # Nothing goes any more: a capture records the stage.
    assert page.capture_centre("A1").x_um == 0.0


def test_a_capture_while_live_goes_with_nothing_waiting_is_taken(
    page: PlatePage,
    fake_microscope: Microscope,
    run_doc: Path,
    seed_camera_calibration: Callable[..., Any],
) -> None:
    # A frame moves nothing: only a drive action handed to live refuses a capture.
    seed_camera_calibration(run_doc)
    fake_microscope.override(Camera, FrameCamera())
    fake_microscope.require(XYStage).move_to_um(300.0, -200.0)
    page.live(True)
    try:
        _wait_for_frame_after(page, 1)
        centre = page.capture_centre("A1")
        wall = page.capture_wall("A1", "left")
    finally:
        page.live(False)
    assert page.join(10.0)
    assert (centre.x_um, centre.y_um) == (300.0, -200.0)
    assert (wall.x_um, wall.y_um) == (300.0, -200.0)


def test_a_capture_argument_error_is_reported_before_the_busy_refusal(
    page: PlatePage, fake_microscope: Microscope
) -> None:
    camera = FrameCamera(block=True)
    fake_microscope.override(Camera, camera)
    page.live(True)
    try:
        assert camera.entered.wait(5)
        page.jog_xy(500.0, 0.0)
        with _refuses(ValueError, "Z9 is not a well of the 96-well plate"):
            page.capture_centre("Z9")
        with _refuses(ValueError, "Z9 is not a well of the 96-well plate"):
            page.capture_wall("Z9", "left")
        with _refuses(
            ValueError, "side must be one of left, right, top, bottom, got 'centre'"
        ):
            page.capture_wall("A1", "centre")
    finally:
        camera.release.set()
        page.live(False)
    assert page.join(10.0)
