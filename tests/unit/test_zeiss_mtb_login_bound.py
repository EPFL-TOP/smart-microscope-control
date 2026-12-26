"""MTB's login is bounded like its logout, and one stuck login is final for the process (#1039, m4 §6).

The next command after a stuck logout connected to the pipe that still existed
and waited for more than 2 min with no message (Zeiss session 3, F11). Every
test that reaches the stuck-login exit handler patches ``session._hard_exit`` and
``logging.shutdown`` and captures what ``atexit.register`` is given, since an
unpatched handler ends the pytest process with ``os._exit`` (FM-332); a test
whose login must return sets a long bound (FM-44).
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from log_lines import records_of
from smc.hardware import Microscope
from smc.hardware.backends.zeiss_mtb import session
from smc.hardware.backends.zeiss_mtb.api import MTBError, MTBSessionError
from smc.hardware.errors import CoreError
from smc.hardware.profile import Profile
from smc.testing.fake_mtb import FakeMTB, fake_stand_config

LOGIN_CALL = ("FakeMTB", "login")


class _AtExit:
    """``atexit`` as ``session`` sees it: what is registered is kept, and nothing runs at the end of pytest."""

    def __init__(self) -> None:
        self.registered: list[Callable[[], None]] = []

    def register(self, handler: Callable[[], None]) -> Callable[[], None]:
        self.registered.append(handler)
        return handler

    def unregister(self, handler: Callable[[], None]) -> None:
        self.registered = [h for h in self.registered if h != handler]

    def stuck_login_handlers(self) -> list[Callable[[], None]]:
        return [
            h for h in self.registered if h is session._end_process_after_stuck_login
        ]


@pytest.fixture
def at_exit(monkeypatch: pytest.MonkeyPatch) -> _AtExit:
    """``session.atexit`` replaced by a recorder (only that module's: no other library's handler is caught)."""
    recorder = _AtExit()
    monkeypatch.setattr(session, "atexit", recorder)
    return recorder


@pytest.fixture
def process_end(monkeypatch: pytest.MonkeyPatch, at_exit: _AtExit) -> list[str]:
    """What the exit handler did to end the process, in order, instead of ending pytest (#967, FM-332).

    It keeps ``logging.shutdown`` from closing pytest's own handlers. It leaves
    the login's bound alone: only a test whose login hangs on purpose cuts it
    (``hung_login``, or the test itself), and every other login runs under the
    real 60 s, so that a thread late by 0.2 s on a loaded runner is not read as
    stuck (FM-44).
    """
    events: list[str] = []
    monkeypatch.setattr(
        session, "_hard_exit", lambda code: events.append(f"exit {code}")
    )
    monkeypatch.setattr(
        session.logging, "shutdown", lambda: events.append("logging.shutdown")
    )
    return events


@pytest.fixture
def login_waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The bound of every wait for a login thread, kept: the count of waits is what ``shared`` made, with no clock to read (FM-44)."""
    waits: list[float] = []
    real = session._wait_for_login

    def counting(done: threading.Event, timeout_s: float) -> bool:
        waits.append(timeout_s)
        return real(done, timeout_s)

    monkeypatch.setattr(session, "_wait_for_login", counting)
    return waits


def _join_login_threads() -> None:
    for thread in threading.enumerate():
        if thread.name == "mtb-login":
            thread.join(10)


@pytest.fixture
def hung_login(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeMTB]:
    """A fake whose login blocks, under a bound of 0.2 s; released at the end, and its threads joined so that a late login logs nothing into the next test."""
    fake = FakeMTB()
    fake.login_hangs = True
    monkeypatch.setattr(session, "LOGIN_TIMEOUT_S", 0.2)
    try:
        yield fake
    finally:
        fake.login_released.set()
        _join_login_threads()


def _shared_on_a_thread(
    timeout_s: float = 10.0,
) -> tuple[session.MTBSession | None, BaseException | None]:
    """``session.shared()`` on a thread joined with a timeout (FM-44): without the bound the call never returns, and the failure says so."""
    outcome: list[object] = []

    def run() -> None:
        try:
            outcome.append(session.shared())
        except BaseException as exc:
            outcome.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(timeout_s)
    assert not thread.is_alive(), (
        "shared() did not return: MTB's login has no bound (#1039)"
    )
    (result,) = outcome
    if isinstance(result, BaseException):
        return None, result
    assert isinstance(result, session.MTBSession)
    return result, None


def _errors(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage() for r in records_of(caplog, "smc") if r.levelno == logging.ERROR
    ]


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage()
        for r in records_of(caplog, "smc")
        if r.levelno == logging.WARNING
    ]


