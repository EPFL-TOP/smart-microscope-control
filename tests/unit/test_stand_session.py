"""The stand session alone, on FakeCore and stub plugins, with no page over it (m5 §29, #780).

``StandSession`` holds the stand between Connect and Disconnect, one activity at a time, STOP,
Live and its frames, the run document and the plugin runs, chains and recipe. What a page knows
(its plate, its wells, its own refusals) it lends an activity through ``PageHooks``; here the
pages are the test's own, or ``NO_PAGE``. Nothing of ``smc.ui.controller`` is imported: the
session is proved without the bench (m5 §29.4). Threads meet on ``threading.Event`` with a bound,
never on a sleep (FM-44), and no order that the fake's speed decides is pinned (FM-96).
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator, Sequence
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest

from smc.hardware import Microscope
from smc.hardware.capabilities import ZStage
from smc.hardware.profile import Profile
from smc.plugins import PluginRunError
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.registry import GROUP
from smc.plugins.scan_plan.plugin import ScanPlanParams
from smc.plugins.slots import PlateResult
from smc.recipes import Ask, Connect, Recipe, Step
from smc.run import RunDocument, StageRecord, StageStatus
from smc.testing import FakeCore
from smc.ui.guide import PLATE_NOT_CHOSEN
from smc.ui.session import (
    NO_PAGE,
    PlanCalibration,
    RecipeView,
    StandSession,
)

#: Bounded waits (FM-44): long enough for a slow CI runner, never forever.
WAIT_S = 10.0


class NoParams(PluginParams):
    pass


class NoResult(PluginResult):
    pass


class _Stub:
    """A tool that ends as ``_Stub.behaviour`` says for its name: ``done``, ``fail``, ``wait`` or ``wait_ignoring_stop``."""

    Params = NoParams
    Result = NoResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    name: str
    provides: str
    summary = "A test stand-in."

    behaviour: ClassVar[dict[str, str]] = {}
    ran: ClassVar[list[str]] = []
    started: ClassVar[dict[str, threading.Event]] = {}
    release: ClassVar[dict[str, threading.Event]] = {}

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        _Stub.ran.append(self.name)
        how = _Stub.behaviour.get(self.name, "done")
        if how == "fail":
            raise PluginRunError(self.name, "it broke")
        if how in ("wait", "wait_ignoring_stop"):
            _Stub.started[self.name].set()
            _Stub.release[self.name].wait(WAIT_S)
            if how == "wait":
                ctx.raise_if_stopped()
        return NoResult()


class First(_Stub):
    name = provides = "first"


class Second(_Stub):
    name = provides = "second"
    reads = ("first",)


class PlateWalls(_Stub):
    """A tool named as the one the bench gates on the plate (``PAGE_PARAMS`` names its ``plate``)."""

    name = "plate-walls"
    provides = "walls-stub"


TOOLS = ("first", "second", "plate-walls")


def _entry_points() -> list[EntryPoint]:
    return [
        EntryPoint(name=cls.name, value=f"{__name__}:{cls.__name__}", group=GROUP)
        for cls in (First, Second, PlateWalls)
    ]


@pytest.fixture(autouse=True)
def _fresh_state() -> Iterator[None]:
    _Stub.behaviour = {}
    _Stub.ran = []
    _Stub.started = {name: threading.Event() for name in TOOLS}
    _Stub.release = {name: threading.Event() for name in TOOLS}
    try:
        yield
    finally:
        for event in _Stub.release.values():
            event.set()


@pytest.fixture
def run_doc(tmp_path: Path) -> Path:
    return tmp_path / "run.json"


@pytest.fixture
def session(fake_microscope: Microscope, run_doc: Path) -> Iterator[StandSession]:
    """A session connected to the fake stand, with the stubs as its plugins; closed afterwards."""
    held = StandSession(fake_microscope, run_doc, entry_points=_entry_points())
    try:
        yield held
    finally:
        for event in _Stub.release.values():
            event.set()
        held.close()


def _ended(session: StandSession) -> str:
    assert session.join(WAIT_S), "the activity did not end"
    status = session.status()
    assert status.running is None
    assert status.outcome is not None
    return status.outcome


class _Page:
    """A page of the test's own: what it refuses, what it follows, and the plate and wells it lends."""

    def __init__(
        self,
        *,
        refuse: str | None = None,
        view: RecipeView | None = None,
    ) -> None:
        self.refuse = refuse
        self.view = view
        self.asked: list[str] = []
        self.followed: list[StageRecord] = []

    def refusal(self, plugin: str, params: Sequence[str]) -> str | None:
        self.asked.append(plugin)
        return self.refuse

    def plan_calibration(
        self, doc: RunDocument, parsed: ScanPlanParams
    ) -> PlanCalibration:
        return PlanCalibration()

    def follow(self, plugin: str) -> Callable[[StageRecord], str]:
        def after(record: StageRecord) -> str:
            self.followed.append(record)
            return f"; followed {record.plugin}"

        return after

    def registered_plate(self, doc: RunDocument) -> PlateResult | None:
        return None

    def recipe_view(self, doc: RunDocument) -> RecipeView | None:
        return self.view

    def goto_params(self, well: str, side: str) -> tuple[str, list[str], str, bool]:
        raise ValueError("this page drives nowhere")


