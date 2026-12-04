"""The stand session on Micro-Manager's demo devices, with no page over it (m5 §29.4, #780).

The session opens the demo stand with its own opener (``Microscope.open`` of the profile, looked up
at Connect), snaps a frame of the camera's size, runs Live with a Z jog between two frames, runs
``stage-report`` into its run document and lets the stand go; then a chain of ``stage-report`` and
a slow stub is ended by STOP in the stub. Measured on the planning of #780: Connect takes 0.04 s
and ``stage-report`` under 0.1 s, so every wait here is a bound, never a sleep (FM-44).
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar

import pytest

from smc.hardware.capabilities import Camera, ZStage
from smc.hardware.profile import Profile
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.registry import GROUP
from smc.run import RunDocument, StageStatus
from smc.ui.session import StandSession

pytestmark = pytest.mark.demo

WAIT_S = 30.0


class NoParams(PluginParams):
    pass


class NoResult(PluginResult):
    pass


class Slow:
    """A tool that waits for the test's release, then looks at the stop."""

    name = provides = "slow"
    Params = NoParams
    Result = NoResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    summary = "A test stand-in that waits."

    started: ClassVar[threading.Event] = threading.Event()
    release: ClassVar[threading.Event] = threading.Event()

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        Slow.started.set()
        Slow.release.wait(WAIT_S)
        ctx.raise_if_stopped()
        return NoResult()


def _entry_points() -> list[EntryPoint]:
    return [
        EntryPoint(
            name="stage-report",
            value="smc.plugins.stage_report:StageReport",
            group=GROUP,
        ),
        EntryPoint(name="slow", value=f"{__name__}:Slow", group=GROUP),
    ]


@pytest.fixture
def session(mm_available: bool, tmp_path: Path) -> Iterator[StandSession]:
    """A session over the demo profile, closed: Connect opens it with ``Microscope.open``."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    Slow.started = threading.Event()
    Slow.release = threading.Event()
    held = StandSession.closed(
        Profile.demo(), tmp_path / "run.json", entry_points=_entry_points()
    )
    try:
        yield held
    finally:
        Slow.release.set()
        held.close()
        held.release()


def _ended(session: StandSession) -> str:
    assert session.join(WAIT_S), "the activity did not end"
    status = session.status()
    assert status.running is None
    assert status.outcome is not None
    return status.outcome


def _connected(session: StandSession) -> None:
    session.connect()
    assert _ended(session).startswith("connect: demo connected, ")
    assert session.connected


def _frame_after(session: StandSession, number: int) -> int:
    """The number of the first frame after ``number``, waited for with a bound (FM-44)."""
    arrived = threading.Event()
    seen = [0]

    def look() -> None:
        while not arrived.is_set():
            frame = session.frame()
            if frame is not None and frame.number > number:
                seen[0] = frame.number
                arrived.set()
                return
            if not session.is_live:
                return
            arrived.wait(0.01)

    looker = threading.Thread(target=look, daemon=True)
    looker.start()
    looker.join(WAIT_S)
    assert arrived.is_set(), f"no frame after {number}: {session.status().outcome}"
    return seen[0]


def test_the_session_connects_snaps_and_lives_on_the_demo_stand(
    session: StandSession,
) -> None:
    _connected(session)
    with session.reading() as microscope:
        assert microscope is not None
        height, width = microscope.require(Camera).image_shape()
        stage = microscope.require(ZStage)
    session.snap()
    assert _ended(session).startswith(f"snap: {height}x{width} ")
    snapped = session.frame()
    assert snapped is not None
    assert snapped.image.shape == (height, width)

    before_um = stage.position_um()
    session.live(True)
    try:
        first = _frame_after(session, snapped.number)
        # A Z jog between two frames: the live worker runs it, and the frames go on (m5 §6.3).
        session.jog_z(5.0)
        _frame_after(session, first + 1)
    finally:
        session.live(False)
    assert _ended(session).startswith("live ended: ")
    assert stage.position_um() == pytest.approx(before_um + 5.0, abs=0.5)

    session.disconnect()
    assert _ended(session) == "disconnect: demo released"
    assert not session.connected


def test_the_session_runs_stage_report_into_the_run_document(
    session: StandSession,
) -> None:
    _connected(session)
    session.run("stage-report", [])

    assert _ended(session).startswith("Stage report done in ")
    record = RunDocument.load(session.run_doc).stages["stage-report"]
    assert record.status is StageStatus.done
    assert record.profile == "demo"


def test_stop_ends_a_chain_of_stage_report_and_a_slow_tool(
    session: StandSession,
) -> None:
    _connected(session)
    session.run_chain(("stage-report", "slow"), {})
    assert Slow.started.wait(WAIT_S)

    session.stop()
    Slow.release.set()

    outcome = _ended(session)
    assert outcome == "Run all that are left: slow stopped; done: Stage report"
    chain = session.status().chain
    assert chain is not None
    assert [(end.plugin, end.how) for end in chain.ended] == [
        ("stage-report", "done"),
        ("slow", "stopped"),
    ]
    stages = RunDocument.load(session.run_doc).stages
    assert stages["stage-report"].status is StageStatus.done
    assert stages["slow"].status is StageStatus.stopped
