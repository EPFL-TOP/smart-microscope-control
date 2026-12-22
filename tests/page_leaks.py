"""A Panel server and a page session never outlive the test that started them (#1083, FM-359).

On the Windows py3.11 job of #1081, a page session's periodic callback (``frame_tick``, 175
runs in 17.5 s) was still running in a worker while ``test_refused_stop`` ran: its INFO
lines fell in front of the line that test asserted on. The test was made to read its own
logger (``tests/log_lines.py``); this plugin is what finds the *cause* the next time, and
names the test that left the session running. Silencing Panel's logger would hide it.

Two checks run after every test (the autouse fixture below, loaded by ``conftest.py``):

* **No ``StoppableThread`` is alive.** Panel's ``pn.serve(..., threaded=True)`` returns one,
  and it is not a daemon: a server a test did not stop holds its port, its sessions and the
  process at exit. A live one is joined for ``JOIN_S`` (a stop that is finishing), then
  stopped, so that the next test does not inherit it, and is an error of the test that left it.
* **No page callback runs in a test it did not start in.** ``PageCallbackWatch`` is a handler on
  Panel's ``PeriodicCallback`` logger. It records, for each ``(session, function)``, the test in
  which its first run was logged; a later run, in another test, is an error of the test it ran
  in, naming the first. It covers what the thread check cannot see: a session that goes on after
  its server thread ended.

Measured (2026-12-22, Panel 1.12.0 with Bokeh 3.10.2 and Panel 1.9.6 with Bokeh 3.9.2): after
``stop()`` and ``join()`` no thread is alive and no callback ticks, so a clean test is never
reported; ``pn.state._servers`` keeps the stopped server's entry on both and ``pn.state._periodic``
keeps the stopped sessions on 1.9.6, so neither is a check. The watch relies on Panel's line
(``Session <id> [finished ]executing periodic callback '<name>' (<n>)``), and on **where Panel
counts**: 1.12 logs the run's number on both lines (``executing (1)``, ``finished (1)``), but 1.9.x
logs the counter before it is incremented on the first (``executing (0)``, ``finished (1)``).
The watch learns the difference from the first pair of lines it sees (``offset``), so a session
begins at its first run on both (a first version that waited for ``(1)`` reported every real
session of Panel 1.9.6, the floor, as a leak: the adversarial review of #1083 found it).
``test_page_leaks.py::test_the_watch_reads_the_line_the_installed_panel_writes`` fails on a Panel
that words the line differently, rather than the guard going blind.
"""

from __future__ import annotations

import contextlib
import logging
import re
import sys
import threading
import time
from collections.abc import Iterator

import pytest

#: Panel's logger of a periodic callback's runs: ``f"{__name__}.PeriodicCallback"`` of
#: ``panel.io.callbacks``. Its parent ``panel`` is at DEBUG and does not propagate, so the
#: line is made whatever the root's level, and a handler on this logger sees it.
PERIODIC_LOGGER = "panel.io.callbacks.PeriodicCallback"

#: ``LOG_PERIODIC_START`` and ``LOG_PERIODIC_END`` of ``panel.io.logging``.
_LINE = re.compile(
    r"Session (?P<session>\d+) (?P<finished>finished )?executing periodic callback "
    r"(?P<function>.+) \((?P<run>\d+)\)$"
)

#: How long a ``StoppableThread`` still alive after its test is waited for, as a stop that
#: is finishing; a thread alive after it is the finding. A module value: a test of this
#: plugin shortens it.
JOIN_S = 5.0

#: How long the cleanup of a leaked server may take before the finding is reported anyway.
CLEANUP_S = 10.0

#: Where a line that no test was running for (a fixture of a wider scope) is put.
BETWEEN_TESTS = "(between tests)"


