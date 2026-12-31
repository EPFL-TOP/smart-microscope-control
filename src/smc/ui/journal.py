"""What the user did on the pages, kept beside the run document (m5 §44, ADR-0016).

An **action** is a method of ``StandSession`` or ``PlatePage`` marked ``@journalled``: one
line for the method the user's press reached, none for those it calls (D2). A refusal is
the action's line too, raised or said (``refusal``). Where the press was made comes from the
page: its handlers' guard opens a *press* (D5), which the action reads from a
``ContextVar``. The worker is silent: what runs there by itself is the run document's.

The press never waits for the disk and never fails for the journal (D3, D4): it puts what
it knows on a queue, and the thread ``smc-ui-journal`` makes the lines, takes the names of
people out of them (D7), appends them, and keeps what goes wrong as text, said once a plate.

No Panel here: the session and the controller use it, and so do the two views.
"""

from __future__ import annotations

import functools
import inspect
import logging
import math
import queue
import re
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from string import Formatter
from typing import Any, Final, Literal, NamedTuple, TypeVar, cast

from smc import __version__
from smc.data.scrub import scrub_text
from smc.run.files import append_lines, new_token
from smc.run.journal import (
    ActionEnded,
    ActionMade,
    JournalLine,
    Opened,
    ScreenShown,
    Value,
    dump_line,
    journal_path,
    last_day_from,
    read_journal,
)

__all__ = [
    "BUSY_WORDS",
    "JOURNAL_NOT_SAVED",
    "JOURNAL_TOLD",
    "WORDS_NOT_KEPT",
    "Place",
    "SessionJournal",
    "Told",
    "journalled",
    "not_a_refusal",
    "noted",
    "refusal",
    "silence",
    "started",
    "unrecorded",
]

log = logging.getLogger(__name__)

#: ADR-0016's sentence, on the tool's first screen and at the top of the bench's (D8).
JOURNAL_TOLD: Final = (
    "smc records the actions made here with their times, without your name, "
    "to improve the tool. Deleted after 6 months."
)
JOURNAL_NOT_SAVED: Final = "The actions are not recorded: {why}. The work goes on"
#: Why an action that quotes what was typed was refused, when its sentence is not one the
#: page says for itself: a folder typed and a preset's file are not kept (D7).
WORDS_NOT_KEPT: Final = "refused; its words are not kept, they may quote what was typed"
#: What a press meets whatever it does, when the page is busy or closed.
BUSY_WORDS: Final = ("{name} is running", "the page is closed")

#: A text of a line is cut here: it says what happened, it is not a log.
_TEXT_CHARS: Final = 300
#: Stands for the run folder while the paths are scrubbed: a word, so that what follows it
#: is read as relative and not as an absolute path of its own.
_RUN_FOLDER: Final = "SMCRUNFOLDER"
#: What follows a folder that was replaced, written with doubled backslashes (an ``OSError``
#: quotes a file name so): ``scrub_text`` would take each pair for a separator of its own.
_DOUBLED_TAIL: Final = re.compile(rf"(~|{_RUN_FOLDER})((?:\\\\[^\\'\"]+)+)")

F = TypeVar("F", bound=Callable[..., Any])


class Place(NamedTuple):
    """Where the user is: the page, its screen, and the recipe's step and question."""

    page: Literal["tool", "bench"]
    screen: str
    step: str | None = None
    ask: str | None = None


class Told(NamedTuple):
    """The action an activity goes for: where its ``ended`` line goes and what it names."""

    path: Path
    id: str


@dataclass(slots=True)
class _Press:
    """The handler that runs now, and whether a line told what it did."""

    place: Place
    told: bool = False


@dataclass(slots=True)
class _Act:
    """The action that runs now, until its line is put."""

    journal: SessionJournal
    action: str
    values: dict[str, object]
    utc: datetime
    path: Path
    press: _Press | None
    #: The sentences a reason is one of, when it may quote what was typed; ``None``: kept.
    words: Sequence[str] | None = None
    id: str = field(default_factory=new_token)
    reason: str | None = None
    put: bool = False

    def finish(self) -> None:
        if not self.put:
            self._put("done" if self.reason is None else "refused")

    def start(self) -> None:
        if not self.put:
            self._put("started")

    def _put(self, how: Literal["done", "refused", "started"]) -> None:
        self.put = True
        self.journal._put_action(self, how)


_PRESS: ContextVar[_Press | None] = ContextVar("smc_journal_press", default=None)
_ACT: ContextVar[_Act | None] = ContextVar("smc_journal_act", default=None)
_SILENT: ContextVar[bool] = ContextVar("smc_journal_silent", default=False)


