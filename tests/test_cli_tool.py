"""``smc tool`` (m5 section 32, #949): the operator's tool started by a double-click, in the order of its decisions.

``smc.ui.plate_page`` is replaced by a stand-in module with a ``serve`` of the test's own
(the ``smc ui`` tests' way, ``test_cli_ui.py``), so none of this needs Panel and it runs on
every CI job; the real server answers its identity in ``tests/unit/test_plate_page_identity.py``
and ``tests/test_tool_launcher_demo.py``. The probe reads **real listeners** on a free port
(``launcher_listeners``): the command's whole job is telling them apart. The runner clears
``SMC_STAND_FILE`` as ``test_cli_ui.py``'s clears ``SMC_PROFILE``, so an operator's machine
variable never reaches ``pytest`` (FM-40), the browser is a recorder in every test (a test that
opens a real one is a bug), and the home is patched where a test reads the default place.
"""

from __future__ import annotations

import contextlib
import re
import socket
import sys
import threading
import time
import types
import webbrowser
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest
from pymmcore_plus import CMMCorePlus
from typer.testing import CliRunner, Result

import smc.cli as cli
from launcher_listeners import free_port, http_server, identity_body, raw_listener
from smc import launcher
from smc.cli import app
from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.launcher import (
    NOT_STARTED_LINES,
    STOPPED_LINE,
    stand_file_path,
)
from smc.testing import FakeCore
from smc.ui.controller import PageServerError, PlatePage

runner = CliRunner(
    env={
        "COLUMNS": "200",
        "SMC_PROFILE": None,
        "SMC_PROFILES": None,
        "SMC_STAND_FILE": None,
    }
)

PROFILES = Path(__file__).resolve().parents[1] / "profiles"
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _plain(result: Result) -> str:
    """The output without colour codes (FM-72)."""
    return _ANSI.sub("", result.output)


def _lines(result: Result) -> list[str]:
    return [line.rstrip() for line in _plain(result).splitlines() if line.strip()]


@dataclass
class World:
    """One PC: a stand file, the profile it names (a copy of the demo's with its own stand name), a runs folder and a port."""

    name: str
    profile: Path
    runs: Path
    port: int
    file: Path

    @property
    def url(self) -> str:
        return f"http://localhost:{self.port}/"

    def invoke(
        self, *args: str, file: bool = True, env: dict[str, str] | None = None
    ) -> Result:
        """``smc tool`` on this PC (``--file`` its stand file, unless ``file`` is False)."""
        command = ["tool", *(["--file", str(self.file)] if file else []), *args]
        return runner.invoke(app, command, env=env)


@pytest.fixture
def make_world(tmp_path: Path) -> Callable[..., World]:
    def make(
        *,
        name: str = "tool-test-stand",
        port: int | None = None,
        make_runs: bool = True,
        profile: str | None = None,
        folder: str = "pc",
    ) -> World:
        base = tmp_path / folder
        base.mkdir(parents=True, exist_ok=True)
        text = (PROFILES / "demo.toml").read_text(encoding="utf-8")
        profile_file = base / f"{name}.toml"
        profile_file.write_text(
            text.replace('name = "demo"', f'name = "{name}"', 1), encoding="utf-8"
        )
        runs = base / "runs"
        if make_runs:
            runs.mkdir(exist_ok=True)
        chosen = port if port is not None else free_port()
        file = base / "stand.toml"
        # Single quotes: a TOML literal string, so a Windows path's backslashes are read as written.
        file.write_text(
            f"profile = '{profile or profile_file}'\nruns = '{runs}'\nport = {chosen}\n",
            encoding="utf-8",
        )
        return World(name, profile_file, runs, chosen, file)

    return make


@pytest.fixture
def world(make_world: Callable[..., World]) -> World:
    return make_world()


