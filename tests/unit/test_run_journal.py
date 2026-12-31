"""``smc.run.journal``: the lines of the journal of the user's actions, its file and its reader (m5 §44, ADR-0016)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from smc.run.journal import (
    JOURNAL_VERSION,
    KEPT_MONTHS,
    ActionEnded,
    ActionMade,
    JournalLine,
    Opened,
    ScreenShown,
    dump_line,
    journal_path,
    last_day_from,
    only_a_journal,
    parse_journal,
    read_journal,
    screen_times,
)

T0 = datetime(2026, 12, 31, 9, 0, tzinfo=timezone.utc)


def _at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def _opened(seconds: float = 0, last_day: date = date(2027, 6, 30)) -> Opened:
    return Opened(
        utc=_at(seconds),
        last_day=last_day,
        smc_version="1.0",
        stand="demo-sample",
        dry_run=False,
    )


def _screen(seconds: float, screen: str, *, step: str | None = None) -> ScreenShown:
    return ScreenShown(utc=_at(seconds), page="tool", screen=screen, step=step)


def _action(
    seconds: float,
    action: str,
    screen: str | None = "plate",
    *,
    how: str = "done",
    step: str | None = None,
) -> ActionMade:
    return ActionMade(
        utc=_at(seconds),
        page=None if screen is None else "tool",
        screen=screen,
        step=step,
        id=f"{action}-{seconds}",
        action=action,
        how=how,  # type: ignore[arg-type]
    )


def test_every_kind_of_line_comes_back_as_written() -> None:
    lines: tuple[JournalLine, ...] = (
        _opened(),
        ScreenShown(
            utc=_at(1), page="bench", screen="stand", step=None, ask="connect-on"
        ),
        ActionMade(
            utc=_at(2),
            page="tool",
            screen="plate",
            id="abc",
            action="run",
            what={
                "plugin": "scan",
                "params": ("wells=A1", "n=2"),
                "resume": True,
                "dx_um": 1.5,
                "n": 3,
                "name": "µm",
            },
            how="started",
            why="",
        ),
        ActionEnded(utc=_at(3), of="abc", how=None, text="scan: done"),
        ActionEnded(utc=_at(4), of="abc", how="stopped", text=""),
    )

    texts = [dump_line(line) for line in lines]
    assert all(text.isascii() and "\n" not in text for text in texts)
    read = parse_journal("".join(f"{t}\n" for t in texts).encode("utf-8"))

    assert read.problems == ()
    assert read.lines == lines
    assert read.last_day == date(2027, 6, 30)
    # The types of what changed come back too: a flag is a flag, a number a number.
    what = read.lines[2].what  # type: ignore[union-attr]
    assert type(what["resume"]) is bool
    assert type(what["n"]) is int
    assert type(what["dx_um"]) is float


def test_a_torn_last_line_loses_only_itself() -> None:
    whole = dump_line(_screen(1, "plate"))
    torn = dump_line(_screen(2, "focus"))[:20]

    read = parse_journal(f"{dump_line(_opened())}\n{whole}\n{torn}".encode())

    assert read.lines == (_opened(), _screen(1, "plate"))
    assert len(read.problems) == 1
    assert read.problems[0].startswith("line 3: ")


def test_a_line_of_a_newer_version_is_a_problem_and_the_others_are_read() -> None:
    newer = dump_line(_screen(1, "plate")).replace(
        f'"v":{JOURNAL_VERSION}', f'"v":{JOURNAL_VERSION + 1}'
    )

    read = parse_journal(
        f"{dump_line(_opened())}\n{newer}\nnot json\n[1]\n"
        f'{{"v":1,"line":"other"}}\n\n{dump_line(_screen(2, "focus"))}\n'.encode()
    )

    assert read.lines == (_opened(), _screen(2, "focus"))
    assert [problem.split(":", 1)[0] for problem in read.problems] == [
        "line 2",
        "line 3",
        "line 4",
        "line 5",
    ]
    assert "newer smc" in read.problems[0]


def test_a_journal_that_is_not_there_has_no_line(tmp_path: Path) -> None:
    read = read_journal(tmp_path / "run.journal.jsonl")

    assert (read.lines, read.problems, read.last_day) == ((), (), None)


def test_the_journal_lies_beside_its_run_document(tmp_path: Path) -> None:
    assert journal_path(tmp_path / "run.json") == tmp_path / "run.journal.jsonl"
    assert journal_path(tmp_path / "b.doc.json") == tmp_path / "b.doc.journal.jsonl"


@pytest.mark.parametrize(
    ("today", "last"),
    [
        (date(2026, 8, 31), date(2027, 2, 28)),
        (date(2027, 8, 31), date(2028, 2, 29)),
        (date(2024, 2, 29), date(2024, 8, 29)),
        (date(2026, 12, 31), date(2027, 6, 30)),
        (date(2026, 1, 15), date(2026, 7, 15)),
    ],
)
def test_the_last_day_is_six_months_later_at_the_end_of_a_short_month_too(
    today: date, last: date
) -> None:
    assert KEPT_MONTHS == 6
    assert last_day_from(today) == last


def test_a_folder_with_a_journal_alone_is_empty_and_with_anything_else_is_not() -> None:
    assert only_a_journal([])
    assert only_a_journal(["run.journal.jsonl"])
    assert only_a_journal(["run.journal.jsonl", "other.journal.jsonl"])
    assert not only_a_journal(["run.journal.jsonl", "run.json"])
    assert not only_a_journal(["run.labels.jsonl"])
    assert not only_a_journal(["journal.jsonl.bak"])


def test_the_time_of_a_screen_ends_where_another_begins() -> None:
    lines: tuple[JournalLine, ...] = (
        _opened(),
        _screen(0, "plate"),
        _action(10, "choose-recipe"),
        _action(20, "recipe", how="started"),
        _screen(30, "going", step="map"),
        ActionEnded(utc=_at(70), of="x", how="done", text=""),
        _screen(90, "focus", step="lock"),
        # Another tab shows the plate screen meanwhile, then this one the focus again:
        # one sequence, whichever tab wrote the line.
        _screen(100, "plate"),
        _screen(110, "focus", step="lock"),
        # An action that shows a new place without a screen line starts that screen's time.
        _action(120, "jog-z", "marks"),
        # A STOP from the close of the command has no page: it shows no screen.
        _action(130, "stop", None),
        # A restart: the time of the screen before ends at its last line, not at the
        # next morning's first.
        _opened(86_400),
        _screen(86_400, "plate"),
        _action(86_405, "wells", how="refused"),
    )

    times = screen_times(lines)

    by_screen = {(t.screen, t.step): t for t in times}
    assert [(t.screen, t.step) for t in times] == [
        ("plate", None),
        ("going", "map"),
        ("focus", "lock"),
        ("marks", None),
    ]
    assert by_screen["plate", None].seconds == 30 + 10 + 5
    assert by_screen["going", "map"].seconds == 60
    assert by_screen["focus", "lock"].seconds == 10 + 10
    assert by_screen["marks", None].seconds == 10
    assert dict(by_screen["plate", None].actions) == {
        "choose-recipe": 1,
        "recipe": 1,
        "wells": 1,
    }
    assert by_screen["plate", None].refused == 1
    assert dict(by_screen["marks", None].actions) == {"jog-z": 1}
    assert dict(by_screen["going", "map"].actions) == {}
    assert all(t.page == "tool" for t in times)


def test_a_line_stamped_before_the_one_ahead_of_it_takes_no_time_back() -> None:
    # A STOP is written after it was sent and carries the time of the press (D6).
    lines = (
        _opened(),
        _screen(0, "going"),
        _screen(50, "plate"),
        _action(40, "stop"),
        _screen(60, "going"),
    )

    times = screen_times(lines)

    assert {t.screen: t.seconds for t in times} == {"going": 50.0, "plate": 10.0}
    assert all(t.seconds >= 0 for t in times)


def test_no_line_no_screen() -> None:
    assert screen_times(()) == ()
    assert screen_times((_opened(),)) == ()
