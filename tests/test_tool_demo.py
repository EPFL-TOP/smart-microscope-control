"""The operator's tool walked from the closed stand to the NIS list on the demo-sample stand (m5 §30, #782).

``tests/test_recipe_demo.py`` is the recipe's walk with the controller's own calls; this is the
same recipe with the tool's page in front of it: the operator's four presses of the one button
(the plate, the focus map, the focus at the scan objective, the choice of the fields), the wells
tapped on the map, the lock pressed on the focus screen, and what each screen draws
between them. What it asserts that no unit test can is that the screen does not flicker while the
worker runs (the worker's activity is named for each action, not for the recipe: ``going`` is
inferred from the timeline, ``smc.ui.tool``), and that the list for NIS is offered as a link at the
end. The stand is ``demo-sample`` with the demo stage's ``Velocity`` raised, as the recipe's walk
has it; the kept calibrations are measured first (a measurement that succeeds is kept, m3 §30.5).
After the map and the focus at the scan objective (version 9, m5 §30.14), the recipe reads the
objects and chooses the fields with the collaborator's algorithms (m5 §30.12): stand-ins run
under their names here (``recipe_stand_ins``), and
``tests/test_recipe_ten_x_end_demo.py`` runs the algorithms themselves.
"""

from __future__ import annotations

import contextlib
import os
import re
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from recipe_stand_ins import StandInDetector, put_the_stand_ins

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

from bokeh.document import Document

from smc.data.draw import Canvas
from smc.hardware import Microscope
from smc.hardware.capabilities import ObjectiveTurret
from smc.hardware.profile import Profile
from smc.plugins import load, parse_params, run_plugin
from smc.plugins.api import Progress
from smc.plugins.kept import kept_path, stand_data_root
from smc.plugins.scan import plugin as scan_plugin
from smc.plugins.slots import TimelapseResult
from smc.plugins.timelapse.companion import COMPANION_NAME
from smc.recipes import PLATE_TO_NIS, PLATE_TO_TIMELAPSE
from smc.recipes.plate_to_nis import (
    ASK_FOCUS_MAP,
    ASK_FOCUS_SCAN,
    ASK_PLATE_ON,
    CONFIRM_PLANE,
    NO_WELLS,
    NO_Z,
)
from smc.recipes.plate_to_timelapse import ASK_MARKS
from smc.recipes.shape import MARKS_ASK
from smc.run import AskText, RecipeEvent, RunDocument, StageStatus
from smc.ui.controller import PlatePage
from smc.ui.guide import RECIPE_CHOICE_FOLLOWS, RECIPE_DRY_RUN_END, SCAN_HALTED
from smc.ui.plate_drawing import MapFlips
from smc.ui.plate_page import plate_drawing
from smc.ui.session import StandSession
from smc.ui.tool import (
    LABEL_CONNECT,
    LABEL_FOCUSED,
    LABEL_MARKED,
    LABEL_NEW_PLATE,
    LABEL_PLATE_ON,
    LABEL_SAVE_LIST,
    LABEL_TRY_AGAIN,
    MODE_WORDS,
    STILL_LINE,
)
from smc.ui.tool_page import (
    FRAMES_VIEW,
    NO_WELLS_YET,
    RECIPE_LINE,
    WELL_VIEW,
    ToolView,
)
from smc.ui.well_mosaic import MOSAIC_MAX_PX, WellMosaics

pytestmark = [
    pytest.mark.demo,
    # No verdict here rests on the machine's disk: 1 TB free (#1199).
    pytest.mark.usefixtures("a_disk_with_1_tb_free"),
]

DEMO_SAMPLE = Path(__file__).resolve().parents[1] / "profiles" / "demo-sample.toml"
TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
#: Bounded waits (FM-44): the press after the lock maps two wells and writes the list, under a minute.
WAIT_S = 600.0
#: The day the next plates' folders are named for: read once, never twice (#858, D12).
DAY = date(2026, 12, 9)
#: The built-in tools that never drive the stand (``offline = True``), spelled out so that the
#: test does not read them from the page's own list: the working panel's still line is theirs.
OFFLINE_ACTIVITIES = {"cells", "density", "route", "nis-export"}


@pytest.fixture(autouse=True)
def _a_fixed_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("smc.ui.controller._today", lambda: DAY)


@pytest.fixture(autouse=True)
def stand_in(monkeypatch: pytest.MonkeyPatch) -> StandInDetector:
    """The objects and the fields after the map, by stand-ins under the algorithms' names (#946)."""
    return put_the_stand_ins(monkeypatch)


def _open(*, dry_run: bool = False) -> Microscope:
    stand = Microscope.open(Profile.load(DEMO_SAMPLE), dry_run=dry_run)
    # The demo moves at 10 mm/s, and a registration from the walls would take minutes.
    stand.core.setProperty("XY", "Velocity", "100000")
    return stand


def _keep_calibrations(scratch: Path) -> None:
    """A camera calibration measured at each objective, which the stand keeps (m3 §30.5)."""
    entry = load("camera-calibration")
    stand = _open()
    try:
        turret = stand.require(ObjectiveTurret)
        for label in (FORTY, TEN):
            turret.select(label, confirm=True)
            record = run_plugin(
                entry.plugin,
                stand,
                parse_params(entry.plugin.Params, []),
                scratch,
                plugin_version=entry.version,
            )
            assert record.status is StageStatus.done, record.error
            assert kept_path(
                stand_data_root(), "camera-calibration", "demo-sample", label
            ).is_file()
    finally:
        stand.close()


@pytest.fixture
def opened(mm_available: bool, tmp_path: Path) -> Iterator[list[Microscope]]:
    """The stands the page's Connect opened; each closed after the test. The calibrations are kept first."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    _keep_calibrations(tmp_path / "scratch.json")
    found: list[Microscope] = []
    try:
        yield found
    finally:
        for stand in found:
            stand.close()


@pytest.fixture
def make_page(
    opened: list[Microscope], tmp_path: Path
) -> Iterator[Callable[..., PlatePage]]:
    pages: list[PlatePage] = []

    def make(*, dry_run: bool = False, over: Path | None = None) -> PlatePage:
        """A page over a new run document, or over ``over``: the same document a process that restarted finds."""
        run_doc = tmp_path / "run" / "run.json" if over is None else over
        if over is None:
            run_doc.parent.mkdir()

        def opener() -> Microscope:
            stand = _open(dry_run=dry_run)
            opened.append(stand)
            return stand

        page = PlatePage.closed(
            Profile.load(DEMO_SAMPLE), run_doc, dry_run=dry_run, opener=opener
        )
        pages.append(page)
        return page

    try:
        yield make
    finally:
        for page in pages:
            page.close()


@dataclass(frozen=True)
class Sample:
    """What the going screen showed at one tick of a press (m5 §30.8): the scan's count, the zoom's marks and well, the image's title."""

    screen: str
    running: str | None
    done: int | None
    marks: int
    framed: str | None
    title: str
    #: The right half's view the radio said at the tick (m5 §30.11 D45): *Frames* until the map's
    #: scan ends, *Well* from then on.
    right: str = ""
    #: The header's state chip, and the working panel's still line, bar and words, at the tick
    #: (m5 §30.15 D98, D103).
    chip: str = ""
    still: str = ""
    bar: int = 0
    words: str = ""


def _sample(view: ToolView) -> Sample:
    assert view.state is not None
    # The status the tick drew from, not a second read of the page: a second read may be a
    # field ahead of the tick that framed the zoom, and the sample would pair a count with a
    # well that was framed from the count before (#911).
    status = view._status
    assert status is not None
    progress = status.progress
    return Sample(
        screen=view.state.screen,
        running=status.running,
        done=progress.done
        if progress is not None and progress.plugin == "scan"
        else None,
        marks=len(view.well_map.imaged_source.data["x"]),
        framed=view.well_map.framed_well,
        title=str(view.image_view.figure.title.text),
        right=str(view.right_view.value),
        chip=str(view.mode_chip.object),
        still=str(view.state_panel.still.object),
        bar=int(view.state_panel.bar.value),
        words=str(view.state_panel.words.object),
    )


#: How many of a scan's first reports the pace holds, one tick each: the frames the going
#: screen draws then are as many, and the test asks for more than ten of them.
_FIELDS_HELD_FIRST = 12
#: How long the pace holds the scan's worker for a tick at the most (FM-44): a tick of a
#: loaded runner is seconds, and a hold that no tick ends lets the scan go on and the
#: assertions say what was not seen.
_HOLD_S = 60.0
#: How many innermost frames of each thread a run-out reports, and of the test's own thread
#: (the one a stall is in): the test's thread goes deeper because the page's call that blocked
#: is a few frames below ``_press``.
_STACK_DEPTH = 8
_TEST_STACK_DEPTH = 25


@dataclass(frozen=True)
class RunOut:
    """What a hold that ran out saw, taken on the worker at the moment it ran out (#977).

    Two holds of 60 s ran out on a Windows runner with no tick between them: the test's thread
    made one call that lasted the end of the recipe, and nothing said which. ``stacks`` is
    every thread's innermost frames then (the test's first), ``ticks`` the ticks that
    came while the worker was held, and ``last_done`` the count the last tick drew, if any came.
    """

    done: int
    waited_s: float
    ticks: int
    last_tick_age_s: float | None
    last_done: int | None
    stacks: str


def _thread_stacks(watched: int) -> str:
    """The innermost frames of every thread, the ``watched`` one (the test's) first and deeper.

    Read from the scan's worker while the test's thread is stalled, which is why it works: a
    dump taken from the stalled thread itself would show nothing.
    """
    names = {thread.ident: thread.name for thread in threading.enumerate()}
    frames = sys._current_frames()
    try:
        # Each frame becomes text-only summaries at once: a frame kept alive keeps its locals
        # (the facade, open files) alive with it, and the dict holds this function's own frame.
        summaries = {
            ident: traceback.extract_stack(frame) for ident, frame in frames.items()
        }
    finally:
        del frames
    blocks = []
    for ident in sorted(summaries, key=lambda i: (i != watched, names.get(i, "?"))):
        is_watched = ident == watched
        depth = _TEST_STACK_DEPTH if is_watched else _STACK_DEPTH
        header = f"thread '{names.get(ident, '?')}'" + (
            " (the test's thread)" if is_watched else ""
        )
        stack = traceback.format_list(summaries[ident][-depth:])
        blocks.append(header + "\n" + "".join(stack))
    return "\n".join(blocks)


