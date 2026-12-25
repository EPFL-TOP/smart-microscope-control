"""Compare two ``summary.txt`` of ``/ui-check``: which states and which facts changed.

A review of a page change reads forty-three states of two runs, and "every fact that read
``yes`` still does" was checked by hand (#1149). This script reads both files as
``ui_snap.format_summary`` writes them and says what differs: the states reached in one run and
not in the other, ``yes`` turned ``NO`` (and back), the lines of facts of each state
(``on screen:``, ``page width:``, ``rail:`` and the rest) and the server's and browser's error
counts::

    python scripts/dev/ui_compare.py <before>/summary.txt <after>/summary.txt [--texts]

A state's text panes are compared too: ``--texts`` prints their differences, without it they are
one line. Two runs of one commit differ as well, in a temporary folder, a date, an elapsed time or
the free disk: those are masked (``MASKS``). What still differs between two runs of one commit is
the demo's own noise (two runs of 2026-12-24: a shift a few tenths of a micrometre apart, two
objects more on its glass and the fields that follow from them, a stage caught moving on the going
screen, a second clause of the Time line's estimate), shown for the reader to judge.

Exit code: 0 the two say the same, 1 they differ, 2 one of them cannot be read as a summary.
"""

from __future__ import annotations

import argparse
import difflib
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

#: What two runs of one commit differ in, masked before the two are compared (measured on two
#: ``demo-sample`` runs, 2026-12-24). A value that is a measurement of the page (a pixel, a
#: count, a shift) is never masked.
MASKS: tuple[tuple[re.Pattern[str], str], ...] = (
    # The run's temporary folder and the checkout it ran from.
    (re.compile(r"[^\s'\"]*smc-ui-check-[\w-]+"), "<work>"),
    (re.compile(r"[^\s'\"]*[/\\]profiles[/\\]"), "<profiles>/"),
    (re.compile(r"[^\s'\"]*[/\\]\.claude[/\\]worktrees[/\\][\w-]+"), "<checkout>"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?(?: UTC)?"), "<date>"),
    (re.compile(r"\bscan([/\\])[0-9a-f]{12}\b"), r"scan\1<id>"),
    (re.compile(r"\b\d+(?:\.\d+)? GB free"), "<n> GB free"),
    # Time: what the run took, and the estimate a timing run of this machine gives.
    (re.compile(r"\(\d+:\d{2} so far\)"), "(<t> so far)"),
    (re.compile(r"\b\d+\.\d+ s\b"), "<n> s"),
    (re.compile(r"\babout \d+ (s|min)\b"), r"about <n> \1"),
    (re.compile(r"^(each press:).*"), r"\1 <times>"),
    # A snap's noise.
    (re.compile(r"\bmin \d+, max \d+\b"), "min <n>, max <n>"),
)

_STATE = re.compile(r"^== (\S+) ==$")
_REASON = "not reached: "
_VERDICT = re.compile(r"\b(yes|NO)\b")
_CUT = 200


class SummaryError(Exception):
    """A file that cannot be read as a ``summary.txt``."""


@dataclass
class State:
    reached: bool
    reason: str = ""
    facts: list[str] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)


@dataclass
class Summary:
    states: dict[str, State]
    server_errors: int
    browser_errors: int


def mask(line: str) -> str:
    for pattern, replacement in MASKS:
        line = pattern.sub(replacement, line)
    return line


def _count(footer: Sequence[str], label: str) -> int:
    for line in footer:
        if line.startswith(f"{label}: "):
            number = line.removeprefix(f"{label}: ")
            if number.isdigit():
                return int(number)
    raise SummaryError(f"no '{label}:' line")


def parse(text: str) -> Summary:
    """The states and the error counts of a ``summary.txt``, masked line by line."""
    lines = text.splitlines()
    ends = [i for i, line in enumerate(lines) if line.startswith("server errors: ")]
    if not ends:
        raise SummaryError(
            "no 'server errors:' line: not a ui-check summary, or a cut one"
        )
    # ``server:`` is the line before the error count, and the states are above it.
    start = max(ends[-1] - 1, 0)
    footer = lines[start:]
    states: dict[str, State] = {}
    name = ""
    block: list[str] = []
    for line in [*lines[:start], "== end =="]:
        match = _STATE.match(line)
        if match is None:
            block.append(line)
            continue
        if name:
            states[name] = _state(name, block)
        name, block = match.group(1), []
    if not states:
        raise SummaryError("no state in it: not a ui-check summary")
    return Summary(
        states, _count(footer, "server errors"), _count(footer, "browser errors")
    )


