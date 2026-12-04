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
with no end is not counted. Output is ASCII (a Windows console is not UTF-8),
and nothing here opens a stand.

Exit codes: 0 when the document holds a timeline, 1 when it holds none, 2 when
it cannot be read or for a usage error.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from smc.recipes import TimelineSummary, timeline_summary
from smc.run import RunDocument, RunDocumentError


def table(recipe: str, version: int, summary: TimelineSummary) -> list[str]:
    """The lines the script prints for a timeline's summary: the steps, the whole and the actions."""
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
    total = (
        "not ended"
        if summary.total_minutes is None
        else f"{summary.total_minutes:.1f} min"
    )
    lines.append(f"total: {total}, {summary.operator_actions} operator actions")
    return lines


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
    for line in table(timeline.recipe, timeline.version, timeline_summary(timeline)):
        print(line.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
