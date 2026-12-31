"""The minutes of each step of a recipe and the count of the asks answered, from a run document (m5 §28.3, #772, #842).

ADR-0012 sets the operator's tool a time budget: 20 minutes from the plate on the
stage to the list loaded in NIS-Elements for a whole well at the 40x, 15 the aim,
and the operator's part is a measure as much as the minutes. A
recipe run from the bench (*Run the recipe*) stamps every step, action, ask and
answer into its run document; this script reads them with the recipe's own
``timeline_summary`` and prints what a hardware session reports::

    python scripts/dev/recipe_times.py <run.json>

One row per step, in the order the timeline names them: its minutes (its
started-to-ended intervals, an ask's wait included), its recovery (from each of its
passes that ended ``failed``, ``stopped`` or ``refused`` to the start of the next pass:
the retry's wait, an ask and the operator's answer included), the operator's minutes in
it (asked to answered) and how each of its passes ended. An interval with no end is not
counted.

Then two lines. ``total`` is the budget's own measure, from the first stamp to the end
of the last step, and the count of asks answered. ``wall`` is the run from its first
stamp to its last, split into three parts that add up to it, as printed (rounded together
to the tenth): the steps' minutes, the recoveries, and what is in neither (the seconds
between two steps, a pass that never ended). Session 8's ``b1-2`` lasted 18 minutes and
its rows added up to 6.7, because the two failures and their retries were in no row.

The count is of the **asks answered**, the only operator action the run document holds
(m5 §28.3). The page's own jogs, Live starts, *Autofocus on* and turns are not in it:
the line says so, so that "2" is not read as the whole of what the operator did.

Where the journal of the actions lies beside the run document (``<stem>.journal.jsonl``,
m5 §44), the line says so no more and a second table gives, for each screen of the tool and
each step of the bench, its minutes, its refused presses and the count of each action.
``--journals`` totals several of them::

    python scripts/dev/recipe_times.py --journals <file or folder> ...

A folder is searched for ``*.journal.jsonl``. The sessions of one version of smc are one
table, a dry run's are apart, and nothing names a person: the journals hold none.

Under the row of each step that took a scan (``map``, the 10x scan, and ``scan``, the 40x
one) comes where that scan's time went: ``ScanResult.timing_line()``, the time of a field
and its four parts, read from the run document (m3 §31.5). The 40x scan's record replaces
the 10x's in the run document, so the 10x one is read from the copy the page keeps beside
it (``<stem>.focus-map.json``, m5 §25 D1). A record is read only when it ended inside the
step's own minutes, so that a copy left by an earlier scan is not put under the wrong step.
A scan that recorded no timing (a dry run, a document written before it existed) has no
line, and its row is as it is for any step.

Output is ASCII (a Windows console is not UTF-8), and nothing here opens a stand.

Exit codes: 0 when the document holds a timeline (with ``--journals``: when a line was
read), 1 when it holds none, 2 when it cannot be read or for a usage error.
"""

from __future__ import annotations

import argparse
import math
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from smc.plugins.slots import ScanResult
from smc.recipes import TimelineSummary, timeline_summary
from smc.run import (
    RecipeEvent,
    RecipeTimeline,
    RunDocument,
    RunDocumentError,
    StageRecord,
)
from smc.run.journal import (
    JournalLine,
    Opened,
    ScreenTime,
    journal_path,
    read_journal,
    screen_times,
)
from smc.ui.guide import focus_map_file

#: What the count's line says it leaves out (#842, #639): the run document holds the asks
#: answered and no jog, Live start or lock of the page.
NOT_RECORDED = "(jogs, Live starts and locks on the page are not in the run document)"


@dataclass(frozen=True, slots=True)
class TimeSplit:
    """The run from its first stamp to its last, in the three parts the table names (#842).

    ``elsewhere_minutes`` is what is left: the seconds between two steps, a pass or a
    recovery that never ended. It is a remainder clamped at 0, so a stretch of time counted
    in two parts would show as a sum above the wall time, never as a negative part.
    """

    wall_minutes: float
    steps_minutes: float
    recovery_minutes: float
    elsewhere_minutes: float