def _fake_zeiss_profile(tmp_path: Path) -> Profile:
    """The ``zeiss-observer7`` profile on its own ``.cfg`` without the PVCAM camera, as ``zeiss_fake_microscope`` builds it."""
    profile = Profile.load("zeiss-observer7")
    cfg = profile.config_path()
    assert cfg is not None
    stand_cfg = fake_stand_config(cfg, tmp_path)
    return profile.model_copy(
        update={
            "micromanager": profile.micromanager.model_copy(
                update={"config": str(stand_cfg)}
            )
        }
    )


# --- the fake's own knob -------------------------------------------------------


def test_a_login_that_hangs_blocks_until_released_and_then_succeeds() -> None:
    fake = FakeMTB()
    fake.login_hangs = True
    thread = threading.Thread(target=fake.login, daemon=True)
    try:
        thread.start()
        deadline = time.monotonic() + 10
        while LOGIN_CALL not in fake.calls and time.monotonic() < deadline:
            time.sleep(0.01)
        assert LOGIN_CALL in fake.calls
        thread.join(0.2)
        assert thread.is_alive()
        assert fake.logins == 0
    finally:
        fake.login_released.set()
    thread.join(10)
    assert not thread.is_alive()
    assert fake.logins == 1
    assert fake.calls.count(LOGIN_CALL) == 1


# --- the bound ----------------------------------------------------------------


def test_a_login_that_does_not_return_is_one_error_within_the_bound(
    process_end: list[str], hung_login: FakeMTB
) -> None:
    with session.use_api_factory(lambda: hung_login):
        mtb, error = _shared_on_a_thread()
        assert mtb is None
        assert isinstance(error, MTBSessionError)
        text = str(error)
        assert "\n" not in text
        assert text.startswith(session.MTB_STUCK)
        assert "did not return within 0.2 s" in text
        assert hung_login.logins == 0
        assert session._session is None
    assert process_end == []


def test_the_other_devices_of_a_load_do_not_wait_out_the_bound_again(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    monkeypatch: pytest.MonkeyPatch,
    login_waits: list[float],
    hung_login: FakeMTB,
) -> None:
    profile = _fake_zeiss_profile(tmp_path)
    monkeypatch.setattr(session, "LOGIN_TIMEOUT_S", 0.3)
    with (
        session.use_api_factory(lambda: hung_login),
        caplog.at_level(logging.ERROR, logger="smc.hardware.zeiss_mtb"),
        pytest.raises(CoreError) as caught,
    ):
        Microscope.open(profile)
    message = str(caught.value)
    for label in (
        "XYStage",
        "Focus",
        "Piezo",
        "Objective",
        "Reflector",
        "Sideport",
        "Condenser",
        "TLShutter",
        "Colibri",
        "DefiniteFocus",
    ):
        assert label in message
    # One login was made and waited for, not one per device (ten bounds would
    # be 3 s of waiting); counted, since no clock is read here (FM-44).
    assert hung_login.calls.count(LOGIN_CALL) == 1
    assert login_waits == [0.3]
    refused = [e for e in _errors(caplog) if "did not initialise" in e]
    assert len(refused) == 10
    for line in refused:
        assert "\n" not in line
        assert line.count(session.MTB_STUCK) == 1
    # The diagnosis rides on the load's error, with the block once.
    assert message.count(session.MTB_RECOVERY) == 1
    assert session.MTB_STUCK in message.partition("\n")[0]
    assert "did not return within 0.3 s" in message