def _state(name: str, block: Sequence[str]) -> State:
    """A block of ``format_summary``: the verdict, the facts up to a blank line, the panes."""
    if not block or not (block[0] == "reached" or block[0].startswith(_REASON)):
        raise SummaryError(f"the state {name!r} says neither reached nor not reached")
    if block[0] != "reached":
        return State(False, mask(block[0].removeprefix(_REASON)))
    rest = [mask(line) for line in block[1:]]
    blank = rest.index("") if "" in rest else len(rest)
    texts = rest[blank:]
    while texts and not texts[-1]:
        texts.pop()
    return State(True, "", rest[:blank], texts)


def _label(line: str) -> str:
    """What a fact is about: ``on screen: <part>``, or the words before its first colon."""
    if line.startswith("on screen: "):
        return "on screen: " + line.removeprefix("on screen: ").split(":")[0]
    return line.split(":")[0]


def flips(before: State, after: State) -> list[tuple[str, str, str]]:
    """``(label, before, after)`` of each fact whose ``yes`` and ``NO`` are not the same."""
    old = {_label(line): line for line in before.facts if _VERDICT.search(line)}
    new = {_label(line): line for line in after.facts if _VERDICT.search(line)}
    return [
        (label, line, new[label])
        for label, line in old.items()
        if label in new and _VERDICT.findall(line) != _VERDICT.findall(new[label])
    ]


def _cut(line: str) -> str:
    return line if len(line) <= _CUT else line[:_CUT] + " ..."


def _changed(before: Sequence[str], after: Sequence[str]) -> list[str]:
    """The lines only one side has, ``-`` before and ``+`` after, in the order of the file."""
    return [
        f"  {line[0]} {_cut(line[1:])}"
        for line in difflib.unified_diff(before, after, n=0, lineterm="")
        if line[:1] in ("-", "+") and not line.startswith(("---", "+++"))
    ]


def compare(before: Summary, after: Summary, *, texts: bool) -> list[str]:
    """What differs, as printable lines; none when the two summaries say the same."""
    both = [name for name in before.states if name in after.states]
    out: list[str] = []
    for label, gone in (
        ("only before", [n for n in before.states if n not in after.states]),
        ("only after", [n for n in after.states if n not in before.states]),
    ):
        if gone:
            out.append(f"states {label}: {', '.join(gone)}")
    for name in both:
        old, new = before.states[name], after.states[name]
        if old.reached and not new.reached:
            out.append(f"{name}: reached before, not reached after: {new.reason}")
        elif new.reached and not old.reached:
            out.append(f"{name}: reached after, not reached before: {old.reason}")
        elif not old.reached and old.reason != new.reason:
            out.append(f"{name}: not reached for another reason: {new.reason}")
    reached_both = [
        name
        for name in both
        if before.states[name].reached and after.states[name].reached
    ]
    for head, wanted in (("yes -> NO", True), ("NO -> yes", False)):
        found = [
            (name, old_line, new_line)
            for name in reached_both
            for _, old_line, new_line in flips(before.states[name], after.states[name])
            if (new_line.count("NO") > old_line.count("NO")) is wanted
        ]
        if found:
            out.append(f"{head} ({len(found)}):")
            for name, old_line, new_line in found:
                out += [f"  {name}: {_cut(old_line)}", f"    now {_cut(new_line)}"]
    for name in reached_both:
        old, new = before.states[name], after.states[name]
        facts = _changed(old.facts, new.facts)
        panes = _changed(old.texts, new.texts)
        if not facts and not panes:
            continue
        out.append(f"== {name} ==")
        out += facts
        if panes:
            out += panes if texts else ["  (the text panes differ too: --texts)"]
    for label, old_count, new_count in (
        ("server errors", before.server_errors, after.server_errors),
        ("browser errors", before.browser_errors, after.browser_errors),
    ):
        if old_count != new_count:
            out.append(f"{label}: {old_count} -> {new_count}")
    return out


def _load(path: Path) -> Summary:
    try:
        return parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SummaryError) as exc:
        raise SummaryError(f"{path}: {exc}") from exc


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")  # a redirected stream may be cp1252 (FM-20)
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("before", type=Path, help="the summary.txt of the run before")
    ap.add_argument("after", type=Path, help="the summary.txt of the run after")
    ap.add_argument(
        "--texts",
        action="store_true",
        help="print what differs in the text panes, not only that they differ",
    )
    ns = ap.parse_args(argv)
    try:
        before, after = _load(ns.before), _load(ns.after)
    except SummaryError as exc:
        print(f"ui_compare: {exc}", file=sys.stderr)
        return 2
    out = compare(before, after, texts=ns.texts)
    reached = [
        sum(1 for state in summary.states.values() if state.reached)
        for summary in (before, after)
    ]
    print(
        f"ui_compare: before {reached[0]} of {len(before.states)} states reached,"
        f" after {reached[1]} of {len(after.states)}"
    )
    for line in out:
        print(line)
    if not out:
        print("no difference (masked: paths, dates, times, free disk)")
    return 1 if out else 0


if __name__ == "__main__":
    raise SystemExit(main())