class PageCallbackWatch(logging.Handler):
    """Who first saw each page session's callback run, and the runs that fall in another test."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.running: str | None = None
        #: ``(session, function)`` to the test in which its first run was logged.
        self.owners: dict[tuple[int, str], str] = {}
        #: What the ``executing`` line's number lacks of the ``finished`` line's for the same
        #: run: 1 on Panel 1.9.x, 0 on 1.12. ``None`` until a pair has been seen.
        self.offset: int | None = None
        self._started: dict[tuple[int, str], int] = {}
        self._findings: dict[tuple[int, str, str, str], list[int]] = {}
        self._guard = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        match = _LINE.search(record.getMessage())
        if match is None:
            return
        session, function = int(match["session"]), match["function"]
        logged = int(match["run"])
        finished = match["finished"] is not None
        key = (session, function)
        with self._guard:
            if finished:
                run = logged
                if self.offset is None and key in self._started:
                    self.offset = logged - self._started[key]
            else:
                self._started[key] = logged
                run = logged + (self.offset or 0)
            now = self.running or BETWEEN_TESTS
            owner = self.owners.get(key)
            if not finished and run <= 1:
                # A callback's first run is where a session begins; a session's id can be
                # reused by a later one once it is freed, and that one begins again.
                self.owners[key] = now
            elif owner != now:
                self._findings.setdefault(
                    (session, function, owner or "an unknown test", now), []
                ).append(run)

    def drain(self) -> list[str]:
        """The runs found in another test since the last call, one line each; and forget them."""
        with self._guard:
            found, self._findings = self._findings, {}
        return [
            f"page session {session} of {owner} ran {function} during {now}: "
            f"run {runs[0]}" + (f" and {len(runs) - 1} more" if len(runs) > 1 else "")
            for (session, function, owner, now), runs in found.items()
        ]


def _server_threads() -> list[threading.Thread]:
    """Panel's server threads (``pn.serve(threaded=True)``'s ``StoppableThread``) that are alive."""
    return [
        thread
        for thread in threading.enumerate()
        if type(thread).__name__ == "StoppableThread" and thread.is_alive()
    ]


def _stop(threads: list[threading.Thread]) -> list[threading.Thread]:
    """Stop what a test left running so the next test does not inherit it; bounded, never raises.

    Returns the threads that are still alive when the budget (``CLEANUP_S``) is spent.
    ``StoppableThread.stop`` ends with a join that has no limit on Panel 1.12, and only
    schedules the end on 1.9.x (measured: the thread was alive for about a millisecond after
    ``stop()`` returned there): the cleanup runs on a thread of its own, so that a server
    that will not stop costs ``CLEANUP_S`` and a finding, not the suite, and each thread is
    then waited for, so that "stopped" is what the caller read and not what it hoped.
    """

    def stop() -> None:
        panel = sys.modules.get("panel")
        if panel is not None:
            with contextlib.suppress(Exception):
                panel.state.kill_all_servers()
        for thread in threads:
            stopper = getattr(thread, "stop", None)
            if callable(stopper):
                with contextlib.suppress(Exception):
                    stopper()

    deadline = time.monotonic() + CLEANUP_S
    cleaner = threading.Thread(target=stop, name="smc-leak-cleanup", daemon=True)
    cleaner.start()
    cleaner.join(CLEANUP_S)
    for thread in threads:
        thread.join(max(0.0, deadline - time.monotonic()))
    return [thread for thread in threads if thread.is_alive()]


_WATCH = pytest.StashKey[PageCallbackWatch]()


def pytest_configure(config: pytest.Config) -> None:
    watch = PageCallbackWatch()
    config.stash[_WATCH] = watch
    logging.getLogger(PERIODIC_LOGGER).addHandler(watch)


def pytest_unconfigure(config: pytest.Config) -> None:
    watch = config.stash.get(_WATCH, None)
    if watch is not None:
        logging.getLogger(PERIODIC_LOGGER).removeHandler(watch)


@pytest.fixture
def page_callback_watch(request: pytest.FixtureRequest) -> PageCallbackWatch:
    """This session's watch, for a test of the watch itself."""
    return request.config.stash[_WATCH]


@pytest.fixture(autouse=True)
def no_page_session_outlives_its_test(request: pytest.FixtureRequest) -> Iterator[None]:
    """No Panel server thread is alive after the test, and no page callback ran that another test started (#1083).

    Set up first, so that it is torn down last: a fixture that stops its server (the plate
    page's ``controller.close()``) has done it before this reads anything. The failure is an
    error of this test's teardown that names the test that left the session running.
    """
    watch = request.config.stash[_WATCH]
    watch.running = request.node.nodeid
    yield
    deadline = time.monotonic() + JOIN_S
    leaked = _server_threads()
    for thread in leaked:
        thread.join(max(0.0, deadline - time.monotonic()))
    leaked = [thread for thread in leaked if thread.is_alive()]
    problems = []
    if leaked:
        survivors = _stop(leaked)
        problems = [
            f"a Panel server thread ({thread.name}) was still running when "
            f"{request.node.nodeid} ended; "
            + ("it would not stop" if thread in survivors else "it was stopped")
            for thread in leaked
        ]
    problems += watch.drain()
    watch.running = None
    if problems:
        pytest.fail("\n".join(problems), pytrace=False)