def test_a_load_that_is_refused_quickly_still_tries_the_login_for_each_device(
    tmp_path: Path, process_end: list[str]
) -> None:
    # The refused login keeps its retry (a stand that comes back during the load
    # is reached): the stuck flag must not leak into it.
    profile = _fake_zeiss_profile(tmp_path)
    fake = FakeMTB()
    fake.unreachable = True
    with (
        session.use_api_factory(lambda: fake),
        pytest.raises(CoreError),
    ):
        Microscope.open(profile)
    assert fake.calls.count(LOGIN_CALL) == 10
    assert process_end == []


def test_a_stuck_login_is_final_for_the_process_until_the_fake_stand_is_left(
    process_end: list[str],
    at_exit: _AtExit,
    login_waits: list[float],
    hung_login: FakeMTB,
) -> None:
    with session.use_api_factory(lambda: hung_login):
        _, first = _shared_on_a_thread()
        assert isinstance(first, MTBSessionError)
        assert hung_login.calls.count(LOGIN_CALL) == 1
        _, again = _shared_on_a_thread()
        # At once: no second wait of the bound, no second login.
        assert login_waits == [0.2]
        assert isinstance(again, MTBSessionError)
        assert str(again) == str(first)
        assert hung_login.calls.count(LOGIN_CALL) == 1
        assert len(at_exit.stuck_login_handlers()) == 1
    # FM-46: the block's exit forgot it, and the next block logs in.
    assert session._login_stuck is None
    assert at_exit.stuck_login_handlers() == []
    fresh = FakeMTB()
    with session.use_api_factory(lambda: fresh):
        session.shared()
        assert fresh.logins == 1
    assert process_end == []


def test_a_stuck_login_ends_the_process_at_interpreter_exit_after_the_error(
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    at_exit: _AtExit,
    hung_login: FakeMTB,
) -> None:
    with session.use_api_factory(lambda: hung_login):
        for _ in range(
            3
        ):  # three devices of a load: one handler, whatever their number
            _, error = _shared_on_a_thread()
            assert isinstance(error, MTBSessionError)
        (handler,) = at_exit.stuck_login_handlers()
        assert process_end == []
        with caplog.at_level(logging.ERROR, logger="smc.hardware.zeiss_mtb"):
            handler()
    assert process_end == ["logging.shutdown", "exit 1"]
    assert "ending the process without MTB's login (exit code 1)" in _errors(caplog)


def test_leaving_a_fake_stand_whose_login_hung_unregisters_the_exit_handler(
    process_end: list[str], at_exit: _AtExit, hung_login: FakeMTB
) -> None:
    # FM-46: a fake stand never ends the process, so never ends pytest.
    with session.use_api_factory(lambda: hung_login):
        _shared_on_a_thread()
        assert len(at_exit.stuck_login_handlers()) == 1
    assert at_exit.stuck_login_handlers() == []
    assert process_end == []


class _LogoutSignals(FakeMTB):
    """A fake that tells a test when its logout was made."""

    def __init__(self) -> None:
        super().__init__()
        self.logged_out = threading.Event()

    def logout(self) -> None:
        super().logout()
        self.logged_out.set()


def test_a_login_that_returns_after_the_bound_is_ignored_and_logged_out_again(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    at_exit: _AtExit,
) -> None:
    monkeypatch.setattr(session, "LOGIN_TIMEOUT_S", 0.2)
    fake = _LogoutSignals()
    fake.login_hangs = True
    try:
        with (
            session.use_api_factory(lambda: fake),
            caplog.at_level(logging.WARNING, logger="smc.hardware.zeiss_mtb"),
        ):
            _, error = _shared_on_a_thread()
            assert isinstance(error, MTBSessionError)
            fake.login_released.set()
            assert fake.logged_out.wait(10), "the late login was not logged out again"
            assert fake.logins == 1
            assert fake.logouts == 1
            assert session._session is None
            _, again = _shared_on_a_thread()
            assert str(again) == str(error)
    finally:
        fake.login_released.set()
        _join_login_threads()
    assert any("returned after the bound" in w for w in _warnings(caplog))
    assert process_end == []


