"""``smc.ui.journal``: what an action of the pages is, and the thread that writes it (m5 §44, D2 to D7)."""

from __future__ import annotations

import logging
import math
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from smc.run.journal import (
    ActionMade,
    JournalLine,
    Opened,
    ScreenShown,
    journal_path,
    read_journal,
)
from smc.ui import journal as module
from smc.ui.journal import (
    BUSY_WORDS,
    JOURNAL_NOT_SAVED,
    WORDS_NOT_KEPT,
    Place,
    SessionJournal,
    journalled,
    not_a_refusal,
    noted,
    refusal,
    silence,
    started,
    unrecorded,
)

PLATE = Place("tool", "plate")


class _Page:
    """A page of actions, as ``StandSession`` and ``PlatePage`` mark theirs."""

    def __init__(self, journal: SessionJournal) -> None:
        self.journal = journal
        self.called: list[str] = []

    @journalled("outer", "n")
    def outer(self, n: object) -> None:
        self.inner(n)

    @journalled("inner", "n", "name")
    def inner(self, n: object, name: str | None = None) -> str:
        self.called.append("inner")
        return "done"

    @journalled("wells")
    def chosen(self, names: Sequence[str]) -> None:
        noted(chosen=len(names))

    @journalled("raises")
    def raises(self, message: str) -> None:
        raise RuntimeError(message)

    @journalled("says")
    def says(self, message: str) -> str:
        return refusal(message)

    @journalled("write")
    def wrote(self, message: str) -> None:
        refusal(message)
        not_a_refusal()

    @journalled("run")
    def run(self, message: str) -> Any:
        return started()

    @journalled(
        "typed",
        words=("{name} holds files", "{name} holds files: type another, {other}."),
    )
    def typed(self, message: str) -> str:
        return refusal(message)

    @journalled("busy", words=BUSY_WORDS)
    def busy(self, message: str) -> None:
        raise RuntimeError(message)


def _begun(tmp_path: Path) -> SessionJournal:
    journal = SessionJournal()
    journal.begin(tmp_path / "run.json", stand="demo-sample", dry_run=False)
    return journal


def _lines(journal: SessionJournal, tmp_path: Path) -> list[JournalLine]:
    assert journal.close(5.0)
    read = read_journal(journal_path(tmp_path / "run.json"))
    assert read.problems == ()
    return list(read.lines)


def _actions(lines: Sequence[JournalLine]) -> list[ActionMade]:
    return [line for line in lines if isinstance(line, ActionMade)]


def test_an_action_called_by_another_is_one_line(tmp_path: Path) -> None:
    journal = _begun(tmp_path)
    page = _Page(journal)

    with journal.pressed(PLATE):
        page.outer(3)
    page.inner(4, "b")

    lines = _lines(journal, tmp_path)
    assert isinstance(lines[0], Opened)
    assert (lines[0].stand, lines[0].dry_run) == ("demo-sample", False)
    first, second = _actions(lines)
    assert (first.action, first.what, first.how) == ("outer", {"n": 3}, "done")
    assert (first.page, first.screen) == ("tool", "plate")
    # Called outside any page's press: no page, no screen.
    assert (second.action, second.what, second.page) == (
        "inner",
        {"n": 4, "name": "b"},
        None,
    )
    assert page.called == ["inner", "inner"]


def test_a_value_noted_by_the_method_is_on_its_line(tmp_path: Path) -> None:
    journal = _begun(tmp_path)

    _Page(journal).chosen(["A1", "B2"])

    (line,) = _actions(_lines(journal, tmp_path))
    assert line.what == {"chosen": 2}


