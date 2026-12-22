"""``smc tool`` as a program, on the ``demo`` stand: a start answers its identity, a second start finds the first, Ctrl-C stops it (m5 section 32, #949).

The one place the command, the real page server and the probe meet: a subprocess per start, its
output in a file and never a pipe (FM-04), ``--no-browser``, a stand file for ``demo`` in
``tmp_path`` and a free port. Every wait is a deadline and none asserts a duration (FM-318): a
Panel import is seconds on a laptop and longer on a runner. On Windows the start and the second
start run through ``scripts/windows/smc-tool.bat``, as a shortcut does, and the stop is
``taskkill /T /F``, which does not exercise the Ctrl-C path: the stopped line and exit 3 are
asserted where SIGINT can be delivered, and the walk at the PC is the owner's (m5 section 32.7).
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO

import pytest

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

from launcher_listeners import free_port
from smc import __version__
from smc.launcher import STOPPED_LINE, probe_tool, tool_url

ROOT = Path(__file__).resolve().parents[1]
BAT = ROOT / "scripts" / "windows" / "smc-tool.bat"
WINDOWS = sys.platform == "win32"

#: A deadline, not an expectation: the server answers some 6 s after the process starts on a laptop.
START_DEADLINE_S = 240.0
SLICE_S = 0.25


@dataclass
class Pc:
    """One PC: a stand file for ``demo``, a runs folder and a free port, in ``tmp_path``."""

    root: Path
    port: int
    file: Path

    @property
    def url(self) -> str:
        return tool_url(self.port)


@pytest.fixture
def pc(tmp_path: Path) -> Pc:
    runs = tmp_path / "runs"
    runs.mkdir()
    port = free_port()
    file = tmp_path / "stand.toml"
    # Single quotes: a TOML literal string, so a Windows path's backslashes are read as written.
    file.write_text(
        f"profile = 'demo'\nruns = '{runs}'\nport = {port}\n", encoding="utf-8"
    )
    return Pc(tmp_path, port, file)


@pytest.fixture(autouse=True)
def default_sigint() -> Iterator[None]:
    """Children begin with SIGINT at its default (FM-160).

    A suite started from a background shell inherits SIGINT as ignored, Python then installs
    no handler, and the Ctrl-C this test sends is a no-op: the tool would never hear it.
    """
    before = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        yield
    finally:
        if before is not None:  # None: a handler that was not installed from Python
            signal.signal(signal.SIGINT, before)


def _command(pc: Pc, via_bat: bool) -> list[str]:
    tool = ["--file", str(pc.file), "--no-browser"]
    if via_bat:
        return [str(BAT), *tool]
    return [sys.executable, "-m", "smc.cli", "tool", *tool]


def _environment(via_bat: bool) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        # An operator's machine variables never reach a test (FM-40); and unbuffered output
        # would hide a banner that is only flushed by luck (FM-307).
        if k
        not in ("SMC_PROFILE", "SMC_PROFILES", "SMC_STAND_FILE", "PYTHONUNBUFFERED")
    }
    env["PYTHONIOENCODING"] = "utf-8"
    if via_bat:
        env["SMC_PYTHON"] = sys.executable
    return env


class Running:
    """A child whose output goes to a file: what it said so far, and how it ends."""

    def __init__(self, command: list[str], env: dict[str, str], log: Path) -> None:
        self.log = log
        self._out: IO[bytes] = log.open("wb")
        # stdin closed: a batch file's `pause` must not wait for a key that nobody presses.
        # A neutral working directory (FM-33): the command finds its files by the stand file.
        self.child = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=self._out,
            stderr=subprocess.STDOUT,
            env=env,
            cwd=log.parent,
        )

    def said(self) -> str:
        return self.log.read_bytes().decode("utf-8", errors="replace")

    def lines(self) -> list[str]:
        return [line.rstrip() for line in self.said().splitlines() if line.strip()]

    def wait(self, deadline_s: float) -> int | None:
        """The exit code, or None at the deadline: in slices, so that Ctrl-C reaches the wait (FM-83)."""
        end = time.monotonic() + deadline_s
        while True:
            code = self.child.poll()
            if code is not None:
                return code
            if time.monotonic() >= end:
                return None
            time.sleep(SLICE_S)

    def end(self) -> None:
        """Whatever is left of the child is ended: SIGINT's way first, then terminate, then kill (FM-35)."""
        try:
            if self.child.poll() is None:
                if WINDOWS:
                    subprocess.run(
                        ["taskkill", "/T", "/F", "/PID", str(self.child.pid)],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=False,
                    )
                else:
                    # What Ctrl-C sends first, so that a tool that holds a stand lets it go;
                    # then terminate(), then kill(): killed is not gone (FM-35), so each wait
                    # is bounded and the last one is a note, not a hang.
                    self.child.send_signal(signal.SIGINT)
                    if self.wait(20) is None:
                        self.child.terminate()
                        if self.wait(10) is None:
                            self.child.kill()
                self.wait(30)
        finally:
            self._out.close()