def test_a_login_that_returns_at_the_instant_of_the_bound_is_adopted(
    monkeypatch: pytest.MonkeyPatch, process_end: list[str], hung_login: FakeMTB
) -> None:
    # The wait says "not in time", but the login's thread has finished by the time
    # the hand-over is decided: the session is made, never lost.
    def released_at_the_instant(done: threading.Event, timeout_s: float) -> bool:
        hung_login.login_released.set()
        assert done.wait(10)
        return False

    monkeypatch.setattr(session, "_wait_for_login", released_at_the_instant)
    monkeypatch.setattr(session, "LOGIN_TIMEOUT_S", 30.0)
    with session.use_api_factory(lambda: hung_login):
        mtb = session.shared()
        assert isinstance(mtb, session.MTBSession)
        assert hung_login.logins == 1
        assert session._login_stuck is None
        assert session.shared() is mtb
    assert hung_login.logouts == 1  # the block's own exit
    assert process_end == []


def test_a_login_that_is_not_done_at_the_hand_over_is_logged_out_by_its_own_thread(
    monkeypatch: pytest.MonkeyPatch, process_end: list[str]
) -> None:
    # The other side of the same race: the wait gave up, the login finished after.
    fake = _LogoutSignals()
    fake.login_hangs = True

    def gave_up(done: threading.Event, timeout_s: float) -> bool:
        return False

    monkeypatch.setattr(session, "_wait_for_login", gave_up)
    try:
        with session.use_api_factory(lambda: fake):
            with pytest.raises(MTBSessionError):
                session.shared()
            fake.login_released.set()
            assert fake.logged_out.wait(10)
            assert fake.logouts == 1
            assert session._session is None
    finally:
        fake.login_released.set()
        _join_login_threads()
    assert process_end == []


def test_a_ctrl_c_during_the_login_wait_is_raised_and_the_process_still_ends(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    at_exit: _AtExit,
    hung_login: FakeMTB,
) -> None:
    def interrupted(done: threading.Event, timeout_s: float) -> bool:
        raise KeyboardInterrupt

    monkeypatch.setattr(session, "_wait_for_login", interrupted)
    with (
        session.use_api_factory(lambda: hung_login),
        caplog.at_level(logging.ERROR, logger="smc.hardware.zeiss_mtb"),
    ):
        with pytest.raises(KeyboardInterrupt):
            session.shared()
        (error,) = _errors(caplog)
        assert error.startswith(f"{session.MTB_STUCK} (not confirmed)")
        # A healthy login can be interrupted too: no fault is asserted.
        assert "may be stuck" in error
        assert session.MTB_RECOVERY in error
        assert "did not return within" not in error
        assert len(at_exit.stuck_login_handlers()) == 1
        # Every later call of the process fails at once.
        with pytest.raises(MTBSessionError, match="not confirmed"):
            session.shared()
        # The diagnosis a failed load carries does not say what the Ctrl-C cut
        # short: that the login lasted the bound, or that the server is stuck.
        diagnosis = session.take_unreachable_diagnosis()
        assert diagnosis is not None
        assert diagnosis.startswith(f"{session.MTB_STUCK} (not confirmed)")
        assert "did not return within" not in diagnosis
        assert "makes no other login" in diagnosis
        assert diagnosis.partition("\n")[2] == session.MTB_RECOVERY
    assert hung_login.calls.count(LOGIN_CALL) == 1
    assert process_end == []


