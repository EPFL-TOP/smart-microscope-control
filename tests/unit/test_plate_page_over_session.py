"""Two plate pages over one stand session: one activity, one STOP, one state, two views (m5 §29.2 D5, #780).

``PlatePage.over(session)`` builds a page over a session made elsewhere: the server of the bench
and the operator's tool (#782), and this test. The stand, the activity and STOP are the
session's, so every page over it sees one state (FM-151); the plate, the selection and the
captures are each page's own. Threads meet on ``threading.Event`` with a bound (FM-44).
"""

from __future__ import annotations

import ast
import gc
import threading
import weakref
from collections.abc import Iterator
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest

import smc.ui.controller as controller_module
from smc.hardware import Microscope
from smc.hardware.capabilities import ObjectiveTurret
from smc.hardware.profile import Profile
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.registry import GROUP
from smc.testing import FakeCore
from smc.ui.controller import PlatePage
from smc.ui.session import StandSession

WAIT_S = 10.0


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


class Quick:
    """A tool that ends at once."""

    name = provides = "quick"
    Params = NoParams
    Result = NoResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    summary = "A test stand-in that ends at once."

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        return NoResult()


def _entry_points() -> list[EntryPoint]:
    return [
        EntryPoint(name=cls.name, value=f"{__name__}:{cls.__name__}", group=GROUP)
        for cls in (Slow, Quick)
    ]


@pytest.fixture
def session(fake_microscope: Microscope, tmp_path: Path) -> Iterator[StandSession]:
    Slow.started = threading.Event()
    Slow.release = threading.Event()
    held = StandSession(
        fake_microscope, tmp_path / "run.json", entry_points=_entry_points()
    )
    try:
        yield held
    finally:
        Slow.release.set()
        held.close()


def _ended(page: PlatePage) -> str:
    assert page.join(WAIT_S), "the activity did not end"
    outcome = page.status().outcome
    assert outcome is not None
    return outcome


def test_two_pages_over_one_session_refuse_a_second_activity(
    session: StandSession,
) -> None:
    first = PlatePage.over(session)
    second = PlatePage.over(session)
    assert first.session is session
    assert second.session is session

    first.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    # The other page sees the activity as its own tick would, and refuses one of its own.
    assert second.status().running == "slow"
    with pytest.raises(RuntimeError, match=r"^slow is running$"):
        second.run("quick", [])
    with pytest.raises(RuntimeError, match=r"^slow is running$"):
        second.snap()

    Slow.release.set()
    assert _ended(first).startswith("slow done in ")


def test_stop_on_one_page_ends_the_run_the_other_started(
    session: StandSession,
) -> None:
    first = PlatePage.over(session)
    second = PlatePage.over(session)

    first.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    second.stop()
    Slow.release.set()

    assert _ended(first) == "slow stopped"
    note = second.status().stop_note
    assert note is not None
    assert note.startswith("slow told to stop; ")
    assert first.status().stop_note == note


def test_each_page_keeps_its_own_selection_over_one_session(
    session: StandSession,
) -> None:
    first = PlatePage.over(session)
    second = PlatePage.over(session)

    first.select_text("A1:A3")
    second.select_text("B2")
    assert first.selection == ("A1", "A2", "A3")
    assert second.selection == ("B2",)

    # One state of the stand: an activity one page ran has ended for both (FM-151).
    assert first.activities_ended == second.activities_ended == 0
    first.run("quick", [])
    assert _ended(second).startswith("quick done in ")
    assert first.activities_ended == second.activities_ended == 1
    assert first.selection == ("A1", "A2", "A3")
    assert second.selection == ("B2",)


def test_the_page_keeps_no_attribute_the_session_holds(
    session: StandSession,
) -> None:
    page = PlatePage.over(session)
    page.select_text("C4")
    page.run("quick", [])
    _ended(page)

    shared = set(vars(page)) & set(vars(session))
    # Each has a lock of its own (m5 §29.2 D4): the page's guards its view, the session's its
    # stand, and they are never the same lock.
    assert shared == {"_lock"}
    assert page._lock is not session._lock
    # The state the bench used to hold itself is the session's now, and read through it.
    for name in (
        "_microscope",
        "_current_run",
        "_outcome",
        "_frame",
        "_worker",
        "_chain",
    ):
        assert name in vars(session)
        assert name not in vars(page)


def test_the_benchs_turn_asks_its_own_registered_plate(
    session: StandSession,
    fake_microscope: Microscope,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The drive bar's turn is capped by the registration of the page's own plate (m2 §15.7):
    # the page lends its hooks to the turn, and the turn asks the page, on the worker.
    page = PlatePage.over(session)
    real = page._registered_plate
    asked: list[str] = []

    def spy(doc: Any) -> Any:
        asked.append(threading.current_thread().name)
        return real(doc)

    monkeypatch.setattr(page, "_registered_plate", spy)
    labels = fake_microscope.require(ObjectiveTurret).labels()

    page.objective(labels[1], confirm=True)

    assert _ended(page).startswith("objective set: ")
    assert asked == ["smc-ui-objective set"]


def test_a_page_dropped_with_its_stand_frees_it_without_the_collector(
    tmp_path: Path,
) -> None:
    # Nothing of the page points back at it (FM-92): a connected page dropped without
    # `release()` (a notebook, a test, an exception before the command's own) frees its
    # session, its facade and its core by reference count, as the bench did before #780.
    core = FakeCore.demo_like()
    stand = Microscope.from_core(cast("Any", core), Profile.demo())
    gc.disable()
    try:
        page = PlatePage(stand, tmp_path / "run.json", entry_points=_entry_points())
        page.run("quick", [])
        assert page.join(WAIT_S)
        alive = [weakref.ref(thing) for thing in (page, page.session, stand, core)]
        del page, stand, core
        assert [ref() is None for ref in alive] == [True, True, True, True]
    finally:
        gc.enable()


def test_the_page_calls_nothing_while_it_holds_its_lock() -> None:
    # The page's half of m5 §29.2 D4: its own lock guards a few of its attributes and is never
    # held across a call (into the session above all, whose lock a hook may then wait for).
    # A walk of the source, so that a call put inside one of those sections is a failure here.
    source = Path(controller_module.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    page = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "PlatePage"
    )
    sections = [
        node
        for node in ast.walk(page)
        if isinstance(node, ast.With)
        and any(ast.unparse(item.context_expr) == "self._lock" for item in node.items)
    ]
    assert len(sections) >= 6  # preset, load and forget, the map's cells, the offsets
    calls = [
        ast.unparse(call)
        for section in sections
        for statement in section.body
        for call in ast.walk(statement)
        if isinstance(call, ast.Call)
    ]
    assert calls == []
