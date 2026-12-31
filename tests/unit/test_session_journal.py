"""The journal of the user's actions, as the session records them (m5 §44, ADR-0016)."""

from __future__ import annotations

import ast
import inspect
import textwrap
import threading
import time
from collections.abc import Callable, Iterator
from datetime import date, datetime, timezone
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest

import smc.ui
from smc.hardware import Microscope
from smc.hardware.capabilities import ZStage
from smc.hardware.profile import Profile
from smc.plugins import PluginRunError
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.registry import GROUP
from smc.recipes import Ask, Connect, Recipe, Run, Step
from smc.run.files import append_lines
from smc.run.journal import (
    ActionEnded,
    ActionMade,
    JournalLine,
    Opened,
    dump_line,
    journal_path,
    read_journal,
)
from smc.testing import FakeCore
from smc.ui.controller import PlatePage
from smc.ui.journal import Place
from smc.ui.session import StandSession

#: Bounded waits (FM-44): long enough for a slow CI runner, never forever.
WAIT_S = 10.0

#: What the views call on the page that changes nothing of the stand, the run or the list
#: (a read, a page's own drawing, or the model started beside the editor).
NOT_ACTIONS = frozenset(
    {
        "algorithms",
        "check_folder_for_the_wells",
        "clear_current_mark",
        "clear_outcome",
        "command_for",
        "condenser_for_objective",
        "condenser_labels",
        "current_mark",
        "field_cells",
        "field_edits",
        "field_frame",
        "field_visit",
        "frame",
        "kept_focus_map",
        "labels_problem",
        "lacks",
        "live_cells_since",
        "map_cells",
        "marks",
        "mosaics",
        "objective_labels",
        "offsets_plan",
        "offsets_step",
        "page_params",
        "presets",
        "recipe",
        "recipe_for",
        "run_file",
        "start_cells",
        "status",
        "view",
    }
)


class NoParams(PluginParams):
    pass


class NoResult(PluginResult):
    pass


class _Stub:
    """A tool that ends as ``_Stub.behaviour`` says for its name: ``done``, ``fail`` or ``wait``."""

    Params = NoParams
    Result = NoResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    name: str
    provides: str
    summary = "A test stand-in."

    behaviour: ClassVar[dict[str, str]] = {}
    started: ClassVar[threading.Event]
    release: ClassVar[threading.Event]

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        how = _Stub.behaviour.get(self.name, "done")
        if how == "fail":
            raise PluginRunError(self.name, "it broke")
        if how == "wait":
            _Stub.started.set()
            _Stub.release.wait(WAIT_S)
            ctx.raise_if_stopped()
        return NoResult()


class Steady(_Stub):
    name = provides = "steady"


class Slow(_Stub):
    name = provides = "slow"


def _entry_points() -> list[EntryPoint]:
    return [
        EntryPoint(name=cls.name, value=f"{__name__}:{cls.__name__}", group=GROUP)
        for cls in (Steady, Slow)
    ]


@pytest.fixture(autouse=True)
def _fresh_state() -> Iterator[None]:
    _Stub.behaviour = {}
    _Stub.started = threading.Event()
    _Stub.release = threading.Event()
    try:
        yield
    finally:
        _Stub.release.set()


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
        _Stub.release.set()
        held.close()


def _closed_session(run_doc: Path, opener: Callable[[], Microscope]) -> StandSession:
    return StandSession.closed(
        Profile.demo(), run_doc, opener=opener, entry_points=_entry_points()
    )


def _fake_stand() -> Microscope:
    return Microscope.from_core(cast("Any", FakeCore.demo_like()), Profile.demo())


def _ended(session: StandSession) -> str:
    assert session.join(WAIT_S), "the activity did not end"
    outcome = session.status().outcome
    assert outcome is not None
    return outcome


def _until(reached: Callable[[], bool]) -> None:
    deadline = time.monotonic() + WAIT_S
    while not reached():
        assert time.monotonic() < deadline, "not reached"
        threading.Event().wait(0.01)


def _lines(session: StandSession) -> list[JournalLine]:
    assert session.journal._flush(WAIT_S)
    read = read_journal(journal_path(session.run_doc))
    assert read.problems == ()
    return list(read.lines)


