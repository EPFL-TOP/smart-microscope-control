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
from smc.hardware.capabilities import ObjectiveTurret, ZStage
from smc.hardware.profile import Profile
from smc.hardware.safety import ZFrame
from smc.plugins import PluginRunError
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.registry import GROUP
from smc.plugins.scan_plan.plugin import ScanPlanParams
from smc.plugins.slots import PlateResult
from smc.recipes import Ask, Connect, Recipe, Step
from smc.run import RunDocument, StageRecord, StageStatus
from smc.testing import FakeCore
from smc.ui.guide import PLATE_NOT_CHOSEN, SCAN_HALTED, GotoAnswer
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


class _OwnedLock:
    """The session's lock, which also says which thread holds it.

    A plain ``threading.Lock`` cannot tell a hook called under the caller's own lock (a
    deadlock in waiting) from the lock held a moment by another thread (``_start_activity``
    holds it while its worker starts, and the worker's first hook may run then).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.owner: threading.Thread | None = None

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        got = self._lock.acquire(blocking, timeout)
        if got:
            self.owner = threading.current_thread()
        return got

    def release(self) -> None:
        self.owner = None
        self._lock.release()

    def locked(self) -> bool:
        return self._lock.locked()

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *exc: object) -> None:
        self.release()


class _Page:
    """A page of the test's own: what it refuses, what it follows, and the plate and wells it lends.

    Each hook notes whether its own thread held the session's lock when it was called (m5 §29.2
    D4: the session calls no hook under its lock, FM-70); the tests assert it after every
    activity. The session's lock is swapped for one that knows its owner, before any activity.
    """

    def __init__(
        self,
        session: StandSession,
        *,
        refuse: str | None = None,
        view: RecipeView | None = None,
    ) -> None:
        self.session = session
        if not isinstance(session._lock, _OwnedLock):
            session._lock = cast("Any", _OwnedLock())
        self.refuse = refuse
        self.view = view
        self.asked: list[str] = []
        self.followed: list[StageRecord] = []
        self.registered: list[str] = []
        self.calls: list[tuple[str, bool]] = []

    def _note(self, hook: str) -> None:
        lock = cast("_OwnedLock", self.session._lock)
        self.calls.append((hook, lock.owner is not threading.current_thread()))

    def under_the_lock(self) -> list[str]:
        """The hooks called while their own thread held the session's lock: none, ever."""
        return [hook for hook, free in self.calls if not free]

    def refusal(self, plugin: str, params: Sequence[str]) -> str | None:
        self._note("refusal")
        self.asked.append(plugin)
        return self.refuse

    def plan_calibration(
        self, doc: RunDocument, parsed: ScanPlanParams
    ) -> PlanCalibration:
        self._note("plan_calibration")
        return PlanCalibration()

    def follow(self, plugin: str) -> Callable[[StageRecord], str]:
        self._note("follow")

        def after(record: StageRecord) -> str:
            self._note("follow-up")
            self.followed.append(record)
            return f"; followed {record.plugin}"

        return after

    def registered_plate(self, doc: RunDocument) -> PlateResult | None:
        self._note("registered_plate")
        self.registered.append(threading.current_thread().name)
        return None

    def recipe_view(self, doc: RunDocument) -> RecipeView | None:
        self._note("recipe_view")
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