@pytest.fixture(autouse=True)
def browser(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every address the command asked a browser to open; the real one is never started."""
    opened: list[str] = []

    def record(url: str) -> bool:
        opened.append(url)
        return True

    monkeypatch.setattr(webbrowser, "open", record)
    return opened


def _stand_in(monkeypatch: pytest.MonkeyPatch, serve: Callable[..., None]) -> None:
    """Put a module with this ``serve`` where ``smc.ui.plate_page`` is looked up."""
    module = types.ModuleType("smc.ui.plate_page")
    module.__dict__["serve"] = serve
    monkeypatch.setitem(sys.modules, "smc.ui.plate_page", module)


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> list[tuple[PlatePage, int]]:
    """A ``serve`` that records its page and port and returns, as the real one does on Ctrl-C."""
    calls: list[tuple[PlatePage, int]] = []
    _stand_in(monkeypatch, lambda page, *, port: calls.append((page, port)))
    return calls


@pytest.fixture
def no_stand(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the test if the command opens a microscope: the tool starts with the stand closed (m5 section 7)."""

    def refuse(cls: type[Microscope], *args: object, **kwargs: object) -> Microscope:
        pytest.fail("the command opened a microscope")

    monkeypatch.setattr(Microscope, "open", classmethod(refuse))


@pytest.fixture
def fake_stand(monkeypatch: pytest.MonkeyPatch) -> list[Microscope]:
    """Open a ``FakeCore`` stand as the profile it is given; the list holds each one opened."""
    opened: list[Microscope] = []

    def open_stand(
        cls: type[Microscope], profile: object = "demo", *, dry_run: bool = False
    ) -> Microscope:
        built = profile if isinstance(profile, Profile) else Profile.demo()
        microscope = Microscope.from_core(
            cast("CMMCorePlus", FakeCore.demo_like()), built, dry_run=dry_run
        )
        opened.append(microscope)
        return microscope

    monkeypatch.setattr(Microscope, "open", classmethod(open_stand))
    return opened


@pytest.fixture
def closes(monkeypatch: pytest.MonkeyPatch) -> list[Microscope]:
    """Every facade that was closed, in order."""
    closed: list[Microscope] = []
    real = Microscope.close

    def close(self: Microscope) -> None:
        closed.append(self)
        real(self)

    monkeypatch.setattr(Microscope, "close", close)
    return closed


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """What the command did, in order: each line it said or failed with, each call of ``ui_command``."""
    log: list[tuple[str, str]] = []
    real_say, real_fail, real_ui = cli._say, cli._fail, cli.ui_command

    def say(text: str) -> None:
        log.append(("say", text))
        real_say(text)

    def fail(message: str, *, indent: str = "") -> None:
        log.append(("fail", message))
        real_fail(message, indent=indent)

    def ui(*args: Any) -> None:
        log.append(("ui_command", ""))
        real_ui(*args)

    monkeypatch.setattr(cli, "_say", say)
    monkeypatch.setattr(cli, "_fail", fail)
    monkeypatch.setattr(cli, "ui_command", ui)
    return log


def _until(condition: Callable[[], bool], what: str, within_s: float = 15.0) -> None:
    """Wait for ``condition`` against a deadline, never for a duration (FM-318)."""
    deadline = time.monotonic() + within_s
    while not condition():
        assert time.monotonic() < deadline, f"gave up waiting for {what}"
        time.sleep(0.01)


def _fast_probe(monkeypatch: pytest.MonkeyPatch, timeout_s: float = 0.3) -> None:
    """The probe's own timeout is 3 s; a listener that never answers would cost that each time."""
    real = launcher.probe_tool

    def quick(port: int, *, timeout_s: float = timeout_s) -> launcher.ToolProbe:
        return real(port, timeout_s=timeout_s)

    monkeypatch.setattr(launcher, "probe_tool", quick)


# --- D5: a start looks before it starts ------------------------------------------------------


def test_a_tool_that_runs_for_this_stand_is_opened_and_nothing_is_started(
    world: World,
    served: list[tuple[PlatePage, int]],
    browser: list[str],
    no_stand: None,
) -> None:
    with http_server(body=identity_body(world.name, "9.9.9"), port=world.port):
        result = world.invoke()
    assert result.exit_code == 0, result.output
    assert served == []
    assert browser == [world.url]
    assert (
        f"The operator's tool ({world.name}, smc 9.9.9) is already running: opened {world.url} in your browser."
        in _lines(result)
    )
    # Nothing is starting, so nothing says it is: the banner is for a start.
    assert "is starting" not in _plain(result)


def test_a_tool_that_runs_is_not_opened_with_no_browser(
    world: World, served: list[tuple[PlatePage, int]], browser: list[str]
) -> None:
    with http_server(body=identity_body(world.name, "9.9.9"), port=world.port):
        result = world.invoke("--no-browser")
    assert result.exit_code == 0, result.output
    assert browser == []
    assert (
        f"The operator's tool ({world.name}, smc 9.9.9) is already running at {world.url}."
        in _lines(result)
    )


def test_a_tool_that_runs_when_no_browser_takes_the_address_says_it(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(webbrowser, "open", lambda url: False)
    with http_server(body=identity_body(world.name, "9.9.9"), port=world.port):
        result = world.invoke()
    assert result.exit_code == 0, result.output
    assert (
        f"The operator's tool ({world.name}, smc 9.9.9) is already running at {world.url} - open it in a browser."
        in _lines(result)
    )


def test_a_tool_for_another_stand_is_refused_naming_both(
    world: World, served: list[tuple[PlatePage, int]], browser: list[str]
) -> None:
    with http_server(body=identity_body("zeiss-observer7"), port=world.port):
        result = world.invoke()
    assert result.exit_code == 2, result.output
    lines = _lines(result)
    assert (
        f"✗ Port {world.port} already serves the operator's tool for zeiss-observer7, and this PC's stand is {world.name}."
        in lines
    )
    assert f"Stop that tool, or give the right port as 'port' in {world.file}." in lines
    assert served == []
    assert browser == []


def test_a_program_that_is_not_the_tool_is_refused(
    world: World, served: list[tuple[PlatePage, int]], browser: list[str]
) -> None:
    with http_server(status=404, body=b"Not Found", kind="text/plain", port=world.port):
        result = world.invoke()
    assert result.exit_code == 2, result.output
    lines = _lines(result)
    assert (
        f"✗ Port {world.port} is used by a program that is not the operator's tool (HTTP 404)."
        in lines
    )
    assert any(
        line.startswith("Close that program, or give a free port as 'port' in ")
        for line in lines
    )
    assert served == []
    assert browser == []


def test_a_listener_that_does_not_answer_is_waited_for_then_refused(
    make_world: Callable[..., World],
    served: list[tuple[PlatePage, int]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fast_probe(monkeypatch)
    monkeypatch.setattr(launcher, "SILENT_WAIT_S", 0.5)
    with raw_listener(None) as port:
        world = make_world(port=port)
        result = world.invoke()
    assert result.exit_code == 2, result.output
    lines = _lines(result)
    # Said once however many probes the wait makes (there are two here): the operator reads it once.
    assert sum("does not answer yet: waiting up to " in line for line in lines) == 1
    assert f"✗ Port {port} is held by a program that does not answer." in lines
    assert any(
        line.startswith("If the operator's tool is running and busy") for line in lines
    )
    assert served == []


def test_a_listener_that_answers_late_is_found(
    world: World,
    served: list[tuple[PlatePage, int]],
    browser: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers = iter(
        [
            launcher.ToolProbe("silent"),
            launcher.ToolProbe("silent"),
            launcher.ToolProbe("tool", world.name, "1.0"),
        ]
    )
    monkeypatch.setattr(launcher, "probe_tool", lambda port, **kwargs: next(answers))
    result = world.invoke()
    assert result.exit_code == 0, result.output
    assert served == []
    assert browser == [world.url]
    assert "is already running: opened" in _plain(result)


# --- D3, D6: the stand file's values reach the page ------------------------------------------


def test_the_stand_file_reaches_serve_and_the_page(
    make_world: Callable[..., World],
    served: list[tuple[PlatePage, int]],
    no_stand: None,
) -> None:
    # A different value at every hop: the profile's own stand name, a runs folder of its own,
    # a port that is neither 5006 nor anything a default would give.
    world = make_world(name="layered-stand")
    other_runs = world.runs.parent / "layered-runs"
    other_runs.mkdir()
    world.file.write_text(
        f"profile = '{world.profile}'\nruns = '{other_runs}'\nport = {world.port}\n",
        encoding="utf-8",
    )
    assert world.port != 5006
    result = world.invoke("--no-browser")
    assert result.exit_code == 3, result.output
    [(page, port)] = served
    assert port == world.port
    assert page.stand_name == "layered-stand"
    assert page.run_doc == other_runs / "run.json"
    assert page.profile_argument == str(world.profile)
    # `ui_command` is called with its arguments by position: the operator's tool is never a dry run.
    assert page.status().dry_run is False
    # The banner names the same stand and the same address.
    lines = _lines(result)
    assert (
        "The operator's tool for layered-stand is starting. This takes a few seconds."
        in lines
    )
    assert f"Open it in a browser: {world.url}" in lines


def test_the_stand_file_is_found_by_option_then_variable_then_default_place(
    make_world: Callable[..., World],
    served: list[tuple[PlatePage, int]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    by_option = make_world(folder="option")
    by_variable = make_world(folder="variable")
    by_default = make_world(folder="default")
    home = tmp_path / "home"
    program_data = tmp_path / "ProgramData"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    # Where the default place is on this system: the home, or ProgramData on Windows.
    place = stand_file_path(
        environ={"PROGRAMDATA": str(program_data)}, platform=sys.platform, home=home
    )
    place.parent.mkdir(parents=True)
    place.write_bytes(by_default.file.read_bytes())
    env = {"SMC_STAND_FILE": str(by_variable.file), "PROGRAMDATA": str(program_data)}

    result = runner.invoke(
        app, ["tool", "--no-browser", "--file", str(by_option.file)], env=env
    )
    assert result.exit_code == 3, result.output
    result = runner.invoke(app, ["tool", "--no-browser"], env=env)
    assert result.exit_code == 3, result.output
    result = runner.invoke(
        app, ["tool", "--no-browser"], env={"PROGRAMDATA": str(program_data)}
    )
    assert result.exit_code == 3, result.output
    assert [port for _, port in served] == [
        by_option.port,
        by_variable.port,
        by_default.port,
    ]
    assert len({by_option.port, by_variable.port, by_default.port}) == 3


# --- D6: the order of a start ----------------------------------------------------------------


def test_the_stand_is_never_opened_by_the_start(
    world: World, monkeypatch: pytest.MonkeyPatch, no_stand: None
) -> None:
    connected: list[bool] = []
    _stand_in(monkeypatch, lambda page, *, port: connected.append(page.connected))
    result = world.invoke("--no-browser")
    assert result.exit_code == 3, result.output
    assert connected == [False]


def test_the_banner_is_printed_before_ui_command_is_called(
    world: World, served: list[tuple[PlatePage, int]], events: list[tuple[str, str]]
) -> None:
    result = world.invoke("--no-browser")
    assert result.exit_code == 3, result.output
    kinds = [kind for kind, _ in events]
    called = kinds.index("ui_command")
    before = [text for kind, text in events[:called] if kind == "say"]
    assert before == launcher.banner_lines(world.name, world.port, no_browser=True)
    # Panel is imported by `ui_command`: the window is not blank while it is.
    assert kinds.count("ui_command") == 1


def test_quick_edit_is_off_while_the_tool_runs_and_back_after(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    events: list[tuple[str, str]],
) -> None:
    @contextmanager
    def recording() -> Iterator[bool]:
        events.append(("quick_edit", "off"))
        try:
            yield True
        finally:
            events.append(("quick_edit", "back"))

    monkeypatch.setattr(launcher, "quick_edit_off", recording)
    _stand_in(monkeypatch, lambda page, *, port: events.append(("serve", "")))
    result = world.invoke("--no-browser")
    assert result.exit_code == 3, result.output
    marks = [(kind, text) for kind, text in events if kind in ("quick_edit", "serve")]
    assert marks == [("quick_edit", "off"), ("serve", ""), ("quick_edit", "back")]
    # What is printed after the run is printed with the console's mode back.
    back = events.index(("quick_edit", "back"))
    assert ("say", STOPPED_LINE) in events[back:]


def test_the_page_is_opened_once_the_tool_answers(
    world: World, browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def serve(page: PlatePage, *, port: int) -> None:
        # The real server answers its identity; this one does, from the moment it is up.
        with http_server(body=identity_body(page.stand_name), port=port):
            _until(lambda: bool(browser), "the page to be opened")

    _stand_in(monkeypatch, serve)
    result = world.invoke()
    assert result.exit_code == 3, result.output
    assert browser == [world.url]
    assert f"Opened {world.url} in your browser." in _lines(result)
    assert f"Its page opens in your browser by itself: {world.url}" in _lines(result)


def test_the_page_is_not_opened_with_no_browser(
    world: World, browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The address is in the banner, and nothing is opened even when the tool answers.
    def serve(page: PlatePage, *, port: int) -> None:
        with http_server(body=identity_body(page.stand_name), port=port):
            time.sleep(0.8)  # several polls of the opener, if there were one

    _stand_in(monkeypatch, serve)
    result = world.invoke("--no-browser")
    assert result.exit_code == 3, result.output
    assert browser == []
    assert not any(line.startswith("Opened ") for line in _lines(result))


# --- D7: the exit codes ----------------------------------------------------------------------


def test_the_stop_of_a_tool_it_started_exits_3_and_says_the_stand_is_released(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    fake_stand: list[Microscope],
    closes: list[Microscope],
    events: list[tuple[str, str]],
) -> None:
    def serve(page: PlatePage, *, port: int) -> None:
        # The operator connected on the page, and then pressed Ctrl-C: `serve` returns.
        page.connect()
        assert page.join(5)
        assert page.connected

    _stand_in(monkeypatch, serve)
    result = world.invoke("--no-browser")
    assert result.exit_code == 3, result.output
    # Released before the line that says so.
    assert closes == fake_stand
    assert _lines(result)[-1] == STOPPED_LINE
    assert events[-1] == ("say", STOPPED_LINE)


@pytest.mark.parametrize(
    "how",
    [
        "server_stopped",
        "port_taken",
        "unreadable_run_document",
        "run_document_is_a_folder",
    ],
)
def test_a_start_that_fails_keeps_its_exit_code_and_says_the_line_above_is_why(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    browser: list[str],
    events: list[tuple[str, str]],
    how: str,
) -> None:
    expected = {
        "server_stopped": 1,
        "port_taken": 2,
        "unreadable_run_document": 1,
        "run_document_is_a_folder": 2,
    }[how]
    reached: list[bool] = []

    def serve(page: PlatePage, *, port: int) -> None:
        reached.append(True)
        raise PageServerError(
            f"the plate page's server stopped on its own (is port {port} taken?)"
        )

    _stand_in(monkeypatch, serve)
    if how == "port_taken":
        monkeypatch.setattr(cli, "_port_is_taken", lambda port: True)
    elif how == "unreadable_run_document":
        (world.runs / "run.json").write_bytes(b"not json")
    elif how == "run_document_is_a_folder":
        (world.runs / "run.json").mkdir()
    result = world.invoke("--no-browser")
    assert result.exit_code == expected, result.output
    lines = _lines(result)
    # The words that say what went wrong come first, then the two lines of the launcher.
    assert tuple(lines[-2:]) == NOT_STARTED_LINES
    assert len(lines) > 7  # the banner (5 lines) and at least the reason
    why = "\n".join(lines[:-2])
    assert {
        "server_stopped": "the plate page's server stopped on its own",
        "port_taken": f"port {world.port} is in use",
        "unreadable_run_document": "is not valid JSON",
        "run_document_is_a_folder": "is a folder",
    }[how] in why
    # The two lines come after the reason, never before it.
    assert reached == ([True] if how == "server_stopped" else [])
    assert STOPPED_LINE not in lines
    assert browser == []


def test_the_not_started_lines_come_after_the_consoles_mode_is_back(
    world: World, monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, str]]
) -> None:
    @contextmanager
    def recording() -> Iterator[bool]:
        events.append(("quick_edit", "off"))
        try:
            yield True
        finally:
            events.append(("quick_edit", "back"))

    monkeypatch.setattr(launcher, "quick_edit_off", recording)

    def serve(page: PlatePage, *, port: int) -> None:
        raise PageServerError("the plate page's server stopped on its own")

    _stand_in(monkeypatch, serve)
    result = world.invoke("--no-browser")
    assert result.exit_code == 1, result.output
    back = events.index(("quick_edit", "back"))
    assert ("say", NOT_STARTED_LINES[0]) in events[back:]
    assert any(kind == "fail" for kind, _ in events[: back + 1])


def test_a_start_that_loses_the_race_opens_the_winners_page(
    world: World, browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The probe saw `free`; by the time `serve` binds, a second double-click's server is there.
    winner = contextlib.ExitStack()

    def serve(page: PlatePage, *, port: int) -> None:
        winner.enter_context(
            http_server(body=identity_body(page.stand_name, "1.0"), port=port)
        )
        raise PageServerError(
            f"the plate page's server stopped on its own (is port {port} taken?)"
        )

    _stand_in(monkeypatch, serve)
    try:
        result = world.invoke()
    finally:
        winner.close()
    assert result.exit_code == 0, result.output
    # Once: the thread that waits for the page and the failed start's own found path must not
    # both open it.
    assert browser == [world.url]
    assert "is already running" in _plain(result)
    assert "✗ the plate page's server stopped on its own" in _plain(result)
    assert not any(line in NOT_STARTED_LINES for line in _lines(result))


def _answers_after(silent: int, body: bytes) -> Callable[[socket.socket], None]:
    """The first double-click's server while it still imports: it holds the port, says nothing to
    the first ``silent`` connections, then answers the identity. Counted in connections, not in
    seconds, so that a stalled runner cannot decide the outcome (FM-44)."""
    seen = 0

    def behaviour(conn: socket.socket) -> None:
        nonlocal seen
        seen += 1
        if seen <= silent:
            return  # accepted and never read: the probe's timeout is its answer
        conn.recv(4096)
        conn.sendall(
            b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n"
            + f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
            + body
        )
        conn.close()

    return behaviour


def test_a_start_that_loses_the_race_to_a_winner_still_starting_waits_for_it(
    world: World, browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The second double-click's `ui_command` meets the first one's server when it holds the port
    # but has not answered yet. The look that follows a failed start waits for it as the first
    # look does, and says so once: it is the same wait, not a second one.
    _fast_probe(monkeypatch)
    # Before the winner holds the port, nothing listens and a look answers `free` (that answer is
    # test_nothing_listening_is_free's). It is not asked of the 0.3 s probe: Windows retries a
    # refused loopback connection for about two seconds, so that probe reads the free port as
    # `silent`, and the first look then waits the whole SILENT_WAIT_S and refuses before the
    # start (both Windows legs of #986's CI).
    fast = launcher.probe_tool
    holding = threading.Event()

    def look(port: int, **kwargs: float) -> launcher.ToolProbe:
        return fast(port, **kwargs) if holding.is_set() else launcher.ToolProbe("free")

    monkeypatch.setattr(launcher, "probe_tool", look)
    monkeypatch.setattr(launcher, "SILENT_WAIT_S", 30.0)
    winner = contextlib.ExitStack()
    body = identity_body(world.name, "1.0")

    def serve(page: PlatePage, *, port: int) -> None:
        winner.enter_context(raw_listener(_answers_after(4, body), port=port))
        holding.set()
        raise PageServerError(
            f"the plate page's server stopped on its own (is port {port} taken?)"
        )

    _stand_in(monkeypatch, serve)
    try:
        result = world.invoke()
    finally:
        winner.close()
    assert result.exit_code == 0, result.output
    lines = _lines(result)
    assert sum("does not answer yet" in line for line in lines) == 1, lines
    assert "is already running" in _plain(result)
    assert not any(line in NOT_STARTED_LINES for line in lines)
    assert browser == [world.url]


def test_the_page_opener_is_ended_when_the_start_returns(
    world: World, served: list[tuple[PlatePage, int]]
) -> None:
    # The thread polls for 2 minutes if nobody ends it; a window that outlives its tool by that
    # long would open a page for the next one. `stop` joins for a second, and a probe of a closed
    # port can be in flight for longer on Windows: the thread is awaited against a deadline.
    result = world.invoke("--no-browser")
    assert result.exit_code == 3, result.output
    _until(
        lambda: not any(t.name == "smc-page-opener" for t in threading.enumerate()),
        "the page opener to end",
    )


def test_a_page_the_waiting_thread_opened_is_not_opened_again_by_the_failed_start(
    world: World, browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The second double-click imports Panel for seconds before `ui_command` meets the held port:
    # the thread that waits for the page has opened the winner's by then, and the failed start's
    # own found path must not open a second tab.
    winner = contextlib.ExitStack()

    def serve(page: PlatePage, *, port: int) -> None:
        winner.enter_context(
            http_server(body=identity_body(page.stand_name, "1.0"), port=port)
        )
        _until(lambda: bool(browser), "the waiting thread to open the page")
        raise PageServerError("the plate page's server stopped on its own")

    _stand_in(monkeypatch, serve)
    try:
        result = world.invoke()
    finally:
        winner.close()
    assert result.exit_code == 0, result.output
    assert browser == [world.url]
    lines = _lines(result)
    assert f"Opened {world.url} in your browser." in lines
    assert (
        f"The operator's tool ({world.name}, smc 1.0) is already running: opened {world.url} in your browser."
        in lines
    )


def test_a_start_that_loses_the_race_to_another_stand_is_a_failure(
    world: World, browser: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    winner = contextlib.ExitStack()

    def serve(page: PlatePage, *, port: int) -> None:
        winner.enter_context(http_server(body=identity_body("zeiss"), port=port))
        raise PageServerError("the plate page's server stopped on its own")

    _stand_in(monkeypatch, serve)
    try:
        result = world.invoke()
    finally:
        winner.close()
    assert result.exit_code == 1, result.output
    assert tuple(_lines(result)[-2:]) == NOT_STARTED_LINES
    assert browser == []


def test_an_unexpected_exception_is_exit_1_not_3(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def serve(page: PlatePage, *, port: int) -> None:
        raise RuntimeError("boom")

    _stand_in(monkeypatch, serve)
    result = world.invoke("--no-browser")
    assert result.exit_code == 1, result.output
    assert "unexpected RuntimeError: boom" in _plain(result)
    # (The banner quotes the line, inside a longer one: whole lines are compared.)
    assert STOPPED_LINE not in _lines(result)

    # A crash of the launcher's own body is the same: never a verdict's code (FM-82).
    def broken(path: Path) -> object:
        raise RuntimeError("the reader broke")

    monkeypatch.setattr(launcher, "read_stand_file", broken)
    result = world.invoke("--no-browser")
    assert result.exit_code == 1, result.output
    assert "unexpected RuntimeError: the reader broke" in _plain(result)


# --- D3, D6: what is refused before anything starts -------------------------------------------


def test_a_missing_stand_file_exits_2_with_sentence_and_what_to_do(
    world: World, served: list[tuple[PlatePage, int]], tmp_path: Path
) -> None:
    missing = tmp_path / "nowhere" / "stand.toml"
    result = runner.invoke(app, ["tool", "--file", str(missing)])
    assert result.exit_code == 2, result.output
    lines = _lines(result)
    assert f"✗ This PC has no stand file: {missing} does not exist." in lines
    assert (
        "Write it as docs/hardware/microscope-pc-setup.md says (The operator's tool on "
        "the desktop), or ask whoever installed smc on this PC." in lines
    )
    assert served == []
    assert "is starting" not in _plain(result)


def test_a_stand_file_that_is_wrong_names_its_key(
    world: World, served: list[tuple[PlatePage, int]]
) -> None:
    world.file.write_text(
        f"profile = '{world.profile}'\nruns = '{world.runs}'\nprot = 5071\n",
        encoding="utf-8",
    )
    result = world.invoke()
    assert result.exit_code == 2, result.output
    assert "'prot'" in _plain(result)
    assert served == []


def test_a_profile_that_does_not_load_is_named(
    make_world: Callable[..., World], served: list[tuple[PlatePage, int]]
) -> None:
    world = make_world(profile="no-such-profile-for-tool-tests")
    result = world.invoke()
    assert result.exit_code == 2, result.output
    lines = _lines(result)
    assert (
        '✗ The stand file names the profile "no-such-profile-for-tool-tests", which does not load:'
        in lines
    )
    assert "No profile named" in _plain(result)
    assert (
        f"Correct 'profile' in {world.file}, or ask whoever installed smc on this PC."
        in lines
    )
    assert served == []


def test_a_missing_runs_folder_is_named_and_nothing_starts(
    make_world: Callable[..., World], served: list[tuple[PlatePage, int]]
) -> None:
    world = make_world(make_runs=False)
    result = world.invoke()
    assert result.exit_code == 2, result.output
    lines = _lines(result)
    assert f"✗ The runs folder {world.runs} does not exist." in lines
    assert f"Create it, or correct 'runs' in {world.file}." in lines
    assert served == []
    assert "is starting" not in _plain(result)


def test_the_runs_folder_is_not_checked_when_the_tool_already_runs(
    make_world: Callable[..., World],
    served: list[tuple[PlatePage, int]],
) -> None:
    # A PC whose service runs the tool needs no runs folder of its own (D6).
    world = make_world(make_runs=False)
    with http_server(body=identity_body(world.name), port=world.port):
        result = world.invoke("--no-browser")
    assert result.exit_code == 0, result.output
    assert served == []


def test_the_tool_help_names_the_stand_file() -> None:
    result = runner.invoke(app, ["tool", "--help"])
    assert result.exit_code == 0, result.output
    text = " ".join(_plain(result).split())
    assert "stand file" in text
    assert "SMC_STAND_FILE" in text
    assert "--no-browser" in text
    assert "--file" in text