class ScanPace:
    """Holds the scan's worker at some of its reports until a tick has drawn them, so that what a test sees of the scan does not depend on how fast the runner ticks (#941).

    A sample taken on the test's own timer meets the scan wherever the ticks fall. The 40x
    scan's 1058 fields go by in about 50 s and a tick of a loaded Windows runner can be
    seconds long: the scan's last reports came between two ticks, and the zoom's marks read
    900 (``main``) and 309 (#939) against a floor of 1000. The reports held are the first
    ``_FIELDS_HELD_FIRST`` (their frames, and the zoom on the first well), the one before the
    last and the last (the zoom on the second well, and its marks at the scan's end). The
    worker is paused inside the report, after the page holds the count, and goes on when a
    tick has sampled a count at least as far (``sampled``): no sleep, no retry, one event.
    ``let_go`` ends every hold for good, and ``_press`` calls it when it ends, whatever
    way it ends.

    A hold that runs out says what the test's thread was doing (``evidence``, ``report``):
    the loop that ticks asserts on ``ran_out`` after each tick, and a loop whose thread is
    stuck in one call never reaches that assertion (#977). ``test_thread`` is the thread the
    pace is made for, the one that ticks: the caller's, unless a test says another.
    """

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, test_thread: int | None = None
    ) -> None:
        #: The counts the worker was held at, in order, the ones whose hold ran out
        #: (``_HOLD_S``: no tick ended it), and the scan's own total.
        self.held: list[int] = []
        self.ran_out: list[int] = []
        #: One entry per run-out, in the same order as ``ran_out``.
        self.evidence: list[RunOut] = []
        self.total: int | None = None
        self._holding: int | None = None
        self._open = False
        self._release = threading.Event()
        self._test_thread = (
            threading.get_ident() if test_thread is None else test_thread
        )
        self._ticks = 0
        self._last_tick_at: float | None = None
        self._last_done: int | None = None
        real = StandSession._on_progress
        pace = self

        def paced(session: StandSession, progress: Progress) -> None:
            real(session, progress)
            pace._hold(progress)

        monkeypatch.setattr(StandSession, "_on_progress", paced)

    def _hold(self, progress: Progress) -> None:
        """On the worker, after the page took the report: wait for a tick to sample it, when it is one the pace holds."""
        total = progress.total
        if progress.plugin != "scan" or total is None or self._open:
            return
        self.total = total
        done = progress.done
        held_here = 1 <= done <= _FIELDS_HELD_FIRST or done >= total - 1
        if done in self.held or not held_here:
            return
        self.held.append(done)
        self._release.clear()
        if self._open:
            # ``let_go`` came between the check above and the clear: its set is erased, and
            # nothing would end this hold before ``_HOLD_S`` (a press that failed).
            return
        # Read before ``_holding`` shows the hold: a tick that comes the moment it does is the
        # hold's, and must be counted as such.
        began = time.monotonic()
        ticks_then = self._ticks
        self._holding = done
        if not self._release.wait(_HOLD_S):
            # The evidence is on record before the count: the loop that ticks reads the count
            # and then the report, and a count whose report is still being taken would say the
            # run-out with no stack. ``finally``, so that whatever the evidence does, the
            # run-out is on record.
            try:
                self.evidence.append(self._run_out(done, began, ticks_then))
            finally:
                self.ran_out.append(done)

    def _run_out(self, done: int, began: float, ticks_then: int) -> RunOut:
        """On the worker, as a hold runs out: what the test's thread was doing, and whether it ticked."""
        # The tick's numbers are read together and before the dump, which takes a moment in
        # which the test's thread may tick: the stacks and the counts are of one instant.
        now = time.monotonic()
        ticks = self._ticks - ticks_then
        last_tick_at = self._last_tick_at
        last_done = self._last_done
        try:
            stacks = _thread_stacks(self._test_thread)
        except Exception as error:
            # This runs inside the page's progress report: an exception would end the scan
            # the test watches, and the stall would be said by nothing.
            stacks = f"the stacks could not be read: {type(error).__name__}: {error}"
        return RunOut(
            done=done,
            waited_s=now - began,
            ticks=ticks,
            last_tick_age_s=None if last_tick_at is None else now - last_tick_at,
            last_done=last_done,
            stacks=stacks,
        )

    def run_out_words(self) -> str:
        """What the loop says when a hold ran out: the counts no tick drew, and what the report saw."""
        return f"no tick drew the count of {self.ran_out}\n{self.report()}"

    def report(self) -> str:
        """What each hold that ran out saw, as text for an assertion's message; empty when none ran out."""
        blocks = []
        for run_out in self.evidence:
            if run_out.last_tick_age_s is None:
                ticked = "no tick before it"
            else:
                ticked = (
                    f"the last tick {run_out.last_tick_age_s:.1f} s before, "
                    f"showing {run_out.last_done}"
                )
            blocks.append(
                f"hold at {run_out.done} of {self.total} ran out after "
                f"{run_out.waited_s:.1f} s: {run_out.ticks} ticks in the hold, "
                f"{ticked}\n{run_out.stacks}"
            )
        return "\n\n".join(blocks)

    def unseen(self, samples: list[Sample]) -> list[int]:
        """The counts the worker was held at that no tick drew as the scan's own: none."""
        drawn = {s.done for s in samples if s.running == "scan"}
        return [done for done in self.held if done not in drawn]

    def sampled(self, sample: Sample) -> None:
        """On the test's thread, after a tick: let the worker go on when the tick showed the count it is held at."""
        self._ticks += 1
        self._last_done = sample.done
        self._last_tick_at = time.monotonic()
        holding = self._holding
        if holding is not None and sample.done is not None and sample.done >= holding:
            self._holding = None
            self._release.set()

    def let_go(self) -> None:
        """End the hold and every later one: the press is over, or failed."""
        self._open = True
        self._holding = None
        self._release.set()


class OfflinePace:
    """Holds the worker at the start of each offline step until a tick has drawn it, so that what a test sees of a step shorter than a tick does not depend on where the ticks fall (#1105).

    ``cells`` and ``route`` last about 40 and 60 ms on the demo, and the loop of ``_press``
    ticks every 50 ms plus the tick: a tick falls in one of them by luck (one run in ten to
    thirty did not, on macOS, and a loop that ticks every 0.3 s misses them every time). The
    walk's claim, that the still line is drawn while a step that never drives the stand goes
    (m5 §30.15 D103), needs a tick in the step. The worker is paused inside ``_begin_tool``,
    **after** the real call: the page then names the tool as the activity that goes, and the
    tick that comes draws it on the going screen. It goes on when a tick has sampled
    ``running`` as that tool: no sleep, no retry, one event, bounded by ``_HOLD_S`` (FM-44),
    and ``let_go`` ends every hold for good, as ``ScanPace`` does. The pace holds an offline
    step (``OFFLINE_ACTIVITIES``) and nothing else, never on ``test_thread`` (the thread that
    ticks: a begin there would wait for a tick it cannot make), and every begin of such a
    step, not each name once. It has the surface ``_press`` asks of a pace (``sampled``,
    ``let_go``, ``ran_out``, ``run_out_words``).
    """

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, test_thread: int | None = None
    ) -> None:
        #: The offline steps the worker was held at, in order, and the ones whose hold ran
        #: out (``_HOLD_S``: no tick showed the step), with what each saw.
        self.held: list[str] = []
        self.ran_out: list[str] = []
        self.evidence: list[str] = []
        self._holding: str | None = None
        self._open = False
        self._release = threading.Event()
        self._test_thread = (
            threading.get_ident() if test_thread is None else test_thread
        )
        self._ticks = 0
        real = StandSession._begin_tool
        pace = self

        def paced(session: StandSession, tool: str, event: threading.Event) -> None:
            real(session, tool, event)
            pace._hold(tool)

        monkeypatch.setattr(StandSession, "_begin_tool", paced)

    def _hold(self, tool: str) -> None:
        """On the worker, after the page named ``tool`` as the activity that goes: wait for a tick to show it, when it is an offline step."""
        if (
            tool not in OFFLINE_ACTIVITIES
            or self._open
            or threading.get_ident() == self._test_thread
        ):
            return
        self.held.append(tool)
        self._release.clear()
        if self._open:
            # ``let_go`` came between the check above and the clear: its set is erased, and
            # nothing would end this hold before ``_HOLD_S`` (a press that failed).
            return
        # Read before ``_holding`` shows the hold: a tick that comes the moment it does is the
        # hold's, and must be counted as such.
        began = time.monotonic()
        ticks_then = self._ticks
        self._holding = tool
        try:
            if not self._release.wait(_HOLD_S):
                # The evidence is on record before the step's name: the loop that ticks reads
                # the name and then the report, and a name whose report is still being taken
                # would say the run-out with no stack.
                try:
                    self.evidence.append(self._run_out(tool, began, ticks_then))
                finally:
                    self.ran_out.append(tool)
        finally:
            self._holding = None

    def _run_out(self, tool: str, began: float, ticks_then: int) -> str:
        """On the worker, as a hold runs out: how long it waited, how many ticks came, and what the test's thread was doing."""
        now = time.monotonic()
        ticks = self._ticks - ticks_then
        try:
            stacks = _thread_stacks(self._test_thread)
        except Exception as error:
            # This runs inside the page's begin of the step: an exception would end the
            # recipe the test watches, and the stall would be said by nothing.
            stacks = f"the stacks could not be read: {type(error).__name__}: {error}"
        return (
            f"hold at {tool} ran out after {now - began:.1f} s: {ticks} ticks in the "
            f"hold\n{stacks}"
        )

    def sampled(self, sample: Sample) -> None:
        """On the test's thread, after a tick: let the worker go on when the tick showed the step it is held at."""
        self._ticks += 1
        holding = self._holding
        if holding is not None and sample.running == holding:
            self._holding = None
            self._release.set()

    def let_go(self) -> None:
        """End the hold and every later one: the press is over, or failed."""
        self._open = True
        self._holding = None
        self._release.set()

    def report(self) -> str:
        """What each hold that ran out saw, as text for an assertion's message; empty when none ran out."""
        return "\n\n".join(self.evidence)

    def run_out_words(self) -> str:
        """What the loop says when a hold ran out: the steps no tick showed, and what the report saw."""
        return f"no tick showed the step {self.ran_out}\n{self.report()}"


def _held_at(total: int) -> list[int]:
    """The counts the pace is to hold a scan of ``total`` fields at, spelled out so that the tests do not take them from the pace's own rule: the first twelve, the next to last and the last."""
    return [*range(1, 13), total - 1, total]


# The period of the loop's ticks in ``_press``: the value of the timed ``join`` it replaces, so the
# cadence of the ticks (and with it the load the page sees) does not change.
_TICK_S = 0.05


def _ended_after_a_tick_period(page: PlatePage) -> bool:
    """Sleep one tick period, then whether the worker has ended, without waiting on it.

    A timed ``Thread.join(0.05)`` did not return on Windows py3.14.10 until the worker it
    waited for ended (three failures with the same signature, #977; the one that has the
    stack waited fourteen minutes, see the Report of its first PR). The loop of ``_press``
    therefore paces itself with ``time.sleep`` and reads the end of the worker with
    ``join(0)``, which makes no wait on the thread (``StandSession.join`` checks its
    deadline before it joins: pinned in
    ``test_join_with_no_time_reads_the_worker_and_never_waits_on_it``). The order is the old
    one, wait then ask, so the first tick still comes one period after the press.
    """
    time.sleep(_TICK_S)
    return page.join(0)


