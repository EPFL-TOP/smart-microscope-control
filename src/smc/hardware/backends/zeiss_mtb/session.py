"""The process's one MTB session: logged in once, logged out only at exit (m4 §6).

MTB tears its realtime subsystem down on ``Logout`` and cannot bring it back in
the same process: a second ``Login`` fails with ``ConnectToRtSystem() …
E_NOINTERFACE`` (observed 2026-09-04, ``lightsheet-live-tracking-tool``). So a
process has exactly one session (ADR-0007 point 3), shared by every device,
and nothing logs out but the process's exit: not ``Microscope.close()``, not a
device's ``shutdown()``, not *Disconnect*, since any of those would leave the
next *Connect* of the same ``smc ui`` unable to reach the stand.

The exit handler is also where the light is switched off for the last time
(m4 §8): every darkener a device registered, then every LED of every
controller the session handed out, then the logout. Each step is tried
whatever the others do, and a failure is an ERROR saying ``LIGHT MAY STILL BE
ON``: a real overnight run once killed its embryos with light left on
outside the exposure.

The logout is bounded (``LOGOUT_TIMEOUT_S``). On 2026-12-10 one of 46 processes
of a day at the stand sat in MTB's ``Logout`` for good: the call stopped in
``DisconnectFromRtSystem``, Ctrl-C did nothing, and after the process was killed
MTB accepted no client until its server process was stopped by hand (#967, F8 of
#966). So the logout runs on a daemon thread that the exit handler waits for,
no longer than the bound; a logout that has not returned is an ERROR naming the
recovery, and at interpreter exit the process then ends through ``os._exit``,
after the light was cut, instead of hanging in the interpreter's finalisation
behind a .NET thread that never returns.

The login is bounded the same way (``LOGIN_TIMEOUT_S``, #1039). The next command
after a stuck logout connected to the pipe that still existed and waited for
more than 2 min with no message, until Ctrl-C (Zeiss session 3, F11). So the
login runs on a daemon thread that ``shared`` waits for, and one that has not
returned is final for the process: every later ``shared`` fails at once, so that
the ten devices of a load wait out one bound and not ten, and the process ends
through ``os._exit`` at its exit as a stuck logout's does. A process that leaves
MTB stuck in either call also leaves a note (``stuck_note``) that the next
command says before it connects. Every text an operator reads about it starts
with ``MTB STUCK``, so that a search of a command's output, or a script's, finds
it however long the output is.
"""

from __future__ import annotations

import atexit
import logging
import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import TypeVar

from smc.hardware.backends.zeiss_mtb import stuck_note
from smc.hardware.backends.zeiss_mtb.api import (
    LED_TIMEOUT_MS,
    MTBLED,
    AxisInfo,
    ChangerElement,
    MTBApi,
    MTBAxis,
    MTBChanger,
    MTBError,
    MTBFocusStabilizer,
    MTBLEDController,
    MTBSessionError,
)

__all__ = [
    "LIGHT_MAY_STILL_BE_ON",
    "LOGIN_TIMEOUT_S",
    "LOGOUT_TIMEOUT_S",
    "MTB_RECOVERY",
    "MTB_RECOVERY_LINES",
    "MTB_STUCK",
    "MTBSession",
    "set_api_dll",
    "set_runtime_config",
    "shared",
    "take_unreachable_diagnosis",
    "use_api_factory",
]

log = logging.getLogger("smc.hardware.zeiss_mtb")

#: The words an operator looks for in the log when a switch-off failed.
LIGHT_MAY_STILL_BE_ON = "LIGHT MAY STILL BE ON"

#: Seconds the exit waits for MTB's ``Logout`` before it calls it stuck (#967). A
#: normal one takes about 2 s (its ``DisconnectFromRtSystem`` 1.83 s in MTB's log;
#: a whole process, open included, about 15 s), so this is several times that,
#: and short enough that the operator does not reach for ``taskkill`` first:
#: Ctrl-C does nothing in a stuck logout. Read at call time, so that a test
#: can set it.
LOGOUT_TIMEOUT_S = 20.0

#: Seconds ``shared`` waits for MTB's ``Login`` before it calls it stuck (#1039).
#: A normal open takes about 12 s (24 s seen once, #1036), so this is 2.5 times
#: the slowest seen, and the operator waits at most a minute where he waited more
#: than 2 min and then pressed Ctrl-C. It covers the whole of ``api.login()`` (the
#: connection, ``Login``, ``GetRoot``, which initialises the stand), not the
#: factory's local DLL load. Read at call time, so that a test can set it.
LOGIN_TIMEOUT_S = 60.0

#: The words an operator, or a script, looks for in the output of a command when
#: MTB is stuck (#1039). Every text about it starts with them, so that a search
#: finds it however many lines a command printed and however far into a
#: redirected log it is: the ERROR of the logout was missed because it came 20 s
#: after a correct result, as the last of many lines (Zeiss session 3, F11).
MTB_STUCK = "MTB STUCK"

#: What the words say of a call that a Ctrl-C ended before the bound: a healthy
#: one can be interrupted too, so no fault is asserted.
_NOT_CONFIRMED = f"{MTB_STUCK} (not confirmed)"