def test_a_refused_action_says_why_and_a_news_line_is_not_a_refusal(
    tmp_path: Path,
) -> None:
    journal = _begun(tmp_path)
    page = _Page(journal)

    with pytest.raises(RuntimeError, match="busy"):
        page.raises("busy")
    assert page.says("not there") == "not there"
    assert page.says("") == ""
    page.wrote("Offsets written into ti2e.toml")

    lines = _actions(_lines(journal, tmp_path))
    assert [(line.action, line.how, line.why) for line in lines] == [
        ("raises", "refused", "busy"),
        ("says", "refused", "not there"),
        ("says", "done", ""),
        ("write", "done", ""),
    ]


def test_an_action_that_starts_an_activity_ends_on_its_own_line(
    tmp_path: Path,
) -> None:
    journal = _begun(tmp_path)

    told = _Page(journal).run("scan")
    journal.ended(told, "done", "Scan: done")

    action, ended = _lines(journal, tmp_path)[1:]
    assert isinstance(action, ActionMade)
    assert action.how == "started"
    assert (ended.line, ended.of, ended.how, ended.text) == (  # type: ignore[union-attr]
        "ended",
        action.id,
        "done",
        "Scan: done",
    )


def test_a_press_the_page_refused_is_a_line_once(tmp_path: Path) -> None:
    journal = _begun(tmp_path)
    page = _Page(journal)

    with journal.pressed(PLATE):
        journal.refused("name the plate first")
        journal.refused("again")
    with journal.pressed(PLATE):
        page.inner(1)
        # The action has its own line: the warning it left is not a second one.
        journal.refused("a warning after it")
    journal.refused("no press at all")

    lines = _actions(_lines(journal, tmp_path))
    assert [(line.action, line.how, line.why) for line in lines] == [
        ("press", "refused", "name the plate first"),
        ("inner", "done", ""),
    ]


def test_a_screen_is_written_when_it_changes_and_not_at_each_report(
    tmp_path: Path,
) -> None:
    journal = _begun(tmp_path)

    journal.shown(PLATE)
    journal.shown(PLATE)
    journal.shown(Place("tool", "focus", "lock", "focus-first"))
    journal.shown(Place("tool", "focus", "lock", "focus-other"))
    with journal.pressed(Place("tool", "marks")):
        _Page(journal).inner(1)
    journal.shown(Place("tool", "marks"))

    shown = [
        (line.screen, line.step, line.ask)
        for line in _lines(journal, tmp_path)
        if isinstance(line, ScreenShown)
    ]
    assert shown == [
        ("plate", None, None),
        ("focus", "lock", "focus-first"),
        ("focus", "lock", "focus-other"),
    ]


def test_a_worker_that_is_silenced_writes_no_line(tmp_path: Path) -> None:
    journal = _begun(tmp_path)
    page = _Page(journal)

    def worker() -> None:
        silence()
        page.inner(1)
        journal.shown(PLATE)
        journal.refused("from the worker")

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()
    page.inner(2)

    lines = _lines(journal, tmp_path)
    assert [line.line for line in lines] == ["opened", "action"]
    assert _actions(lines)[0].what == {"n": 2}


def test_a_journal_that_is_off_writes_nothing_and_starts_no_thread(
    tmp_path: Path,
) -> None:
    before = {t.ident for t in threading.enumerate()}
    journal = SessionJournal()
    page = _Page(journal)

    with journal.pressed(PLATE):
        page.inner(1)
        journal.refused("no")
    journal.shown(PLATE)
    journal.use(tmp_path / "run.json")

    assert {t.ident for t in threading.enumerate()} <= before
    assert page.called == ["inner"]
    assert journal.close(1.0)
    assert not journal_path(tmp_path / "run.json").exists()
    assert journal.problem == ""


class _Unsayable:
    def __str__(self) -> str:
        raise RuntimeError("no words")