# --- what the session imports ---------------------------------------------------------------


def test_the_session_imports_without_panel_and_without_the_page() -> None:
    # A child process, so that the blocked modules do not outlive the test: `None` in
    # `sys.modules` makes `import panel` raise, as on a PC without the extra (m5 §29.2 D1).
    code = (
        "import sys\n"
        "sys.modules['panel'] = None\n"
        "sys.modules['bokeh'] = None\n"
        "import smc.ui.session\n"
        "loaded = sorted(\n"
        "    name for name in ('smc.ui.controller', 'smc.ui.plate_page',\n"
        "                      'smc.ui.image_view', 'smc.ui.plate_map')\n"
        "    if name in sys.modules\n"
        ")\n"
        "print(','.join(loaded))\n"
    )
    # No `-I`: the interpreter keeps PYTHONPATH, so it imports the code under test.
    done = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == ""


# --- one activity at a time, STOP -------------------------------------------------------------


def test_a_second_activity_is_refused_while_one_goes(session: StandSession) -> None:
    _Stub.behaviour["first"] = "wait"
    session.run("first", [])
    assert _Stub.started["first"].wait(WAIT_S)
    assert session.running == "first"

    with pytest.raises(RuntimeError, match=r"^first is running$"):
        session.run("second", [])
    with pytest.raises(RuntimeError, match=r"^first is running$"):
        session.snap()
    with pytest.raises(RuntimeError, match=r"^first is running$"):
        session.run_chain(("second",), {})

    _Stub.release["first"].set()
    assert _ended(session).startswith("first done in ")
    assert _Stub.ran == ["first"]


def test_stop_during_a_run_ends_it_and_the_status_says_so(
    session: StandSession,
) -> None:
    _Stub.behaviour["first"] = "wait"
    session.run("first", [])
    assert _Stub.started["first"].wait(WAIT_S)

    session.stop()  # the event first; the stub then looks at it
    _Stub.release["first"].set()

    assert _ended(session) == "first stopped"
    status = session.status()
    assert status.stop_note is not None
    assert status.stop_note.startswith("first told to stop; stopped: ")
    assert status.halted
    record = RunDocument.load(session.run_doc).stages["first"]
    assert record.status is StageStatus.stopped
    session.resume()
    assert not session.status().halted


def test_stop_between_two_tools_starts_no_second_tool(session: StandSession) -> None:
    # The first ignores the stop and ends `done`: the chain looks at the stop before the next
    # tool and starts none (FM-226's entry).
    _Stub.behaviour["first"] = "wait_ignoring_stop"
    session.run_chain(("first", "second"), {})
    assert _Stub.started["first"].wait(WAIT_S)

    session.stop()
    _Stub.release["first"].set()

    outcome = _ended(session)
    assert outcome.startswith("Run all that are left: stopped before second")
    assert _Stub.ran == ["first"]
    chain = session.status().chain
    assert chain is not None
    assert [end.how for end in chain.ended] == ["done"]
    assert chain.current is None


# --- Live, its frames and a drive action between two of them ----------------------------------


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


def test_live_hands_frames_and_a_jog_runs_between_two_of_them(
    session: StandSession, fake_microscope: Microscope
) -> None:
    stage = fake_microscope.require(ZStage)
    before_um = stage.position_um()
    session.live(True)
    try:
        first = _frame_after(session, 0)
        assert session.is_live
        # A drive action is not refused while Live goes: the live worker runs it between two
        # frames (m5 §6.3), and the frames go on after it.
        session.jog_z(5.0)
        later = _frame_after(session, first + 1)
        assert later > first
    finally:
        session.live(False)
    assert _ended(session).startswith("live ended: ")
    assert stage.position_um() == pytest.approx(before_um + 5.0, abs=0.01)
    frame = session.frame()
    assert frame is not None
    assert frame.image.ndim == 2