def _press(
    view: ToolView,
    samples: list[Sample] | None = None,
    pace: ScanPace | OfflinePace | None = None,
) -> list[str]:
    """Press the one button and tick while the worker runs; the screens drawn, in order, with no repeat.

    A screen other than the going one that shows between two actions of the recipe is a
    flicker the operator would see: a button to press while the recipe still runs. The frame
    tick runs too, as the page's callback does, and ``samples`` receives what each tick showed;
    ``pace`` (which needs ``samples``) holds the scan's worker until a tick has sampled it, or
    an offline step's worker until a tick has shown the step, and is let go whatever way the
    press ends, the click's own tick included.
    """
    assert pace is None or samples is not None
    try:
        view.on_button()
        assert view.state is not None
        seen = [view.state.screen]
        deadline = time.monotonic() + WAIT_S
        while not _ended_after_a_tick_period(view.page):
            view.tick()
            view.frame_tick()
            assert view.state is not None
            if samples is not None:
                samples.append(_sample(view))
                if pace is not None:
                    pace.sampled(samples[-1])
                    # A hold that no tick ended says so at once, with its own words, and not
                    # after the deadline with the recipe's.
                    assert not pace.ran_out, pace.run_out_words()
            if view.state.screen != seen[-1]:
                seen.append(view.state.screen)
            assert time.monotonic() < deadline, "the recipe did not end"
    finally:
        if pace is not None:
            pace.let_go()
    # A loop whose thread was stuck in one call while a hold ran out made no tick after it, so
    # the assertion above was never reached: this is the stall of #977, said here with the
    # stacks the run-out took.
    assert pace is None or not pace.ran_out, pace.report()
    view.tick()
    assert view.state is not None
    if view.state.screen != seen[-1]:
        seen.append(view.state.screen)
    return seen


def _scan_frames(samples: list[Sample]) -> set[str]:
    """The scan's frames the going screen drew, by their titles (``scan B3_0005: ...``)."""
    return {
        s.title for s in samples if s.screen == "going" and s.title.startswith("scan ")
    }


def _scan_marks(samples: list[Sample]) -> list[int]:
    """The zoom's marks at each tick at which the scan ran."""
    return [s.marks for s in samples if s.running == "scan"]


def _marks_off_the_count(samples: list[Sample]) -> list[Sample]:
    """The ticks of the scan at which the zoom's marks were not the scan's count: the marks are drawn from the status the tick read (m5 §30.8 D17), so none."""
    return [
        s
        for s in samples
        if s.running == "scan" and s.done is not None and s.marks != s.done
    ]


def _still_line_off_its_rule(samples: list[Sample]) -> list[Sample]:
    """The ticks of the going screen at which the still line was not the rule's: drawn for a step that never drives the stand, and for none other (m5 §30.15 D103).

    Only the going screen draws it: the screen leaves ``going`` at the stamp of the question
    the recipe ends on, and ``status.running`` names the last step until the worker's own end
    clears it a moment later, so a tick of the choice screen can read ``route`` as running with
    no line, and that is no tick of the rule (``Sample(screen='choice', running='route',
    still='')`` on Windows py3.14, #1105). A tick with no activity going has no line to judge.
    """
    return [
        s
        for s in samples
        if s.screen == "going"
        and s.running is not None
        and (s.still == STILL_LINE) != (s.running in OFFLINE_ACTIVITIES)
    ]


#: The zoom is on the scan's well from the first field the scan reports (m5 §30.9 D25, #911).
#: It followed the stage's readback, which the status serves from a thread of its own and is a
#: field or two behind the scan's count (§30.8.1): the first fields were seen with the zoom on
#: a well the stage crossed on its way (#888 counted from the third field, #911 from the
#: first). The scan's own report is never late.
_SETTLED_DONE = 1


def _zoom_wells(samples: list[Sample]) -> list[str | None]:
    """The wells the zoom framed while the scan imaged its fields, in order, with no repeat."""
    wells: list[str | None] = []
    scanning = [
        s.framed
        for s in samples
        if s.running == "scan" and s.done is not None and s.done >= _SETTLED_DONE
    ]
    for framed in scanning:
        if not wells or wells[-1] != framed:
            wells.append(framed)
    return wells


def _tap(view: ToolView, well: str) -> None:
    drawing = plate_drawing(view.page.view(), label=None, frame_wells=())
    x_um, y_um = next(w for w in drawing.wells if w.name == well).center_um
    view.on_tap(SimpleNamespace(x=x_um, y=y_um))


def _report(done: int, total: int = 72, plugin: str = "scan") -> Progress:
    return Progress(plugin, done, total, f"B3_{done:04d}")


def _tick_that_showed(done: int | None) -> Sample:
    return Sample(
        screen="going",
        running="scan",
        done=done,
        marks=done or 0,
        framed=None,
        title="",
    )


def _hold_on_a_thread(pace: ScanPace, progress: Progress) -> threading.Thread:
    """``pace._hold`` as the scan's worker calls it, on a thread; returned once the worker is held or has gone on."""
    worker = threading.Thread(target=pace._hold, args=(progress,), daemon=True)
    worker.start()
    deadline = time.monotonic() + 10.0
    while worker.is_alive() and pace._holding != progress.done:
        assert time.monotonic() < deadline, "the worker neither held nor went on"
        time.sleep(0.001)
    return worker