def test_a_journal_that_cannot_make_or_write_a_line_never_fails_the_action(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="smc.ui.journal")
    folder = tmp_path / "plate"
    folder.mkdir()
    journal = SessionJournal()
    journal.begin(folder / "run.json", stand="demo-sample", dry_run=False)
    page = _Page(journal)

    # A number that is not finite is written as its text, and is no failure.
    page.inner(math.nan)
    page.inner(math.inf, "a")
    # A value that cannot be said loses its line, not the action.
    page.inner(_Unsayable())
    assert journal._flush(5.0)
    # The folder gone: the line cannot be written.
    folder.rename(tmp_path / "moved")
    page.inner(1)
    page.inner(2)
    assert journal._flush(5.0)
    assert page.called == ["inner"] * 5
    assert journal.problem == JOURNAL_NOT_SAVED.format(why="No such file or directory")
    said = [r for r in caplog.records if r.name == "smc.ui.journal"]
    assert len(said) == 1

    # The next line is tried: the folder back, it is written.
    (tmp_path / "moved").rename(folder)
    page.inner(3)
    assert journal.close(5.0)

    written = _actions(read_journal(journal_path(folder / "run.json")).lines)
    assert [line.what.get("n") for line in written] == ["nan", "inf", 3]


def test_no_login_and_no_path_reach_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = Path(r"C:\Users\Marguerite Yourcenar")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    run = tmp_path / "plates"
    run.mkdir()
    journal = SessionJournal()
    journal.begin(run / "run.json", stand="demo-sample", dry_run=False)
    page = _Page(journal)
    below = f"{run}/scan/0123/A1.tif"
    texts = (
        r"cannot read C:\Users\Marguerite Yourcenar\models\m.pt",
        "cannot read c:/users/marguerite yourcenar/models/m.pt",
        "'C:\\\\Users\\\\MARGUERITE YOURCENAR\\\\models\\\\m.pt' is not there",
        f"could not write {below}",
        f"could not write {str(run).upper()}/run.json",
        "model=/mnt/lab/other/model.pt",
        "x " * 400,
    )

    for text in texts:
        page.says(text)
    page.inner(Path(below), r"C:\Users\Marguerite Yourcenar\preset.toml")

    lines = _actions(_lines(journal, run))
    written = journal_path(run / "run.json").read_text(encoding="utf-8")
    assert "arguerite" not in written.lower()
    assert "yourcenar" not in written.lower()
    assert str(tmp_path).lower() not in written.lower()
    whys = [line.why for line in lines[: len(texts)]]
    assert whys[0] == r"cannot read ~\models\m.pt"
    assert whys[1] == "cannot read ~/models/m.pt"
    assert whys[3] == "could not write <run folder>/scan/0123/A1.tif"
    assert whys[4] == "could not write <run folder>/run.json"
    assert whys[5] == "model=model.pt"
    assert len(whys[6]) == 300
    assert whys[6].endswith("...")
    assert lines[-1].what == {
        # A Path spells itself with the platform's separator.
        "n": str(Path("<run folder>/scan/0123/A1.tif")),
        "name": r"~\preset.toml",
    }


def test_the_run_folder_below_the_home_folder_is_the_run_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    run = tmp_path / "plates"
    run.mkdir()
    journal = SessionJournal()
    journal.begin(run / "run.json", stand="demo-sample", dry_run=False)

    _Page(journal).says(f"could not write {run}/run.json or {tmp_path}/a.toml")

    (line,) = _actions(_lines(journal, run))
    assert line.why == "could not write <run folder>/run.json or ~/a.toml"


def test_a_file_name_an_os_error_quotes_keeps_its_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = Path(r"C:\Users\Marguerite Yourcenar")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    run = tmp_path / "plates"
    run.mkdir()
    journal = SessionJournal()
    journal.begin(run / "run.json", stand="demo-sample", dry_run=False)
    page = _Page(journal)
    # As str() of an OSError writes a Windows file name: every backslash doubled.
    doubled = str(run).replace("/", "\\").replace("\\", "\\\\")

    page.says(f"[Errno 13] Permission denied: '{doubled}\\\\run.json'")
    page.says(
        "[Errno 2] No such file: "
        "'C:\\\\Users\\\\Marguerite Yourcenar\\\\presets\\\\a.toml'"
    )

    assert [line.why for line in _actions(_lines(journal, run))] == [
        r"[Errno 13] Permission denied: '<run folder>\run.json'",
        r"[Errno 2] No such file: '~\presets\a.toml'",
    ]