# --- the run document --------------------------------------------------------------------------


def test_a_run_writes_its_record_into_the_run_document(
    session: StandSession, run_doc: Path
) -> None:
    ended = session.activities_ended
    session.run("first", [])

    assert _ended(session).startswith("first done in ")
    assert session.activities_ended == ended + 1
    record = RunDocument.load(run_doc).stages["first"]
    assert record.status is StageStatus.done
    assert record.profile == "demo"
    assert session.document()[0].stages["first"].attempt == record.attempt


# --- what a page lends a run -------------------------------------------------------------------


def test_no_page_does_not_refuse_a_tool_the_bench_gates_on_the_plate(
    session: StandSession, run_doc: Path
) -> None:
    # The bench refuses `plate-walls` while its plate is the placeholder (m5 §11.3); a session
    # with no page has no plate to gate on, and runs the tool as `smc run` would.
    session.run("plate-walls", [])

    outcome = _ended(session)
    assert PLATE_NOT_CHOSEN not in outcome
    assert outcome.endswith(" s"), outcome
    assert RunDocument.load(run_doc).stages["plate-walls"].status is StageStatus.done
    assert NO_PAGE.refusal("plate-walls", []) is None


def test_a_page_refusal_is_the_outcome_and_nothing_is_written(
    session: StandSession, run_doc: Path
) -> None:
    page = _Page(refuse="first: the page says no")
    ended = session.activities_ended

    session.run("first", [], page=page)

    status = session.status()
    assert status.outcome == "first: the page says no"
    assert status.running is None
    assert page.asked == ["first"]
    # Refused before a thread started: no activity ended, and nothing was written.
    assert session.activities_ended == ended
    assert not run_doc.exists()
    assert _Stub.ran == []


def test_a_page_follow_up_is_the_tail_of_a_done_run_only(
    session: StandSession,
) -> None:
    page = _Page()
    session.run("first", [], page=page)
    done = _ended(session)
    assert done.startswith("first done in ")
    assert done.endswith("; followed first")
    assert [record.plugin for record in page.followed] == ["first"]

    _Stub.behaviour["second"] = "fail"
    session.run("second", [], page=page)
    failed = _ended(session)
    assert failed == "second failed: second: it broke"
    # Called after a `done` record only: the failed run is not followed.
    assert [record.plugin for record in page.followed] == ["first"]


# --- the recipe ----------------------------------------------------------------------------------

ASKED = "Put the {plate} on the stage, with {wells} chosen, then press Run the recipe."


def _ask_text(facts: Any) -> str:
    return ASKED.format(plate=facts.plate, wells=" and ".join(facts.wells))


RECIPE = Recipe(
    name="session-recipe",
    version=1,
    title="A recipe of the session",
    steps=(
        Step(
            "stand",
            lambda f: "The stand",
            (Connect(),),
            lambda f: None if f.connected else "the stand is not connected",
        ),
        Step(
            "plate-on",
            lambda f: "The plate",
            (Ask("plate-on", _ask_text),),
            lambda f: None,
        ),
    ),
)


def test_the_recipe_runs_on_the_session_to_its_first_ask_with_a_page_of_its_own(
    run_doc: Path,
) -> None:
    # Closed at first: the recipe's Connect opens the stand with the session's opener, then the
    # ask reads the page's plate and wells (m5 §28.3, §29.3).
    opened: list[Microscope] = []

    def open_stand() -> Microscope:
        stand = Microscope.from_core(cast("Any", FakeCore.demo_like()), Profile.demo())
        opened.append(stand)
        return stand

    session = StandSession.closed(
        Profile.demo(), run_doc, opener=open_stand, entry_points=_entry_points()
    )
    page = _Page(
        view=RecipeView(
            plate="96-well",
            orientation="not-turned",
            wells=("B2", "B3"),
            reachable_corners=(),
        )
    )
    try:
        session.run_recipe(RECIPE, page=page)
        outcome = _ended(session)
        recipe = session.status().recipe
    finally:
        session.close()
        for stand in opened:
            stand.close()

    asked = ASKED.format(plate="96-well", wells="B2 and B3")
    assert outcome == f"Run the recipe: {asked}"
    assert recipe is not None
    assert recipe.asking
    assert recipe.step == 2
    assert recipe.text == f"Step 2 of 2, The plate: {asked}"
    assert len(opened) == 1