def test_the_pace_holds_a_report_until_a_tick_has_sampled_a_count_at_least_as_far(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The rule that makes what a test sees independent of the tick's speed: a tick whose status
    # was read before the worker reached the report (a count behind, or none) lets nothing go.
    pace = ScanPace(monkeypatch)
    worker = _hold_on_a_thread(pace, _report(3))

    pace.sampled(_tick_that_showed(2))
    pace.sampled(_tick_that_showed(None))
    worker.join(0.3)
    assert worker.is_alive()

    pace.sampled(_tick_that_showed(3))
    worker.join(10.0)
    assert not worker.is_alive()
    assert pace.held == [3]
    assert pace.ran_out == []


def test_the_pace_holds_the_first_twelve_fields_and_the_last_two_of_a_scan_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pace = ScanPace(monkeypatch)

    for done in range(1, 73):
        worker = _hold_on_a_thread(pace, _report(done))
        if worker.is_alive():
            pace.sampled(_tick_that_showed(done))
        worker.join(10.0)
        assert not worker.is_alive()
    # The same count reported again (a message of the scan's own) is not held twice, and
    # another plugin's report is not held at all.
    _hold_on_a_thread(pace, _report(1)).join(10.0)
    _hold_on_a_thread(pace, _report(72, plugin="cells")).join(10.0)

    assert pace.held == _held_at(72)
    assert pace.total == 72


def test_a_hold_that_no_tick_ends_runs_out_and_is_said(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(f"{__name__}._HOLD_S", 0.05)
    pace = ScanPace(monkeypatch)

    worker = _hold_on_a_thread(pace, _report(5))
    worker.join(10.0)

    assert not worker.is_alive()
    assert pace.ran_out == [5]


def test_let_go_ends_the_hold_that_waits_and_every_later_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pace = ScanPace(monkeypatch)
    worker = _hold_on_a_thread(pace, _report(3))

    pace.let_go()
    worker.join(10.0)

    assert not worker.is_alive()
    assert pace.ran_out == []
    # Every later report goes by: the worker of a press that failed runs on to its end.
    _hold_on_a_thread(pace, _report(4)).join(10.0)
    assert pace.held == [3]


def test_a_let_go_that_comes_between_the_check_and_the_clear_is_not_lost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The windows reviewer's interleaving (#941): ``let_go`` sets the event after the worker
    # checked that the pace was open and before it cleared the event, and the clear would
    # erase the set. Forced here by a clear that lets go first.
    pace = ScanPace(monkeypatch)

    class LetGoThenClear(threading.Event):
        def clear(self) -> None:
            pace.let_go()
            super().clear()

    pace._release = LetGoThenClear()
    worker = threading.Thread(target=pace._hold, args=(_report(3),), daemon=True)
    worker.start()
    worker.join(10.0)

    assert not worker.is_alive()


def _blocked_in_a_tick(
    entered: threading.Event, release: threading.Event, levels: int = 0
) -> None:
    """A stand-in for the test's thread stuck in a call of a tick, ``2 * levels`` frames below its first: it waits until the test frees it."""
    if levels:
        _a_frame_below(entered, release, levels - 1)
        return
    entered.set()
    release.wait(30.0)


def _a_frame_below(
    entered: threading.Event, release: threading.Event, levels: int
) -> None:
    # Two functions that call each other, not one that calls itself: a traceback prints a
    # run of the same line once and says "repeated", and the frames would not be counted.
    _blocked_in_a_tick(entered, release, levels)


class _RunsOutOnDemand(threading.Event):
    """A release event whose wait ends, unreleased, when the test says so, so that the ticks that fall in a hold are counted with no timeout to race them."""

    def __init__(self) -> None:
        super().__init__()
        self.waiting = threading.Event()
        self.now = threading.Event()

    def wait(self, timeout: float | None = None) -> bool:
        self.waiting.set()
        self.now.wait(10.0)
        return False


def test_a_hold_that_runs_out_records_the_stack_of_the_thread_that_made_the_pace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The stall of #977 is a call of the test's thread that does not return, so the worker
    # that runs out names where that thread is. Here the "test's thread" is a helper blocked in
    # a function with a name to look for; its name sorts last, so a report that lists it first
    # does so because it is the pace's thread and not by luck. It is thirteen frames deep (seven
    # of them ``_blocked_in_a_tick``), more than the eight of the others: the call that blocks
    # in a real stall is below pytest's and ``_press``'s frames, and a dump of the innermost
    # eight would show three of the seven.
    monkeypatch.setattr(f"{__name__}._HOLD_S", 0.05)
    entered = threading.Event()
    release = threading.Event()
    blocked = threading.Thread(
        target=_blocked_in_a_tick,
        args=(entered, release, 6),
        name="zzz-the-blocked-thread",
        daemon=True,
    )
    blocked.start()
    try:
        assert entered.wait(10.0)
        assert blocked.ident is not None
        pace = ScanPace(monkeypatch, test_thread=blocked.ident)

        worker = _hold_on_a_thread(pace, _report(5))
        worker.join(10.0)
        assert not worker.is_alive()
    finally:
        release.set()
        blocked.join(10.0)
    assert not blocked.is_alive()

    assert pace.ran_out == [5]
    (run_out,) = pace.evidence
    assert (run_out.ticks, run_out.last_tick_age_s, run_out.last_done) == (
        0,
        None,
        None,
    )
    report = pace.report()
    assert report.count("in _blocked_in_a_tick") == 7
    assert "no tick before it" in report
    headers = re.findall(r"^thread '([^']*)'(.*)$", report, re.MULTILINE)
    assert len(headers) > 1
    assert headers[0] == ("zzz-the-blocked-thread", " (the test's thread)")
    assert all("test's thread" not in marked for _, marked in headers[1:])


def test_a_run_out_counts_the_ticks_of_its_own_hold_and_names_the_last_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    began = time.monotonic()
    pace = ScanPace(monkeypatch)
    wait = _RunsOutOnDemand()
    pace._release = wait
    # Five ticks before any hold: they are not the hold's.
    for _ in range(5):
        pace.sampled(_tick_that_showed(3))

    worker = _hold_on_a_thread(pace, _report(71))
    # Two ticks in the hold, both below its count: neither lets the worker go.
    pace.sampled(_tick_that_showed(70))
    pace.sampled(_tick_that_showed(70))
    assert wait.waiting.wait(10.0)
    wait.now.set()
    worker.join(10.0)
    ended = time.monotonic()
    assert not worker.is_alive()

    assert pace.ran_out == [71]
    (run_out,) = pace.evidence
    assert run_out.done == 71
    assert run_out.ticks == 2
    assert run_out.last_done == 70
    assert run_out.last_tick_age_s is not None
    assert 0 <= run_out.last_tick_age_s <= run_out.waited_s
    # The wait is the hold's own, from its start: it cannot be longer than the test.
    assert run_out.waited_s <= ended - began
    report = pace.report()
    assert "hold at 71 of 72" in report
    assert "2 ticks in the hold" in report
    assert "showing 70" in report


def test_a_hold_that_a_tick_ends_leaves_no_evidence_and_an_empty_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The control of the two above: a report that is empty because nothing ran out, not
    # because the instrument reads nothing.
    pace = ScanPace(monkeypatch)
    worker = _hold_on_a_thread(pace, _report(3))

    pace.sampled(_tick_that_showed(3))
    worker.join(10.0)

    assert not worker.is_alive()
    assert pace.held == [3]
    assert pace.ran_out == []
    assert pace.evidence == []
    assert pace.report() == ""


def test_a_stack_that_cannot_be_read_is_said_as_text_and_the_run_out_is_still_recorded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The dump runs on the scan's worker, inside the page's progress report: an exception there
    # would end the scan the test is watching, and say nothing of the stall.
    def unreadable(watched: int) -> str:
        raise RuntimeError("no frames for you")

    monkeypatch.setattr(f"{__name__}._HOLD_S", 0.05)
    monkeypatch.setattr(f"{__name__}._thread_stacks", unreadable)
    pace = ScanPace(monkeypatch)

    worker = _hold_on_a_thread(pace, _report(5))
    worker.join(10.0)

    assert not worker.is_alive()
    assert pace.ran_out == [5]
    (run_out,) = pace.evidence
    assert run_out.stacks.startswith(
        "the stacks could not be read: RuntimeError: no frames for you"
    )


def test_a_run_out_is_on_record_even_when_its_evidence_cannot_be_built(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The guard of the dump keeps this from happening; this is the net under it: whatever the
    # evidence does, the count of the run-out is on record, since the assertions read it.
    def broken(self: ScanPace, done: int, began: float, ticks_then: int) -> RunOut:
        raise RuntimeError("no evidence for you")

    monkeypatch.setattr(ScanPace, "_run_out", broken)
    monkeypatch.setattr(f"{__name__}._HOLD_S", 0.05)
    pace = ScanPace(monkeypatch)

    def hold() -> None:
        # The error is the instrument's own bug: it is not the thing this test asserts on, and
        # a thread that ends on it would be a warning of pytest's.
        with contextlib.suppress(RuntimeError):
            pace._hold(_report(5))

    worker = threading.Thread(target=hold, daemon=True)
    worker.start()
    worker.join(10.0)

    assert not worker.is_alive()
    assert pace.ran_out == [5]
    assert pace.evidence == []


def _a_view(join: Callable[[float], bool]) -> Any:
    """What ``_press`` asks of a view, with the page's ``join`` the test gives: no tick draws anything."""
    return SimpleNamespace(
        on_button=lambda: None,
        state=SimpleNamespace(screen="going"),
        page=SimpleNamespace(join=join),
        tick=lambda: None,
        frame_tick=lambda: None,
    )


def _a_view_whose_first_join_runs_a_hold_out(pace: ScanPace, *, answer: bool) -> Any:
    """The stalled press's shape: the test's thread sits in its first ``join`` while a hold runs out, and ``join`` then answers ``answer`` (``True``: the recipe ended, so the loop never ticks again)."""
    calls: list[int] = []

    def join(timeout: float) -> bool:
        calls.append(1)
        if len(calls) > 1:
            return True
        worker = _hold_on_a_thread(pace, _report(5))
        worker.join(10.0)
        assert not worker.is_alive()
        return answer

    return _a_view(join)


def test_a_press_whose_loop_made_no_tick_while_a_hold_ran_out_fails_with_the_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The stall of #977: one call of the test's thread lasts the recipe's whole end, so the loop's
    # own assertion is never reached. The press says it on its way out, and with the stacks.
    monkeypatch.setattr(f"{__name__}._HOLD_S", 0.05)
    pace = ScanPace(monkeypatch)
    view = _a_view_whose_first_join_runs_a_hold_out(pace, answer=True)

    with pytest.raises(AssertionError) as raised:
        _press(view, [], pace)

    assert "hold at 5" in str(raised.value)
    assert "0 ticks in the hold" in str(raised.value)
    # The pace was made on this thread, as the two tests that use it make it: its stack is the
    # one the report marks and goes deep into.
    me = threading.current_thread().name
    assert f"thread '{me}' (the test's thread)" in str(raised.value)


def test_a_run_out_whose_stacks_are_still_being_read_is_not_reported_without_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The loop keeps ticking while the worker reads the stacks of a run-out (a cold read of the
    # source files on a loaded runner takes longer than an iteration). The count must not show
    # before the evidence does, or the message of the in-loop assertion says the count and no
    # stack (#977, the case where the ticks kept coming).
    dump_started = threading.Event()
    proceed = threading.Event()

    def slow_dump(watched: int) -> str:
        dump_started.set()
        proceed.wait(10.0)
        return "the stacks"

    monkeypatch.setattr(f"{__name__}._HOLD_S", 0.05)
    monkeypatch.setattr(f"{__name__}._thread_stacks", slow_dump)
    monkeypatch.setattr(f"{__name__}._sample", lambda view: _tick_that_showed(None))
    pace = ScanPace(monkeypatch)
    workers: list[threading.Thread] = []

    def join(timeout: float) -> bool:
        if not workers:
            worker = threading.Thread(
                target=pace._hold, args=(_report(5),), daemon=True
            )
            workers.append(worker)
            worker.start()
            # The loop's first tick comes while the dump is being read.
            assert dump_started.wait(10.0)
        else:
            proceed.set()
            workers[0].join(10.0)
            assert not workers[0].is_alive()
        return False

    try:
        with pytest.raises(AssertionError) as raised:
            _press(_a_view(join), [], pace)
    finally:
        proceed.set()

    assert "no tick drew the count of [5]" in str(raised.value)
    assert "hold at 5" in str(raised.value)
    assert "the stacks" in str(raised.value)


def test_a_press_whose_loop_ticked_after_a_hold_ran_out_fails_with_the_count_and_the_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(f"{__name__}._HOLD_S", 0.05)
    monkeypatch.setattr(f"{__name__}._sample", lambda view: _tick_that_showed(None))
    pace = ScanPace(monkeypatch)
    view = _a_view_whose_first_join_runs_a_hold_out(pace, answer=False)

    with pytest.raises(AssertionError) as raised:
        _press(view, [], pace)

    assert "no tick drew the count of [5]" in str(raised.value)
    assert "hold at 5" in str(raised.value)


def test_a_press_paces_its_ticks_with_a_sleep_and_only_reads_the_end_of_the_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The stall of #977 was one timed ``Thread.join`` that did not return until the worker
    # ended. The loop no longer waits on the thread at all: it sleeps one tick period and asks
    # ``join(0)``, which reads the worker's end and waits on nothing (the production half is
    # pinned in tests/unit/test_plate_page_controller.py).
    events: list[str] = []
    joins: list[float] = []
    sleeps: list[float] = []
    answers = iter([False, False, True])

    def join(timeout: float) -> bool:
        events.append("join")
        joins.append(timeout)
        return next(answers)

    def sleep(seconds: float) -> None:
        events.append("sleep")
        sleeps.append(seconds)

    view = _a_view(join)
    view.tick = lambda: events.append("tick")
    # The period is the old wait's: a faster loop calls the page's ``tick`` and ``frame_tick``
    # (Panel and Bokeh code) more often than before, and the proof of the fix is made at the
    # old cadence. Read before the patch below.
    assert _TICK_S == 0.05
    # Read before the patch below: the module's ``time`` is the stub afterwards.
    real_monotonic = time.monotonic
    # Not the default 0.05: a period written as a literal in the helper must fail here.
    monkeypatch.setattr(f"{__name__}._TICK_S", 0.0125)
    # The module's name, not the shared ``time.sleep``: other threads sleep on that one (FM-44).
    monkeypatch.setattr(
        f"{__name__}.time", SimpleNamespace(sleep=sleep, monotonic=real_monotonic)
    )

    assert _press(view) == ["going"]

    assert joins == [0, 0, 0]
    assert sleeps == [0.0125] * 3
    # Sleep, ask, tick; the last tick is the one after the loop.
    assert events == ["sleep", "join", "tick"] * 3


def test_a_press_with_no_pace_or_a_pace_that_held_cleanly_returns_its_screens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The controls of the two above: the assertion that says a stall is silent on a press that
    # had none.
    view = _a_view(lambda timeout: True)

    assert _press(view) == ["going"]
    assert _press(view, [], ScanPace(monkeypatch)) == ["going"]
    assert _press(view, [], OfflinePace(monkeypatch)) == ["going"]


# --- the pace of the offline steps and the rule of the still line (#1105) -------------------


def _tick_of(running: str | None, screen: str = "going", still: str = "") -> Sample:
    """What a tick showed: the activity the status named, on which screen, and the still line drawn."""
    return Sample(
        screen=screen,
        running=running,
        done=None,
        marks=0,
        framed=None,
        title="",
        still=still,
    )


def _begin_on_a_thread(pace: OfflinePace, tool: str) -> threading.Thread:
    """``pace._hold`` as the worker calls it after the page began ``tool``, on a thread; returned once the worker is held or has gone on."""
    worker = threading.Thread(target=pace._hold, args=(tool,), daemon=True)
    worker.start()
    deadline = time.monotonic() + 10.0
    while worker.is_alive() and pace._holding != tool:
        assert time.monotonic() < deadline, "the worker neither held nor went on"
        time.sleep(0.001)
    return worker


def test_the_offline_pace_holds_the_worker_at_an_offline_step_until_a_tick_showed_that_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # What makes the claim independent of the ticks' luck: a tick whose status was read before
    # the step began (the step before's, or none), or in another offline step, lets nothing go.
    pace = OfflinePace(monkeypatch)
    worker = _begin_on_a_thread(pace, "cells")

    pace.sampled(_tick_of("objective-shift"))
    pace.sampled(_tick_of(None))
    pace.sampled(_tick_of("route"))
    # Read, not waited for: nothing of the three ticks ended the hold (FM-367).
    assert pace._holding == "cells"
    assert not pace._release.is_set()
    assert worker.is_alive()

    pace.sampled(_tick_of("cells"))
    worker.join(10.0)
    assert not worker.is_alive()
    assert pace.held == ["cells"]
    assert pace.ran_out == []


def test_the_offline_pace_begins_the_step_before_it_holds_so_that_a_tick_can_see_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A hold placed before the page's own begin would wait for a tick that cannot show a step
    # the page does not yet name as the activity that goes.
    begun: list[tuple[Any, str, threading.Event]] = []
    monkeypatch.setattr(
        StandSession,
        "_begin_tool",
        lambda session, tool, event: begun.append((session, tool, event)),
    )
    pace = OfflinePace(monkeypatch)
    session, event = object(), threading.Event()
    worker = threading.Thread(
        target=StandSession._begin_tool, args=(session, "route", event), daemon=True
    )
    worker.start()
    try:
        deadline = time.monotonic() + 10.0
        while pace._holding != "route":
            assert time.monotonic() < deadline, "the worker was never held"
            time.sleep(0.001)
        assert begun == [(session, "route", event)]
    finally:
        pace.let_go()
        worker.join(10.0)
    assert not worker.is_alive()


def test_the_offline_pace_holds_an_offline_step_only_and_never_on_the_test_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Short, so that a hold the pace should not make ends the test by its own run-out, and
    # long enough that a stall of the test's thread does not end a hold it should make
    # (10 s against a stall of 2 s): only a failing test pays it.
    monkeypatch.setattr(f"{__name__}._HOLD_S", 10.0)
    pace = OfflinePace(monkeypatch)
    for tool in (
        "scan",
        "camera-calibration",
        "objective-shift",
        "goto-well",
        "turn map",
    ):
        _begin_on_a_thread(pace, tool).join(10.0)
    assert pace.held == []

    steps = sorted(OFFLINE_ACTIVITIES)
    assert steps == ["cells", "density", "nis-export", "route"]
    for tool in steps:
        worker = _begin_on_a_thread(pace, tool)
        assert worker.is_alive()
        pace.sampled(_tick_of(tool))
        worker.join(10.0)
        assert not worker.is_alive()
    assert pace.held == steps

    # The thread that ticks: a begin there returns at once and holds nothing.
    pace._hold("cells")
    assert pace.held == steps
    assert pace.ran_out == []


def test_an_offline_hold_that_no_tick_ends_runs_out_and_is_said(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(f"{__name__}._HOLD_S", 0.05)
    pace = OfflinePace(monkeypatch)

    _begin_on_a_thread(pace, "route").join(10.0)

    assert pace.ran_out == ["route"]
    assert "hold at route ran out" in pace.report()
    assert "0 ticks in the hold" in pace.report()
    me = threading.current_thread().name
    assert f"thread '{me}' (the test's thread)" in pace.report()
    assert "no tick showed the step ['route']" in pace.run_out_words()


def test_a_run_out_counts_the_ticks_of_its_own_hold_and_not_those_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The hold ends when the test says so, with no timeout to race the two ticks (FM-44).
    pace = OfflinePace(monkeypatch)
    wait = _RunsOutOnDemand()
    pace._release = wait
    # A tick before any hold is not the hold's.
    pace.sampled(_tick_of("objective-shift"))
    worker = _begin_on_a_thread(pace, "cells")
    pace.sampled(_tick_of("objective-shift"))
    pace.sampled(_tick_of(None))
    assert wait.waiting.wait(10.0)
    wait.now.set()
    worker.join(10.0)

    assert not worker.is_alive()
    assert pace.ran_out == ["cells"]
    assert "2 ticks in the hold" in pace.report()


def test_every_begin_of_an_offline_step_is_held_and_not_each_name_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A step begun twice in a press (a try again, a resume) is drawn twice, or the second is
    # seen by the luck of the ticks again.
    pace = OfflinePace(monkeypatch)
    for _ in range(2):
        worker = _begin_on_a_thread(pace, "route")
        assert worker.is_alive()
        pace.sampled(_tick_of("route"))
        worker.join(10.0)
        assert not worker.is_alive()

    assert pace.held == ["route", "route"]


def test_a_press_that_raises_while_an_offline_step_is_held_lets_the_worker_go(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The page's ``close()`` waits for a worker: one left held would keep the test for _HOLD_S
    # at each offline step. ``_press`` lets the pace go whatever way it ends.
    pace = OfflinePace(monkeypatch)
    workers: list[threading.Thread] = []

    def join(timeout: float) -> bool:
        if not workers:
            workers.append(_begin_on_a_thread(pace, "route"))
        return False

    def failing_tick() -> None:
        raise RuntimeError("the tick failed")

    view = _a_view(join)
    view.tick = failing_tick

    try:
        with pytest.raises(RuntimeError, match="the tick failed"):
            _press(view, [], pace)
        assert pace._open
        workers[0].join(10.0)
        assert not workers[0].is_alive()
    finally:
        pace.let_go()


def test_an_offline_run_out_whose_stacks_are_still_being_read_is_not_reported_without_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # ``ScanPace``'s case (#977): the loop keeps ticking while the worker reads the stacks of a
    # run-out, and the step's name must not show before the evidence does.
    dump_started = threading.Event()
    proceed = threading.Event()

    def slow_dump(watched: int) -> str:
        dump_started.set()
        proceed.wait(10.0)
        return "the stacks"

    monkeypatch.setattr(f"{__name__}._HOLD_S", 0.05)
    monkeypatch.setattr(f"{__name__}._thread_stacks", slow_dump)
    monkeypatch.setattr(f"{__name__}._sample", lambda view: _tick_of(None))
    pace = OfflinePace(monkeypatch)
    workers: list[threading.Thread] = []

    def join(timeout: float) -> bool:
        if not workers:
            worker = threading.Thread(target=pace._hold, args=("route",), daemon=True)
            workers.append(worker)
            worker.start()
            # The loop's first tick comes while the dump is being read.
            assert dump_started.wait(10.0)
        else:
            proceed.set()
            workers[0].join(10.0)
            assert not workers[0].is_alive()
        return False

    try:
        with pytest.raises(AssertionError) as raised:
            _press(_a_view(join), [], pace)
    finally:
        proceed.set()

    assert "no tick showed the step ['route']" in str(raised.value)
    assert "hold at route ran out" in str(raised.value)
    assert "the stacks" in str(raised.value)


def test_an_offline_stack_that_cannot_be_read_is_said_as_text_and_the_run_out_is_still_recorded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(watched: int) -> str:
        raise OSError("no frames")

    monkeypatch.setattr(f"{__name__}._HOLD_S", 0.05)
    monkeypatch.setattr(f"{__name__}._thread_stacks", broken)
    pace = OfflinePace(monkeypatch)

    _begin_on_a_thread(pace, "route").join(10.0)

    assert pace.ran_out == ["route"]
    assert "the stacks could not be read: OSError: no frames" in pace.report()


def test_let_go_ends_an_offline_hold_and_every_later_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pace = OfflinePace(monkeypatch)
    worker = _begin_on_a_thread(pace, "route")

    pace.let_go()
    worker.join(10.0)

    assert not worker.is_alive()
    assert pace.ran_out == []
    # Every later begin goes by: the worker of a press that failed runs on to its end.
    _begin_on_a_thread(pace, "cells").join(10.0)
    assert pace.held == ["route"]


def test_a_let_go_between_the_check_and_the_clear_of_an_offline_hold_is_not_lost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # ``ScanPace``'s interleaving (#941), forced the same way: ``let_go`` sets the event after the
    # worker checked that the pace was open and before it cleared the event.
    pace = OfflinePace(monkeypatch)

    class LetGoThenClear(threading.Event):
        def clear(self) -> None:
            pace.let_go()
            super().clear()

    pace._release = LetGoThenClear()
    worker = threading.Thread(target=pace._hold, args=("route",), daemon=True)
    worker.start()
    worker.join(10.0)

    assert not worker.is_alive()


def _a_view_whose_first_join_holds_an_offline_step_out(
    pace: OfflinePace, *, answer: bool
) -> Any:
    """The stalled press's shape with an offline step: the test's thread sits in its first ``join`` while a hold at ``route`` runs out, and ``join`` then answers ``answer``."""
    calls: list[int] = []

    def join(timeout: float) -> bool:
        calls.append(1)
        if len(calls) > 1:
            return True
        _begin_on_a_thread(pace, "route").join(10.0)
        return answer

    return _a_view(join)


def test_a_press_whose_loop_made_no_tick_while_an_offline_hold_ran_out_fails_with_the_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(f"{__name__}._HOLD_S", 0.05)
    pace = OfflinePace(monkeypatch)
    view = _a_view_whose_first_join_holds_an_offline_step_out(pace, answer=True)

    with pytest.raises(AssertionError) as raised:
        _press(view, [], pace)

    assert "hold at route ran out" in str(raised.value)
    assert "0 ticks in the hold" in str(raised.value)


def test_a_press_whose_loop_ticked_after_an_offline_hold_ran_out_fails_with_the_step_and_the_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(f"{__name__}._HOLD_S", 0.05)
    monkeypatch.setattr(f"{__name__}._sample", lambda view: _tick_of(None))
    pace = OfflinePace(monkeypatch)
    view = _a_view_whose_first_join_holds_an_offline_step_out(pace, answer=False)

    with pytest.raises(AssertionError) as raised:
        _press(view, [], pace)

    assert "no tick showed the step ['route']" in str(raised.value)
    assert "hold at route ran out" in str(raised.value)


def test_the_still_line_rule_is_read_on_the_going_screen_only() -> None:
    # The second form of #1105, as the Windows py3.14 run of #1137 drew it: the choice screen,
    # the question's stamp already read, and the status still naming the last step.
    boundary = Sample(
        screen="choice",
        running="route",
        done=None,
        marks=72,
        framed="B2",
        title="B3: the choice at 800 um",
        right="Well",
        chip="smc is waiting for you",
        still="",
        bar=100,
        words="",
    )

    assert _still_line_off_its_rule([boundary]) == []
    # The same activity on the going screen with no line is the rule broken.
    assert _still_line_off_its_rule([replace(boundary, screen="going")]) == [
        replace(boundary, screen="going")
    ]


def test_the_still_line_rule_refuses_a_line_on_a_step_that_drives_the_stand_and_a_missing_one_on_an_offline_step() -> (
    None
):
    drawn = [_tick_of(tool, still=STILL_LINE) for tool in sorted(OFFLINE_ACTIVITIES)]
    absent = [_tick_of(tool) for tool in ("scan", "objective-shift", "Run the recipe")]
    # A tick with no activity going has no line to judge, drawn or not.
    idle = [_tick_of(None), _tick_of(None, still=STILL_LINE)]
    assert _still_line_off_its_rule([*drawn, *absent, *idle]) == []

    wrong_line = _tick_of("scan", still=STILL_LINE)
    no_line = _tick_of("cells")
    assert _still_line_off_its_rule([wrong_line, *drawn, no_line]) == [
        wrong_line,
        no_line,
    ]


def _shows(view: ToolView, parts: AskText) -> None:
    """The request card draws ``parts`` as the operator reads them: the headline, the steps numbered, the press, the why (m5 §30.15 D99)."""
    panel = view.state_panel
    assert panel.panel.visible
    assert panel.headline.object == parts.headline
    assert panel.steps.object == "\n".join(
        f"{n}. {step[:1].upper()}{step[1:]}" for n, step in enumerate(parts.steps, 1)
    )
    assert panel.press.object == f'{len(parts.steps) + 1}. Press "{view.button.label}"'
    assert panel.why.object == (f"Why: {parts.why}" if parts.why else "")
    # What the operator no longer reads: the question as one sentence with "then go on".
    assert view.lead.object == ""


def test_the_tool_walks_the_recipe_with_five_answers_and_a_link_to_the_nis_list(
    make_page: Callable[..., PlatePage], monkeypatch: pytest.MonkeyPatch
) -> None:
    page = make_page()
    view = ToolView(page)
    view.tick()
    assert view.button.label == LABEL_CONNECT
    assert view.state is not None
    assert view.state.screen == "plate"
    # The closed stand asks the operator to connect: the one word is *waiting* (m5 §30.15 D98).
    assert view.mode_chip.object == MODE_WORDS["waiting"]

    # 1. The stand is closed: the first press runs the recipe's own first step, which opens
    # it, and the recipe asks for the plate.
    assert _press(view) == ["going", "plate"]
    assert page.connected
    assert view.mode_chip.object == MODE_WORDS["waiting"]
    assert view.button.label == LABEL_PLATE_ON
    _shows(
        view,
        ASK_PLATE_ON.format(
            turns=f"turns to {TEN} and later to {FORTY}, turning between {TEN} and "
            f"{FORTY} to measure the shift between them"
        ),
    )
    # No well is chosen: the press says so and runs nothing.
    assert view.button.disabled
    view.on_button()
    assert view.message.object == NO_WELLS_YET
    assert not page.status().running

    # 2. The wells are tapped on the map. The profile's [sample] names the plate, so it is
    # not the page's placeholder (a stand with no [sample] makes the operator name it).
    assert page.plate_chosen
    _tap(view, "B2")
    _tap(view, "B3")
    assert page.selection == ("B2", "B3")
    assert not view.button.disabled
    assert _press(view) == ["going", "focus"]
    assert view.state is not None
    assert view.state.ask == "focus-map"
    assert view.button.label == LABEL_FOCUSED
    _shows(view, ASK_FOCUS_MAP.format(well="B2", map=TEN))
    assert view.lock_button.visible
    assert view.right.visible
    assert view.layout.visible

    # 3. The operator locks the autofocus by hand (the screen's button) and goes on: the
    # registration and B3's plane, measured at B2's offset, which the operator confirms in B3
    # with the lock button at hand (m5 §30.13 D61, D63).
    view.lock_button.clicks += 1
    assert page.join(WAIT_S), "the engage did not end"
    assert _press(view) == ["going", "focus"]
    assert view.state is not None
    assert view.state.ask == "well-plane B3"
    assert view.button.label == LABEL_FOCUSED
    _shows(view, CONFIRM_PLANE.format(well="B3", map=TEN, dz="+0.0", first="B2"))
    assert view.lock_button.visible
    # 3 bis. The map, then the turn to the scan objective and the question of its focus in the
    # first well (m5 §30.14 D71), with no lock button: the lock is the map's.
    assert _press(view) == ["going", "focus"]
    assert view.state is not None
    assert view.state.ask == "focus-scan"
    assert view.button.label == LABEL_FOCUSED
    _shows(view, ASK_FOCUS_SCAN.format(well="B2", scan=FORTY))
    assert not view.lock_button.visible
    # 3 ter. The focus at the scan objective is answered: the check, the shift, the objects and
    # the fields, and the one question left is the choice of the fields (m5 §34).
    samples: list[Sample] = []
    offline = OfflinePace(monkeypatch)
    assert _press(view, samples, offline) == ["going", "choice"]
    # The still line is drawn for the steps that never drive the stand and for none other
    # (m5 §30.15 D103): a stage that moves needs no such claim, and one that does not needs it.
    assert _still_line_off_its_rule(samples) == []
    # The walk saw each offline step go, and the line drawn while it did. The steps last tens of
    # milliseconds on the demo (cells about 40, route about 60), shorter than a tick, so the pace
    # held the worker at the start of each until a tick showed it: no tick that fell elsewhere
    # can take the claim away, and the loop above could hold for any rule without them. The
    # steps are spelled out, not read from the pace's own rule (#1105).
    assert offline.held == ["cells", "route"]
    for step in offline.held:
        assert [
            s
            for s in samples
            if s.screen == "going" and s.running == step and s.still == STILL_LINE
        ], (step, samples)
    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("choice", "choice")
    assert view.choice_button.label == LABEL_SAVE_LIST
    assert not view.choice_button.disabled
    assert view.choice_column.visible
    assert not view.left.visible
    # 4. The list is written from the choice as it stands, and the screen is done.
    assert _press(view) == ["going", "done"]
    doc = RunDocument.load(page.run_doc)
    exported: Any = doc.stages["nis-export"].result
    assert exported is not None
    # smc scans nothing at the 40x: the one scan is the map's.
    assert doc.stages["scan"].params["autofocus"] == "required"
    assert not view.button.visible
    assert view.mode_chip.object == MODE_WORDS["done"]
    assert not view.state_panel.panel.visible
    assert view.done_line.object.startswith("Done in ")
    # Each answer is one operator action in ``timeline_summary``: the plate's, the two focuses',
    # B3's plane and the choice's, the press of *Save* (m5 §34, §30.14, §30.13).
    assert view.done_line.object.endswith(" min, 5 operator actions.")
    # What the list does not carry, under the time (D57): the shift was measured.
    assert view.done_notes.object == NO_Z.format(scan=FORTY)
    assert 'href="/run-files/' in view.done_link.object
    assert str(exported["file"]) in view.done_link.object
    assert view.message.object == ""

    # 5. The next plate (#858): the done screen's own button makes the next run document, the
    # stand stays held with the kept calibrations, and the plate's question is on the screen.
    old = page.run_doc
    served = Path(str(exported["file"])).as_posix()
    assert page.run_file(served) == (old.parent / served).resolve()
    assert view.new_plate_button.label == LABEL_NEW_PLATE
    first_plate = old.read_bytes()

    view.new_plate_button.clicks += 1
    assert page.join(WAIT_S), "the recipe did not stop at the new plate's question"
    view.tick()

    new = old.parent / f"plate-{DAY.isoformat()}-1" / "run.json"
    assert page.run_doc == new
    assert page.connected
    assert old.read_bytes() == first_plate
    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("plate", "plate-on")
    _shows(
        view,
        ASK_PLATE_ON.format(
            turns=f"turns to {TEN} and later to {FORTY}, turning between {TEN} and "
            f"{FORTY} to measure the shift between them"
        ),
    )
    assert view.wells_line.object == "No well chosen yet."
    # The last plate's list is not served for this one, and its map is not this plate's.
    assert page.run_file(served) is None
    assert page.kept_focus_map() is None
    # One press, with a well tapped, reaches the map's focus question at the map objective on
    # the new document: the kept calibrations stand, nothing of the stand is measured again.
    _tap(view, "B2")
    assert _press(view) == ["going", "focus"]
    assert view.state.ask == "focus-map"
    _shows(view, ASK_FOCUS_MAP.format(well="B2", map=TEN))
    assert page.connected
    assert "camera-calibration" not in RunDocument.load(new).stages
    assert old.read_bytes() == first_plate


def _events(page: PlatePage) -> list[RecipeEvent]:
    timeline = RunDocument.load(page.run_doc).recipe
    assert timeline is not None
    return list(timeline.events)


def _to_the_lock_at_the_ten(view: ToolView) -> None:
    """The tool's first two presses and the operator's lock: the next press registers the plate and maps it."""
    assert _press(view) == ["going", "plate"]
    _tap(view, "B2")
    _tap(view, "B3")
    assert _press(view) == ["going", "focus"]
    view.lock_button.clicks += 1
    assert view.page.join(WAIT_S), "the engage did not end"


def _to_b3s_plane(view: ToolView) -> None:
    """The press after the lock: the registration and B3's plane, to its confirmation; the next press maps (#926)."""
    assert _press(view) == ["going", "focus"]
    assert view.state is not None
    assert view.state.ask == "well-plane B3"


def test_the_going_screen_of_the_maps_scan_draws_its_frames_marks_its_fields_and_frames_its_wells(
    make_page: Callable[..., PlatePage], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The owner after session 9 (#888): "during the scan we do not see the images; it should
    # zoom on the well in question; the scanned tiles do not appear as done during the scan".
    page = make_page()
    view = ToolView(page)
    view.tick()
    _to_the_lock_at_the_ten(view)
    _to_b3s_plane(view)
    samples: list[Sample] = []
    # The scan lasts about 7 s on the demo, a few ticks of a loaded runner: the pace holds the
    # worker at its first fields and its last two until a tick has drawn them (#941).
    pace = ScanPace(monkeypatch)

    # The press runs to the question of the scan objective's focus, after the map (m5 §30.14).
    assert _press(view, samples, pace) == ["going", "focus"]

    assert pace.total is not None
    assert pace.held == _held_at(pace.total)
    assert pace.ran_out == [], pace.report()
    assert pace.unseen(samples) == []
    assert len(_scan_frames(samples)) > 10
    marks = _scan_marks(samples)
    # The count only grows while the scan runs, step by step, to the plan's last field (72).
    assert marks == sorted(marks)
    assert len(set(marks)) >= 5
    assert _marks_off_the_count(samples) == []
    assert pace.total >= 60
    assert max(marks) == pace.total
    # The zoom is on the well of the fields the ticks drew: B3 first (the scan's order), then
    # B2. The held worker gives the stage's readback time to settle, so the readback's lag
    # behind the scan's count (#911) is pinned by the walk, whose long scan the pace does not
    # hold between its reports, and by the unit test of ``progress_field``, not by this test.
    assert _zoom_wells(samples) == ["B3", "B2"]
    # The working panel (m5 §30.15 D98, D103): the chip says *working* at every tick of the going
    # screen, the words count the fields as the scan reports them over a bar that fills, and no
    # still line is drawn: the stage moves, and the zoom and the images are the sign of it.
    going = [s for s in samples if s.screen == "going"]
    assert going
    assert {s.chip for s in going} == {MODE_WORDS["working"]}
    counted = [s for s in samples if s.running == "scan" and s.done]
    assert counted
    for sampled in counted:
        found = re.match(r"^(\d+) of (\d+): ", sampled.words)
        assert found is not None, sampled
        assert int(found.group(1)) == sampled.done, sampled
        assert 0 <= sampled.bar <= 100, sampled
        assert sampled.still == "", sampled
    bars = [s.bar for s in counted]
    assert bars == sorted(bars)
    assert bars[-1] > bars[0]


def test_a_stop_in_the_maps_scan_is_the_ended_screen_and_try_again_continues_the_scan_after_resume(
    make_page: Callable[..., PlatePage], monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §28.10 D20 and §30: STOP in the map's 10x scan, at the start of the second well it
    # visits. The tool shows the step that stopped with *Try again*; a press before *Resume*
    # says to press it and writes nothing; after it the same button continues the scan from
    # its checkpoint (FM-172), and the first well visited is not scanned again.
    real = scan_plugin._check_well
    pressed: dict[str, PlatePage] = {}
    calls: list[str] = []

    def stop_at_the_second_well(camera: Any, plan: Any, stand: Any, at: str) -> None:
        calls.append(at)
        starts = [call for call in calls if call.startswith(" at well ")]
        page = pressed.get("page")
        if (
            page is not None
            and starts
            and at.startswith(" at well ")
            and at != starts[0]
        ):
            del pressed["page"]
            page.stop()
        real(camera, plan, stand, at)

    monkeypatch.setattr(scan_plugin, "_check_well", stop_at_the_second_well)
    page = make_page()
    view = ToolView(page)
    view.tick()
    _to_the_lock_at_the_ten(view)
    _to_b3s_plane(view)
    pressed["page"] = page

    screens = _press(view)

    assert "page" not in pressed  # the STOP was pressed, once
    assert screens[0] == "going"
    assert screens[-1] == "ended"
    assert view.state is not None
    assert (view.state.screen, view.state.step) == ("ended", "map")
    assert view.button.label == LABEL_TRY_AGAIN
    assert "Scan stopped" in view.ended_outcome.object
    assert view.resume_button.visible
    # The chip says it in red words, not only by the button (m5 §30.15 D98).
    assert view.mode_chip.object == MODE_WORDS["stopped"]
    stopped = RunDocument.load(page.run_doc).stages["scan"]
    assert stopped.status is StageStatus.stopped
    first = calls[0].removeprefix(" at well ")
    assert stopped.checkpoint is not None
    assert stopped.checkpoint["wells_done"] == [first]

    # Before Resume: the press says so, and writes nothing.
    stamps = len(_events(page))
    view.button.clicks += 1
    assert view.message.object == SCAN_HALTED
    assert len(_events(page)) == stamps

    # After Resume: the same button continues the scan and the recipe goes on to the question
    # of the scan objective's focus (m5 §30.14).
    view.resume_button.clicks += 1
    assert not page.status().halted
    samples: list[Sample] = []
    assert _press(view, samples)[-1] == "focus"
    assert view.mode_chip.object == MODE_WORDS["waiting"]
    # The continued scan's marks start from the checkpoint's well (36 of the 72 fields), never
    # from 0: the page's count adds the checkpoint's fields back (m5 §30.8 D17).
    drawn = [m for m in _scan_marks(samples) if m > 0]
    assert drawn, "no field was marked during the continued scan"
    assert drawn[0] >= 36, drawn[:5]
    assert calls.count(f" at the end of well {first}") == 1, calls
    scans = [
        e.how
        for e in _events(page)
        if e.step == "map" and e.action == "scan" and e.kind == "ended"
    ]
    assert scans == ["stopped", "done"]


@pytest.mark.parametrize("stop_in", ["first", "second"])
def test_a_stop_in_the_wells_scan_then_resume_and_try_again_goes_to_the_marks(
    make_page: Callable[..., PlatePage], monkeypatch: pytest.MonkeyPatch, stop_in: str
) -> None:
    # #1204 D3, F18: after STOP in the time-lapse's scan of the wells, then *Resume* and *Try
    # again*, the well select was emptied while a document held it and the tool said
    # "the well view failed: RecursionError". It is emptied by a STOP in the first well,
    # whose picture the continued scan does not keep; a STOP in the second keeps the first,
    # which is not scanned again.
    real_check = scan_plugin._check_well
    real_put = WellMosaics.put
    pressed: dict[str, PlatePage] = {}
    calls: list[str] = []
    said: list[str] = []
    held: list[bool] = []

    def check(camera: Any, plan: Any, stand: Any, at: str) -> None:
        calls.append(at)
        wells = [call for call in calls if call.startswith(" at well ")]
        if held and at.startswith(" at well "):
            # The continued scan before its first field: its builder has no well, and two
            # ticks draw that (the window of D3, which a loaded runner could miss).
            held.clear()
            seen = len(said) + 2
            deadline = time.monotonic() + WAIT_S
            while len(said) < seen and time.monotonic() < deadline:
                time.sleep(0.01)
        if (
            stop_in == "second"
            and "page" in pressed
            and at.startswith(" at well ")
            and at != wells[0]
        ):
            pressed.pop("page").stop()
        real_check(camera, plan, stand, at)

    def put(builder: WellMosaics, shown: Any) -> None:
        real_put(builder, shown)
        if stop_in == "first" and "page" in pressed:
            pressed.pop("page").stop()

    monkeypatch.setattr(scan_plugin, "_check_well", check)
    monkeypatch.setattr(WellMosaics, "put", put)
    page = make_page()
    view = ToolView(page)
    real_tick = view.tick

    def tick() -> None:
        real_tick()
        said.append(view.message.object)

    monkeypatch.setattr(view, "tick", tick)
    # A served page's widgets are held by a document, and only there does D3 recurse.
    view.layout.get_root(Document())
    view.tick()
    view.recipe_select.value = PLATE_TO_TIMELAPSE.name
    _to_the_lock_at_the_ten(view)
    _to_b3s_plane(view)
    pressed["page"] = page

    assert _press(view)[-1] == "ended"
    assert "page" not in pressed  # the STOP was pressed, once
    first = next(c for c in calls if c.startswith(" at well ")).removeprefix(
        " at well "
    )
    stopped = RunDocument.load(page.run_doc).stages["scan"]
    # No checkpoint is saved before a well is finished.
    done = [] if stopped.checkpoint is None else stopped.checkpoint["wells_done"]
    assert done == ([] if stop_in == "first" else [first])

    view.resume_button.clicks += 1
    held.append(True)
    before = len(said)
    assert _press(view)[-1] == "marks"

    # No tick of the continued scan said a line of trouble; a later one would take it away.
    assert [line for line in said[before:] if line] == []
    assert RunDocument.load(page.run_doc).stages["scan"].status is StageStatus.done
    assert calls.count(f" at the end of well {first}") == 1, calls


def _plate_to_done(view: ToolView) -> None:
    """The plate's question is on the screen; the wells are tapped and the two presses end the dry run at its done screen."""
    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("plate", "plate-on")
    _tap(view, "B2")
    _tap(view, "B3")
    assert _press(view) == ["going", "focus"]
    view.lock_button.clicks += 1
    assert view.page.join(WAIT_S), "the engage did not end"
    assert _press(view) == ["going", "done"]


def test_two_plates_in_a_row_through_the_tool_each_have_their_own_run_document_and_timeline(
    make_page: Callable[..., PlatePage],
) -> None:
    # #858: the service is not restarted between two plates. A dry run, so that three plates are
    # quick: each has its own run document in a dated folder beside the first, its own timeline
    # (the same steps, its own stamps) and its own scan record, and the first is left as it was.
    page = make_page(dry_run=True)
    view = ToolView(page)
    view.tick()
    _to_the_lock_at_the_ten(view)
    assert _press(view) == ["going", "done"]
    first = page.run_doc
    plates = [first]

    for number in (1, 2):
        before = [path.read_bytes() for path in plates]
        view.new_plate_button.clicks += 1
        assert page.join(WAIT_S), "the recipe did not stop at the plate's question"
        view.tick()
        assert (
            page.run_doc
            == first.parent / f"plate-{DAY.isoformat()}-{number}" / "run.json"
        )
        assert page.connected
        assert view.message.object == ""
        # The question is on the screen after one press, with the turns it names (FM-14).
        _shows(
            view,
            ASK_PLATE_ON.format(
                turns=f"turns to {TEN} and later to {FORTY}, turning between {TEN} and "
                f"{FORTY} to measure the shift between them"
            ),
        )
        _plate_to_done(view)
        plates.append(page.run_doc)
        # Nothing a later plate did touched an earlier plate's document.
        assert [path.read_bytes() for path in plates[:-1]] == before

    assert [path.parent.name for path in plates[1:]] == [
        f"plate-{DAY.isoformat()}-1",
        f"plate-{DAY.isoformat()}-2",
    ]
    documents = [RunDocument.load(path) for path in plates]
    timelines = [document.recipe for document in documents]
    assert all(timeline is not None for timeline in timelines)
    started = [
        [
            (event.step, event.utc)
            for event in timeline.events
            if event.kind == "started" and event.action is None
        ]
        for timeline in timelines
        if timeline is not None
    ]
    # The same steps in the same order, each plate stamped at its own time.
    assert [[step for step, _ in plate] for plate in started] == [
        [step for step, _ in started[0]]
    ] * 3
    assert started[0][0][1] < started[1][0][1] < started[2][0][1]
    scans = [document.stages["scan"] for document in documents]
    assert all(scan.status is StageStatus.done for scan in scans)
    # Each plate's scan is its own: it started after the last plate's ended, so that the first
    # plate's is never taken for the second's.
    first_end, second_end = scans[0].finished_utc, scans[1].finished_utc
    assert first_end is not None
    assert second_end is not None
    assert scans[1].started_utc > first_end
    assert scans[2].started_utc > second_end


def test_a_dry_run_from_the_tool_ends_at_the_done_screen_after_the_map_and_says_why(
    make_page: Callable[..., PlatePage],
) -> None:
    page = make_page(dry_run=True)
    view = ToolView(page)
    view.tick()
    _to_the_lock_at_the_ten(view)

    # A dry run takes no frame, so it keeps no map and the 40x scan's map would refuse: the
    # recipe ends after the map, and the tool says so with nothing left to press.
    assert _press(view) == ["going", "done"]

    assert not view.button.visible
    expected = RECIPE_DRY_RUN_END.format(scan=FORTY)
    # The recipe's words with a capital and, on a finished screen, a full stop (#911).
    assert view.done_line.object == expected[:1].upper() + expected[1:] + "."
    assert view.done_link.object == ""
    # A finished screen: the real done screen's own button, which starts the next plate.
    assert view.new_plate_button.visible
    assert not view.resume_button.visible


def test_a_restart_at_the_focus_question_goes_on_to_the_dry_runs_end_with_the_wells_chosen_before(
    make_page: Callable[..., PlatePage], opened: list[Microscope]
) -> None:
    # m5 §30.10 D33, D34 (#892): the service restarted (a PC's night update, a crash) at the
    # focus map's question. The run document held the wells nowhere before `scan-plan` ran, so
    # the page that came back had none and the map step ended `click the wells to scan on the
    # map`, with only *Try again* to press: the same line again.
    page = make_page(dry_run=True)
    view = ToolView(page)
    view.tick()
    assert _press(view) == ["going", "plate"]
    _tap(view, "B2")
    _tap(view, "C3")
    assert _press(view) == ["going", "focus"]
    assert view.state is not None
    assert view.state.ask == "focus-map"
    run_doc = page.run_doc
    # The answer to the plate's question carries what the operator had chosen.
    [answer] = [e for e in _events(page) if e.kind == "answered"]
    assert (answer.plate, answer.wells) == ("96-well", ("B2", "C3"))

    # The process ends and a new one starts over the same run document: a page, a session, a
    # stand that is closed until the operator presses.
    page.close()
    opened.pop().close()
    again = make_page(dry_run=True, over=run_doc)
    assert not again.connected
    assert (again.plate, again.plate_chosen) == ("96-well", True)
    assert again.selection == ("B2", "C3")
    reopened = ToolView(again)
    reopened.tick()
    assert reopened.state is not None
    assert (reopened.state.screen, reopened.state.ask) == ("focus", "focus-map")
    assert reopened.button.label == LABEL_CONNECT
    assert reopened.wells_line.object == "Wells chosen: B2, C3"

    # Connect, the operator's lock, and the press that goes on: the map's step lays the fields
    # of the wells chosen before the restart and the dry run ends where it always does.
    reopened.on_button()
    assert again.join(WAIT_S), "the stand did not open"
    reopened.tick()
    assert reopened.button.label == LABEL_FOCUSED
    reopened.lock_button.clicks += 1
    assert again.join(WAIT_S), "the engage did not end"
    assert _press(reopened) == ["going", "done"]

    assert reopened.message.object == ""
    document = RunDocument.load(run_doc)
    assert document.stages["scan-plan"].params["wells"] == "B2,C3"
    # No step ended on the line a restart used to end the map on (the plate's own question,
    # which asks for the wells in other words, is no end).
    assert not [e for e in _events(again) if e.kind == "ended" and NO_WELLS in e.text]
    assert {e.how for e in _events(again) if e.kind == "ended"} == {"done"}


def _data_point(
    canvas: Canvas, flips: MapFlips, x_um: float, y_um: float
) -> tuple[float, float]:
    """Where a stage point is on the drawn well, in the view's data (the picture's pixels times the canvas's scale): a click there is a click on that point."""
    scale = canvas.um_per_px
    col = (x_um - canvas.x_min_um) / scale
    row = (canvas.y_max_um - y_um) / scale
    if flips.x:
        col = canvas.width_px - col
    if flips.y:
        row = canvas.height_px - row
    return col * scale, row * scale


def test_the_maps_scan_ends_with_the_well_on_the_right_half(
    make_page: Callable[..., PlatePage], monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §30.11 D37, D45 to D47 (#927): the map's 10x scan builds each well's mosaic as its
    # frames arrive; the right half shows the frames until the scan ends, then the well once,
    # sent 2000 px wide, with each well in the select; a click on a field opens its frame and
    # *Back to the well* returns; and every well is a PNG recorded in the run document. Since
    # version 9 the recipe stops after the turn to the scan objective, at the question of its
    # focus (m5 §30.14 D71): the well is on the right half beside that question.
    page = make_page()
    view = ToolView(page)
    view.tick()
    _to_the_lock_at_the_ten(view)
    _to_b3s_plane(view)
    samples: list[Sample] = []
    pace = ScanPace(monkeypatch)

    assert _press(view, samples, pace) == ["going", "focus"]

    assert view.state is not None
    assert (view.state.screen, view.state.step) == ("focus", "focus-scan")
    _the_well_on_the_right_half(view, page, samples)
    # The question answered, the recipe waits at the choice of the fields: the list is the
    # operator's *Save* (m5 §34).
    assert _press(view)[-1] == "choice"
    assert view.state.screen == "choice"


def _the_well_on_the_right_half(
    view: ToolView, page: PlatePage, samples: list[Sample]
) -> None:
    """What the right half holds once the map's scan has ended, and what a click on it does."""
    # While the scan counted fields the right half was the frames; the switch is the end's.
    counted = [s for s in samples if s.done is not None]
    last = max(s.done for s in counted if s.done is not None)
    assert last >= 60
    assert {s.right for s in counted if s.done is not None and s.done < last} == {
        FRAMES_VIEW
    }
    assert view.right_view.visible
    assert view.right_view.value == WELL_VIEW
    mosaics = page.mosaics()
    assert mosaics is not None
    assert mosaics.ended() == "done"
    assert set(mosaics.wells()) == {"B2", "B3"}
    assert view.mosaic_well.visible
    assert set(view.mosaic_well.options.values()) == {"B2", "B3"}
    # The zoom's well when the scan ended: the second well the scan imaged (the zoom is on
    # B3 and then B2, as the going screen's own test has it).
    assert view.mosaic_well.value == "B2"
    well_title = str(view.image_view.figure.title.text)
    assert re.fullmatch(
        r"B2: (\d+) of \1 fields; click a field to open its frame", well_title
    ), well_title
    sent = view.image_view.source.data["image"][0]
    assert sent.dtype == np.uint8
    assert sent.shape[1] == MOSAIC_MAX_PX
    assert not view.mosaic_back.visible

    # Each well is a PNG and a record of the run document, at the place D42 says.
    doc = RunDocument.load(page.run_doc)
    assert sorted(record.well for record in doc.mosaics) == ["B2", "B3"]
    for record in doc.mosaics:
        assert record.file.startswith("scan/")
        assert record.file.endswith(f"/mosaic/{record.well}.png")
        assert (page.run_doc.parent / record.file).is_file()
        assert record.missing == ()
        assert len(record.fields) == len(set(f.name for f in record.fields))

    # A click on a field opens its frame whole, and *Back to the well* the well again.
    record = next(r for r in doc.mosaics if r.well == "B2")
    picture = mosaics.picture("B2")
    assert picture is not None
    field = record.fields[0]
    x, y = _data_point(picture.canvas, view._flips(), field.x_um, field.y_um)
    height, width = record.image_shape_px

    view.on_mosaic_tap(x, y)

    assert str(view.image_view.figure.title.text).startswith(
        f"{field.name} at full resolution: {width} x {height} "
    )
    assert view.image_view.source.data["image"][0].shape == (height, width)
    assert view.mosaic_back.visible
    view.mosaic_back.clicks += 1
    assert str(view.image_view.figure.title.text) == well_title
    assert not view.mosaic_back.visible


def test_after_a_stop_in_the_maps_scan_and_try_again_every_well_is_whole_and_recorded(
    make_page: Callable[..., PlatePage], monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §30.11 D48 (#927): a STOP *inside* the second well. The first well was finished, so
    # it is recorded and its picture kept; the second is not recorded, since the checkpoint
    # does not hold it and the resume scans it again. After *Resume* and *Try again* the scan
    # ends done, the first well is the stopped run's own (its record is not written again),
    # and the second is whole and recorded.
    real_put = WellMosaics.put
    pressed: dict[str, PlatePage] = {}
    labels: list[str] = []

    def stop_in_the_second_well(self: WellMosaics, shown: Any) -> None:
        real_put(self, shown)
        labels.append(str(shown.label))
        page = pressed.get("page")
        first = labels[0].split("_")[0]
        in_the_second = [label for label in labels if label.split("_")[0] != first]
        if page is not None and len(in_the_second) == 4:
            del pressed["page"]
            page.stop()

    monkeypatch.setattr(WellMosaics, "put", stop_in_the_second_well)
    page = make_page()
    view = ToolView(page)
    view.tick()
    _to_the_lock_at_the_ten(view)
    _to_b3s_plane(view)
    pressed["page"] = page

    screens = _press(view)

    assert "page" not in pressed  # the STOP was pressed, once
    assert screens[-1] == "ended"
    first = labels[0].split("_")[0]
    stopped = RunDocument.load(page.run_doc)
    assert stopped.stages["scan"].status is StageStatus.stopped
    # Only the finished well is recorded; the one the stop interrupted is not.
    assert [record.well for record in stopped.mosaics] == [first]
    first_record = stopped.mosaics[0]
    assert first_record.missing == ()

    view.resume_button.clicks += 1
    assert not page.status().halted
    # The scan ends and the recipe waits at the question of the scan objective's focus (m5
    # §30.14).
    assert _press(view)[-1] == "focus"

    done = RunDocument.load(page.run_doc)
    assert sorted(record.well for record in done.mosaics) == ["B2", "B3"]
    # The first well is the stopped run's own: read back, never written again.
    assert next(r for r in done.mosaics if r.well == first) == first_record
    mosaics = page.mosaics()
    assert mosaics is not None
    assert mosaics.ended() == "done"
    for record in done.mosaics:
        assert record.missing == ()
        assert len(record.fields) == len(set(f.name for f in record.fields))
        assert (page.run_doc.parent / record.file).is_file()
        picture = mosaics.picture(record.well)
        assert picture is not None
        assert not picture.imaging
        assert picture.placed == picture.planned == len(record.fields)
    # The right half goes to the well once the resumed scan ends, as after a scan with no stop.
    assert view.right_view.value == WELL_VIEW
    assert set(view.mosaic_well.options.values()) == {"B2", "B3"}


# --- the second recipe: the time-lapse through the tool (timelapse §4, D34, D35, #861) --------


def _mark_a_field(view: ToolView, well: str) -> None:
    """The operator taps the middle field of ``well``'s mosaic: a mark, with the Z the map's scan read there (D24)."""
    page = view.page
    view.mosaic_well.value = well
    record = next(r for r in RunDocument.load(page.run_doc).mosaics if r.well == well)
    field = record.fields[len(record.fields) // 2]
    mosaics = page.mosaics()
    assert mosaics is not None
    picture = mosaics.picture(well)
    assert picture is not None
    x, y = _data_point(picture.canvas, view._flips(), field.x_um, field.y_um)
    view.on_mosaic_tap(x, y)


def test_the_tool_offers_the_two_recipes_and_runs_the_one_chosen(
    make_page: Callable[..., PlatePage],
) -> None:
    page = make_page()
    view = ToolView(page)
    view.tick()

    # Before the first stamp the plate screen offers the choice, the first recipe selected.
    assert view.recipe_select.visible
    assert view.recipe_select.options == {
        PLATE_TO_NIS.title: PLATE_TO_NIS.name,
        PLATE_TO_TIMELAPSE.title: PLATE_TO_TIMELAPSE.name,
    }
    assert view.recipe_select.value == PLATE_TO_NIS.name
    view.recipe_select.value = PLATE_TO_TIMELAPSE.name

    # The first press runs the chosen recipe: its first ask names the turn to the map objective
    # and none to a scan objective (FM-14), and the select gave way to the line that names it.
    assert _press(view) == ["going", "plate"]
    _shows(view, ASK_PLATE_ON.format(turns=f"turns to {TEN}"))
    assert not view.recipe_select.visible
    assert view.recipe_line.object == RECIPE_LINE.format(title=PLATE_TO_TIMELAPSE.title)
    # The first stamp fixed it: another choice is refused in the page's words, on the server.
    view.on_choose_recipe(PLATE_TO_NIS.name)
    assert view.message.object == RECIPE_CHOICE_FOLLOWS.format(
        title=PLATE_TO_TIMELAPSE.title
    )
    assert page.recipe() is PLATE_TO_TIMELAPSE


def test_the_tool_walks_plate_to_timelapse_with_its_presses(
    make_page: Callable[..., PlatePage],
) -> None:
    page = make_page()
    view = ToolView(page)
    view.tick()
    view.recipe_select.value = PLATE_TO_TIMELAPSE.name
    _to_the_lock_at_the_ten(view)
    _to_b3s_plane(view)

    # The map, then the marks screen: the operator's last question before the time-lapse.
    assert _press(view) == ["going", "marks"]
    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("marks", MARKS_ASK)
    _shows(view, ASK_MARKS.format())
    # Nothing marked, nothing to follow: the press is refused in the screen's words.
    assert view.button.disabled
    _mark_a_field(view, "B2")
    _mark_a_field(view, "B3")
    assert [m.name for m in page.marks()] == ["B2_1", "B3_1"]
    assert not view.button.disabled
    assert view.button.label == LABEL_MARKED

    # The press runs the time-lapse at the marks and ends on the done screen, which says where
    # it is and links its root companion (D33).
    assert _press(view) == ["going", "done"]
    result = TimelapseResult.model_validate(
        RunDocument.load(page.run_doc).stages["timelapse"].result
    )
    assert result.positions == ("B2_1", "B3_1")
    companion = f"{result.folder}/{COMPANION_NAME}"
    assert (page.run_doc.parent / companion).is_file()
    assert not view.button.visible
    assert view.done_line.object.startswith("Done in ")
    # The operator's actions: the plate, the focus, B3's plane and the marks.
    assert view.done_line.object.endswith(" min, 4 operator actions.")
    assert view.done_notes.object.split("\n")[0] == (
        f"The time-lapse is in {result.folder}"
    )
    assert f'href="/run-files/{companion}"' in view.done_link.object
    assert page.run_file(companion) == (page.run_doc.parent / companion).resolve()
    # No NIS list was written, so there is none to offer.
    assert not view.list_row.visible
    assert view.new_plate_button.visible
    assert view.recipe_line.object == RECIPE_LINE.format(title=PLATE_TO_TIMELAPSE.title)