def test_a_refusal_that_may_quote_what_was_typed_keeps_the_pages_sentence_only(
    tmp_path: Path,
) -> None:
    journal = _begun(tmp_path)
    page = _Page(journal)

    page.typed("mcurie holds files")
    page.typed("mcurie holds files: type another, mcurie-2.")
    page.typed("no preset named mcurie")
    assert page.typed("") == ""
    with pytest.raises(RuntimeError):
        page.busy("scan is running")

    lines = _actions(_lines(journal, tmp_path))
    assert [(line.how, line.why) for line in lines] == [
        ("refused", "... holds files"),
        # The sentence with the most words of its own, not the first that matches.
        ("refused", "... holds files: type another, ...."),
        ("refused", WORDS_NOT_KEPT),
        ("done", ""),
        ("refused", "... is running"),
    ]
    assert "mcurie" not in journal_path(tmp_path / "run.json").read_text("utf-8")


def test_what_the_page_does_by_itself_writes_no_line(tmp_path: Path) -> None:
    journal = _begun(tmp_path)
    page = _Page(journal)

    with journal.pressed(PLATE):
        with unrecorded():
            page.inner(1)
        page.inner(2)

    assert [line.what["n"] for line in _actions(_lines(journal, tmp_path))] == [2]


def test_a_plate_come_back_to_is_opened_again(tmp_path: Path) -> None:
    journal = _begun(tmp_path)
    page = _Page(journal)
    other = tmp_path / "other"
    other.mkdir()

    page.inner(1)
    journal.use(other / "run.json")
    page.inner(2)
    journal.use(tmp_path / "run.json")
    page.inner(3)

    # Without the second ``opened`` a reader gave the other plate's time to this one's screen.
    assert [line.line for line in _lines(journal, tmp_path)] == [
        "opened",
        "action",
        "opened",
        "action",
    ]


def test_a_journal_taken_away_is_begun_again(tmp_path: Path) -> None:
    journal = _begun(tmp_path)
    page = _Page(journal)
    path = journal_path(tmp_path / "run.json")

    page.inner(1)
    assert journal._flush(5.0)
    path.unlink()
    page.inner(2)

    assert [line.line for line in _lines(journal, tmp_path)] == ["opened", "action"]


def test_a_name_to_keep_that_the_method_lacks_is_refused_at_import() -> None:
    def move(self: object, dx_um: float) -> None: ...

    with pytest.raises(TypeError, match="move has no argument dz_um"):
        journalled("move", "dx_um", "dz_um")(move)


def test_close_waits_no_longer_than_its_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = threading.Event()
    real = module.append_lines

    def slow(path: Path, texts: Sequence[str]) -> None:
        held.wait(10)
        real(path, texts)

    monkeypatch.setattr(module, "append_lines", slow)
    journal = _begun(tmp_path)
    _Page(journal).inner(1)

    assert not journal.close(0.05)
    held.set()


def test_a_journal_opened_again_keeps_the_first_last_day(tmp_path: Path) -> None:
    first = _begun(tmp_path)
    _Page(first).inner(1)
    assert first.close(5.0)
    path = journal_path(tmp_path / "run.json")
    text = path.read_text(encoding="utf-8")
    known = read_journal(path).last_day
    assert known is not None
    path.write_text(
        text.replace(known.isoformat(), "2030-01-02"), encoding="utf-8", newline="\n"
    )

    again = _begun(tmp_path)
    _Page(again).inner(2)
    assert again.close(5.0)

    lines = read_journal(path).lines
    opened = [line for line in lines if isinstance(line, Opened)]
    assert [o.last_day.isoformat() for o in opened] == ["2030-01-02", "2030-01-02"]