@pytest.fixture
def started(tmp_path: Path) -> Iterator[list[Running]]:
    """Every child a test starts, ended at the end of the test whatever it asserted."""
    children: list[Running] = []
    try:
        yield children
    finally:
        for running in reversed(children):
            running.end()


def _start(
    started: list[Running], pc: Pc, *, via_bat: bool, name: str = "tool"
) -> Running:
    running = Running(
        _command(pc, via_bat), _environment(via_bat), pc.root / f"{name}-output.txt"
    )
    started.append(running)
    return running


def _wait_for_the_tool(running: Running, pc: Pc) -> None:
    """Until the server answers its identity on the port, the child alive, or a failure that says why."""
    end = time.monotonic() + START_DEADLINE_S
    while True:
        answer = probe_tool(pc.port, timeout_s=5.0)
        if answer.kind == "tool":
            assert answer.stand == "demo"
            assert answer.version == __version__
            return
        code = running.child.poll()
        assert code is None, (
            f"the tool ended with {code} before it answered:\n{running.said()}"
        )
        assert time.monotonic() < end, (
            f"the tool did not answer within {START_DEADLINE_S:g} s "
            f"(last probe: {answer}):\n{running.said()}"
        )
        time.sleep(SLICE_S)


VIA = [
    pytest.param(False, id="python"),
    pytest.param(
        True,
        id="bat",
        marks=pytest.mark.skipif(
            not WINDOWS, reason="a batch file is run by cmd.exe: Windows only"
        ),
    ),
]


@pytest.mark.parametrize("via_bat", VIA)
def test_a_start_on_the_demo_stand_answers_its_identity_and_a_second_start_finds_the_first(
    pc: Pc, started: list[Running], via_bat: bool
) -> None:
    first = _start(started, pc, via_bat=via_bat, name="first")
    # The banner is read after the server has answered, not while it is still being written: the
    # launcher says it one `_say` a line, each at least one flushed write of its own, so a read
    # between two of them finds the first line and not the second (#1111: the push of #1094 on
    # Windows py3.14). It is printed before Panel is imported and the server exists, so once the
    # server answers every line is in the file, and the wait for it is already a deadline.
    _wait_for_the_tool(first, pc)
    # The lines are in the file while the child is still running, so they were not left to the
    # exit's flush (FM-307: PYTHONUNBUFFERED is taken out of the environment). That the banner
    # comes before ui_command is pinned in tests/test_cli_tool.py.
    assert first.child.poll() is None, first.said()
    assert (
        "The operator's tool for demo is starting. This takes a few seconds."
        in first.lines()
    ), first.said()
    assert f"Open it in a browser: {pc.url}" in first.lines(), first.said()

    second = _start(started, pc, via_bat=via_bat, name="second")
    code = second.wait(START_DEADLINE_S)
    assert code == 0, second.said()
    assert (
        f"The operator's tool (demo, smc {__version__}) is already running at {pc.url}."
        in second.lines()
    )
    # It started nothing: no banner, no server of its own.
    assert "is starting" not in second.said()
    # The first is still alive and is the only one answering.
    assert first.child.poll() is None, first.said()
    answer = probe_tool(pc.port, timeout_s=5.0)
    assert (answer.kind, answer.stand) == ("tool", "demo")


@pytest.mark.skipif(
    WINDOWS,
    reason="a Ctrl-C cannot be sent to a child on Windows (taskkill is used to end the "
    "others, which does not exercise this path): the stop is walked at the PC",
)
def test_ctrl_c_in_the_window_stops_the_tool_with_the_stopped_line_and_exit_3(
    pc: Pc, started: list[Running]
) -> None:
    running = _start(started, pc, via_bat=False)
    _wait_for_the_tool(running, pc)
    running.child.send_signal(signal.SIGINT)
    code = running.wait(120)
    assert code == 3, running.said()
    # The last line says the stand is released, and it is the last: nothing is printed after.
    assert running.lines()[-1] == STOPPED_LINE, running.said()
    # The port is free again: the server was stopped, not left behind.
    assert probe_tool(pc.port, timeout_s=5.0).kind == "free"