def test_a_ctrl_c_after_the_login_returned_is_raised_with_the_session_made(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    at_exit: _AtExit,
) -> None:
    fake = FakeMTB()

    def interrupted_late(done: threading.Event, timeout_s: float) -> bool:
        assert done.wait(10)  # the login has returned; the Ctrl-C comes after
        raise KeyboardInterrupt

    monkeypatch.setattr(session, "_wait_for_login", interrupted_late)
    with session.use_api_factory(lambda: fake):
        with (
            caplog.at_level(logging.ERROR, logger="smc.hardware.zeiss_mtb"),
            pytest.raises(KeyboardInterrupt),
        ):
            session.shared()
        # The login is not lost: the exit logs it out.
        assert session._session is not None
        assert session._login_stuck is None
    assert fake.logins == 1
    assert fake.logouts == 1
    assert _errors(caplog) == []
    assert at_exit.stuck_login_handlers() == []


def test_a_ctrl_c_after_a_login_that_failed_is_raised_and_makes_no_session(
    monkeypatch: pytest.MonkeyPatch, process_end: list[str]
) -> None:
    fake = FakeMTB()
    fake.fail_next_login = True

    def interrupted_late(done: threading.Event, timeout_s: float) -> bool:
        assert done.wait(10)
        raise KeyboardInterrupt

    monkeypatch.setattr(session, "_wait_for_login", interrupted_late)
    with session.use_api_factory(lambda: fake):
        with pytest.raises(KeyboardInterrupt):
            session.shared()
        assert session._session is None


def test_a_login_thread_the_interpreter_refuses_runs_the_login_inline(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    at_exit: _AtExit,
) -> None:
    fake = FakeMTB()

    def refused(self: threading.Thread) -> None:
        raise RuntimeError("can't create new thread at interpreter shutdown")

    with session.use_api_factory(lambda: fake):
        with monkeypatch.context() as patch:
            patch.setattr(session.threading.Thread, "start", refused)
            with caplog.at_level(logging.WARNING, logger="smc.hardware.zeiss_mtb"):
                session.shared()
        assert fake.logins == 1
        assert at_exit.stuck_login_handlers() == []
    warnings = _warnings(caplog)
    assert len(warnings) == 1
    assert "could not start a thread for MTB's login" in warnings[0]
    assert "can't create new thread at interpreter shutdown" in warnings[0]
    assert "it runs without a bound" in warnings[0]
    assert process_end == []


class _SlowLogin(FakeMTB):
    def login(self) -> None:
        time.sleep(0.1)
        super().login()


def test_a_slow_login_that_returns_in_time_is_no_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
    at_exit: _AtExit,
) -> None:
    fake = _SlowLogin()
    # A login that returns ends the wait at once: a long bound costs nothing.
    monkeypatch.setattr(session, "LOGIN_TIMEOUT_S", 30.0)
    with (
        session.use_api_factory(lambda: fake),
        caplog.at_level(logging.INFO, logger="smc.hardware.zeiss_mtb"),
    ):
        assert isinstance(session.shared(), session.MTBSession)
    assert fake.logins == 1
    assert _errors(caplog) == []
    assert at_exit.stuck_login_handlers() == []
    assert process_end == []


def test_a_login_that_fails_in_the_thread_is_raised_on_the_calling_thread_as_before(
    monkeypatch: pytest.MonkeyPatch, process_end: list[str]
) -> None:
    # The classification of `shared()` is unchanged: a refusal for another reason
    # is raised as it is, and a failure that is no MTBError is a session error.
    monkeypatch.setattr(session, "LOGIN_TIMEOUT_S", 30.0)
    off = FakeMTB()
    off.fail_next_login = True

    class _Broken(FakeMTB):
        def login(self) -> None:
            raise OSError("the pipe is gone (fake)")

    with session.use_api_factory(lambda: off):
        with pytest.raises(MTBError, match="the stand is off"):
            session.shared()
        assert session._login_stuck is None
    with session.use_api_factory(_Broken):
        with pytest.raises(MTBSessionError, match="MTB login failed: the pipe is gone"):
            session.shared()
        assert session._login_stuck is None


