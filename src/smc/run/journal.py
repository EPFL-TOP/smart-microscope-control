"""The journal of the user's actions: its lines, its file and its reader (m5 §44, ADR-0016).

``<stem>.journal.jsonl`` lies beside the run document ``<stem>.json``: JSON lines, ASCII,
appended as the run goes (``smc.run.files.append_lines``), never rewritten, so that what the
user did is on disk when a page or a server dies. A line is one of: **opened** (a journal
begun, and again after a restart: its last day, the version of smc, the stand), **screen**
(a page shows another screen or question), **action** (what the user asked for, and what came
of it) and **ended** (how an action that went on the worker ended).

Nobody is named: the writer (``smc.ui.journal``) keeps no folder typed and no preset's file,
and takes the account's name out of the texts (m5 §44 D7). The deletion after
``KEPT_MONTHS`` is #1224's; the first line carries the day it is due.

Only the standard library, pydantic and ``smc.run.files``: the tool, ``scripts/dev/
recipe_times.py`` and a later collector (#1052) all read it.
"""

from __future__ import annotations

import calendar
import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Final, Literal, NamedTuple

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from smc.run.files import retry_on_permission_error

__all__ = [
    "JOURNAL_VERSION",
    "KEPT_MONTHS",
    "ActionEnded",
    "ActionMade",
    "JournalLine",
    "Opened",
    "RunJournal",
    "ScreenShown",
    "ScreenTime",
    "Value",
    "dump_line",
    "journal_path",
    "last_day_from",
    "only_a_journal",
    "parse_journal",
    "read_journal",
    "screen_times",
]

JOURNAL_VERSION: Final = 1
#: ADR-0016: deleted by smc after this long (#1224 builds the deletion).
KEPT_MONTHS: Final = 6
Value = str | int | float | bool | tuple[str, ...]

_SUFFIX: Final = ".journal.jsonl"