def _tenths(split: TimeSplit) -> tuple[int, int, int, int]:
    """The wall time and its three parts in tenths of a minute, rounded together so that the parts add up to the wall.

    Rounding each alone shows 1.7 + 1.7 = 3.4 under a wall of 3.3 (two parts of 100 s in a run
    of 200 s), and session 8's ``b1-2`` read 6.6 + 11.9 under 18.4: a line that says it adds
    up must. The parts are floored and the tenths the wall still lacks go to the largest
    remainders. A row's own number is rounded alone, as it always was.
    """
    wall = round(split.wall_minutes * 10)
    exact = [
        split.steps_minutes * 10,
        split.recovery_minutes * 10,
        split.elsewhere_minutes * 10,
    ]
    parts = [math.floor(value) for value in exact]
    lacking = wall - sum(parts)
    by_remainder = sorted(range(3), key=lambda i: exact[i] - parts[i], reverse=True)
    for index in by_remainder[: max(0, lacking)]:
        parts[index] += 1
    return wall, parts[0], parts[1], parts[2]


def table(
    recipe: str,
    version: int,
    summary: TimelineSummary,
    recovery: Mapping[str, float],
    split: TimeSplit,
    scan_lines: Mapping[str, str] | None = None,
    *,
    recorded: bool = False,
) -> list[str]:
    """The lines the script prints for a timeline's summary: the steps, the whole, the asks and the wall time.

    ``recovery`` maps a step's key to its recovery minutes (a step with none reads 0.0);
    ``scan_lines`` maps a step's key to the sentence printed under its row. ``recorded`` is
    ``True`` when the journal of the actions is there: the count's line no longer says what
    it leaves out.
    """
    width = max([len("step"), *(len(step.step) for step in summary.steps)])
    lines = [
        f"recipe {recipe} v{version}",
        f"{'step':<{width}}  {'minutes':>8}  {'recovery':>8}  {'operator':>8}  ends",
    ]
    for step in summary.steps:
        ends = ", ".join(step.ends) if step.ends else "-"
        lines.append(
            f"{step.step:<{width}}  {step.minutes:>8.1f}  "
            f"{recovery.get(step.step, 0.0):>8.1f}  "
            f"{step.operator_minutes:>8.1f}  {ends}"
        )
        if scan_lines is not None and step.step in scan_lines:
            lines.append(f"  {scan_lines[step.step]}")
    total = (
        "not ended"
        if summary.total_minutes is None
        else f"{summary.total_minutes:.1f} min"
    )
    left_out = "" if recorded else f" {NOT_RECORDED}"
    lines.append(f"total: {total}, asks answered: {summary.operator_actions}{left_out}")
    wall, steps, recovering, elsewhere = (value / 10 for value in _tenths(split))
    lines.append(
        f"wall: {wall:.1f} min, first stamp to last = {steps:.1f} in the steps + "
        f"{recovering:.1f} recovering from a failure + {elsewhere:.1f} elsewhere"
    )
    return lines


def recovery_minutes(timeline: RecipeTimeline) -> dict[str, float]:
    """Per step, the minutes from each pass of it that did not end ``done`` to the start of the next pass (#842).

    ``timeline_summary`` counts the passes (started to ended), so the wait between a failed
    pass and the click that runs it again was in no row: at the Ti2-E (session 8, ``b1-2``)
    two such waits held 64 % of the run. A pass that ended ``failed``, ``stopped`` or
    ``refused`` opens the recovery, which runs to the next ``started`` of a step (the retry's
    own, never an action's): an ask and its answer stamped in between are inside it. A step
    that ended ``done`` has none, so the time before the next step is not a failure's. A
    recovery with no later start (the run stopped there) is not counted, as a pass with no
    end is not: its time is in ``TimeSplit.elsewhere_minutes``. A negative gap (an
    ``answered`` is stamped with the click's time, and a coarse clock gives two stamps in
    one tick) counts as 0.
    """
    recovery: dict[str, float] = {}
    since: tuple[str, datetime] | None = None
    for event in timeline.events:
        if event.action is not None:
            continue
        if event.kind == "started":
            if since is not None:
                step, failed_at = since
                gap = (event.utc - failed_at).total_seconds() / 60.0
                recovery[step] = recovery.get(step, 0.0) + max(0.0, gap)
            since = None
        elif event.kind == "ended":
            since = None if event.how == "done" else (event.step, event.utc)
    return recovery


def time_split(timeline: RecipeTimeline, summary: TimelineSummary) -> TimeSplit:
    """The wall time of the timeline and its three parts: the steps, the recoveries and what is in neither (#842).

    The wall time is the earliest stamp to the latest (not the first to the last written,
    which an ``answered`` stamped with the click's time can put out of order).
    """
    stamps = [event.utc for event in timeline.events]
    wall = 0.0 if not stamps else (max(stamps) - min(stamps)).total_seconds() / 60.0
    steps = sum(step.minutes for step in summary.steps)
    recovery = sum(recovery_minutes(timeline).values())
    return TimeSplit(
        wall_minutes=wall,
        steps_minutes=steps,
        recovery_minutes=recovery,
        elsewhere_minutes=max(0.0, wall - steps - recovery),
    )