def _actions(session: StandSession) -> list[ActionMade]:
    return [line for line in _lines(session) if isinstance(line, ActionMade)]


def _ends(session: StandSession) -> dict[str, ActionEnded]:
    ends = [line for line in _lines(session) if isinstance(line, ActionEnded)]
    assert len({end.of for end in ends}) == len(ends), "an action ended twice"
    return {end.of: end for end in ends}


def _journal_threads() -> set[threading.Thread]:
    return {t for t in threading.enumerate() if t.name == "smc-ui-journal"}


def test_a_session_records_nothing_until_it_is_told_to(
    fake_microscope: Microscope, run_doc: Path
) -> None:
    before = _journal_threads()
    held = StandSession(fake_microscope, run_doc, entry_points=_entry_points())
    try:
        held.run("steady", [])
        _ended(held)
        held.jog_z(1.0)
        _ended(held)
        held.stop()
        assert held.journal.on is False
        assert _journal_threads() <= before
    finally:
        held.close()
    assert not journal_path(run_doc).exists()


def test_an_activity_is_a_line_when_it_starts_and_one_when_it_ends(
    session: StandSession,
) -> None:
    session.record_actions()
    session.run("steady", [])
    _ended(session)
    _Stub.behaviour["steady"] = "fail"
    session.run("steady", [])
    _ended(session)
    _Stub.behaviour["slow"] = "wait"
    session.run("slow", [])
    assert _Stub.started.wait(WAIT_S)
    session.stop()
    _Stub.release.set()
    _ended(session)

    runs = [a for a in _actions(session) if a.action == "run"]
    assert [(a.how, a.what["plugin"]) for a in runs] == [
        ("started", "steady"),
        ("started", "steady"),
        ("started", "slow"),
    ]
    ends = _ends(session)
    assert [ends[a.id].how for a in runs] == ["done", "failed", "stopped"]
    assert "it broke" in ends[runs[1].id].text


def test_an_activity_that_judges_nothing_ends_with_its_words(
    session: StandSession,
) -> None:
    session.record_actions()
    # A tool's run before it: what it came to is not the jog's.
    session.run("steady", [])
    _ended(session)
    session.jog_z(5.0)
    outcome = _ended(session)

    _run, jog = _actions(session)
    assert (jog.action, jog.how, jog.what) == ("jog-z", "started", {"dz_um": 5.0})
    end = _ends(session)[jog.id]
    assert end.how is None
    assert end.text == outcome


def _stop_the_slow_tool_once_it_runs(session: StandSession) -> None:
    assert _Stub.started.wait(WAIT_S)
    session.stop()
    _Stub.release.set()


@pytest.mark.parametrize("slow", ["done", "fail", "wait"])
def test_a_chain_says_how_it_ended(session: StandSession, slow: str) -> None:
    session.record_actions()
    _Stub.behaviour["slow"] = slow
    session.run_chain(["steady", "slow"], {})
    if slow == "wait":
        _stop_the_slow_tool_once_it_runs(session)
    _ended(session)

    (chain,) = [a for a in _actions(session) if a.action == "run-chain"]
    how = {"done": "done", "fail": "failed", "wait": "stopped"}[slow]
    assert _ends(session)[chain.id].how == how


WORKING = Recipe(
    name="journal-working",
    version=1,
    title="A recipe that runs a tool",
    steps=(Step("work", lambda f: "The work", (Run("slow"),), lambda f: None),),
)
UNMET = Recipe(
    name="journal-unmet",
    version=1,
    title="A recipe whose check refuses",
    steps=(Step("work", lambda f: "The work", (Run("steady"),), lambda f: "not yet"),),
)


@pytest.mark.parametrize(
    ("recipe", "slow", "how"),
    [
        (WORKING, "done", "done"),
        (WORKING, "fail", "failed"),
        (WORKING, "wait", "stopped"),
        (UNMET, "done", "failed"),
    ],
)
def test_a_recipe_says_how_it_ended(
    session: StandSession, recipe: Recipe, slow: str, how: str
) -> None:
    session.record_actions()
    _Stub.behaviour["slow"] = slow
    session.run_recipe(recipe)
    if slow == "wait":
        _stop_the_slow_tool_once_it_runs(session)
    _ended(session)

    (pressed,) = [a for a in _actions(session) if a.action == "recipe"]
    assert _ends(session)[pressed.id].how == how