#: What to type at the stand's PC once MTB is stuck, one command a line, to be
#: pasted as it is into an administrator PowerShell (#1039; session 3 typed it
#: by hand twice, #1036): stop MTB's server process and its service, wait for
#: the service, the process and the pipe to be gone, start the service. The
#: service and the pipe carry MTB's version in their names, hence the
#: wildcards, and the service is taken while it runs, so that a version that
#: was not running is not started. ``Get-Service`` reads ``Stopped`` about 15 s
#: before the old process and its pipe are gone, so the loop waits for all
#: three (2 min where reading by hand took 5). A service that was already
#: ``Stopped`` (a refused login) is not touched: ``Start-Service`` it. Plain
#: literals, never a template: the braces of the ``while`` are PowerShell's.
#: Not run by the code that wrote it (no PowerShell here): see ``docs/design/m4-zeiss.md`` §12.
MTB_RECOVERY_LINES: tuple[str, ...] = (
    "$svc = Get-Service 'MTBService*' | Where-Object Status -eq 'Running'",
    "Stop-Process -Name ZISProtocolServerx64 -Force -ErrorAction SilentlyContinue",
    "$svc | Stop-Service -Force -ErrorAction SilentlyContinue",
    "while ((Get-Service 'MTBService*' | Where-Object Status -ne 'Stopped') "
    "-or (Get-Process ZISProtocolServerx64 -ErrorAction SilentlyContinue) "
    r"-or ([System.IO.Directory]::GetFiles('\\.\pipe\') -match 'MTBServer')) "
    "{ Write-Host -NoNewline '.'; Start-Sleep -Seconds 2 }",
    "$svc | Start-Service",
)

#: The recovery as a block: a header line that ends with a colon, then the lines
#: of ``MTB_RECOVERY_LINES`` and nothing after them, so that nothing but a command
#: is pasted. ``Restart-Service`` is the trap the header names: the new instance
#: crashes on the old pipe (exit 1067, #967).
MTB_RECOVERY = (
    "Check first that no other client is using the stand (ZEN, another smc "
    "command, smc ui): this stops MTB under it. Then paste these lines as they are "
    "into an administrator PowerShell on the stand's PC; a dot a turn shows that "
    "they wait, 1 to 2 min, for the old MTB server, its service and its pipe to go "
    "(never Restart-Service: the new instance crashes on the old pipe, "
    "docs/hardware/zeiss-observer7.md):\n" + "\n".join(MTB_RECOVERY_LINES)
)

#: The exit code of a process whose logout was stuck and that ended without it:
#: a failure, whatever the command had to say (a script that reads the code must
#: see that the stand needs the recovery).
_LOGOUT_HUNG_EXIT_CODE = 1

#: How the process ends when MTB's logout never returned: ``os._exit``, which
#: skips the ``atexit`` handlers and the interpreter's finalisation, the one
#: thing that waits for a .NET thread that will not return. A name of this
#: module so that a test replaces it: a test that reaches it unpatched ends pytest.
_hard_exit: Callable[[int], object] = os._exit

#: MTB's own words when its server accepts no client (Zeiss session 2, F8): the
#: service is down, or an earlier client is stuck in its logout.
_SERVER_UNREACHABLE = "Not possible to connect to MTB server"

T = TypeVar("T")

_LOGGED_OUT = "MTB was logged out; it cannot log in twice in one process"

#: Guards the session's creation, so that devices initialised in parallel
#: (unicore initialises on a thread pool) log in once.
_lock = threading.Lock()
_session: MTBSession | None = None
_logged_out = False
#: ``use_api_factory``'s factory while its block runs; ``None`` means .NET.
_factory: Callable[[], MTBApi] | None = None
#: The ``MTBApi.dll`` the profile named (``set_api_dll``); ``None`` means the
#: code's default, MTB 2.12's (#873).
_api_dll: Path | None = None
#: The ``runtimeconfig.json`` of the .NET runtime the profile named
#: (``set_runtime_config``); ``None`` means pythonnet's default, .NET Framework
#: (MTB 2.12) (#878).
_runtime_config: Path | None = None
#: ``dotnet.connect`` returned once: the DLL is in the process's .NET runtime,
#: even when the login that followed failed (the stand was off), and .NET
#: does not unload an assembly. The runtime pythonnet loaded for it stays too.
_dll_loaded = False
#: The last login attempt failed because MTB's server accepts no client (D8 of
#: #967): ``take_unreachable_diagnosis`` reads and clears it, a login resets it.
_last_login_unreachable = False
#: The one line that says MTB's login did not return within ``LOGIN_TIMEOUT_S``
#: (#1039), or ``None``. Once set it is final for the process: the thread that
#: made the call may stay in .NET for good, and a second login on top of it
#: would wait out a second bound for nothing, so every later ``shared`` raises
#: it at once. Only ``use_api_factory``'s exit (a fake stand) and the test
#: fixture clear it.
_login_stuck: str | None = None
#: The note of an earlier stuck MTB was looked for in this process (it is said,
#: or found absent, once, not once per device).
_stuck_note_said = False


def _first_line(text: str) -> str:
    """The first line of a .NET exception's text, without its ``---> inner exception``, that still names MTB's own words.

    .NET's ``ToString()`` puts the exception, then each inner one after `` ---> ``,
    then the stack: about 100 lines for one refused login, and ten devices tried
    it (#966, F8).
    """
    lines = text.splitlines()
    line = lines[0].split(" ---> ")[0].strip() if lines else ""
    if _SERVER_UNREACHABLE in line:
        return line
    # A wrapper exception before MTB's own: the cause must still be in the line.
    return f"{line}: {_SERVER_UNREACHABLE}" if line else _SERVER_UNREACHABLE


def _login_stuck_now() -> str | None:
    """``_login_stuck`` as it is when this is called (a function, so that a type checker does not narrow it from an assignment made earlier in the caller)."""
    return _login_stuck


def _stuck_login_diagnosis(stuck: str) -> str:
    """The diagnosis of a login that did not return, from the line ``_login_stuck`` holds: its first line, then the recovery block.

    A login a Ctrl-C ended (``_NOT_CONFIRMED``) is not said to have lasted the
    bound or to be stuck, since it may only have been slow: it says that this
    process makes no other login, and that the block is for a command that hangs
    again.
    """
    if stuck.startswith(_NOT_CONFIRMED):
        return (
            f"{stuck} This process makes no other login: run the command again in "
            f"a new one. If that one hangs too:\n{MTB_RECOVERY}"
        )
    return (
        f"{MTB_STUCK}: MTB's login did not return within {LOGIN_TIMEOUT_S:g} s: "
        "its server is stuck in an earlier client's logout (#967), or the stand "
        "was still starting. If the stand was just switched on, wait a minute "
        f"and run the command again; otherwise:\n{MTB_RECOVERY}"
    )