def _own_events(timeline: RecipeTimeline, step: str) -> list[RecipeEvent]:
    return [e for e in timeline.events if e.step == step and e.action is None]


def _minutes_of(
    timeline: RecipeTimeline, step: str
) -> tuple[datetime, datetime] | None:
    """From the step's first start to its last end, ``None`` when it never ended.

    A step passed several times (a stop, a resume) is one span: the scan's record is the
    last attempt's, and may have ended in any of the passes.
    """
    own = _own_events(timeline, step)
    starts = [e.utc for e in own if e.kind == "started"]
    ends = [e.utc for e in own if e.kind == "ended"]
    if not starts or not ends:
        return None
    return min(starts), max(ends)


def _skipped_whole(timeline: RecipeTimeline, step: str) -> bool:
    """Whether the step's last end is its skip: ``ended done`` with ``not needed: <why>`` (``Step.skip_when``).

    A skipped step is stamped started and ended at one instant and ran nothing, so the scan on
    record is another step's (``plate-to-timelapse`` skips ``map-eye`` where the autofocus holds
    focus, and ``map`` where it does not): its span would only make the line say that the scan
    ended outside the step's minutes, on every ordinary run.
    """
    ends = [e for e in _own_events(timeline, step) if e.kind == "ended"]
    return (
        bool(ends)
        and ends[-1].how == "done"
        and ends[-1].text.startswith("not needed:")
    )


def _scan_line(
    record: StageRecord | None, span: tuple[datetime, datetime] | None
) -> tuple[str | None, str | None]:
    """The scan record's time sentence, or the reason there is none to say; ``(None, None)`` for a scan with no timing.

    The reason is for stderr: a record that ended outside the step's minutes belongs to
    another scan, and one whose result does not read is a finding, not a missing line.
    """
    if record is None or record.result is None:
        return None, None
    if span is None or record.finished_utc is None:
        return None, None
    if not span[0] <= record.finished_utc <= span[1]:
        return None, "the scan on record ended outside this step's minutes"
    try:
        result = ScanResult.model_validate(record.result)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "result"
        return None, f"the scan's result does not read: {where}: {first['msg']}"
    return result.timing_line(), None


def scan_lines(
    run_doc: Path, doc: RunDocument, timeline: RecipeTimeline
) -> dict[str, str]:
    """The sentence of each scan step of the timeline, by step key; what could not be read is said on stderr.

    ``map`` is the page's kept copy of the 10x scan, ``scan`` the document's own record: the
    40x scan replaced the 10x's there (m5 §25 D1). ``map-eye`` is the wells' scan of
    ``plate-to-timelapse`` at a stand whose autofocus does not hold focus (timelapse §4.3 D40):
    it keeps no focus map, so its scan is the document's own record too (D43).
    """
    sources: dict[str, Path | None] = {
        "map": focus_map_file(run_doc),
        "map-eye": None,
        "scan": None,
    }
    said: dict[str, str] = {}
    for step, kept in sources.items():
        span = _minutes_of(timeline, step)
        if span is None or _skipped_whole(timeline, step):
            continue
        source = doc
        if kept is not None:
            # Before Python 3.14 ``is_file`` raises the OSErrors it does not know (a share
            # that dropped, a placeholder that is not there): a line, not a traceback (FM-116).
            try:
                present = kept.is_file()
            except OSError as exc:
                print(f"recipe_times: step {step}: {exc}", file=sys.stderr)
                continue
            if not present:
                continue
            try:
                source = RunDocument.load(kept)
            except RunDocumentError as exc:
                print(f"recipe_times: step {step}: {exc}", file=sys.stderr)
                continue
        line, why = _scan_line(source.stages.get("scan"), span)
        if why is not None:
            print(f"recipe_times: step {step}: {why}", file=sys.stderr)
        if line is not None:
            said[step] = line
    return said


