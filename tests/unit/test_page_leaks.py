"""The guard of ``tests/page_leaks.py``: a Panel server or a page session that outlives its test is found, and named (#1083, FM-359).

The guard is a fixture that every test of the suite runs under, so its failures are tested
in an inner ``pytest`` run, in a subprocess like ``test_testing_fixtures.py``'s: the inner
tests leave a server thread running, or log a session's periodic callback in a test that is
not the one that began it, and the outer tests read what the inner run said of each, from its
JUnit file. One inner run serves all of them (it takes a few seconds: it imports Panel), and it
is made twice: Panel 1.12 numbers a callback's run the same on its ``executing`` and its
``finished`` line, and Panel 1.9.x (the floor of the matrix, the Windows py3.10 and py3.11
jobs) logs the counter before it is incremented on the first, so its first line is ``(0)``.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parents[1]

#: Bounds the inner run: a server that will not stop must not hang the CI job.
INNER_TIMEOUT_S = 120.0

#: ``page_leaks`` is a module of ``tests/``; the inner run finds it through ``PYTHONPATH``.
INNER_CONFTEST = """
import page_leaks

pytest_plugins = ["page_leaks"]
# A thread that is still alive after its test is a finding after this long: shorter than the
# suite's own bound, so that the inner run is quick, and longer than the stop that a test of
# a server that is finishing its stop takes.
page_leaks.JOIN_S = 1.0
"""

#: The inner tests, in the order they run. Each one is a scenario the outer tests read.
#: ``__STYLE__`` is how the Panel that is imitated counts: ``new`` (1.12) logs the run's
#: number on both lines, ``old`` (1.9.x) logs the counter before the increment on the first.
INNER_TESTS = '''
import logging
import socket
import threading

import panel as pn
from panel.io.logging import LOG_PERIODIC_END, LOG_PERIODIC_START

from page_leaks import _server_threads

STYLE = "__STYLE__"
PERIODIC = logging.getLogger("panel.io.callbacks.PeriodicCallback")


def _run(session, n, *, finished=False):
    """What Panel writes when a session's periodic callback makes its n-th run, in Panel's words."""
    old_start = STYLE == "old" and not finished
    PERIODIC.info(
        LOG_PERIODIC_END if finished else LOG_PERIODIC_START,
        session,
        "frame_tick",
        n - 1 if old_start else n,
    )


def _serve():
    with socket.socket() as probe:
        probe.bind(("localhost", 0))
        port = probe.getsockname()[1]
    return pn.serve(
        {"": lambda: pn.pane.Markdown("a page")},
        address="localhost", port=port, show=False, threaded=True,
    )


def test_a_session_begins_and_runs_in_its_own_test():
    _run(111, 1)
    _run(111, 1, finished=True)
    _run(111, 2)
    _run(111, 2, finished=True)


def test_the_same_session_runs_again_in_another_test():
    _run(111, 3)
    _run(111, 3, finished=True)
    _run(111, 4)


def test_a_session_id_that_was_freed_begins_again_at_its_first_run():
    _run(111, 1)
    _run(111, 2)


def test_a_session_that_no_test_saw_begin_runs():
    _run(222, 40)


def test_a_session_begins_in_a_test_that_ends_before_the_run_finishes():
    _run(444, 1)


def test_the_run_of_that_session_finishes_in_the_next_test():
    _run(444, 1, finished=True)


def test_a_server_is_left_running():
    thread = _serve()
    assert thread.is_alive()


def test_the_next_test_inherits_no_server():
    assert _server_threads() == []


def test_a_server_stopped_by_its_test_is_not_reported():
    thread = _serve()
    thread.stop()
    thread.join(timeout=10)
    assert not thread.is_alive()


def test_a_server_that_is_finishing_its_stop_is_waited_for():
    thread = _serve()
    threading.Timer(0.1, thread.stop).start()
'''

INNER_COUNT = 10
FIRST = "test_inner.py::test_a_session_begins_and_runs_in_its_own_test"


class Inner:
    """What the inner run said of each of its tests: ``None`` for a clean one, else the error."""

    def __init__(self, errors: dict[str, str | None]) -> None:
        self.errors = errors

    def error_of(self, name: str) -> str:
        message = self.errors[name]
        assert message is not None, f"{name} has no error"
        return message


@pytest.fixture(
    scope="module", params=["panel 1.12 counts", "panel 1.9 counts"], ids=str
)
def inner(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Inner:
    style = "new" if "1.12" in request.param else "old"
    folder = tmp_path_factory.mktemp(f"page-leaks-inner-{style}")
    (folder / "conftest.py").write_text(INNER_CONFTEST, encoding="utf-8")
    (folder / "test_inner.py").write_text(
        INNER_TESTS.replace("__STYLE__", style), encoding="utf-8"
    )
    env = dict(os.environ)
    env.pop("PYTEST_ADDOPTS", None)
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(TESTS), env.get("PYTHONPATH", "")) if part
    )
    env["PYTHONUTF8"] = "1"
    # The output goes to a file, not to pipes: a launcher that is killed at the timeout (a
    # Windows venv's python.exe, FM-186) leaves its child holding a pipe, and reading it
    # would wait for the child. A file is read once the run is over.
    output = folder / "inner-output.txt"
    with output.open("wb") as sink:
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-p",
                "no:cacheprovider",
                "-q",
                "--junitxml=junit.xml",
                "test_inner.py",
            ],
            cwd=folder,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=sink,
            stderr=subprocess.STDOUT,
            timeout=INNER_TIMEOUT_S,
            check=False,
        )
    said = output.read_text(encoding="utf-8", errors="replace")
    junit = folder / "junit.xml"
    assert junit.is_file(), said
    errors: dict[str, str | None] = {}
    for case in ET.parse(junit).getroot().iter("testcase"):
        name = f"{case.get('classname', '').replace('.', '/')}.py::{case.get('name')}"
        problems = [
            (child.get("message") or "") + (child.text or "")
            for child in case
            if child.tag in ("error", "failure")
        ]
        errors[name] = "\n".join(problems) if problems else None
    assert len(errors) == INNER_COUNT, said
    return Inner(errors)


def test_a_page_session_of_an_earlier_test_that_ticks_again_fails_the_test_it_ticked_in_and_names_the_first(
    inner: Inner,
) -> None:
    second = "test_inner.py::test_the_same_session_runs_again_in_another_test"
    message = inner.error_of(second)
    assert (
        f"page session 111 of {FIRST} ran 'frame_tick' during {second}: "
        "run 3 and 2 more"
    ) in message
    # The test that began it is not the one that fails.
    assert inner.errors[FIRST] is None


def test_a_session_whose_runs_all_fall_in_its_own_test_is_not_reported(
    inner: Inner,
) -> None:
    assert inner.errors[FIRST] is None


def test_a_reused_session_id_that_starts_again_at_its_first_run_is_not_taken_for_the_old_one(
    inner: Inner,
) -> None:
    name = (
        "test_inner.py::test_a_session_id_that_was_freed_begins_again_at_its_first_run"
    )
    assert inner.errors[name] is None


def test_a_run_of_a_session_that_no_test_saw_begin_is_reported_as_unknown(
    inner: Inner,
) -> None:
    name = "test_inner.py::test_a_session_that_no_test_saw_begin_runs"
    assert (
        f"page session 222 of an unknown test ran 'frame_tick' during {name}: run 40"
    ) in inner.error_of(name)


def test_the_end_of_a_run_in_another_test_than_the_one_that_began_it_is_reported(
    inner: Inner,
) -> None:
    began = "test_inner.py::test_a_session_begins_in_a_test_that_ends_before_the_run_finishes"
    ended = "test_inner.py::test_the_run_of_that_session_finishes_in_the_next_test"
    assert inner.errors[began] is None
    assert (
        f"page session 444 of {began} ran 'frame_tick' during {ended}: run 1"
    ) in inner.error_of(ended)


def test_a_server_thread_left_running_fails_its_own_test_and_is_stopped(
    inner: Inner,
) -> None:
    name = "test_inner.py::test_a_server_is_left_running"
    message = inner.error_of(name)
    assert "a Panel server thread (" in message
    assert f"was still running when {name} ended; it was stopped" in message
    # Stopped: the next test finds no server, and does not inherit the port.
    assert inner.errors["test_inner.py::test_the_next_test_inherits_no_server"] is None


def test_a_server_stopped_by_its_test_is_not_reported(inner: Inner) -> None:
    assert (
        inner.errors["test_inner.py::test_a_server_stopped_by_its_test_is_not_reported"]
        is None
    )


def test_a_server_that_is_finishing_its_stop_is_waited_for_and_not_reported(
    inner: Inner,
) -> None:
    name = "test_inner.py::test_a_server_that_is_finishing_its_stop_is_waited_for"
    assert inner.errors[name] is None


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("localhost", 0))
        return int(probe.getsockname()[1])


def test_the_watch_reads_the_line_the_installed_panel_writes(
    page_callback_watch: object, request: pytest.FixtureRequest
) -> None:
    # The watch reads Panel's own line, which a Panel release may word or count differently:
    # this test fails then, instead of the guard going blind (or, on the floor's Panel, of every
    # real session being reported as a leak). A real server, a real session (a websocket, as
    # a browser's tab opens) and a real periodic callback.
    import panel as pn
    from bokeh.client import pull_session

    from page_leaks import PageCallbackWatch

    assert isinstance(page_callback_watch, PageCallbackWatch)
    watch = page_callback_watch

    def build() -> object:
        pn.state.add_periodic_callback(lambda: None, period=50)
        return pn.pane.Markdown("a page")

    port = _free_port()
    thread = pn.serve(
        {"": build}, address="localhost", port=port, show=False, threaded=True
    )
    session = None
    try:
        deadline = time.monotonic() + 30
        while session is None and time.monotonic() < deadline:
            try:
                session = pull_session(url=f"http://localhost:{port}/")
            except OSError:  # the server is not accepting connections yet
                time.sleep(0.2)
        assert session is not None, "no session could be opened"
        mine: list[tuple[int, str]] = []
        while (not mine or watch.offset is None) and time.monotonic() < deadline:
            mine = [
                key
                for key, owner in list(watch.owners.items())
                if owner == request.node.nodeid
            ]
            time.sleep(0.05)
    finally:
        if session is not None:
            session.close()
        thread.stop()
        thread.join(timeout=10)
    assert not thread.is_alive()
    assert mine, "the watch saw no run of the session's callback: Panel's line changed"
    # 0 where Panel numbers both lines alike (1.12), 1 where it logs the counter before the
    # increment on the first (1.9.x): another number is a Panel that counts in a new way.
    assert watch.offset in (0, 1), watch.offset