def test_handed_to_live_names_the_action_that_waits_then_the_one_that_runs_then_none(
    session: StandSession, fake_microscope: Microscope, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A view that ends Live for the operator reads it first: an action still waiting when Live
    # ends is dropped (m5 §30.2 D6, #1090).
    stage = fake_microscope.require(ZStage)
    move = stage.move_by_um
    entered = [threading.Event(), threading.Event()]
    release = [threading.Event(), threading.Event()]
    calls: list[None] = []

    def held(*args: Any, **kwargs: Any) -> Any:
        turn = len(calls)
        calls.append(None)
        entered[turn].set()
        assert release[turn].wait(WAIT_S), "the test never released the move"
        return move(*args, **kwargs)

    monkeypatch.setattr(stage, "move_by_um", held)
    assert session.handed_to_live is None
    session.live(True)
    try:
        assert session.handed_to_live is None
        session.jog_z(5.0)
        assert entered[0].wait(WAIT_S), "Live did not take the first jog"
        assert session.handed_to_live == "z jog"
        # The one that waits is the one an end of Live would drop: it is named first.
        session.autofocus(False)
        assert session.handed_to_live == "autofocus disengage"
        release[0].set()
        _frame_after(session, _frame_after(session, 0) + 2)
        assert session.handed_to_live is None
    finally:
        for event in release:
            event.set()
        session.live(False)
    _ended(session)
    assert session.handed_to_live is None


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
    page = _Page(session, refuse="first: the page says no")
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
    assert page.under_the_lock() == []


def test_a_page_follow_up_is_the_tail_of_a_done_run_only(
    session: StandSession,
) -> None:
    page = _Page(session)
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
    assert [hook for hook, _free in page.calls] == [
        "refusal",
        "follow",
        "follow-up",
        "refusal",
        "follow",
    ]
    assert page.under_the_lock() == []
    # The page was lent for the activity, and is not kept after it (m5 §29.2 D3).
    assert session._activity_page is NO_PAGE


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
        session,
        view=RecipeView(
            plate="96-well",
            orientation="not-turned",
            wells=("B2", "B3"),
            reachable_corners=(),
        ),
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
    assert "recipe_view" in [hook for hook, _free in page.calls]
    assert page.under_the_lock() == []
    assert session._activity_page is NO_PAGE


def test_the_recipe_with_no_page_has_no_plate_and_no_wells(run_doc: Path) -> None:
    # NO_PAGE lends nothing (m5 §29.3): the facts have no plate, no wells and no corners, and
    # the ask names none.
    opened: list[Microscope] = []

    def open_stand() -> Microscope:
        stand = Microscope.from_core(cast("Any", FakeCore.demo_like()), Profile.demo())
        opened.append(stand)
        return stand

    session = StandSession.closed(
        Profile.demo(), run_doc, opener=open_stand, entry_points=_entry_points()
    )
    try:
        session.run_recipe(RECIPE)
        outcome = _ended(session)
    finally:
        session.close()
        for stand in opened:
            stand.close()

    assert outcome == f"Run the recipe: {ASKED.format(plate=None, wells='')}"


def test_a_turn_asks_the_registered_plate_of_the_page_that_asked_for_it(
    session: StandSession, fake_microscope: Microscope
) -> None:
    # The turn's ceiling is built from the registered plate of the page whose button was
    # pressed (m2 §15.7, m5 §29.3), as its own activity and when Live runs it between two
    # frames; the page is given back after the turn and after the activity (D3).
    labels = fake_microscope.require(ObjectiveTurret).labels()
    page = _Page(session)

    session.objective(labels[1], confirm=True, page=page)
    assert _ended(session).startswith("objective set: ")
    assert page.registered == ["smc-ui-objective set"]
    assert session._activity_page is NO_PAGE

    session.live(True)
    try:
        _frame_after(session, 0)
        session.objective(labels[0], confirm=True, page=page)
        # The turn waits for the next turn of the live loop: a bounded wait for it (FM-44).
        waited = threading.Event()
        for _ in range(int(WAIT_S / 0.01)):
            if len(page.registered) >= 2 or not session.is_live:
                break
            waited.wait(0.01)
    finally:
        session.live(False)
    assert _ended(session).startswith("live ended: ")
    assert page.registered == ["smc-ui-objective set", "smc-ui-live"]
    assert page.under_the_lock() == []
    assert session._activity_page is NO_PAGE


def test_a_halted_stand_is_said_before_a_pages_refusal(session: StandSession) -> None:
    # The stand's own checks come first (m5 §29.3): a run afresh on a halted stand is told to
    # press Resume, never what the page refuses, and the page is not asked.
    session.stop()
    assert session.status().halted
    page = _Page(session, refuse="first: the page says no")

    session.run("first", [], afresh=True, page=page)

    assert session.status().outcome == f"first: {SCAN_HALTED}"
    assert page.asked == []
    session.resume()
    session.run("first", [], afresh=True, page=page)
    assert session.status().outcome == "first: the page says no"


def test_settle_goto_answers_a_drive_refused_before_it_started_and_leaves_one_that_ran(
    session: StandSession,
) -> None:
    # `goto()`'s two sections (m5 §29.3): a run refused before a thread started is the
    # answer; one that started and ended since says its own end.
    ended = session.say_goto("going to A1", GotoAnswer("A1", "going", False, ""))
    session.say("goto-well: the stand is not connected")
    session.settle_goto(ended, "A1", False, "going to A1")
    assert session.goto_answer == GotoAnswer(
        "A1", "refused", False, "the stand is not connected"
    )
    assert session.status().goto == "goto-well: the stand is not connected"

    going = GotoAnswer("B2", "going", False, "")
    ended = session.say_goto("going to B2", going)
    session.run("first", [])
    _ended(session)
    session.settle_goto(ended, "B2", False, "going to B2")
    assert session.goto_answer == going
    assert session.status().goto == "going to B2"


def _frames(
    monkeypatch: pytest.MonkeyPatch, answers: list[ZFrame | None]
) -> list[ZFrame | None]:
    """Every stand answers ``z_frame()`` with ``answers`` in order, the last one from then on; the list of what was read."""
    read: list[ZFrame | None] = []

    def z_frame(self: Microscope) -> ZFrame | None:
        read.append(answers[min(len(read), len(answers) - 1)])
        return read[-1]

    monkeypatch.setattr(Microscope, "z_frame", z_frame)
    return read


DOUBT = ZFrame(False, None, "Focus reports Frame = 'in doubt'", "")
ABSOLUTE = ZFrame(True, 0.0, "", "")


@pytest.mark.parametrize("answer", [ABSOLUTE, None])
def test_an_absolute_frame_is_not_read_again_by_a_tick(
    monkeypatch: pytest.MonkeyPatch, run_doc: Path, answer: ZFrame | None
) -> None:
    # timelapse §4.9 D83: one read when the stand is taken, and none in a tick after it, on a
    # stand whose frame is absolute or that declares none.
    read = _frames(monkeypatch, [answer])
    session = StandSession.closed(
        Profile.demo(),
        run_doc,
        opener=lambda: Microscope.from_core(
            cast("Any", FakeCore.demo_like()), Profile.demo()
        ),
        entry_points=_entry_points(),
    )
    try:
        assert session.status().z_in_doubt is False
        assert read == []
        session.connect()
        assert session.join(WAIT_S)
        for _ in range(3):
            assert session.status().z_in_doubt is False
        assert read == [answer]
    finally:
        session.close()
        session.release()


def test_a_frame_in_doubt_is_read_until_it_is_absolute_and_again_for_the_next_stand(
    monkeypatch: pytest.MonkeyPatch, run_doc: Path
) -> None:
    read = _frames(monkeypatch, [DOUBT, DOUBT, ABSOLUTE, DOUBT])
    session = StandSession.closed(
        Profile.demo(),
        run_doc,
        opener=lambda: Microscope.from_core(
            cast("Any", FakeCore.demo_like()), Profile.demo()
        ),
        entry_points=_entry_points(),
    )
    try:
        session.connect()
        assert session.join(WAIT_S)
        assert [session.status().z_in_doubt for _ in range(4)] == [
            True,
            False,
            False,
            False,
        ]
        assert read == [DOUBT, DOUBT, ABSOLUTE]
        session.disconnect()
        assert session.join(WAIT_S)
        assert session.status().z_in_doubt is False
        # The next connection reads its own: the stand may have been switched off.
        session.connect()
        assert session.join(WAIT_S)
        assert session.status().z_in_doubt is True
    finally:
        session.close()
        session.release()


def test_the_doubt_is_known_during_an_activity_that_began_before_any_status(
    monkeypatch: pytest.MonkeyPatch, session: StandSession
) -> None:
    # The first status of an activity serves no read (m3 §15.4 D4): what was read of the frame
    # is said all the same, and nothing is read on the caller's thread.
    session._z_doubt = True
    _frames(monkeypatch, [DOUBT])
    _Stub.behaviour["first"] = "wait"
    session.run("first", [])
    try:
        assert _Stub.started["first"].wait(WAIT_S)
        assert session.status().z_in_doubt is True
    finally:
        _Stub.release["first"].set()
        assert session.join(WAIT_S)
