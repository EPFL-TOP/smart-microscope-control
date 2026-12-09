"""The stand session starts the next plate in place: a new run document, the stand still held (m5 §30 D10, #858).

``StandSession.new_run`` switches the session to a run document that is not there yet, once no
activity goes, and forgets what the last plate left on the status. The tests run the session on
``FakeCore`` with two stub tools (a quick one that reports progress and a slow one that waits), as
``test_stand_session.py`` does, and never import the page. Threads meet on ``threading.Event``
with a bound, never on a sleep (FM-44).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from importlib.metadata import EntryPoint
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar, cast

import pytest

from smc.hardware import Microscope
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.registry import GROUP
from smc.recipes import Ask, Connect, Recipe, Step
from smc.run import RunDocument
from smc.ui.guide import CALIBRATIONS_FOLDER, GotoAnswer, focus_map_file
from smc.ui.session import StandSession

#: Bounded waits (FM-44): long enough for a slow CI runner, never forever.
WAIT_S = 10.0


class NoParams(PluginParams):
    pass


class NoResult(PluginResult):
    pass


class _Stub:
    """A tool of the test: ``Quick`` reports three fields and ends, ``Slow`` waits until released or stopped."""

    Params = NoParams
    Result = NoResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    name: str
    provides: str
    summary = "A test stand-in."

    started: ClassVar[threading.Event] = threading.Event()
    release: ClassVar[threading.Event] = threading.Event()


class Quick(_Stub):
    name = provides = "quick"

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        ctx.progress(1, 3, "field")
        ctx.progress(3, 3, "field")
        return NoResult()


class Slow(_Stub):
    name = provides = "slow"

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        _Stub.started.set()
        _Stub.release.wait(WAIT_S)
        ctx.raise_if_stopped()
        return NoResult()


class After(_Stub):
    name = provides = "after"
    reads = ("quick",)

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        ctx.progress(2, 2, "field")
        return NoResult()


def _entry_points() -> list[EntryPoint]:
    return [
        EntryPoint(name=cls.name, value=f"{__name__}:{cls.__name__}", group=GROUP)
        for cls in (Quick, Slow, After)
    ]


@pytest.fixture(autouse=True)
def _fresh_state() -> Iterator[None]:
    _Stub.started = threading.Event()
    _Stub.release = threading.Event()
    try:
        yield
    finally:
        _Stub.release.set()


@pytest.fixture
def run_doc(tmp_path: Path) -> Path:
    return tmp_path / "runs" / "run.json"


@pytest.fixture
def session(
    fake_microscope: Microscope, run_doc: Path
) -> Iterator[Callable[[], StandSession]]:
    """A factory: the session connected to the fake stand, its runs folder made; closed afterwards."""
    held: list[StandSession] = []

    def make() -> StandSession:
        run_doc.parent.mkdir(exist_ok=True)
        made = StandSession(fake_microscope, run_doc, entry_points=_entry_points())
        held.append(made)
        return made

    try:
        yield make
    finally:
        _Stub.release.set()
        for made in held:
            made.close()


def _ended(session: StandSession) -> str:
    assert session.join(WAIT_S), "the activity did not end"
    outcome = session.status().outcome
    assert outcome is not None
    return outcome


def _next(run_doc: Path, n: int = 1) -> Path:
    return run_doc.parent / f"plate-2026-12-09-{n}" / "run.json"


def test_new_run_switches_the_run_document_and_makes_its_folder_and_keeps_the_stand(
    session: Callable[[], StandSession], run_doc: Path
) -> None:
    held = session()
    held.run("quick", [])
    _ended(held)
    new = _next(run_doc)

    held.new_run(new)

    assert held.run_doc_as_given == new
    assert held.run_doc == new.absolute()
    assert held.calibrations_folder == new.parent / CALIBRATIONS_FOLDER
    assert held.focus_map_path == focus_map_file(new.absolute())
    assert held.connected
    assert new.parent.is_dir()
    # Nothing is written: the first stamp of the new timeline is the recipe's own.
    assert not new.exists()
    document, unreadable = held.document()
    assert unreadable is None
    assert document.stages == {}


def test_new_run_touches_no_file_while_an_activity_goes(
    session: Callable[[], StandSession],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-238: a stat or a mkdir at the press of an operator whose scan goes is work the loop does
    # not need to do for a refusal. The spies record every path looked at or made, from any thread.
    held = session()
    held.run("slow", [])
    assert _Stub.started.wait(WAIT_S)
    new = _next(run_doc)
    looked: list[Path] = []
    made: list[Path] = []
    original_exists, original_mkdir = Path.exists, Path.mkdir

    def exists(self: Path, *args: Any, **kwargs: Any) -> bool:
        looked.append(self)
        return original_exists(self, *args, **kwargs)

    def mkdir(self: Path, *args: Any, **kwargs: Any) -> None:
        made.append(self)
        original_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "exists", exists)
    monkeypatch.setattr(Path, "mkdir", mkdir)

    with pytest.raises(RuntimeError, match=r"^slow is running$"):
        held.new_run(new)

    assert new not in looked
    assert new.parent not in looked
    assert new.parent not in made
    assert held.run_doc_as_given == run_doc


def test_new_run_is_refused_after_close(
    session: Callable[[], StandSession], run_doc: Path
) -> None:
    held = session()
    held.close()
    with pytest.raises(RuntimeError, match=r"^the page is closed$"):
        held.new_run(_next(run_doc))
    assert not _next(run_doc).parent.exists()
    assert held.run_doc_as_given == run_doc


def test_new_run_never_overwrites_an_existing_document_or_a_folder_of_that_name(
    session: Callable[[], StandSession], run_doc: Path
) -> None:
    held = session()
    held.run("quick", [])
    _ended(held)
    before = run_doc.read_bytes()

    # The run document itself, and a folder named for it: both are "there".
    with pytest.raises(ValueError, match="exists already"):
        held.new_run(run_doc)
    folder_named_run_json = _next(run_doc)
    folder_named_run_json.mkdir(parents=True)
    with pytest.raises(ValueError, match="exists already"):
        held.new_run(folder_named_run_json)

    assert run_doc.read_bytes() == before
    assert held.run_doc_as_given == run_doc


def test_new_run_with_a_missing_runs_folder_is_a_refusal_and_creates_no_tree(
    session: Callable[[], StandSession], tmp_path: Path, run_doc: Path
) -> None:
    held = session()
    missing = tmp_path / "typed-wrong" / "plate-2026-12-09-1"

    with pytest.raises(RuntimeError, match="could not make or look into") as error:
        held.new_run(missing / "run.json")

    assert str(missing) in str(error.value)
    assert not (tmp_path / "typed-wrong").exists()
    assert held.run_doc_as_given == run_doc


def test_new_run_says_the_systems_reason_and_names_the_folder_once_as_typed(
    session: Callable[[], StandSession],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-288: ``str`` of an OSError spells its file name with ``repr``, every backslash doubled,
    # and not as the operator typed it; the line says the folder once and the system's reason.
    held = session()
    new = _next(run_doc)

    def refused(self: Path, *args: object, **kwargs: object) -> None:
        raise PermissionError(13, "Access is denied", r"C:\smc\runs\plate-2026-12-09-1")

    monkeypatch.setattr(Path, "mkdir", refused)
    with pytest.raises(RuntimeError) as error:
        held.new_run(new)

    text = str(error.value)
    assert str(new.parent) in text
    assert "Access is denied" in text
    assert "C:\\\\smc" not in text
    assert held.run_doc_as_given == run_doc


def test_new_run_whose_folder_cannot_be_looked_at_is_a_refusal_not_a_defect(
    session: Callable[[], StandSession],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # ``Path.exists`` re-raises what a dropped share or a refused search answers (Python 3.10 to
    # 3.13): the tool shows the refusal's line, not "that action failed on the page" (FM-98).
    held = session()
    new = _next(run_doc)

    def exists(self: Path, *args: object, **kwargs: object) -> bool:
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, "exists", exists)
    with pytest.raises(RuntimeError, match="could not make or look into") as error:
        held.new_run(new)

    assert "Permission denied" in str(error.value)
    assert held.run_doc_as_given == run_doc


def test_new_run_accepts_an_empty_folder_a_lost_race_left_behind(
    session: Callable[[], StandSession], run_doc: Path
) -> None:
    held = session()
    new = _next(run_doc)
    new.parent.mkdir()

    held.new_run(new)

    assert held.run_doc_as_given == new


def test_new_run_refuses_a_folder_that_holds_anything_and_makes_no_switch(
    session: Callable[[], StandSession], run_doc: Path
) -> None:
    # A sync client restoring another plate's frames, a second PC on the share: the folder
    # exists with no run.json in it, and the scan's frames would land beside theirs.
    held = session()
    new = _next(run_doc)
    new.parent.mkdir()
    (new.parent / "B2_0001.tif").write_bytes(b"another plate's frame")

    with pytest.raises(ValueError, match="holds files already"):
        held.new_run(new)

    assert held.run_doc_as_given == run_doc
    assert [path.name for path in new.parent.iterdir()] == ["B2_0001.tif"]


def test_new_run_asks_again_under_the_lock_when_an_activity_starts_while_the_folder_is_made(
    session: Callable[[], StandSession],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Another tab presses Run between the busy check and the switch (the window holds a stat and
    # a mkdir, long on a share): the document must not change under the activity, whose records
    # are written to ``self._run_doc`` as they come (FM-238, FM-70).
    held = session()
    new = _next(run_doc)
    original = Path.mkdir
    fired: list[Path] = []

    def mkdir(self: Path, *args: Any, **kwargs: Any) -> None:
        original(self, *args, **kwargs)
        if self == new.parent and not fired:
            fired.append(self)
            held.run("slow", [])
            assert _Stub.started.wait(WAIT_S)

    monkeypatch.setattr(Path, "mkdir", mkdir)
    with pytest.raises(RuntimeError, match=r"^slow is running$"):
        held.new_run(new)

    assert held.run_doc_as_given == run_doc


def test_new_run_asks_again_under_the_lock_when_the_page_closes_while_the_folder_is_made(
    session: Callable[[], StandSession],
    run_doc: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    held = session()
    new = _next(run_doc)
    original = Path.mkdir

    def mkdir(self: Path, *args: Any, **kwargs: Any) -> None:
        original(self, *args, **kwargs)
        if self == new.parent:
            held._closed = True

    monkeypatch.setattr(Path, "mkdir", mkdir)
    with pytest.raises(RuntimeError, match=r"^the page is closed$"):
        held.new_run(new)

    assert held.run_doc_as_given == run_doc


def test_a_report_still_in_the_queue_is_not_the_new_plates_progress(
    session: Callable[[], StandSession], run_doc: Path
) -> None:
    # The operator can press before any tick has read the last report: the queue, not only the
    # status, is the last plate's (``_ended`` in the other tests reads the status, which drains it).
    held = session()
    held.run("quick", [])
    assert held.join(WAIT_S)

    held.new_run(_next(run_doc))

    assert held.status().progress is None


def _a_plate_s_worth_of_status(held: StandSession) -> None:
    """Leave on the session what a finished plate leaves: the recipe's line, a chain, reports, a drive's text."""
    held.run_recipe(RECIPE)
    _ended(held)
    held.run_chain(("quick", "after"), {})
    _ended(held)
    held.say_goto("going to A1", GotoAnswer("A1", "going", False, ""))
    # What only a scan sets, stood in for by hand: a counting worker, why another did not
    # count, a resumed scan's count and a STOP pressed in a scan.
    counted = SimpleNamespace(
        generation=1,
        started_utc=datetime.now(timezone.utc),
        scanning=False,
        live=SimpleNamespace(snapshot=lambda: None),
    )
    held._live_worker = cast("Any", counted)
    held._live_off = "a dry run counts nothing"
    held._counted_over = ("scan", 72)
    held._stopped_activity.add("scan")


RECIPE = Recipe(
    name="new-run-recipe",
    version=1,
    title="A recipe of the test",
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
            (Ask("plate-on", lambda f: "Put the plate on."),),
            lambda f: None,
        ),
    ),
)


def test_new_run_clears_what_the_last_plate_left_on_the_status(
    session: Callable[[], StandSession], run_doc: Path
) -> None:
    held = session()
    _a_plate_s_worth_of_status(held)
    before = held.status()
    # The fixture is not vacuous: every field the test clears was set.
    assert before.outcome is not None
    assert before.progress is not None
    assert before.clock is not None
    assert before.clock.last is not None
    assert before.recipe is not None
    assert before.chain is not None
    assert before.goto == "going to A1"
    assert before.live is not None
    assert before.live_off
    assert held._reported
    assert held._attempts
    assert held._counted_over == ("scan", 72)
    assert held._stopped_activity == {"scan"}
    ended = held.activities_ended

    held.new_run(_next(run_doc))

    after = held.status()
    assert after.outcome is None
    assert after.progress is None
    assert after.clock is None
    assert after.recipe is None
    assert after.chain is None
    assert after.live is None
    assert after.live_off == ""
    assert after.goto == ""
    assert after.goto_answer is None
    assert held._reported == {}
    assert held._stopped_activity == set()
    assert held._attempts == {}
    assert held._counted_over is None
    assert held._first_report is None
    assert held._last_report is None
    assert held.activities_ended == ended


def test_new_run_keeps_the_stands_halt_and_its_stop_note(
    session: Callable[[], StandSession], run_doc: Path
) -> None:
    # STOP is the operator's last word until Resume: a new plate does not lift it.
    held = session()
    held.run("slow", [])
    assert _Stub.started.wait(WAIT_S)
    held.stop()
    _Stub.release.set()
    _ended(held)
    note = held.status().stop_note
    assert note is not None
    assert held.status().halted

    held.new_run(_next(run_doc))

    after = held.status()
    assert after.halted
    assert after.stop_note == note
    held.resume()
    assert not held.status().halted


def test_the_next_activity_writes_into_the_new_run_document(
    session: Callable[[], StandSession], run_doc: Path
) -> None:
    held = session()
    held.run("quick", [])
    _ended(held)
    old = run_doc.read_bytes()
    new = _next(run_doc)

    held.new_run(new)
    held.run("quick", [])
    _ended(held)

    assert "quick" in RunDocument.load(new).stages
    assert run_doc.read_bytes() == old