def take_unreachable_diagnosis() -> str | None:
    """One diagnosis when this process's login failed because MTB is stuck or accepts no client; else ``None`` (#967, #1039).

    ``Microscope.open`` appends it to the ``CoreError`` of a load that failed,
    so that the operator reads one diagnosis with the cause and the recovery
    block, where the ten devices each logged their own failure. It is a first
    line, then the block on the lines after it (the CLI prints them as they
    are, the page keeps the line breaks), and it starts with ``MTB_STUCK``.

    A login MTB refused (its server accepts no client): the state is cleared by
    reading it, and by the next login, whatever that login does, so that a
    later load that fails for another reason never carries an old diagnosis. A
    login that did not return within ``LOGIN_TIMEOUT_S`` is final for the
    process, so its diagnosis is not cleared by being read: every later load of
    this process fails for that cause.
    """
    global _last_login_unreachable
    with _lock:
        stuck = _login_stuck
        unreachable, _last_login_unreachable = _last_login_unreachable, False
    if stuck is not None:
        return _stuck_login_diagnosis(stuck)
    if not unreachable:
        return None
    return (
        f"{MTB_STUCK}: MTB's server accepted no client ({_SERVER_UNREACHABLE}): "
        "its service is not running, or an earlier client is stuck in its logout "
        "(#967). If Get-Service MTBService* reads Stopped, Start-Service it; "
        f"otherwise:\n{MTB_RECOVERY}"
    )


#: The longest single blocking wait of ``_wait_for_logout`` and
#: ``_wait_for_login``. On Windows a Ctrl-C is not delivered during one long
#: ``Event.wait`` (FM-83): the terminal looks frozen until it ends, which is what
#: the operator saw in F8. Slices let Python run its signal handler between two
#: of them.
_WAIT_SLICE_S = 0.5


def _wait_in_slices(done: threading.Event, timeout_s: float) -> bool:
    """Whether ``done`` was set within ``timeout_s``, waiting in slices of ``_WAIT_SLICE_S``."""
    deadline = time.monotonic() + timeout_s
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return done.is_set()
        if done.wait(min(_WAIT_SLICE_S, remaining)):
            return True


def _wait_for_logout(done: threading.Event, timeout_s: float) -> bool:
    """Whether the logout thread ended within ``timeout_s``, waiting in slices of ``_WAIT_SLICE_S``.

    A function of the module so that a test replaces it: a Ctrl-C met in the wait
    is the case that matters, and no test can send one at the right moment.
    """
    return _wait_in_slices(done, timeout_s)


def _wait_for_login(done: threading.Event, timeout_s: float) -> bool:
    """Whether the login thread ended within ``timeout_s``, waiting in slices of ``_WAIT_SLICE_S`` (#1039).

    A function of the module for the reason of ``_wait_for_logout``'s, and a
    second one so that a test patches the one wait and not the other.
    """
    return _wait_in_slices(done, timeout_s)


def set_api_dll(path: Path | None) -> None:
    """Load ``path`` (``None``: the default) at this process's login, if no DLL is loaded yet.

    ``Microscope.open`` calls it with the profile's ``[zeiss] mtb_api_dll``
    before the ``.cfg`` loads, since the first Python device logs in during
    that load. A process loads one DLL and logs in once (m4 §1.1), so another
    path once a DLL is loaded (a login, or a login that failed after the load)
    is a WARNING naming both, and changes nothing: the DLL in use stays the
    one loaded. ``use_api_factory`` still wins over it (tests). Imports
    nothing of pythonnet.
    """
    global _api_dll
    with _lock:
        loaded = _session is not None or _logged_out or _dll_loaded
        if not loaded or path == _api_dll:
            _api_dll = path
            return
        in_use = _api_dll
    log.warning(
        "MTB already runs on %s in this process; the profile's [zeiss] "
        "mtb_api_dll %s takes effect only in a new process",
        in_use if in_use is not None else "the default MTBApi.dll",
        path if path is not None else "(the default MTBApi.dll)",
    )


def set_runtime_config(path: Path | None) -> None:
    """Load pythonnet on the .NET runtime ``path`` names (``None``: the default) at this process's login, if none is loaded yet (#878).

    ``Microscope.open`` calls it with the profile's
    ``[zeiss] mtb_runtime_config`` next to ``set_api_dll``, for the same
    reason and under the same rule. pythonnet loads one runtime per process
    and ``pythonnet.load`` does nothing once one is loaded, so another file
    once a DLL is loaded (a login, or a login that failed after the load) is
    a WARNING naming both, and changes nothing: the runtime in use stays the
    one loaded (FM-315, applied to the runtime). ``use_api_factory`` still
    wins over it (tests). Imports nothing of pythonnet.
    """
    global _runtime_config
    with _lock:
        loaded = _session is not None or _logged_out or _dll_loaded
        if not loaded or path == _runtime_config:
            _runtime_config = path
            return
        in_use = _runtime_config
    log.warning(
        "MTB already runs on %s in this process; the profile's [zeiss] "
        "mtb_runtime_config %s takes effect only in a new process",
        in_use if in_use is not None else "the default .NET runtime",
        path if path is not None else "(the default .NET runtime)",
    )