def test_the_login_bound_is_60_seconds_by_default_and_read_at_call_time(
    monkeypatch: pytest.MonkeyPatch, at_exit: _AtExit
) -> None:
    # Every other test patches the bound: this one holds the value a login runs
    # with (D1), and that the next call reads what a test set (a child process
    # test crosses that layer). The exit handler is only recorded, never run.
    assert session.LOGIN_TIMEOUT_S == 60.0
    for bound in (0.2, 0.3):
        fake = FakeMTB()
        fake.login_hangs = True
        monkeypatch.setattr(session, "LOGIN_TIMEOUT_S", bound)
        try:
            with session.use_api_factory(lambda stand=fake: stand):
                _, error = _shared_on_a_thread()
                assert f"did not return within {bound:g} s" in str(error)
        finally:
            fake.login_released.set()
            _join_login_threads()


def test_the_stuck_login_diagnosis_reaches_the_core_error_and_is_not_forgotten_by_being_read(
    process_end: list[str], hung_login: FakeMTB
) -> None:
    with session.use_api_factory(lambda: hung_login):
        assert session.take_unreachable_diagnosis() is None
        _shared_on_a_thread()
        diagnosis = session.take_unreachable_diagnosis()
        assert diagnosis is not None
        assert diagnosis.startswith(session.MTB_STUCK)
        assert "did not return within 0.2 s" in diagnosis
        assert diagnosis.partition("\n")[2] == session.MTB_RECOVERY
        # Every later load of this process fails for this cause.
        assert session.take_unreachable_diagnosis() == diagnosis
    # The block forgot it (FM-46).
    assert session.take_unreachable_diagnosis() is None


def test_a_refused_login_s_diagnosis_is_still_taken_once_and_forgotten() -> None:
    fake = FakeMTB()
    fake.unreachable = True
    with session.use_api_factory(lambda: fake):
        with pytest.raises(MTBError):
            session.shared()
        diagnosis = session.take_unreachable_diagnosis()
        assert diagnosis is not None
        assert diagnosis.startswith(session.MTB_STUCK)
        assert diagnosis.partition("\n")[2] == session.MTB_RECOVERY
        assert session.take_unreachable_diagnosis() is None


class _LateFailure(_LogoutSignals):
    """A fake whose login, once released, fails: a login that failed after the bound."""

    def login(self) -> None:
        self.login_released.wait()
        raise MTBError("the login failed after the bound (fake)")


def test_a_login_that_fails_after_the_bound_is_not_logged_out(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_end: list[str],
) -> None:
    # A logout of a connection that never logged in would be a second error on top
    # of the first, and its WARNING would say that a login returned.
    monkeypatch.setattr(session, "LOGIN_TIMEOUT_S", 0.2)
    fake = _LateFailure()
    try:
        with (
            session.use_api_factory(lambda: fake),
            caplog.at_level(logging.DEBUG, logger="smc.hardware.zeiss_mtb"),
        ):
            _, error = _shared_on_a_thread()
            assert isinstance(error, MTBSessionError)
            fake.login_released.set()
            _join_login_threads()
    finally:
        fake.login_released.set()
        _join_login_threads()
    assert not fake.logged_out.is_set()
    assert fake.logouts == 0
    assert not any("returned after the bound" in w for w in _warnings(caplog))
    assert any(
        "failed after the bound" in r.getMessage()
        for r in caplog.records
        if r.levelno == logging.DEBUG
    )