def journal_table(title: str, times: Sequence[ScreenTime]) -> list[str]:
    """The minutes, the refused presses and the actions of each screen, under ``title`` (m5 §44 D12)."""
    header = ("page", "screen", "step", "minutes", "refused", "actions")
    rows = [
        (
            time.page,
            time.screen,
            time.step or "-",
            f"{time.seconds / 60.0:.1f}",
            str(time.refused),
            ", ".join(f"{name} {count}" for name, count in sorted(time.actions.items()))
            or "-",
        )
        for time in times
    ]
    widths = [max(len(row[i]) for row in (header, *rows)) for i in range(5)]

    def line(row: tuple[str, ...]) -> str:
        names = (f"{row[i]:<{widths[i]}}" for i in range(3))
        numbers = (f"{row[i]:>{widths[i]}}" for i in range(3, 5))
        return "  ".join((*names, *numbers, row[5]))

    return [title, line(header), *(line(row) for row in rows)]


def _sessions(lines: Sequence[JournalLine]) -> list[list[JournalLine]]:
    """A journal's lines cut at each ``opened``: one run of the page's server apiece."""
    sessions: list[list[JournalLine]] = []
    for line in lines:
        if isinstance(line, Opened) or not sessions:
            sessions.append([])
        sessions[-1].append(line)
    return sessions


def _journal_files(named: Sequence[Path]) -> list[Path] | None:
    """The journals the arguments name, a folder's found below it; ``None`` when one is not there."""
    files: list[Path] = []
    for path in named:
        try:
            if path.is_dir():
                files += sorted(path.rglob("*.journal.jsonl"))
                continue
            path.stat()
        except OSError as exc:
            print(f"recipe_times: {path}: {exc.strerror or exc}", file=sys.stderr)
            return None
        files.append(path)
    return files


def totals(named: Sequence[Path]) -> int:
    """Print one table per version of smc over the journals named, a dry run's apart; the exit code."""
    files = _journal_files(named)
    if files is None:
        return 2
    lines: dict[tuple[str, bool], list[JournalLine]] = {}
    used: dict[tuple[str, bool], set[Path]] = {}
    for file in files:
        try:
            journal = read_journal(file)
        except OSError as exc:
            print(f"recipe_times: {file}: {exc.strerror or exc}", file=sys.stderr)
            return 2
        for problem in journal.problems:
            print(f"recipe_times: {file}: {problem}", file=sys.stderr)
        for session in _sessions(journal.lines):
            first = session[0]
            if not isinstance(first, Opened):
                # No version or dry run to put them under, and no start to time them from.
                print(
                    f"recipe_times: {file}: {len(session)} lines before the first "
                    "opened line are left out",
                    file=sys.stderr,
                )
                continue
            key = (first.smc_version, first.dry_run)
            lines.setdefault(key, []).extend(session)
            used.setdefault(key, set()).add(file)
    if not lines:
        print("recipe_times: no journal line in what was named", file=sys.stderr)
        return 1
    for key in sorted(lines):
        version, dry_run = key
        count = len(used[key])
        title = (
            f"smc {version}{', dry run' if dry_run else ''}: {count} "
            f"journal{'s' if count != 1 else ''}"
        )
        _show(journal_table(title, screen_times(lines[key])))
    return 0


def _show(lines: Sequence[str]) -> None:
    for line in lines:
        print(line.encode("ascii", "replace").decode("ascii"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument(
        "run_doc", type=Path, nargs="?", help="the run document the recipe ran into"
    )
    what.add_argument(
        "--journals",
        type=Path,
        nargs="+",
        metavar="FILE_OR_FOLDER",
        help="total the journals of the actions named, or found below a folder",
    )
    ns = ap.parse_args(argv)
    if ns.journals:
        return totals(ns.journals)
    try:
        doc = RunDocument.load(ns.run_doc)
    except RunDocumentError as exc:
        print(f"recipe_times: {exc}", file=sys.stderr)
        return 2
    timeline = doc.recipe
    if timeline is None:
        print(
            f"recipe_times: {ns.run_doc} holds no recipe timeline: no recipe ran into it",
            file=sys.stderr,
        )
        return 1
    summary = timeline_summary(timeline)
    journal: Sequence[JournalLine] = ()
    try:
        found = read_journal(journal_path(ns.run_doc))
    except OSError as exc:
        print(f"recipe_times: the journal: {exc}", file=sys.stderr)
    else:
        journal = found.lines
        for problem in found.problems:
            print(f"recipe_times: the journal: {problem}", file=sys.stderr)
    _show(
        table(
            timeline.recipe,
            timeline.version,
            summary,
            recovery_minutes(timeline),
            time_split(timeline, summary),
            scan_lines(ns.run_doc, doc, timeline),
            recorded=bool(journal),
        )
    )
    if journal:
        title = "journal: time and actions of each screen"
        _show(journal_table(title, screen_times(journal)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