def _default_factory() -> MTBApi:
    """``dotnet.connect()`` on the DLL and the .NET runtime set, imported here so that nothing else imports pythonnet.

    Called by :func:`shared` under ``_lock`` (not re-entrant), so it reads
    and writes the module's state without taking it.
    """
    global _dll_loaded
    from smc.hardware.backends.zeiss_mtb import dotnet

    dll = _api_dll
    api = dotnet.connect(
        dll if dll is not None else dotnet.DEFAULT_MTB_API,
        runtime_config=_runtime_config,
    )
    _dll_loaded = True
    return api


class MTBSession:
    """The logged-in MTB connection, its components cached by id, and the darkeners.

    Built only by :func:`shared`. The components it hands out refuse every
    call with an ``MTBSessionError`` once the session has logged out.
    """

    def __init__(self, api: MTBApi, factory: Callable[[], MTBApi]) -> None:
        self._api = api
        self._factory = factory
        self._lock = threading.Lock()
        self._axes: dict[str, MTBAxis] = {}
        self._changers: dict[str, MTBChanger] = {}
        self._controllers: dict[str, MTBLEDController] = {}
        #: The raw controllers, which the exit handler darkens after the logout flag.
        self._raw_controllers: dict[str, MTBLEDController] = {}
        self._stabilizers: dict[str, MTBFocusStabilizer] = {}
        self._darkeners: dict[str, Callable[[], None]] = {}
        self._closed = False
        self._closing = False
        #: ``True`` from just before the logout is started until it returns:
        #: still ``True`` at the end of the exit handler means MTB is stuck in it.
        self._logout_hung = False
        #: ``False`` once a darkener or an LED-off failed at exit (LIGHT MAY
        #: STILL BE ON was logged): the stuck-logout ERROR must not say otherwise.
        self._light_cut = True

    def _check(self) -> None:
        if self._closed:
            raise MTBSessionError(_LOGGED_OUT)

    def axis(self, mtb_id: str) -> MTBAxis:
        """The axis ``mtb_id``, looked up once; an ``MTBError`` naming it when absent."""
        with self._lock:
            self._check()
            if mtb_id not in self._axes:
                self._axes[mtb_id] = _GuardedAxis(
                    self, _wrapped(self._api.axis, mtb_id)
                )
            return self._axes[mtb_id]

    def changer(self, mtb_id: str) -> MTBChanger:
        """The changer ``mtb_id``, looked up once; an ``MTBError`` naming it when absent."""
        with self._lock:
            self._check()
            if mtb_id not in self._changers:
                raw = _wrapped(self._api.changer, mtb_id)
                self._changers[mtb_id] = _GuardedChanger(self, raw)
            return self._changers[mtb_id]

    def led_controller(self, mtb_id: str) -> MTBLEDController:
        """The LED controller ``mtb_id``, looked up once; darkened at exit."""
        with self._lock:
            self._check()
            if mtb_id not in self._controllers:
                raw = _wrapped(self._api.led_controller, mtb_id)
                self._raw_controllers[mtb_id] = raw
                self._controllers[mtb_id] = _GuardedController(self, raw)
            return self._controllers[mtb_id]

    def focus_stabilizer(self, mtb_id: str) -> MTBFocusStabilizer:
        """The focus stabilizer ``mtb_id``, looked up once; an ``MTBError`` naming it when absent."""
        with self._lock:
            self._check()
            if mtb_id not in self._stabilizers:
                raw = _wrapped(self._api.focus_stabilizer, mtb_id)
                self._stabilizers[mtb_id] = _GuardedStabilizer(self, raw)
            return self._stabilizers[mtb_id]

    def register_darkener(self, label: str, darken: Callable[[], None]) -> None:
        """Run ``darken`` at process exit, before the logout; one per label."""
        with self._lock:
            self._darkeners[label] = darken

    def unregister_darkener(self, label: str) -> None:
        """Forget ``label``'s darkener; a label without one is ignored."""
        with self._lock:
            self._darkeners.pop(label, None)

    def _run_darkeners(self) -> BaseException | None:
        """Run every registered darkener, each tried; a failure is an ERROR.

        Returns a ``KeyboardInterrupt`` (or other ``BaseException``) met on the
        way, after every darkener has been tried, so that the caller still cuts
        the light and then lets the operator's stop through (FM-49, FM-71).
        """
        with self._lock:
            darkeners = list(self._darkeners.items())
        interrupted: BaseException | None = None
        for label, darken in darkeners:
            try:
                darken()
            except Exception as exc:
                self._light_cut = False
                log.error("%s: %s: %s", LIGHT_MAY_STILL_BE_ON, label, exc)
            except BaseException as exc:
                self._light_cut = False
                log.error("%s: %s: interrupted (%r)", LIGHT_MAY_STILL_BE_ON, label, exc)
                interrupted = interrupted or exc
        return interrupted

    def _darken_now(self) -> None:
        """Darken every lit device now, before an unload waits for a move (m4 §8).

        An unload goes in load order, and an axis or a changer waits there for
        a move MTB cannot stop, up to its timeout: the light must not wait with
        it. Never raises a failure; an interrupt goes on once all were tried.
        """
        interrupted = self._run_darkeners()
        if interrupted is not None:
            raise interrupted

    def _close_at_exit(self) -> None:
        """Darken, switch every LED off, then log out, for no longer than ``LOGOUT_TIMEOUT_S``; each step tried, no failure raised.

        The darkeners run while the session still serves: they go through the
        components it handed out, which refuse every call once it is closed.
        Only then is it closed and logged out, and the logout is bounded
        (:meth:`_logout_bounded`): MTB's did not return once, and an exit that
        waits for it has no end (#967, F8). A ``KeyboardInterrupt`` met on the
        way, the wait for the logout included, is raised after the logout, so
        the light is still cut and the operator's stop is not lost (FM-49,
        FM-71).

        Idempotent: ``use_api_factory`` runs it and unregisters it from
        ``atexit``, and a second run finds it already run.
        """
        global _logged_out
        with self._lock:
            if self._closing:
                return
            self._closing = True
            controllers = list(self._raw_controllers.items())
        self._light_cut = True
        interrupted = self._run_darkeners()
        for mtb_id, controller in controllers:
            try:
                if not _all_off(controller, mtb_id):
                    self._light_cut = False
            except BaseException as exc:
                self._light_cut = False
                interrupted = interrupted or exc
        with self._lock:
            self._closed = True
            self._darkeners.clear()
        _logged_out = True
        try:
            self._logout_bounded()
        except BaseException as exc:
            interrupted = interrupted or exc
        if interrupted is not None:
            raise interrupted

    def _logout_bounded(self) -> bool:
        """Log out on a thread of its own and wait for it no longer than ``LOGOUT_TIMEOUT_S``; whether it returned in time.

        A logout that returned, or raised, is reported as the exit always did
        (INFO, or the ERROR ``MTB logout failed at exit``). One that has not
        returned is one ERROR: what happened, that MTB accepts no client until
        it is restarted, whether the light was cut, and the recovery
        (``MTB_RECOVERY``). The thread is a daemon: it may stay in .NET for good
        and must not keep the interpreter alive. The wait only ends on time if
        pythonnet releases the GIL while the .NET call blocks, which it does
        across a call, and which only a stand can show (#967, not verified).

        An interpreter that refuses a new thread (some do at shutdown) logs a
        WARNING and logs out on the calling thread, without a bound.

        Raises:
            BaseException: What interrupted the wait (a ``KeyboardInterrupt``),
                after the ERROR above was logged.
        """
        done = threading.Event()
        failures: list[BaseException] = []

        def run() -> None:
            # Kept for the caller: a failure raised in the thread would be lost there.
            try:
                self._api.logout()
            except BaseException as exc:
                failures.append(exc)
            finally:
                self._logout_hung = False
                done.set()

        started = time.monotonic()
        self._logout_hung = True
        thread = threading.Thread(target=run, name="mtb-logout", daemon=True)
        try:
            thread.start()
        except RuntimeError as exc:
            log.warning(
                "could not start a thread for MTB's logout (%s); it runs without a bound",
                exc,
            )
            run()
        interrupt: BaseException | None = None
        try:
            returned = _wait_for_logout(done, LOGOUT_TIMEOUT_S)
        except BaseException as exc:
            # A Ctrl-C: reported below, raised once the ERROR is logged.
            interrupt = exc
            returned = done.is_set()
        if returned:
            failure = failures[0] if failures else None
            if failure is None:
                log.info("MTB logged out")
            elif isinstance(failure, Exception):
                log.error("MTB logout failed at exit: %s", failure)
            else:
                # Only the inline logout can raise this (no other thread gets a Ctrl-C).
                interrupt = interrupt or failure
        else:
            waited_s = time.monotonic() - started
            noted = ""
            if interrupt is None:
                what = (
                    f"{MTB_STUCK}: MTB's logout did not return within "
                    f"{LOGOUT_TIMEOUT_S:g} s (a normal one takes about 2 s): MTB is "
                    "stuck in it (#967) and accepts no client until it is restarted."
                )
                # Only the real connection: a fake stand never writes the note, so
                # that a demo stand run on the stand's own PC cannot leave one.
                if self._factory is _default_factory:
                    try:
                        written = stuck_note.leave("logout") is not None
                    except BaseException as exc:
                        # A Ctrl-C in the write (slow under an antivirus): the
                        # ERROR below is still logged, then the stop is raised.
                        written = False
                        interrupt = exc
                    if written:
                        noted = " The next smc command on this PC will say so."
            else:
                # Ctrl-C into a logout that may only be slow: not asserted as a
                # fault, and no note is left for it.
                what = (
                    f"{_NOT_CONFIRMED}: MTB's logout was interrupted after "
                    f"{waited_s:.1f} s without returning (a normal one takes about "
                    "2 s): MTB may be stuck in it (#967), and a stuck one accepts no "
                    "client until it is restarted."
                )
            light = (
                "The light was switched off before the logout."
                if self._light_cut
                else f"The light may NOT be off: see the {LIGHT_MAY_STILL_BE_ON} lines above."
            )
            log.error("%s %s%s\n%s", what, light, noted, MTB_RECOVERY)
        if interrupt is not None:
            raise interrupt
        return returned

    def _at_interpreter_exit(self) -> None:
        """What ``atexit`` runs: :meth:`_close_at_exit`, then the process ends if MTB's logout is stuck.

        A process whose logout never returned would otherwise hang in the
        interpreter's finalisation, behind the .NET thread that is still in it
        (F8: Ctrl-C did nothing, for four minutes). Only this wrapper ends the
        process: ``use_api_factory`` closes a fake stand through
        :meth:`_close_at_exit`, which never does.
        """
        try:
            self._close_at_exit()
        finally:
            if self._logout_hung:
                _end_process()