def silence() -> None:
    """Record nothing more in this thread: the worker's, whose steps are not the user's (D2).

    Said by the worker itself and not left to an empty context: a thread starts with one on a
    build with the GIL and with a copy of its starter's on a free-threaded 3.14.
    """
    _SILENT.set(True)
    _ACT.set(None)
    _PRESS.set(None)


def started() -> Told | None:
    """Put the line of the action that runs now as ``started``: an activity goes for it.

    ``None`` when no action runs (nothing is recorded, or the worker asks).
    """
    act = _ACT.get()
    if act is None:
        return None
    act.start()
    return Told(act.path, act.id)


def noted(**what: object) -> None:
    """Add to what the line of the action that runs now says, what it knows only afterwards."""
    act = _ACT.get()
    if act is not None and not act.put:
        act.values.update(what)


def refusal(text: str) -> str:
    """``text``, kept as why the action that runs now was refused: a refusal said or returned.

    An empty text is none: ``click_cell`` answers ``""`` when it wrote.
    """
    act = _ACT.get()
    if act is not None and not act.put and text:
        act.reason = text
    return text


def not_a_refusal() -> None:
    """What was said last was news, not a refusal (the offsets written into the profile)."""
    act = _ACT.get()
    if act is not None and not act.put:
        act.reason = None


@contextmanager
def unrecorded() -> Iterator[None]:
    """What runs here is the page's own doing and not a press: no line (D2)."""
    token = _SILENT.set(True)
    try:
        yield
    finally:
        _SILENT.reset(token)


def journalled(
    action: str, *keep: str, words: Sequence[str] | None = None
) -> Callable[[F], F]:
    """Mark a method of ``StandSession`` or ``PlatePage`` as the action ``action`` (D2).

    ``keep`` names the arguments the line says (what changed). ``words`` is for a method whose
    refusals quote what the user typed (a folder, a preset): the sentences it can say, their
    placeholders unfilled, so that the line keeps smc's words and none of what was typed (D7).
    The line is put when the method
    returns or raises, ``refused`` with the reason when it was, or ``started`` when it started
    an activity (``started()``). Called by another action it writes nothing. The object it is
    marked on holds the journal as ``journal``.

    Raises:
        TypeError: ``keep`` names an argument the method does not have, at import.
    """

    def mark(fn: F) -> F:
        signature = inspect.signature(fn)
        missing = [name for name in keep if name not in signature.parameters]
        if missing:
            raise TypeError(f"{fn.__name__} has no argument {', '.join(missing)}")

        @functools.wraps(fn)
        def run(self: Any, *args: Any, **kwargs: Any) -> Any:
            journal: SessionJournal | None = getattr(self, "journal", None)
            act = (
                None
                if journal is None
                else journal._act(action, signature, keep, words, (self, *args), kwargs)
            )
            if act is None:
                return fn(self, *args, **kwargs)
            token = _ACT.set(act)
            try:
                return fn(self, *args, **kwargs)
            except Exception as exc:
                act.reason = _words(exc)
                raise
            finally:
                _ACT.reset(token)
                act.finish()

        run.__journalled__ = action  # type: ignore[attr-defined]
        return cast("F", run)

    return mark


def _words(exc: BaseException) -> str:
    """The text of ``exc``, never the exception (FM-98); its type when it has none to give."""
    with suppress(Exception):
        if str(exc):
            return str(exc)
    return type(exc).__name__


def _own_words(reason: str, sentences: Sequence[str]) -> str:
    """The sentence of ``sentences`` that ``reason`` is, what it quotes left as ``...`` (D7).

    ``WORDS_NOT_KEPT`` for none: only the page's own words can come out, never the reason's.
    """
    found = ""
    longest = 0
    for sentence in sentences:
        pattern = words = ""
        said = 0
        for literal, placeholder, _, _ in Formatter().parse(sentence):
            gap = "" if placeholder is None else ".*?"
            pattern += re.escape(literal) + gap
            words += literal + ("" if placeholder is None else "...")
            said += len(literal)
        if said > longest and re.search(pattern, reason, re.DOTALL):
            found, longest = words, said
    return found or WORDS_NOT_KEPT


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _spelt(folder: str) -> re.Pattern[str] | None:
    """``folder`` in either spelling of a Windows path and whatever the case; ``None`` for a root.

    A backslash, a slash and a doubled backslash (an ``OSError`` quotes a file name so) are
    one separator. It ends at a name's end: ``/home/ann`` is not ``/home/anna``.
    """
    parts = re.split(r"[\\/]+", folder.rstrip("\\/"))
    if not any(part and not part.endswith(":") for part in parts):
        return None
    body = r"[\\/]+".join(re.escape(part) for part in parts)
    return re.compile(rf"{body}(?![\w-]|\.\w)", re.IGNORECASE)