def test_a_fake_stand_opened_after_a_real_login_hung_does_not_inherit_it_and_gives_it_back(
    monkeypatch: pytest.MonkeyPatch,
    process_end: list[str],
    at_exit: _AtExit,
    hung_login: FakeMTB,
) -> None:
    # The real connection's login hung (no block: `_default_factory`), then the page
    # opened a demo stand in the same process (FM-46 in reverse): the demo stand
    # logs in as if none had hung, and its block's exit leaves the real state, and
    # the exit handler that ends the process, as it found them.
    monkeypatch.setattr(session, "_default_factory", lambda: hung_login)
    _, error = _shared_on_a_thread()
    assert isinstance(error, MTBSessionError)
    stuck = session._login_stuck
    assert stuck is not None
    assert len(at_exit.stuck_login_handlers()) == 1
    demo = FakeMTB()
    with session.use_api_factory(lambda: demo):
        assert isinstance(session.shared(), session.MTBSession)
        assert demo.logins == 1
        assert session.take_unreachable_diagnosis() is None
    assert session._login_stuck == stuck
    assert len(at_exit.stuck_login_handlers()) == 1
    _, again = _shared_on_a_thread()
    assert str(again) == stuck
    assert hung_login.calls.count(LOGIN_CALL) == 1


# --- a process whose login hangs ------------------------------------------------

#: Seconds after which the child dumps every thread's stack and exits (#538),
#: below the parent's own bound: a hang names its stuck thread in the failure.
_CHILD_DUMP_AFTER_S = 45

_CHILD_HANGING_LOGIN = (
    f"""
import faulthandler

faulthandler.dump_traceback_later({_CHILD_DUMP_AFTER_S}, exit=True)
"""
    + """
import sys
from pathlib import Path

from smc.hardware import Microscope
from smc.hardware.backends.zeiss_mtb import session
from smc.hardware.errors import CoreError
from smc.hardware.profile import Profile
from smc.testing.fake_mtb import FakeMTB, fake_stand_config

out = Path(sys.argv[1])
fake = FakeMTB()
fake.login_hangs = True  # MTB's login never returns: nobody releases it
# The real connection's path (the note is left only there), on the fake.
session._default_factory = lambda: fake
session.LOGIN_TIMEOUT_S = 0.5
profile = Profile.load(Path(sys.argv[2]))
cfg = fake_stand_config(profile.config_path(), out.parent)
mm = profile.micromanager.model_copy(update={"config": str(cfg)})
try:
    Microscope.open(profile.model_copy(update={"micromanager": mm}))
except CoreError as exc:
    print(exc, file=sys.stderr)  # the command ends normally after its error
"""
)


def _run_child(tmp_path: Path, source: str) -> tuple[int, str]:
    """Run ``source`` as a child process on the Zeiss profile; its exit code and its stderr.

    It is killed at the parent's bound, and a hang then fails the test with the
    child's own ``faulthandler`` dump of every thread (#538).
    """
    script = tmp_path / "child.py"
    script.write_text(source, encoding="utf-8")
    profile = Path(__file__).resolve().parents[2] / "profiles" / "zeiss-observer7.toml"
    stderr = tmp_path / "stderr.txt"
    with (tmp_path / "stdout.txt").open("wb") as out, stderr.open("wb") as err:
        child = subprocess.Popen(
            [sys.executable, str(script), str(tmp_path / "calls.json"), str(profile)],
            stdout=out,
            stderr=err,
        )
        try:
            code = child.wait(timeout=60)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=10)
            raise
    return code, stderr.read_text(encoding="utf-8", errors="replace")


def test_process_whose_login_hangs_ends_with_exit_code_1_and_the_error(
    tmp_path: Path,
) -> None:
    code, stderr = _run_child(tmp_path, _CHILD_HANGING_LOGIN)
    # A command that ended normally would exit 0: the hard exit is what is proved.
    assert code == 1, stderr
    assert session.MTB_STUCK in stderr
    assert "did not return within 0.5 s" in stderr
    assert "Stop-Process -Name ZISProtocolServerx64" in stderr
    assert "ending the process without MTB's login (exit code 1)" in stderr
    # The note the next command reads, in the folder of the test's own.
    note = Path(os.environ["SMC_STAND_DATA"]) / "zeiss-mtb-stuck.json"
    assert json.loads(note.read_text(encoding="utf-8"))["kind"] == "login"