def _end_process_after_stuck_login() -> None:
    """What ``atexit`` runs once MTB's login did not return: the process ends without it (#1039).

    A daemon thread stuck in .NET is what hung a stuck logout's finalisation for
    4 min (#966, F8), and the same is assumed of a stuck login (not measurable
    offline). The process is failing anyway, and nothing was lit: no device
    initialised, so there is no darkener and no LED to cut. Registered by
    :func:`shared` at the first stuck login and unregistered by
    ``use_api_factory``'s exit, so that a fake stand never ends pytest (FM-46).
    """
    _end_process("login")


def _end_process(what: str = "logout") -> None:
    """End the process now, without MTB's ``what`` (``"logout"`` or ``"login"``), after the ERROR that says so (exit code 1).

    ``os._exit`` skips the ``atexit`` handlers registered before the login
    (the core's detach, pythonnet's unload, ``logging.shutdown``), so the log and
    the standard streams are flushed first. The command's own exit code is lost:
    the stand needs the recovery whatever the command had to say.
    """
    # Each step is tried whatever the one before raises (a handler whose flush
    # fails, a second Ctrl-C), and the exit comes last in every case: an error
    # that got out before it would leave the process in the finalisation that
    # hangs behind the stuck .NET thread.
    try:
        try:
            log.error(
                "ending the process without MTB's %s (exit code %d)",
                what,
                _LOGOUT_HUNG_EXIT_CODE,
            )
        finally:
            try:
                logging.shutdown()
            finally:
                _flush_standard_streams()
    finally:
        _hard_exit(_LOGOUT_HUNG_EXIT_CODE)