class SessionJournal:
    """The journal of one ``StandSession``: off until ``begin``, its file the run document's.

    One object for the session's life: a new plate changes its file (``use``), never the
    object a view holds. Nothing here takes a lock of the page's or the session's: ``stop()``
    records through it (FM-70).
    """

    def __init__(self) -> None:
        self.on = False
        self._stand = ""
        self._dry_run = False
        self._path: Path | None = None
        self._problem = ""
        self._logged = False
        self._in_force: Place | None = None
        self._generation = 0
        self._queue: queue.SimpleQueue[
            tuple[Path, datetime, Callable[[], JournalLine]] | threading.Event | None
        ] = queue.SimpleQueue()
        self._replaced: dict[Path, tuple[tuple[re.Pattern[str], str], ...]] = {}

    @property
    def problem(self) -> str:
        """``""``, or ``JOURNAL_NOT_SAVED`` filled: a line of this plate was not recorded."""
        return JOURNAL_NOT_SAVED.format(why=self._problem) if self._problem else ""

    @property
    def generation(self) -> int:
        """Counts the plates: a view that reported its screen reports it again to a new one."""
        return self._generation

    def begin(self, run_doc: Path, *, stand: str, dry_run: bool) -> None:
        """Record from now on, beside ``run_doc``; ``smc ui`` alone calls it (D9)."""
        if self.on:
            return
        self._stand, self._dry_run = stand, dry_run
        self.use(run_doc)
        self._queue = queue.SimpleQueue()
        threading.Thread(target=self._write, name="smc-ui-journal", daemon=True).start()
        self.on = True

    def use(self, run_doc: Path) -> None:
        """The plate is ``run_doc``'s from now on (``new_run``, D10).

        Called under the session's ``_lock``: it sets attributes and nothing else.
        """
        try:
            path: Path | None = journal_path(run_doc.absolute())
        except OSError:
            path = None
        self._path = path
        self._problem = ""
        self._logged = False
        self._in_force = None
        self._generation += 1

    @contextmanager
    def pressed(self, place: Place) -> Iterator[None]:
        """A handler of a page runs: its actions were made at ``place`` (D5)."""
        token = _PRESS.set(_Press(place))
        try:
            yield
        finally:
            _PRESS.reset(token)

    def refused(self, text: str) -> None:
        """A press the page refused before it asked the session for anything, with the words shown.

        Nothing when an action of this press has its line already.
        """
        press = _PRESS.get()
        path = self._path
        if not self.on or path is None or press is None or press.told:
            return
        if _SILENT.get() or _ACT.get() is not None:
            return
        _Act(self, "press", {}, _now(), path, press, reason=text).finish()

    def shown(self, place: Place) -> None:
        """A page shows ``place``; a line when it is another screen or question than the last."""
        path = self._path
        if not self.on or path is None or _SILENT.get() or place == self._in_force:
            return
        self._in_force = place
        utc = _now()
        self._put(
            path,
            utc,
            lambda: ScreenShown(
                utc=utc,
                page=place.page,
                screen=place.screen,
                step=place.step,
                ask=place.ask,
            ),
        )

    def ended(
        self,
        told: Told | None,
        how: Literal["done", "stopped", "failed"] | None,
        text: str,
    ) -> None:
        """How the activity of the action ``told`` ended; nothing for one that was not recorded."""
        if told is None or not self.on:
            return
        utc = _now()
        self._put(
            told.path,
            utc,
            lambda: ActionEnded(
                utc=utc,
                of=told.id,
                how=how,
                text=self._text(text, told.path.parent),
            ),
        )

    def close(self, timeout_s: float) -> bool:
        """Record nothing more; wait ``timeout_s`` for what is queued, whether it was written."""
        if not self.on:
            return True
        self.on = False
        written = threading.Event()
        self._queue.put(written)
        self._queue.put(None)
        return written.wait(timeout_s)

    def _flush(self, timeout_s: float) -> bool:
        """Wait for what is queued, and go on recording (the tests')."""
        written = threading.Event()
        self._queue.put(written)
        return written.wait(timeout_s)

    def _act(
        self,
        action: str,
        signature: inspect.Signature,
        keep: Sequence[str],
        words: Sequence[str] | None,
        args: Sequence[object],
        kwargs: Mapping[str, object],
    ) -> _Act | None:
        """The action that begins now, or ``None``: off, the worker, or called by another."""
        path = self._path
        if not self.on or path is None or _SILENT.get() or _ACT.get() is not None:
            return None
        values: dict[str, object] = {}
        with suppress(Exception):
            # Wrong arguments are the method's to refuse, in its own words.
            given = signature.bind_partial(*args, **kwargs).arguments
            for name in keep:
                if name in given:
                    value = given[name]
                    # A copy: the caller may change its list after the press.
                    values[name] = (
                        tuple(value) if isinstance(value, list | tuple) else value
                    )
        return _Act(self, action, values, _now(), path, _PRESS.get(), words=words)

    def _put_action(
        self, act: _Act, how: Literal["done", "refused", "started"]
    ) -> None:
        place = None
        if act.press is not None:
            act.press.told = True
            place = act.press.place
            self._in_force = place
        values = dict(act.values)
        reason = act.reason
        if reason is not None and act.words is not None:
            reason = _own_words(reason, act.words)
        folder = act.path.parent

        def line() -> ActionMade:
            return ActionMade(
                utc=act.utc,
                page=None if place is None else place.page,
                screen=None if place is None else place.screen,
                step=None if place is None else place.step,
                ask=None if place is None else place.ask,
                id=act.id,
                action=act.action,
                what={
                    name: self._value(value, folder)
                    for name, value in values.items()
                    if value is not None
                },
                how=how,
                why="" if reason is None else self._text(reason, folder),
            )

        self._put(act.path, act.utc, line)

    def _put(self, path: Path, utc: datetime, line: Callable[[], JournalLine]) -> None:
        self._queue.put((path, utc, line))

    def _write(self) -> None:
        """The thread ``smc-ui-journal``: the lines in the order of the calls (D3)."""
        items = self._queue
        # The plate the line before was of: another, or a file that is gone, is begun again,
        # so that a reader never gives one plate's time to another's (D10, D12).
        last: Path | None = None
        while True:
            item = items.get()
            if item is None:
                return
            if isinstance(item, threading.Event):
                item.set()
                continue
            path, utc, line = item
            try:
                if path != last or not path.exists():
                    append_lines(path, [dump_line(self._opened(path, utc))])
                    last = path
                append_lines(path, [dump_line(line())])
            # D4: whatever goes wrong while a line is made or written, the next is tried.
            except Exception as exc:
                self._lost(path, exc)

    def _opened(self, path: Path, utc: datetime) -> Opened:
        """The line that begins ``path``; a journal begun before keeps its last day (D10)."""
        known = read_journal(path).last_day
        return Opened(
            utc=utc,
            last_day=known or last_day_from(utc.astimezone().date()),
            smc_version=__version__,
            stand=self._text(self._stand, path.parent),
            dry_run=self._dry_run,
        )

    def _lost(self, path: Path, exc: Exception) -> None:
        """A line was not recorded: the reason as text (FM-98), logged once a plate."""
        why = (exc.strerror if isinstance(exc, OSError) else None) or type(exc).__name__
        if path == self._path:
            self._problem = why
        if not self._logged:
            self._logged = True
            log.warning("the actions are not recorded: %s", why)

    def _value(self, value: object, folder: Path) -> Value:
        """``value`` as a line holds it: a number that is not finite as its text (D4)."""
        if isinstance(value, bool):
            return value
        if isinstance(value, int):
            return int(value)
        if isinstance(value, float):
            return float(value) if math.isfinite(value) else str(float(value))
        if isinstance(value, list | tuple):
            return tuple(self._text(str(item), folder) for item in value)
        return self._text(str(value), folder)

    def _text(self, text: str, folder: Path) -> str:
        """``text`` with nobody named (D7), on one line, cut at ``_TEXT_CHARS``."""
        for pattern, instead in self._replacements(folder):
            text = pattern.sub(instead, text)
        text = _DOUBLED_TAIL.sub(
            lambda found: found[1] + found[2].replace("\\\\", "\\"), text
        )
        flat = " ".join(scrub_text(text).replace(_RUN_FOLDER, "<run folder>").split())
        if len(flat) <= _TEXT_CHARS:
            return flat
        return f"{flat[: _TEXT_CHARS - 3]}..."

    def _replacements(self, folder: Path) -> tuple[tuple[re.Pattern[str], str], ...]:
        """The run folder, as given and as resolved, then the home folder: its last part is a login."""
        known = self._replaced.get(folder)
        if known is not None:
            return known
        spellings = [(str(folder), _RUN_FOLDER)]
        with suppress(OSError, RuntimeError):
            spellings.append((str(folder.resolve()), _RUN_FOLDER))
        with suppress(RuntimeError):
            spellings.append((str(Path.home()), "~"))
        found = tuple(
            (pattern, instead)
            for spelling, instead in spellings
            if (pattern := _spelt(spelling)) is not None
        )
        self._replaced[folder] = found
        return found