class _NextStartsAtRelease:
    """The session's lock, behind which the next activity starts as soon as one has ended."""

    def __init__(self, session: StandSession) -> None:
        self._session = session
        self._lock = session._lock

    def __enter__(self) -> None:
        self._lock.acquire()

    def __exit__(self, *exc: object) -> None:
        self._lock.release()
        if (
            threading.current_thread() is self._session._worker
            and self._session._current_run is None
        ):
            # What ``_start_activity`` does to the judgement of the one before.
            self._session._judged_as = None


def test_how_an_activity_ended_is_read_before_the_next_can_start(
    session: StandSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    session.record_actions()
    monkeypatch.setattr(session, "_lock", _NextStartsAtRelease(session))
    # Its tool ends done and its check refuses: only the recipe's judgement says failed.
    session.run_recipe(UNMET)
    _ended(session)

    (pressed,) = [a for a in _actions(session) if a.action == "recipe"]
    assert _ends(session)[pressed.id].how == "failed"


def test_a_refusal_a_method_returns_is_why_it_was_refused(
    session: StandSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    session.record_actions()
    returned = [
        session.accept_cells(frame_number=1),
        # Off every field, then past the cap of the ticked marks.
        session.place_mark("A1", 0.0, 0.0),
        session.remove_mark("M9"),
        session.tick_mark("M9", True),
    ]
    monkeypatch.setattr("smc.ui.session.MAX_MARKS", 0)
    returned.append(session.place_mark("A1", 0.0, 0.0))
    _Stub.behaviour["slow"] = "wait"
    session.run("slow", [])
    assert _Stub.started.wait(WAIT_S)
    returned.append(session.remove_mark("M9"))

    assert all(returned)
    said = [a for a in _actions(session) if a.action != "run"]
    assert [(a.how, a.why) for a in said] == [("refused", text) for text in returned]


def test_a_refused_action_says_why(session: StandSession) -> None:
    session.record_actions()
    with pytest.raises(ValueError, match="not both") as raised:
        session.run("steady", [], resume=True, afresh=True)
    session.connect()
    said = _ended_line(session)
    returned = session.click_cell(1.0, 1.0, frame_number=1)

    assert returned
    assert [(a.action, a.how, a.why) for a in _actions(session)] == [
        ("run", "refused", str(raised.value)),
        ("connect", "refused", said),
        ("click-cell", "refused", returned),
    ]


def _ended_line(session: StandSession) -> str:
    """The strip's line, said with no activity: a refusal."""
    outcome = session.status().outcome
    assert outcome is not None
    return outcome


def test_an_action_says_where_it_was_pressed_and_one_it_calls_says_nothing(
    session: StandSession,
) -> None:
    session.record_actions()
    with session.journal.pressed(Place("tool", "choice", "fields", "walls")):
        # Refused by ``run`` inside it: one line, the button's.
        session.choose_again(12.0, drop_edits=False)

    (line,) = _actions(session)
    assert (line.action, line.page, line.screen, line.step, line.ask) == (
        "choose-again",
        "tool",
        "choice",
        "fields",
        "walls",
    )
    assert line.how == "refused"
    assert line.what == {"wall_margin_um": 12.0, "drop_edits": False}


def test_a_drive_handed_to_live_ends_with_its_own_line(
    session: StandSession, fake_microscope: Microscope
) -> None:
    session.record_actions()
    before_um = fake_microscope.require(ZStage).position_um()
    session.live(True)
    try:
        session.jog_z(5.0)
        _until(lambda: (session.status().outcome or "").startswith("z jog"))
    finally:
        session.live(False)
    _ended(session)

    assert fake_microscope.require(ZStage).position_um() == pytest.approx(
        before_um + 5.0, abs=0.01
    )
    live, jog, off = _actions(session)
    assert (live.action, live.how, live.what) == ("live", "started", {"on": True})
    assert (jog.action, jog.how) == ("jog-z", "started")
    assert (off.action, off.how, off.what) == ("live", "done", {"on": False})
    ends = _ends(session)
    assert ends[jog.id].how is None
    assert ends[jog.id].text.startswith("z jog")
    assert ends[live.id].text.startswith("live ended: ")


def test_a_drive_live_never_ran_ends_stopped(
    session: StandSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    inside = threading.Event()
    release = threading.Event()

    def held(event: threading.Event) -> str:
        inside.set()
        release.wait(WAIT_S)
        return "live ended: 0 frames"

    monkeypatch.setattr(session, "_live_frames", held)
    session.record_actions()
    session.live(True)
    assert inside.wait(WAIT_S)
    session.jog_z(5.0)
    session.live(False)
    release.set()
    _ended(session)

    live, jog, _off = _actions(session)
    end = _ends(session)[jog.id]
    assert (end.how, end.text) == ("stopped", "z jog was not run")
    assert live.id in _ends(session)


def test_stop_is_sent_before_its_line_and_takes_no_lock(
    session: StandSession,
    fake_microscope: Microscope,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session.record_actions()
    order: list[str] = []
    send = fake_microscope.stop
    put = session.journal._put

    def stop_sent() -> None:
        order.append("sent")
        send()

    def line_put(*args: Any) -> None:
        order.append("line")
        put(*args)

    monkeypatch.setattr(fake_microscope, "stop", stop_sent)
    monkeypatch.setattr(session.journal, "_put", line_put)
    presser = threading.Thread(target=session.stop, daemon=True)
    before = datetime.now(timezone.utc)
    with session._lock:
        presser.start()
        presser.join(WAIT_S)
        assert not presser.is_alive(), "STOP waited for the session's lock"
    after = datetime.now(timezone.utc)

    assert order == ["sent", "line"]
    (line,) = _actions(session)
    assert (line.action, line.how, line.page) == ("stop", "done", None)
    assert before <= line.utc <= after


def test_a_stop_carried_out_by_connect_is_one_line(run_doc: Path) -> None:
    opening = threading.Event()
    opened_now = threading.Event()
    stands: list[Microscope] = []

    def opener() -> Microscope:
        opening.set()
        opened_now.wait(WAIT_S)
        stands.append(_fake_stand())
        return stands[-1]

    held = _closed_session(run_doc, opener)
    try:
        held.record_actions()
        held.connect()
        assert opening.wait(WAIT_S)
        held.stop()
        opened_now.set()
        outcome = _ended(held)
        assert "STOP was pressed" in outcome
        actions = _actions(held)
    finally:
        held.close()
        for stand in stands:
            stand.close()

    assert [a.action for a in actions] == ["connect", "stop"]


ASKED = "Put the plate on the stage, then press Run the recipe."
RECIPE = Recipe(
    name="journal-recipe",
    version=1,
    title="A recipe of the journal's tests",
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
            (Ask("plate-on", lambda f: ASKED),),
            lambda f: None,
        ),
    ),
)


def test_the_recipes_own_steps_write_no_line(run_doc: Path) -> None:
    stands: list[Microscope] = []

    def opener() -> Microscope:
        stands.append(_fake_stand())
        return stands[-1]

    held = _closed_session(run_doc, opener)
    try:
        held.record_actions()
        held.run_recipe(RECIPE)
        outcome = _ended(held)
        lines = _lines(held)
    finally:
        held.close()
        for stand in stands:
            stand.close()

    assert stands, "the recipe connected the stand"
    opened, pressed, ended = lines
    assert isinstance(opened, Opened)
    assert isinstance(pressed, ActionMade)
    assert (pressed.action, pressed.how) == ("recipe", "started")
    assert isinstance(ended, ActionEnded)
    assert (ended.of, ended.text) == (pressed.id, outcome)


def test_a_new_plate_has_its_own_journal_and_the_press_that_made_it_is_in_the_old_one(
    session: StandSession, run_doc: Path, tmp_path: Path
) -> None:
    session.record_actions()
    next_doc = tmp_path / "next" / "run.json"
    with session.journal.pressed(Place("tool", "done")):
        session.new_run(next_doc)
    session.jog_z(1.0)
    _ended(session)
    new = _actions(session)
    assert session.journal._flush(WAIT_S)
    old = read_journal(journal_path(run_doc)).lines

    assert [line.action for line in old if isinstance(line, ActionMade)] == [
        "new-plate"
    ]
    assert [a.action for a in new] == ["jog-z"]


def test_a_folder_that_holds_only_a_journal_is_a_new_plates(
    session: StandSession, tmp_path: Path
) -> None:
    session.record_actions()
    folder = tmp_path / "left"
    folder.mkdir()
    (folder / "run.journal.jsonl").write_bytes(b"")

    session.new_run(folder / "run.json")

    assert session.run_doc == folder / "run.json"


def test_a_journal_opened_again_keeps_its_first_last_day(
    fake_microscope: Microscope, run_doc: Path
) -> None:
    first = Opened(
        utc=datetime(2026, 1, 1, tzinfo=timezone.utc),
        last_day=date(2027, 1, 2),
        smc_version="0.0.0",
        stand="demo",
        dry_run=False,
    )
    append_lines(journal_path(run_doc), [dump_line(first)])
    held = StandSession(fake_microscope, run_doc, entry_points=_entry_points())
    try:
        held.record_actions()
        held.jog_z(1.0)
        _ended(held)
        lines = _lines(held)
    finally:
        held.close()

    opened = [line for line in lines if isinstance(line, Opened)]
    assert [line.last_day for line in opened] == [date(2027, 1, 2)] * 2


def test_close_writes_what_is_queued_and_records_no_more(
    fake_microscope: Microscope, run_doc: Path
) -> None:
    held = StandSession(fake_microscope, run_doc, entry_points=_entry_points())
    held.record_actions()
    held.jog_z(1.0)
    _ended(held)
    held.close()
    lines = read_journal(journal_path(run_doc)).lines
    held.stop()

    assert held.journal.on is False
    assert [line.action for line in lines if isinstance(line, ActionMade)] == ["jog-z"]
    assert read_journal(journal_path(run_doc)).lines == lines


def test_close_during_a_run_writes_the_stop_and_how_the_run_ended(
    fake_microscope: Microscope, run_doc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = StandSession(fake_microscope, run_doc, entry_points=_entry_points())
    held.record_actions()
    _Stub.behaviour["slow"] = "wait"
    held.run("slow", [])
    assert _Stub.started.wait(WAIT_S)
    send = fake_microscope.stop

    def stop_then_let_go() -> None:
        send()
        _Stub.release.set()

    monkeypatch.setattr(fake_microscope, "stop", stop_then_let_go)
    held.close()

    assert held.journal.on is False, "the close left the journal open"
    lines = read_journal(journal_path(run_doc)).lines
    pressed, stopped = [line for line in lines if isinstance(line, ActionMade)]
    assert (pressed.action, stopped.action, stopped.page) == ("run", "stop", None)
    (ended,) = [line for line in lines if isinstance(line, ActionEnded)]
    assert (ended.of, ended.how) == (pressed.id, "stopped")


# --- every action of the pages -----------------------------------------------------------------


def _reached_by_the_views() -> set[str]:
    """The methods of the page the two views name, called there or handed to what calls them."""
    names: set[str] = set()
    for view in ("tool_page.py", "plate_page.py"):
        source = (Path(smc.ui.__file__).parent / view).read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Attribute)
                and node.value.attr == "page"
                and isinstance(node.value.value, ast.Name)
                and node.value.value.id == "self"
                and inspect.isfunction(
                    inspect.getattr_static(PlatePage, node.attr, None)
                )
            ):
                names.add(node.attr)
    return names


def _marked(owner: type, name: str) -> bool:
    return hasattr(getattr(owner, name, None), "__journalled__")


def _calls_a_marked_one(name: str) -> bool:
    source = textwrap.dedent(inspect.getsource(getattr(PlatePage, name)))
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        target = node.func.value
        if isinstance(target, ast.Name) and target.id == "self":
            owner: type = PlatePage
        elif isinstance(target, ast.Attribute) and target.attr == "_session":
            owner = StandSession
        else:
            continue
        if _marked(owner, node.func.attr):
            return True
    return False


def test_every_action_of_the_pages_is_journalled_or_named_as_none() -> None:
    reached = _reached_by_the_views()
    assert {"jog_z", "add_field_here", "stop"} <= reached, "the views were not read"

    silent = sorted(
        name
        for name in reached - NOT_ACTIONS
        if not _marked(PlatePage, name) and not _calls_a_marked_one(name)
    )

    assert silent == []
    assert reached >= NOT_ACTIONS, "a name the views no longer reach"
    assert [name for name in NOT_ACTIONS if _marked(PlatePage, name)] == []