def _flush_standard_streams() -> None:
    """Flush ``sys.stdout`` and ``sys.stderr``, each tried; a closed or broken one is skipped."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None and not stream.closed:
                stream.flush()
        except Exception:  # a closed or broken pipe: nothing more can be said
            pass


def _all_off(controller: MTBLEDController, mtb_id: str) -> bool:
    """Every LED of ``controller`` off, each tried; a failure is an ERROR (FM-49). Whether all went off."""
    try:
        leds = controller.leds()
    except Exception as exc:
        log.error(
            "%s: %s: could not list the LEDs: %s", LIGHT_MAY_STILL_BE_ON, mtb_id, exc
        )
        return False
    all_off = True
    for led in leds:
        try:
            led.set_on(False, LED_TIMEOUT_MS)
        except Exception as exc:
            all_off = False
            log.error(
                "%s: %s LED %s nm: %s",
                LIGHT_MAY_STILL_BE_ON,
                mtb_id,
                getattr(led, "wavelength_nm", "?"),
                exc,
            )
    return all_off


def _wrapped(lookup: Callable[[str], T], mtb_id: str) -> T:
    """``lookup(mtb_id)``, with any failure that is no ``MTBError`` wrapped in one (FM-113)."""
    try:
        return lookup(mtb_id)
    except MTBError:
        raise
    except Exception as exc:
        raise MTBError(f"MTB component {mtb_id!r}: lookup failed: {exc}") from exc


class _GuardedAxis:
    """An axis that refuses every call once the session has logged out."""

    def __init__(self, session: MTBSession, raw: MTBAxis) -> None:
        self._session = session
        self._raw = raw
        self.mtb_id = raw.mtb_id

    def info(self) -> AxisInfo:
        self._session._check()
        return self._raw.info()

    def position_um(self) -> float:
        self._session._check()
        return self._raw.position_um()

    def move_um(self, target_um: float, timeout_ms: int) -> bool:
        self._session._check()
        return self._raw.move_um(target_um, timeout_ms)

    def measurement_origin_um(self) -> float:
        self._session._check()
        return self._raw.measurement_origin_um()


class _GuardedChanger:
    """A changer that refuses every call once the session has logged out."""

    def __init__(self, session: MTBSession, raw: MTBChanger) -> None:
        self._session = session
        self._raw = raw
        self.mtb_id = raw.mtb_id

    def elements(self) -> tuple[ChangerElement, ...]:
        self._session._check()
        return self._raw.elements()

    def position(self) -> int:
        self._session._check()
        return self._raw.position()

    def move(self, position: int, timeout_ms: int) -> bool:
        self._session._check()
        return self._raw.move(position, timeout_ms)


class _GuardedLED:
    """An LED that refuses every call once the session has logged out."""

    def __init__(self, session: MTBSession, raw: MTBLED) -> None:
        self._session = session
        self._raw = raw
        self.wavelength_nm = raw.wavelength_nm

    def is_on(self) -> bool:
        self._session._check()
        return self._raw.is_on()

    def set_on(self, on: bool, timeout_ms: int) -> None:
        self._session._check()
        self._raw.set_on(on, timeout_ms)

    def intensity_pct(self) -> float:
        self._session._check()
        return self._raw.intensity_pct()

    def set_intensity_pct(self, pct: float, timeout_ms: int) -> None:
        self._session._check()
        self._raw.set_intensity_pct(pct, timeout_ms)


class _GuardedController:
    """An LED controller that refuses every call once the session has logged out."""

    def __init__(self, session: MTBSession, raw: MTBLEDController) -> None:
        self._session = session
        self._raw = raw
        self.mtb_id = raw.mtb_id
        self._leds: tuple[MTBLED, ...] | None = None

    def leds(self) -> tuple[MTBLED, ...]:
        self._session._check()
        if self._leds is None:
            self._leds = tuple(
                _GuardedLED(self._session, led) for led in self._raw.leds()
            )
        return self._leds

    def set_manual_mode(self, timeout_ms: int) -> None:
        self._session._check()
        self._raw.set_manual_mode(timeout_ms)


class _GuardedStabilizer:
    """A focus stabilizer that refuses every call once the session has logged out."""

    def __init__(self, session: MTBSession, raw: MTBFocusStabilizer) -> None:
        self._session = session
        self._raw = raw
        self.mtb_id = raw.mtb_id

    def learn(self, timeout_ms: int) -> bytes:
        self._session._check()
        return self._raw.learn(timeout_ms)

    def restore(self, reference: bytes, timeout_ms: int) -> bool:
        self._session._check()
        return self._raw.restore(reference, timeout_ms)

    def stabilize_now(self, timeout_ms: int) -> bool:
        self._session._check()
        return self._raw.stabilize_now(timeout_ms)

    def stop(self, timeout_ms: int) -> None:
        self._session._check()
        self._raw.stop(timeout_ms)

    def operation_mode(self) -> str:
        self._session._check()
        return self._raw.operation_mode()

    def set_operation_mode(self, mode: str) -> None:
        self._session._check()
        self._raw.set_operation_mode(mode)

    def piezo_focus_usage(self) -> bool:
        self._session._check()
        return self._raw.piezo_focus_usage()

    def periodic(self) -> bool:
        self._session._check()
        return self._raw.periodic()

    def stop_periodic(self, timeout_ms: int) -> None:
        self._session._check()
        self._raw.stop_periodic(timeout_ms)


def _darken_if_logged_in() -> None:
    """Run the darkeners of the process's session, if it has one; never logs in.

    For a device's unload, which must neither log in nor wait for a move
    with the light on (m4 §8).
    """
    with _lock:
        session = _session
    if session is not None and not session._closing:
        session._darken_now()


def _say_the_stuck_note() -> None:
    """Say what an earlier process's note of a stuck MTB says, once per process, before the login connects (#1039).

    The next command is not refused: its login is bounded, and the operator may
    have done the recovery already. It is told, then it tries. A note that
    cannot be read is said as that. Called under ``_lock``, for the real
    connection only.
    """
    global _stuck_note_said
    if _stuck_note_said:
        return
    _stuck_note_said = True
    what = stuck_note.describe()
    if what is None:
        return
    log.warning(
        "%s: %s. This login gives up after %g s; if the recovery below was done "
        "since, it clears this note.\n%s",
        MTB_STUCK,
        what,
        LOGIN_TIMEOUT_S,
        MTB_RECOVERY,
    )


def _undo_a_late_login(api: MTBApi, failures: list[BaseException]) -> None:
    """A login that returned after its caller gave up: log it out again, best effort (D4 of #1039).

    Nothing adopts it: the caller raised the stuck error, and every later
    ``shared`` of the process fails at once. The process ends through
    ``os._exit`` at its exit whatever this call does, so a logout that hangs
    here costs nothing but its own daemon thread.
    """
    if failures:
        log.debug("MTB's login failed after the bound: %s", failures[0])
        return
    log.warning(
        "MTB's login returned after the bound, too late to be used: logging it out again"
    )
    try:
        api.logout()
    except BaseException as exc:
        log.debug("the logout of the late login failed: %s", exc)


def _login_bounded(api: MTBApi, *, leave_note: bool) -> BaseException | None:
    """``api.login()`` on a daemon thread, waited for no longer than ``LOGIN_TIMEOUT_S``; what was met after it returned, if anything (#1039).

    A login that returned is raised, or returned, as ``api.login()`` would have
    (``shared`` classifies what it raised, unchanged). One that has not
    returned is **final for the process**: ``_login_stuck`` is set, a note is
    left (``leave_note``, the real connection only), the exit handler that ends
    the process is registered, and an ``MTBSessionError`` carrying the one line
    is raised. The thread is a daemon: it may stay in .NET for good and must
    not keep the interpreter alive. The wait only ends on time if pythonnet
    releases the GIL while the .NET call blocks, which only a stand can show
    (the logout's did, #980).

    The hand-over between the thread and this function is decided under one
    small lock, so that a login that returns at the instant of the bound is
    adopted (it counts as returned) or logged out again by its own thread, and
    never lost.

    A ``KeyboardInterrupt`` met in the wait gets the stuck state too, with
    "not confirmed" (a healthy login can be interrupted), and no note; it is
    raised once the state is set. Met after the login had returned, it is
    returned for ``shared`` to raise once the session exists (FM-71).

    An interpreter that refuses a new thread gets a WARNING and the login on the
    calling thread, without a bound.
    """
    global _login_stuck
    done = threading.Event()
    abandoned = threading.Event()
    handover = threading.Lock()
    failures: list[BaseException] = []

    def run() -> None:
        # Kept for the caller: a failure raised in the thread would be lost there.
        try:
            api.login()
        except BaseException as exc:
            failures.append(exc)
        finally:
            with handover:
                done.set()
                late = abandoned.is_set()
            if late:
                _undo_a_late_login(api, failures)

    started = time.monotonic()
    thread = threading.Thread(target=run, name="mtb-login", daemon=True)
    try:
        thread.start()
    except RuntimeError as exc:
        log.warning(
            "could not start a thread for MTB's login (%s); it runs without a bound",
            exc,
        )
        run()
    interrupt: BaseException | None = None
    try:
        _wait_for_login(done, LOGIN_TIMEOUT_S)
    except BaseException as exc:
        # A Ctrl-C: raised below, once the state is set.
        interrupt = exc
    with handover:
        returned = done.is_set()
        if not returned:
            abandoned.set()
    if returned:
        if failures:
            if interrupt is None:
                raise failures[0]
            # The operator's stop wins (FM-71); the failure is not lost to the log.
            log.debug("MTB's login failed as the wait was interrupted: %s", failures[0])
            raise interrupt
        return interrupt
    waited_s = time.monotonic() - started
    if interrupt is None:
        line = (
            f"{MTB_STUCK}: MTB's login did not return within {LOGIN_TIMEOUT_S:g} s "
            "(a normal one takes about 12 s): its server is probably stuck in an "
            "earlier client's logout (#967, #1039), or the stand was still starting."
        )
    else:
        # Ctrl-C into a login that may only be slow: not asserted as a fault.
        line = (
            f"{_NOT_CONFIRMED}: MTB's login was interrupted after "
            f"{waited_s:.1f} s without returning (a normal one takes about 12 s): "
            "MTB may be stuck in it (#967, #1039)."
        )
    _login_stuck = line
    # The handler before the note: the note's write can be slow (an antivirus on
    # Windows), and a Ctrl-C in it must not leave a stuck flag and no exit that
    # ends the process.
    atexit.register(_end_process_after_stuck_login)
    if leave_note and interrupt is None:
        stuck_note.leave("login")
    if interrupt is not None:
        log.error("%s", _stuck_login_diagnosis(line))
        raise interrupt
    raise MTBSessionError(line)


def shared() -> MTBSession:
    """The process's session, logging in on the first call.

    A login that fails leaves no session, so the next call tries again (the
    stand was off; it is now on). A logout is final, and so is a login that did
    not return (below).

    A login that MTB refuses with ``Not possible to connect to MTB server`` (its
    service is down, or an earlier client is stuck in its logout, #967) is
    raised as one line: .NET's text is about 100 lines per attempt, once per
    device, and goes to DEBUG. The error is not chained for the same reason:
    unicore logs a device's failure with its traceback.
    :func:`take_unreachable_diagnosis` then hands the diagnosis to whoever
    reports the failed load.

    The login is bounded (``LOGIN_TIMEOUT_S``, #1039): one that has not
    returned is one error starting with ``MTB_STUCK``, and every later call of
    the process raises it again at once, with no wait and no new login, so that
    the ten devices of a load wait out one bound and not ten. The process then
    ends through ``os._exit(1)`` at its exit. Before the first login of a
    process connects to the real MTB, the note an earlier process left of a
    stuck MTB is said, once (``MTB_STUCK`` WARNING), and a login that returns
    clears it.

    Raises:
        MTBSessionError: MTB was logged out in this process, the login did not
            return, or the connection could not be made (pythonnet or the DLL
            missing).
        MTBError: MTB refused the login.
    """
    global _session, _last_login_unreachable
    with _lock:
        if _logged_out:
            raise MTBSessionError(_LOGGED_OUT)
        if _session is not None:
            return _session
        if _login_stuck is not None:
            raise MTBSessionError(_login_stuck)
        _last_login_unreachable = False
        factory = _factory if _factory is not None else _default_factory
        # A fake stand reads, writes and clears no note: a demo stand run on the
        # stand's own PC must not clear what a real hang left.
        real = factory is _default_factory
        if real:
            _say_the_stuck_note()
        try:
            api = factory()
        except MTBError:
            raise
        except Exception as exc:
            raise MTBSessionError(f"MTB login failed: {exc}") from exc
        try:
            interrupt = _login_bounded(api, leave_note=real)
        except MTBSessionError:
            raise
        except MTBError as exc:
            text = str(exc)
            if _SERVER_UNREACHABLE not in text:
                raise
            _last_login_unreachable = True
            log.debug("MTB's login was refused: %s", text)
            raise MTBError(_first_line(text)) from None
        except Exception as exc:
            raise MTBSessionError(f"MTB login failed: {exc}") from exc
        session = MTBSession(api, factory)
        atexit.register(session._at_interpreter_exit)
        _session = session
        if real and stuck_note.clear():
            log.info(
                "MTB's login returned: the note of an earlier stuck MTB was cleared"
            )
        log.info("MTB logged in")
        if interrupt is not None:
            raise interrupt
        return session


def use_api_factory(factory: Callable[[], MTBApi]) -> AbstractContextManager[None]:
    """For tests, and smc.testing's ``[fake_mtb]`` stand (m1 §8): :func:`shared` builds its session from ``factory`` inside the block.

    On exit it runs the session's exit handler (darken, logout), unregisters it
    from ``atexit`` and forgets the session, so the next block starts clean
    (FM-46). The DLL and the .NET runtime the process was set to (``set_api_dll``,
    ``set_runtime_config``, and the ``_dll_loaded`` that a login which failed
    after the load leaves) go back to what they were when the block was
    entered: what a profile set inside it does not reach the next test, and a
    block of a ``[fake_mtb]`` stand, which loads and sets none, does not erase a
    failed real login's (FM-315, #902). The one caller outside tests is
    ``Microscope.open``, for a profile with a ``[fake_mtb]`` table, which is
    refused beside a profile that names an MTB: a real stand never reaches a
    fake.

    Raises:
        MTBSessionError: On entry, while a session made by another factory
            exists, or another block is open.
    """
    return _using(factory)


@contextmanager
def _using(factory: Callable[[], MTBApi]) -> Iterator[None]:
    global _factory, _session, _logged_out, _api_dll, _runtime_config, _dll_loaded
    global _last_login_unreachable, _login_stuck, _stuck_note_said
    with _lock:
        if _factory is not None or (
            _session is not None and _session._factory is not factory
        ):
            raise MTBSessionError(
                "an MTB session made by another factory exists; a test can only "
                "swap the API before the process has logged in"
            )
        _factory = factory
        found = (_api_dll, _runtime_config, _dll_loaded)
        # A real login that did not return is the process's, not the block's: the
        # fake stand inside it logs in as if none had hung, and the real state,
        # with the exit handler that ends the process, is given back at the end.
        stuck_before, note_said_before = _login_stuck, _stuck_note_said
        _login_stuck = None
    try:
        yield
    finally:
        with _lock:
            session = _session
        try:
            if session is not None:
                atexit.unregister(session._at_interpreter_exit)
                session._close_at_exit()
        finally:
            with _lock:
                if _login_stuck_now() is not None and stuck_before is None:
                    # A fake stand never ends the process (FM-46): the handler a
                    # login that hung in the block registered goes with the block.
                    # Not when a real login had hung before it: that handler is
                    # the process's own, and an unregister removes every
                    # registration of the function.
                    atexit.unregister(_end_process_after_stuck_login)
                _session = None
                _logged_out = False
                _factory = None
                _last_login_unreachable = False
                _login_stuck = stuck_before
                _stuck_note_said = note_said_before
                # Given back as found, not reset: a profile's DLL and runtime set
                # in the block must not reach the next test, but a failed real
                # login's `_dll_loaded` is not the block's to erase.
                _api_dll, _runtime_config, _dll_loaded = found