class _Line(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    #: On each line, not on the file: a newer smc appends to an older one.
    v: Literal[1] = 1
    utc: AwareDatetime


class Opened(_Line):
    """A journal begun, and begun again by each process that writes into it (D10)."""

    line: Literal["opened"] = "opened"
    #: The day it is deleted after; a restart keeps the first one's (``RunJournal.last_day``).
    last_day: date
    smc_version: str
    stand: str
    dry_run: bool


class _Placed(_Line):
    """Where the user was: the page, the screen, the recipe's step and question.

    All ``None`` for an action no page's press asked for (the command's ``close()``).
    """

    page: Literal["tool", "bench"] | None = None
    screen: str | None = None
    step: str | None = None
    ask: str | None = None


class ScreenShown(_Placed):
    """A page shows another screen or question."""

    line: Literal["screen"] = "screen"


class ActionMade(_Placed):
    """What the user asked for, and whether it was done, refused (``why``) or went on the worker."""

    line: Literal["action"] = "action"
    id: str
    action: str
    what: dict[str, Value] = {}
    how: Literal["done", "refused", "started"]
    why: str = ""


class ActionEnded(_Line):
    """How the action ``of`` that went on the worker ended.

    ``how`` is ``None`` where the activity does not judge itself (a connect, a live view, a
    drive): ``text`` says what happened.
    """

    line: Literal["ended"] = "ended"
    of: str
    how: Literal["done", "stopped", "failed"] | None = None
    text: str = ""


JournalLine = Opened | ScreenShown | ActionMade | ActionEnded

_LINES: Final[dict[str, type[_Line]]] = {
    "opened": Opened,
    "screen": ScreenShown,
    "action": ActionMade,
    "ended": ActionEnded,
}


@dataclass(frozen=True, slots=True)
class RunJournal:
    """A journal read: its lines in the file's order, and what could not be read."""

    lines: tuple[JournalLine, ...]
    #: ``"line 12: ..."``: a line that cannot be read is a problem, not an end.
    problems: tuple[str, ...]

    @property
    def last_day(self) -> date | None:
        """The day after which the file is deleted: the first ``opened`` line's (D10)."""
        return next(
            (line.last_day for line in self.lines if isinstance(line, Opened)), None
        )


class ScreenTime(NamedTuple):
    """The time on one screen (of one step), and what was done there (D12)."""

    page: str
    screen: str
    step: str | None
    seconds: float
    actions: Mapping[str, int]
    refused: int


def journal_path(run_doc: Path) -> Path:
    """``<stem>.journal.jsonl`` beside the run document: a folder can hold several documents."""
    return run_doc.with_name(f"{run_doc.stem}{_SUFFIX}")


def last_day_from(today: date) -> date:
    """``KEPT_MONTHS`` after ``today``, at the end of a month that is shorter (31 August: the last of February)."""
    month0 = today.month - 1 + KEPT_MONTHS
    year, month = today.year + month0 // 12, month0 % 12 + 1
    return date(year, month, min(today.day, calendar.monthrange(year, month)[1]))


def dump_line(line: JournalLine) -> str:
    """``line`` as the one line of the file, ASCII: a Windows console or tool reads it as it is."""
    return json.dumps(
        line.model_dump(mode="json"), ensure_ascii=True, separators=(",", ":")
    )


def parse_journal(data: bytes) -> RunJournal:
    """The lines of a journal's bytes; never raises: a line that cannot be read is a problem."""
    lines: list[JournalLine] = []
    problems: list[str] = []
    for number, raw in enumerate(data.split(b"\n"), start=1):
        if not raw.strip():
            continue
        try:
            lines.append(_parse_line(raw))
        except (ValueError, RecursionError) as exc:
            problems.append(f"line {number}: {_why(exc)}")
    return RunJournal(tuple(lines), tuple(problems))


def _parse_line(raw: bytes) -> JournalLine:
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("it is not a JSON object")
    version = value.get("v")
    if type(version) is not int:
        raise ValueError("it has no version")
    if version > JOURNAL_VERSION:
        raise ValueError(
            f"written by a newer smc (journal version {version}, this one reads "
            f"{JOURNAL_VERSION}): upgrade smc to read it"
        )
    kind = value.get("line")
    model = _LINES.get(kind) if isinstance(kind, str) else None
    if model is None:
        raise ValueError(f"an unknown line {kind!r}")
    return model.model_validate(value)  # type: ignore[return-value]


def _why(exc: BaseException) -> str:
    """Why a line could not be read, on one line, without the line's own values."""
    if isinstance(exc, ValidationError):
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        return f"{where or 'the line'}: {first['msg']}"
    return str(exc).splitlines()[0] if str(exc) else type(exc).__name__


def read_journal(path: Path) -> RunJournal:
    """The journal at ``path``; no file, no line.

    Raises:
        OSError: The file is there and cannot be read.
    """
    try:
        data = retry_on_permission_error(path.read_bytes)
    except FileNotFoundError:
        return RunJournal((), ())
    return parse_journal(data)


def only_a_journal(names: Iterable[str]) -> bool:
    """Whether a folder holding ``names`` is empty for a new plate: nothing, or journals alone (D11)."""
    return all(name.endswith(_SUFFIX) for name in names)


def screen_times(lines: Sequence[JournalLine]) -> tuple[ScreenTime, ...]:
    """The time and the actions of each screen, in the order first shown (D12).

    A screen's time runs from the line that shows it to the next line that shows another
    one, or to the last line before the next ``opened`` (a restart: the hours between two
    runs of the server are nobody's). Two tabs are one sequence. A line that carries a
    page and a screen shows it, an action included; the time between two actions is never
    named.
    """
    seconds: dict[tuple[str, str, str | None], float] = {}
    actions: dict[tuple[str, str, str | None], Counter[str]] = {}
    refused: Counter[tuple[str, str, str | None]] = Counter()
    shown: tuple[tuple[str, str, str | None], datetime] | None = None
    latest: datetime | None = None

    def end(until: datetime) -> None:
        if shown is not None:
            key, since = shown
            # A STOP carries the time of its press, so a later line can be older.
            seconds[key] += max(0.0, (until - since).total_seconds())

    for line in lines:
        if isinstance(line, Opened):
            if latest is not None:
                end(latest)
            shown, latest = None, line.utc
            continue
        if (
            isinstance(line, ScreenShown | ActionMade)
            and line.page is not None
            and line.screen is not None
        ):
            key = (line.page, line.screen, line.step)
            if shown is None or shown[0] != key:
                end(line.utc)
                shown = (key, line.utc)
                seconds.setdefault(key, 0.0)
                actions.setdefault(key, Counter())
            if isinstance(line, ActionMade):
                actions[key][line.action] += 1
                refused[key] += line.how == "refused"
        latest = line.utc if latest is None else max(latest, line.utc)
    if latest is not None:
        end(latest)
    return tuple(
        ScreenTime(*key, total, dict(actions[key]), refused[key])
        for key, total in seconds.items()
    )
