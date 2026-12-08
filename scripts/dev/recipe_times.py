"""The minutes of each step of a recipe and the count of the operator's actions, from a run document (m5 §28.3, #772).

ADR-0012 sets the operator's tool a time budget: 20 minutes from the plate on the
stage to the list loaded in NIS-Elements for a whole well at the 40x, 15 the aim,
and the count of the operator's actions is a measure as much as the minutes. A
recipe run from the bench (*Run the recipe*) stamps every step, action, ask and
answer into its run document; this script reads them with the recipe's own
``timeline_summary`` and prints what a hardware session reports::

    python scripts/dev/recipe_times.py <run.json>

One row per step, in the order the timeline names them: its minutes (its
started-to-ended intervals, an ask's wait included), the operator's minutes in
it (asked to answered) and how each of its passes ended; then the whole, from
the first stamp to the last step's end, and the count of answers. An interval
with no end is not counted.

Under the row of each step that took a scan (``map``, the 10x scan, and ``scan``, the 40x
one) comes where that scan's time went: ``ScanResult.timing_line()``, the time of a field
and its four parts, read from the run document (m3 §31.5). The 40x scan's record replaces
the 10x's in the run document, so the 10x one is read from the copy the page keeps beside
it (``<stem>.focus-map.json``, m5 §25 D1). A record is read only when it ended inside the
step's own minutes, so that a copy left by an earlier scan is not put under the wrong step.
A scan that recorded no timing (a dry run, a document written before it existed) has no
line, and its row is as it is for any step.

Output is ASCII (a Windows console is not UTF-8), and nothing here opens a stand.

Exit codes: 0 when the document holds a timeline, 1 when it holds none, 2 when
it cannot be read or for a usage error.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping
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
from smc.ui.guide import focus_map_file


def table(
    recipe: str,
    version: int,
    summary: TimelineSummary,
    scan_lines: Mapping[str, str] | None = None,
) -> list[str]:
    """The lines the script prints for a timeline's summary: the steps, the whole and the actions.

    ``scan_lines`` maps a step's key to the sentence printed under its row.
    """
    width = max([len("step"), *(len(step.step) for step in summary.steps)])
    lines = [
        f"recipe {recipe} v{version}",
        f"{'step':<{width}}  {'minutes':>8}  {'operator':>8}  ends",
    ]
    for step in summary.steps:
        ends = ", ".join(step.ends) if step.ends else "-"
        lines.append(
            f"{step.step:<{width}}  {step.minutes:>8.1f}  "
            f"{step.operator_minutes:>8.1f}  {ends}"
        )
        if scan_lines is not None and step.step in scan_lines:
            lines.append(f"  {scan_lines[step.step]}")
    total = (
        "not ended"
        if summary.total_minutes is None
        else f"{summary.total_minutes:.1f} min"
    )
    lines.append(f"total: {total}, {summary.operator_actions} operator actions")
    return lines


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
    40x scan replaced the 10x's there (m5 §25 D1).
    """
    sources: dict[str, Path | None] = {"map": focus_map_file(run_doc), "scan": None}
    said: dict[str, str] = {}
    for step, kept in sources.items():
        span = _minutes_of(timeline, step)
        if span is None:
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("run_doc", type=Path, help="the run document the recipe ran into")
    ns = ap.parse_args(argv)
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
    lines = table(
        timeline.recipe,
        timeline.version,
        timeline_summary(timeline),
        scan_lines(ns.run_doc, doc, timeline),
    )
    for line in lines:
        print(line.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
