"""The next action of one lane of the Point, for /lane.

A Point (``point.py``'s tracking issue) lists up to three lanes, one session at a
time inside each: ``S1``..``S3`` on the stand track's Point ("Point: next steps"),
``A1``, ``A2`` on the analysis track's ("Point (analysis): next steps", ADR-0010).
The lane's letter picks the track and so the tracking issue. This script reads the
newest ``## Point`` comment of that issue, derives from GitHub where every step of
one lane stands, and prints what the lane session does next: start a session for a
step (with the exact prompt, ``BRIEF:``), wait for something (a CI run, a merge),
hand over to the lead of the track (``NEXT: owner``), or stop. The lane session
decides nothing: its decisions are the ``NEXT:`` line.

    python scripts/dev/lane.py S1 [--from S1.3] [--wait [--every 120] [--timeout 28800]]
    python scripts/dev/lane.py A1 [--from A1.2] [--wait ...]
    python scripts/dev/lane.py --check <file with a draft Point>

``--check`` prints the problems of the draft's lanes, or ``ok``, then a ``warning:``
line when the Point is longer than ``/point`` allows (``POINT_MAX_LINES``).

Exit codes: 0 done (or the next action printed; a ``warning:`` of ``--check`` is not
a problem); 1 an unknown lane (a letter other than ``S`` and ``A`` included: it ends
before any ``gh`` call), no Point, or the problems that ``--check`` found; 2 a ``gh``
failure; 3 ``--wait`` timed out; 4 a usage error or an unexpected crash (a crash
must not read as the verdict of 1, FM-82). A ``gh`` call that fails for a short
GitHub reason (a 5xx, a timeout, a body that is not JSON) is tried again, three
tries with a pause between, in a single run and at every poll of ``--wait``; exit
2 is the third failure in a row (#591).

The grammar of a lane is fixed in ``/point`` (step 7); ``parse_point`` is its
only reader. Stdlib only, Python 3.10, ASCII output (#42): the Point's text is
transliterated before it is printed.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn

HERE = Path(__file__).resolve().parent
GH_TIMEOUT_S = 120
# A child sharing the console can change its code page (FM-22): no `gh` child gets one.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MODELS = ("opus", "sonnet", "haiku")
PR_FIELDS = (
    "number,state,isDraft,headRefName,closingIssuesReferences,reviews,comments,"
    "statusCheckRollup,createdAt"
)


def _load_script(name: str, path: Path) -> Any:
    """The module at ``path`` loaded under ``name`` (once): a script's readers are not copied."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _load_point() -> Any:
    """``point.py`` loaded from this folder: its readers of a PR are not copied.

    One reading of "ready to merge", "running" or "changes requested" in the
    project: a second copy would drift from the one the owner's point shows.
    """
    return _load_script("smc_dev_point", HERE / "point.py")


point = _load_point()

# The one reader of the two tracks, already loaded by `point.py` under this name: a lane's
# letter picks its track, and the CODEOWNERS map is not read here.
tracks = _load_script("smc_dev_tracks", HERE / "tracks.py")

# The CI's own reader of a branch name (``<type>/<N>-<slug>``, ``docs/`` and ``adr/`` close
# nothing): a PR is the issue's by its branch under the same grammar that the closing
# references check enforces, and never under a second copy of it (#658).
closing_refs = _load_script(
    "smc_ci_check_closing_refs", HERE.parent / "ci" / "check_closing_refs.py"
)


# -- the grammar of a lane (pure) ----------------------------------------------

_ARROW = " \N{RIGHTWARDS ARROW} "
_LANE_HEAD = re.compile(rf"^\*\*({tracks.LANE_ID})(?=[\s*])")
_STEP = re.compile(rf"^({tracks.LANE_ID})\.(\d+)\s+(.*)$")
_AFTER = re.compile(
    rf"^after\s+({tracks.LANE_ID}\.\d+(?:\s*(?:,|and)\s*{tracks.LANE_ID}\.\d+)*)\s*:\s*",
    re.IGNORECASE,
)
_STEP_ID = re.compile(rf"{tracks.LANE_ID}\.\d+")
_PLAN = re.compile(r"`/plan\s+(\d+)`")
_DEVELOP = re.compile(r"`/develop\s+(\d+)`")
_FEATURE = re.compile(r"`/feature\s+(\d+)`")
_REVIEW = re.compile(r"`/review(?:\s+([^`]*))?`")
# A session "with you" is the owner's: a subagent cannot talk to them. `/idea` is one
# by its nature (it converges with the lead), also on a line that names the plans it
# leads to.
_WITH_YOU = re.compile(r"\bwith you\b", re.IGNORECASE)
_OWNER_COMMAND = re.compile(r"`/(?:hardware-session|adr|idea|point)\b")
_COMMAND = re.compile(r"`/[\w-]+(?:\s[^`]*)?`")
_MODEL = re.compile(r"\b(opus|sonnet|haiku)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Segment:
    """One session or one merge of a step: ``kind`` is how /lane treats it."""

    kind: str
    issue: int | None
    pr: int | None
    model: str | None
    text: str


@dataclass(frozen=True)
class Step:
    """One line of a lane: ``S1.2``, what it waits for, and its segments in order."""

    id: str
    after: tuple[str, ...]
    segments: tuple[Segment, ...]


def classify(text: str) -> str:
    """The kind of a segment, first match wins; anything unparsed is the owner's.

    The owner check comes first: a `/plan 431` "with you" is a walk the owner
    takes part in, which a subagent cannot do.
    """
    if _WITH_YOU.search(text) or _OWNER_COMMAND.search(text):
        return "owner"
    for kind, rx in (
        ("plan", _PLAN),
        ("develop", _DEVELOP),
        ("feature", _FEATURE),
        ("review", _REVIEW),
    ):
        if rx.search(text):
            return kind
    low = text.lower()
    if "design pr" in low and "merge" in low:
        return "design-merge"
    if low.strip().startswith("merge"):
        return "merge"
    return "owner"


def _own_issue(text: str) -> int | None:
    for rx in (_PLAN, _DEVELOP, _FEATURE):
        m = rx.search(text)
        if m:
            return int(m.group(1))
    return None


def _review_pr(text: str) -> int | None:
    m = _REVIEW.search(text)
    arg = (m.group(1) or "").strip() if m else ""
    return int(arg) if arg.isdigit() else None


def _model_of(text: str) -> str | None:
    """The model in the parenthesis that follows the segment's backticked command."""
    cmd = _COMMAND.search(text)
    if cmd is None:
        return None
    start = text.find("(", cmd.end())
    if start < 0:
        return None
    depth = 0
    end = len(text)
    for i in range(start, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                end = i
                break
    found = _MODEL.search(text[start + 1 : end])
    return found.group(1).lower() if found else None


def parse_point(body: str) -> dict[str, list[Step]]:
    """The lanes of a Point: ``{"S1": [Step, ...], ...}`` in the order written.

    A lane starts at a line beginning ``**S<k> `` (``**A<k> `` on the analysis track's
    Point); its steps are the following lines beginning ``S<k>.<n> `` (``A<k>.<n> ``);
    it ends at the next line beginning ``**``
    that is not a step. A segment's issue is its own command's, else the last
    issue seen before it on the line or in the lane's earlier steps.
    """
    lanes: dict[str, list[Step]] = {}
    current: str | None = None
    issue: int | None = None
    for raw in body.splitlines():
        line = raw.rstrip()
        head = _LANE_HEAD.match(line)
        if head:
            current = head.group(1)
            lanes.setdefault(current, [])
            issue = None
            continue
        if line.startswith("**"):
            current = None
            continue
        m = _STEP.match(line)
        if m is None or current is None or m.group(1) != current:
            continue
        rest = m.group(3)
        after: tuple[str, ...] = ()
        prefix = _AFTER.match(rest)
        if prefix:
            after = tuple(_STEP_ID.findall(prefix.group(1)))
            rest = rest[prefix.end() :]
        segments: list[Segment] = []
        for piece in rest.split(_ARROW):
            text = piece.strip()
            if not text:
                continue
            kind = classify(text)
            own = _own_issue(text)
            if own is not None:
                issue = own
            segments.append(
                Segment(
                    kind=kind,
                    issue=issue,
                    pr=_review_pr(text) if kind == "review" else None,
                    model=_model_of(text),
                    text=text,
                )
            )
        lanes[current].append(
            Step(f"{m.group(1)}.{m.group(2)}", after, tuple(segments))
        )
    return lanes


def check_point(body: str) -> list[str]:
    """One line per problem of a draft Point; [] when its lanes can be driven."""
    lanes = parse_point(body)
    known = {step.id for steps in lanes.values() for step in steps}
    problems: list[str] = []
    if len({lane[0] for lane in lanes}) > 1:
        # One Point is one track's (ADR-0010): `lane.py A1` reads the analysis track's
        # Point and `S1` the stand's, so a lane of the other letter could never be run.
        problems.append(f"a Point holds the lanes of one track: {', '.join(lanes)}")
    for lane, steps in lanes.items():
        if not steps:
            problems.append(f"{lane}: a lane with no step")
        flat = [(step, seg) for step in steps for seg in step.segments]
        for k, (step, seg) in enumerate(flat):
            if seg.kind in ("review", "merge", "design-merge") and seg.issue is None:
                problems.append(
                    f"{step.id}: a {seg.kind} segment names no issue"
                    f" (put a /plan, /develop or /feature of it earlier in the lane):"
                    f" {point.clip(seg.text, 80)}"
                )
            if seg.kind == "plan" and not any(
                later.kind in ("develop", "feature") and later.issue == seg.issue
                for _, later in flat[k + 1 :]
            ):
                problems.append(
                    f"{step.id}: the plan of #{seg.issue} has no develop or feature"
                    f" of #{seg.issue} after it in {lane} (an incomplete lane)"
                )
        for i, step in enumerate(steps):
            for name in step.after:
                if name not in known:
                    problems.append(f"{step.id}: after {name} names no step")
                elif name in {s.id for s in steps[i:]}:
                    problems.append(
                        f"{step.id}: after {name} is not an earlier step of {lane}"
                    )
            cycle = after_cycle(lanes, step.id)
            if cycle:
                problems.append(
                    f"{step.id}: after leads back to {step.id}"
                    f" ({' -> '.join(cycle)}): a lane that waits forever"
                )
    return problems


# A Point is read on a screen, and the owner could not follow two that were long (#1235):
# the limit counts the lines a screen shows, so a paragraph of history costs what it takes
# there, not one line. `/point`'s skill names both numbers, and a test holds them together.
POINT_MAX_LINES = 75
POINT_LINE_CHARS = 160


def screen_lines(body: str) -> int:
    """The lines ``body`` takes on a screen: a long line as many as its characters fill.

    A blank line is one, the blank lines that end the text are none.
    """
    return sum(
        max(1, math.ceil(len(line) / POINT_LINE_CHARS))
        for line in body.rstrip().splitlines()
    )


def length_warnings(body: str) -> list[str]:
    """One line when a draft Point is longer than ``/point`` allows; [] when it is not.

    A warning, not a problem: the lanes of a long Point can still be driven.
    """
    lines = screen_lines(body)
    if lines <= POINT_MAX_LINES:
        return []
    return [
        f"warning: {lines} lines on a screen ({len(body.rstrip().splitlines())} in the"
        f" file), more than the {POINT_MAX_LINES} that /point allows: cut the history,"
        " shorten the long lines"
    ]


def after_cycle(lanes: dict[str, list[Step]], step_id: str) -> list[str] | None:
    """The steps of an ``after`` chain that leads from ``step_id`` back to itself.

    Two lanes that each wait for the other would both poll until the timeout,
    and neither would ever say why: it is the owner's to untangle.
    """
    graph = {s.id: s.after for steps in lanes.values() for s in steps}
    seen: set[str] = set()
    stack = [(step_id, [step_id])]
    while stack:
        node, path = stack.pop()
        for nxt in graph.get(node, ()):
            if nxt == step_id:
                return [*path, nxt]
            if nxt in graph and nxt not in seen:
                seen.add(nxt)
                stack.append((nxt, [*path, nxt]))
    return None


# -- the facts and the state of a step (pure: the facts are passed in) ----------


@dataclass
class Facts:
    """What GitHub says, fetched once per run; the state functions never fetch.

    ``refs`` maps a ``#N`` on a plan's Depends-on or Ready line to ``open``,
    ``closed``, ``merged`` or ``closed-unmerged``; ``pr_numbers`` says which
    of them are pull requests (an open one is merged, an open issue is closed).
    """

    issues: dict[int, dict[str, Any]]
    prs: list[dict[str, Any]]
    refs: dict[int, str] = field(default_factory=dict)
    pr_numbers: frozenset[int] = frozenset()
    # The open issues labelled `status: in-progress`: a develop session is on each of them
    # (the label is set first, the PR last), and `concurrent_builds` reads their plans too.
    building: frozenset[int] = frozenset()


_PLAN_HEAD = re.compile(r"## Plan(?:\s*\(|\s*$)")
_READY = re.compile(r"\*\*Ready for /develop\*\*:?\s*(.*)", re.IGNORECASE)
_NUMBER = re.compile(r"#(\d+)")
# The plan's `**Do not run at the same time**:` line (`/plan`'s format block): that line only,
# so that a reason on the next one is not read as an issue of its own.
_NOT_WITH = re.compile(
    r"^\s*(?:[-*]\s+)?\**Do not run at the same time\**\s*:?\**\s*(?P<rest>.*)$",
    re.IGNORECASE,
)


def latest_plan(issue: dict[str, Any]) -> dict[str, Any] | None:
    """The newest ``## Plan`` comment; a ``## Plan deviation`` is not a plan."""
    hits = []
    for c in issue.get("comments", []):
        body = str(c.get("body", "")).strip()
        first = body.splitlines()[0] if body else ""
        if _PLAN_HEAD.match(first):
            hits.append(c)
    return max(hits, key=lambda c: str(c.get("createdAt", "")), default=None)


def ready_refs(plan: str) -> list[int]:
    """Numbers on the plan's ``**Ready for /develop**`` line: the design PR is there."""
    for line in plan.splitlines():
        m = _READY.search(line)
        if m:
            return [int(n) for n in _NUMBER.findall(m.group(1))]
    return []


def plan_refs(plan: str) -> list[int]:
    """What a plan waits on: its Depends-on refs, then its Ready line's."""
    return list(dict.fromkeys([*point.depends_on(plan), *ready_refs(plan)]))


def not_with_refs(plan: str) -> list[int]:
    """The issues the plan says its build must not run beside, from that one line.

    A line that opens with ``none`` or ``nothing`` holds no issue, whatever it cites after.
    """
    for line in plan.splitlines():
        m = _NOT_WITH.match(line)
        if m:
            rest = m.group("rest").lstrip("* \t")
            if rest.lower().startswith(("none", "nothing")):
                return []
            return [int(n) for n in _NUMBER.findall(rest)]
    return []


def concurrent_builds(number: int, facts: Facts) -> list[int]:
    """The issues being built now that ``number`` must not be built beside.

    The line is read both ways: ``number``'s latest plan names the other, or the other's
    latest plan names ``number``. Only one of the two plans may have been written after the
    conflict was seen (#1075 and #1144 were built on the same files at the same time).
    """
    mine = latest_plan(facts.issues.get(number, {}))
    named = set(not_with_refs(str(mine["body"]))) if mine else set()
    hits = []
    for other in sorted(facts.building - {number}):
        theirs = latest_plan(facts.issues.get(other, {}))
        if other in named or (theirs and number in not_with_refs(str(theirs["body"]))):
            hits.append(other)
    return hits


def design_prs(facts: Facts, number: int) -> set[int]:
    """The design PRs that the issue's latest plan names on its ``Ready for /develop`` line."""
    plan = latest_plan(facts.issues.get(number, {}))
    return set(ready_refs(str(plan["body"]))) if plan else set()


def _pr_state(pr: dict[str, Any]) -> str:
    return str(pr.get("state", "")).upper()


# The labels of an issue built on a ``docs/<N>-<slug>`` branch (`/develop` step 13, `/feature`).
_DOCS_LABELS = frozenset({"area: docs", "type: docs"})


def is_docs_issue(facts: Facts, number: int) -> bool:
    """Whether the issue is a docs issue: its own work is a ``docs/<N>-<slug>`` PR."""
    issue = facts.issues.get(number, {})
    labels = {str(x.get("name")) for x in issue.get("labels") or []}
    return bool(labels & _DOCS_LABELS)


def issue_pr(facts: Facts, number: int, since: str = "") -> dict[str, Any] | None:
    """The newest PR of the issue that was not closed without a merge.

    A PR is the issue's when GitHub lists the issue among the ones it closes, or when its
    branch is ``<type>/<number>-<slug>`` (CLAUDE.md, workflow step 3). The second link is for
    a PR that says ``Refs #N`` on purpose, because an item of the issue stays open (#614's
    PR of 2026-11-25): GitHub then lists nothing, the lane saw no PR and started the step
    again. An ``adr/`` branch is a decision, never a develop's PR.

    A ``docs/<number>-<slug>`` branch closes nothing (the closing references check refuses
    ``Closes`` there) and is two things: the work of a docs issue, built with ``Refs #N``
    (#718: the lane started the ``/feature`` of #673 again after its merge), and a plan's
    design PR (``/plan`` opens it on the same kind of branch, whatever the issue is). The
    issue tells them apart: a **code** issue (``type: bug``, ``area: backend``, ...) has no
    ``docs/`` PR of its own, so such a PR is its design PR, named on the plan's Ready line
    or not (#890: the merged #871 of #838 ended S1.3 before its ``/develop`` ran, the plan's
    line said ``yes``). A **docs** issue (``area: docs`` or ``type: docs``) takes the
    ``docs/`` PR as its develop's unless its plan names that PR on its ``Ready for
    /develop`` line. The PR's body is not read (the listing has none, and a design PR says
    ``Refs #N`` as well). A ``/plan`` step never comes here: it reads the plan comment.

    ``since`` is the Point's time: a PR linked **by its branch only** counts when it was created
    at or after it, so that an issue an earlier cycle left open does not read as done when this
    Point lists it again (a silent skip). A PR that closes the issue is never dated: the issue
    is closed with it. ISO strings compare as strings.
    """
    hits = []
    designs = design_prs(facts, number)
    docs_issue = is_docs_issue(facts, number)
    for p in facts.prs:
        if _pr_state(p) == "CLOSED":
            continue
        closes = number in {
            int(r["number"]) for r in p.get("closingIssuesReferences") or []
        }
        branch = str(p.get("headRefName") or "")
        by_branch = (
            number in closing_refs.allowed(branch)
            or (
                docs_issue
                and branch.startswith("docs/")
                and closing_refs.branch_issue(branch) == number
                and int(p["number"]) not in designs
            )
        ) and str(p.get("createdAt", "")) >= str(since)
        if closes or by_branch:
            hits.append(p)
    return max(
        hits,
        key=lambda p: (str(p.get("createdAt", "")), int(p["number"])),
        default=None,
    )


def blockers(plan: str, facts: Facts) -> tuple[list[str], list[int]]:
    """``(what is still open, the refs closed without a merge)`` for a plan's refs."""
    waiting: list[str] = []
    dead: list[int] = []
    for ref in plan_refs(plan):
        state = facts.refs.get(ref, "open")
        if state == "closed-unmerged":
            dead.append(ref)
        elif state == "open":
            is_pr = ref in facts.pr_numbers
            waiting.append(f"merge #{ref}" if is_pr else f"#{ref}")
    return waiting, dead


def _blocked(plan: str, facts: Facts) -> tuple[str, str] | None:
    waiting, dead = blockers(plan, facts)
    if dead:
        names = ", ".join(f"#{n}" for n in dead)
        return ("owner", f"design PR {names} was closed unmerged: re-plan or decide")
    if waiting:
        return ("wait", ", ".join(waiting))
    return None


def _beside(number: int, facts: Facts) -> tuple[str, str] | None:
    """``wait`` while an issue another lane is building must not run beside ``number``.

    The text names that issue: a session that died leaves ``status: in-progress`` behind, and
    the lead reads from the lane's note which label to remove.
    """
    others = concurrent_builds(number, facts)
    if not others:
        return None
    names = ", ".join(f"#{n}" for n in others)
    verb = "is" if len(others) == 1 else "are"
    return ("wait", f"{names} {verb} being built, not at the same time as #{number}")


def _segment_pr(seg: Segment, facts: Facts, t0: str) -> dict[str, Any] | None:
    """The PR a ``review`` or ``merge`` segment is about: the one it names, else the issue's.

    One reader for the state of the segment and for what holds it back
    (``_open_pr``), so that the two cannot read different PRs.
    """
    if seg.pr is not None:
        return next((p for p in facts.prs if int(p["number"]) == seg.pr), None)
    if seg.issue is not None:
        return issue_pr(facts, seg.issue, t0)
    return None


def _open_pr(seg: Segment, facts: Facts, t0: str) -> int | None:
    """The number of the PR a review or a merge segment reads, when it is still open.

    An open PR is first-hand evidence that the segment is not done, whatever a later
    segment says: the later one may be done for a wrong reason (#871, a design PR, read as the
    develop of #838) or by an order the Point did not plan, and ``lane_status`` would end the
    lane with the PR unreviewed (#890: #870 stayed open and unreviewed behind a ``NEXT: done``).
    """
    if seg.kind not in ("review", "merge"):
        return None
    pr = _segment_pr(seg, facts, t0)
    if pr is None or _pr_state(pr) != "OPEN":
        return None
    return int(pr["number"])


def _review_state(seg: Segment, facts: Facts, t0: str) -> tuple[str, str]:
    n = seg.issue
    pr = _segment_pr(seg, facts, t0)
    if pr is None:
        if seg.pr is not None:
            return ("owner", f"PR #{seg.pr} is not among the last 100 pull requests")
        return ("owner", f"no PR for #{n}")
    num = int(pr["number"])
    state = _pr_state(pr)
    if state == "MERGED":
        return ("done", f"PR #{num} merged")
    if state == "CLOSED":
        return ("owner", f"PR #{num} was closed unmerged")
    ci = point.checks(pr.get("statusCheckRollup") or [])
    if ci == "running":
        return ("wait", f"CI of #{num}")
    if ci.startswith("failing"):
        return ("owner", f"#{num} is red: {ci.removeprefix('failing: ')}")
    if ci == "no checks":
        return ("owner", f"#{num} has no checks: it may conflict with main")
    texts = point.review_texts(pr)
    found = point.verdict(texts)
    if found == "ready to merge":
        return ("done", "ready to merge")
    if found == "no design review yet" or found.endswith("needs a re-review"):
        return ("session", f"review {num}")
    if found == "changes requested":
        rounds = sum(
            1
            for t in texts
            if str(t.get("body", "")).lstrip().startswith("## Review (")
            and "Verdict: changes requested" in str(t.get("body", ""))
        )
        if rounds == 1:
            issue = n
            if issue is None:
                refs = pr.get("closingIssuesReferences") or []
                issue = int(refs[0]["number"]) if refs else num
            return ("session", f"develop {issue} fix-round")
        return (
            "owner",
            f"#{num}: changes requested twice; read the review and decide",
        )
    return ("owner", f"#{num}: {found}")


def segment_state(seg: Segment, facts: Facts, t0: str) -> tuple[str, str]:
    """``(state, detail)``: ``done``, ``session``, ``wait`` or ``owner``.

    ``t0`` is the Point comment's ``createdAt``: a plan counts as this Point's
    only when it was posted after it. ISO strings compare as strings.
    """
    if seg.kind == "owner":
        return ("owner", point.clip(seg.text, 160))
    n = seg.issue
    if n is None:
        return ("owner", f"a {seg.kind} segment names no issue")
    issue = facts.issues.get(n, {})
    plan = latest_plan(issue)
    if seg.kind == "plan":
        if str(issue.get("state", "")).upper() == "CLOSED":
            return ("done", f"#{n} is closed")
        if plan and str(plan["createdAt"]) > t0:
            return ("done", f"plan of #{n} posted since the point")
        return ("session", f"plan {n}")
    if seg.kind == "design-merge":
        if plan is None or str(plan["createdAt"]) <= t0:
            # A plan older than the Point would let a lane skip the owner's walk.
            return ("owner", f"no plan on #{n} since the point: no design PR to read")
        return _blocked(str(plan["body"]), facts) or ("done", "design PR merged")
    if seg.kind in ("develop", "feature"):
        pr = issue_pr(facts, n, t0)
        if pr is not None:
            return ("done", f"PR #{pr['number']}")
        labels = {str(x.get("name")) for x in issue.get("labels") or []}
        if "status: in-progress" in labels:
            # A session is on it, or died on it (the label is set first, the PR last):
            # a second one would stop "not ready" and cost a subagent to say so.
            return (
                "owner",
                f"#{n} is status: in-progress: a session is on it or died;"
                " finish it by hand",
            )
        if seg.kind == "feature":
            return _beside(n, facts) or ("session", f"feature {n}")
        if plan is None:
            return ("owner", f"no plan on #{n}")
        return (
            _blocked(str(plan["body"]), facts)
            or _beside(n, facts)
            or ("session", f"develop {n}")
        )
    if seg.kind == "review":
        return _review_state(seg, facts, t0)
    pr = _segment_pr(seg, facts, t0)  # merge
    if pr is None:
        return ("owner", f"no PR for #{n}")
    if _pr_state(pr) == "MERGED":
        return ("done", f"PR #{pr['number']} merged")
    return ("wait", f"merge #{pr['number']}")


Row = tuple[Step, Segment, str, str]


def _after_state(
    lanes: dict[str, list[Step]],
    step: Step,
    facts: Facts,
    t0: str,
    visiting: frozenset[str],
    rows: list[Row],
) -> tuple[str, str] | None:
    """``wait after S2.3`` while a step this one follows is unfinished."""
    cycle = after_cycle(lanes, step.id)
    if cycle:
        # Decided here, not by the nested lane: that one would say "owner" to
        # itself and the outer lane would still read it as "not finished".
        return ("owner", f"after leads back to {step.id}: {' -> '.join(cycle)}")
    unfinished: list[str] = []
    for name in step.after:
        lane = name.split(".")[0]
        steps = lanes.get(lane, [])
        if name not in {s.id for s in steps}:
            return ("owner", f"after {name} names no step")
        if lane in visiting:
            done = [r for r in rows if r[0].id == name]
            if not done:
                return ("owner", f"after {name} is not an earlier step of {lane}")
            finished = all(r[2] == "done" for r in done)
        else:
            other = lane_status(lanes, lane, facts, t0, None, visiting)
            finished = all(r[2] == "done" for r in other if r[0].id == name)
        if not finished:
            unfinished.append(name)
    return ("wait", "after " + ", ".join(unfinished)) if unfinished else None


def lane_status(
    lanes: dict[str, list[Step]],
    lane_id: str,
    facts: Facts,
    t0: str,
    start: str | None = None,
    visiting: frozenset[str] = frozenset(),
) -> list[Row]:
    """Every segment of a lane with its state, in order.

    A segment followed by a done segment is done (the owner did it, or it was
    done by hand); the steps before ``start`` are done. The one exception is a
    ``review`` or a ``merge`` of a PR that is still open: it keeps its own state
    (``_open_pr``), so a step is done only when its open PRs are reviewed and merged,
    whatever a later segment reads. A step that follows others waits for them before its
    first segment starts.
    """
    steps = lanes[lane_id]
    ids = [s.id for s in steps]
    if start is not None and start not in ids:
        raise ValueError(f"{start} is not a step of {lane_id}: {', '.join(ids)}")
    cut = ids.index(start) if start is not None else 0
    rows: list[Row] = []
    inside = visiting | {lane_id}
    for i, step in enumerate(steps):
        for j, seg in enumerate(step.segments):
            if i < cut:
                state, detail = "done", "before --from"
            else:
                state, detail = segment_state(seg, facts, t0)
                if j == 0 and state != "done" and step.after:
                    waiting = _after_state(lanes, step, facts, t0, inside, rows)
                    if waiting is not None:
                        state, detail = waiting
            rows.append((step, seg, state, detail))
    later_done = False
    # The (kind, PR) of the open PRs that a later segment already waits for: an issue listed in
    # two steps reads its newest PR in both (`issue_pr`), and the later step's review is the one
    # to run, as it was before an open PR held its segment (#890).
    waiting: set[tuple[str, int]] = set()
    for k in range(len(rows) - 1, -1, -1):
        step, seg, state, _ = rows[k]
        if state == "done":
            later_done = True
            continue
        open_pr = _open_pr(seg, facts, t0)
        key = (seg.kind, open_pr) if open_pr is not None else None
        if later_done and (key is None or key in waiting):
            rows[k] = (step, seg, "done", "done: a later segment is done")
        elif key is not None:
            waiting.add(key)
    return rows


# -- the model, the brief, the output --------------------------------------------


def _field_word(plan: str, name: str) -> str:
    m = re.search(rf"\*\*{re.escape(name)}\*\*:?\s*([A-Za-z-]+)", plan)
    return m.group(1).lower() if m else ""


def session_model(seg: Segment, skill: str, facts: Facts) -> str:
    """The model of a session: the segment's, else the plan's, else Sonnet.

    A review with no model of its own is Opus for a plan whose risk is
    ``moves-hardware`` and Sonnet otherwise. A fix round is a develop session
    started from a review segment: that segment's model is the review's, not
    the develop's.
    """
    own = seg.model if seg.kind == skill else None
    if own:
        return own
    plan = latest_plan(facts.issues.get(seg.issue, {})) if seg.issue else None
    body = str(plan["body"]) if plan else ""
    if skill == "review":
        return "opus" if _field_word(body, "Risk") == "moves-hardware" else "sonnet"
    if skill in ("develop", "feature"):
        word = _field_word(body, "Suggested model")
        if word in MODELS:
            return word
    return "sonnet"


# The whole prompt of a step's subagent. It takes no fact from GitHub and nothing
# a previous subagent said: a review's brief cannot carry the develop's opinion of
# its own work. A test pins the text.
BRIEF = (
    "You are a fresh session that `/lane {lane_id}` runs for one step. Invoke the"
    " Skill tool with skill `{skill}` and args `{arg}`, and follow it as a top-level"
    " session would, with its section *In a lane*: you run as a subagent in your own"
    " worktree (`isolation: worktree`); EnterWorktree and ExitWorktree are refused"
    " there; you cannot ask the owner anything, so where the skill would ask, stop"
    " and say what you need.{fix} End with at most five lines: the URL of what you"
    " posted (comment or PR), the verdict or state, and anything that stops the lane."
)
_FIX_ROUND = " The PR's latest review says changes requested: this is the fix round."


def brief(skill: str, arg: int, lane_id: str, fix_round: bool) -> str:
    """The subagent's whole prompt, from the skill and its argument only."""
    return BRIEF.format(
        lane_id=lane_id, skill=skill, arg=arg, fix=_FIX_ROUND if fix_round else ""
    )


# One transliteration for the two scripts: the Point's text is printed by both.
ascii_only = point.ascii_only


@dataclass
class View:
    """One run's output: the lines to print and the kind of the next action."""

    lines: list[str]
    next_kind: str
    point_id: str


def render(
    lane_id: str,
    rows: list[Row],
    facts: Facts,
    point_comment: dict[str, Any],
    tracking_number: int,
) -> View:
    """The header, one line per segment, then exactly one ``NEXT:`` line."""
    lines = [
        f"lane {lane_id} | point {point_comment['createdAt']}"
        f" (comment {point_comment.get('id', '?')}) | tracking #{tracking_number}"
    ]
    for step, seg, state, detail in rows:
        index = next(k for k, s in enumerate(step.segments, 1) if s is seg)
        label = seg.kind
        if seg.kind in ("plan", "develop", "feature", "review"):
            label += f" ({session_model(seg, seg.kind, facts)})"
        lines.append(f"{step.id} [{index}] {label}  {state}  {detail}")
    next_kind = "done"
    tail = ["NEXT: done"]
    for step, seg, state, detail in rows:
        if state == "done":
            continue
        next_kind = state
        if state == "session":
            skill, arg, *rest = detail.split()
            model = session_model(seg, skill, facts)
            text = brief(skill, int(arg), lane_id, "fix-round" in rest)
            tail = [f"NEXT: session {skill} {arg} {model}", f"BRIEF: {text}"]
        elif state == "wait":
            tail = [f"NEXT: wait {detail}"]
        else:
            tail = [f"NEXT: owner {detail}"]
            target = _resume_step(rows, step, seg)
            if target is not None:
                tail.append(f"RESUME: /lane {lane_id} from {target}")
        break
    lines += tail
    return View(
        [ascii_only(line) for line in lines],
        next_kind,
        str(point_comment.get("id", "")),
    )


def _resume_step(rows: list[Row], step: Step, seg: Segment) -> str | None:
    """The step ``/lane <S> from <step>`` resumes at once the owner has acted.

    An owner segment is done by the owner: the lane resumes after its step (None
    when it was the last). A red PR, a missing plan or a second "changes
    requested" is fixed by the owner and the same step runs again.
    """
    if seg.kind != "owner":
        return step.id
    ids = list(dict.fromkeys(r[0].id for r in rows))
    here = ids.index(step.id)
    return ids[here + 1] if here + 1 < len(ids) else None


# -- GitHub ------------------------------------------------------------------------


class GhError(Exception):
    """A ``gh`` call failed: the run ends with exit code 2 and the stderr."""


class NoLaneError(Exception):
    """No tracking issue or no Point, or a lane the Point does not have: exit 1."""


class TransientGhError(GhError):
    """A ``gh`` failure that GitHub's own hiccups cause: worth another try."""


# A short GitHub failure is tried again before it ends a run: three lanes stopped on one
# on 2026-11-18 and each stop cost the owner a relaunch. The pauses sit between two tries,
# so these are three tries in all, 20 s of waiting at most.
GH_PAUSES_S = (5, 15)

# What `gh` printed on 2026-11-18 (`HTTP 504: 504 Gateway Timeout (.../graphql)`, `gh:
# Server Error (HTTP 502)`, `unexpected end of JSON input`) and the same families (a
# client timeout, a connection reset). Go words a network failure by the OS: the Windows
# wordings (`forcibly closed`, `connection attempt failed`, `connection was aborted`) are
# Go's `net` texts as documented, not measured on a Windows PC. A 4xx (a missing issue, a
# refused token, a rate limit) is no hiccup: asking again gives the same answer, so it is
# not listed.
_TRANSIENT = re.compile(
    r"HTTP 5\d\d|bad gateway|service unavailable|gateway time-?out|server error|"
    r"unexpected end of JSON input|unexpected EOF|: EOF\b|timed out|timeout|"
    r"deadline exceeded|connection reset|forcibly closed|connection attempt failed|"
    r"connection was aborted",
    re.IGNORECASE,
)


def is_transient(stderr: str) -> bool:
    """Whether a failed ``gh`` call's stderr is a short GitHub failure."""
    return _TRANSIENT.search(stderr) is not None


def _retrying(attempt: Callable[[], Any]) -> Any:
    """Call ``attempt`` again, after a pause, while it raises ``TransientGhError``.

    The last failure ends as a plain ``GhError`` that says how many times it was
    tried, so the exit code stays 2 and the lane's note can say it was not one hiccup.
    """
    for pause in (*GH_PAUSES_S, None):
        try:
            return attempt()
        except TransientGhError as exc:
            if pause is None:
                raise GhError(f"{exc} (after {len(GH_PAUSES_S) + 1} tries)") from exc
            time.sleep(pause)


def _gh_once(args: tuple[str, ...]) -> str:
    try:
        proc = subprocess.run(
            ["gh", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=GH_TIMEOUT_S,
            creationflags=_NO_WINDOW,
        )
    except FileNotFoundError:
        raise GhError("gh is not installed or not on PATH") from None
    except subprocess.TimeoutExpired:
        raise TransientGhError(
            f"gh {' '.join(args[:2])} timed out after {GH_TIMEOUT_S} s"
        ) from None
    if proc.returncode != 0:
        message = (
            f"gh {' '.join(args[:2])} failed ({proc.returncode}): {proc.stderr.strip()}"
        )
        if is_transient(proc.stderr):
            raise TransientGhError(message)
        raise GhError(message)
    return proc.stdout


def gh(*args: str) -> str:
    """``gh``'s stdout; a short GitHub failure is tried again (``GH_PAUSES_S``)."""
    return str(_retrying(lambda: _gh_once(args)))


def gh_json(*args: str) -> Any:
    """``gh``'s stdout as JSON; a body that is not JSON is tried again like a 502.

    ``gh`` exits 0 with an empty or cut-short body when GitHub's answer breaks off
    in transit, and the reader would crash on it with exit 4, the code of a bug.
    """

    def attempt() -> Any:
        text = _gh_once(args)
        try:
            return json.loads(text)
        except ValueError as exc:
            raise TransientGhError(
                f"gh {' '.join(args[:2])} returned a body that is not JSON ({exc})"
            ) from None

    return _retrying(attempt)


def ref_state(repo: str, number: int) -> tuple[str, bool]:
    """``(state, is_pr)``: open, closed, merged or closed-unmerged."""
    data = gh_json("api", f"repos/{repo}/issues/{number}")
    pull = data.get("pull_request")
    is_open = str(data.get("state")) == "open"
    if pull:
        if pull.get("merged_at"):
            return ("merged", True)
        return ("open" if is_open else "closed-unmerged", True)
    return ("open" if is_open else "closed", False)


def fetch_point(title: str) -> tuple[int, dict[str, Any]]:
    """The number of the open issue titled ``title`` and its newest ``## Point`` comment."""
    issues = gh_json(
        "issue", "list", "--state", "open", "--limit", "300", "--json", "number,title"
    )
    tracking = next((i for i in issues if i["title"] == title), None)
    if tracking is None:
        raise NoLaneError(f"no open issue titled {title!r}")
    full = gh_json(
        "issue", "view", str(tracking["number"]), "--json", "number,comments"
    )
    newest = point.latest(full.get("comments", []), "## Point")
    if newest is None:
        raise NoLaneError(f"#{tracking['number']} has no ## Point comment")
    return int(tracking["number"]), newest


def fetch_facts(repo: str, lanes: dict[str, list[Step]]) -> Facts:
    numbers = sorted(
        {
            seg.issue
            for steps in lanes.values()
            for step in steps
            for seg in step.segments
            if seg.issue is not None
        }
    )
    # What is being built now, the lane's own issues among it: its plan may name one of them,
    # or be named by it (`concurrent_builds`).
    listing = gh_json(
        "issue",
        "list",
        "--state",
        "open",
        "--label",
        "status: in-progress",
        "--limit",
        "100",
        "--json",
        "number",
    )
    building = frozenset(int(i["number"]) for i in listing)
    issues = {
        n: gh_json("issue", "view", str(n), "--json", "number,state,labels,comments")
        for n in sorted(set(numbers) | building)
    }
    prs = gh_json("pr", "list", "--state", "all", "--limit", "100", "--json", PR_FIELDS)
    # The listing cuts a PR's comments and reviews at 100 (point.LISTING_CAP): a verdict
    # past it would read as "no design review yet". The issues above are read by
    # `issue view`, which pages by itself.
    point.complete(repo, prs, "pr", gh_json)
    refs: dict[int, str] = {}
    pr_numbers = {int(p["number"]) for p in prs}
    for number in numbers:  # the lane's issues only: a building one's deps are not its
        plan = latest_plan(issues[number])
        for ref in plan_refs(str(plan["body"])) if plan else []:
            if ref not in refs:
                refs[ref], is_pr = ref_state(repo, ref)
                if is_pr:
                    pr_numbers.add(ref)
    return Facts(issues, prs, refs, frozenset(pr_numbers), building)


def collect(lane_id: str, start: str | None) -> View:
    """Everything one run needs from GitHub, then its output.

    The lane's letter says whose Point it is: a lane of no track is an unknown lane (exit 1),
    said before any ``gh`` call and never as a crash (FM-82).
    """
    try:
        track = tracks.lane_track(lane_id)
    except ValueError as exc:
        raise NoLaneError(str(exc)) from None
    repo = str(gh_json("repo", "view", "--json", "nameWithOwner")["nameWithOwner"])
    tracking, newest = fetch_point(tracks.TRACKING_TITLES[track])
    lanes = parse_point(str(newest["body"]))
    if lane_id not in lanes:
        raise NoLaneError(
            f"the point has no lane {lane_id}: {', '.join(lanes) or 'none'}"
        )
    facts = fetch_facts(repo, lanes)
    try:
        rows = lane_status(lanes, lane_id, facts, str(newest["createdAt"]), start)
    except ValueError as exc:
        raise NoLaneError(str(exc)) from None
    return render(lane_id, rows, facts, newest, tracking)


# -- the command line ----------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    """A usage error ends with 4: 2 is a ``gh`` failure here."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(4, f"{self.prog}: error: {message}\n")


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def run_lane(
    lane_id: str, start: str | None, wait: bool, every: int, timeout: int
) -> int:
    """Print the next action; with ``wait``, re-read while it is a wait.

    A new Point ends the wait too: the lane session must see its comment id
    change and stop, not keep waiting on a Point that was replaced.
    """
    deadline = time.monotonic() + timeout
    first: str | None = None
    while True:
        view = collect(lane_id, start)
        if first is None:
            first = view.point_id
        if not wait or view.next_kind != "wait" or view.point_id != first:
            print("\n".join(view.lines))
            return 0
        if time.monotonic() >= deadline:
            print("\n".join(view.lines))
            return 3
        time.sleep(every)


def main(argv: list[str] | None = None) -> int:
    ap = _Parser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "lane", nargs="?", help="the lane to run: S1 (stand track), A1 (analysis track)"
    )
    ap.add_argument("--check", metavar="FILE", help="check a draft Point and exit")
    ap.add_argument(
        "--from", dest="start", metavar="S<k>.<n>", help="steps before it are done"
    )
    ap.add_argument(
        "--wait", action="store_true", help="re-read while the next action is a wait"
    )
    ap.add_argument(
        "--every", type=_positive, default=120, help="seconds between two reads"
    )
    ap.add_argument(
        "--timeout", type=_positive, default=28800, help="seconds before giving up"
    )
    ns = ap.parse_args(argv)

    if ns.check:
        try:
            # utf-8-sig: a draft saved on Windows may start with a BOM, which would
            # hide the first lane's head from the grammar and print "ok" (FM-80).
            text = Path(ns.check).read_text(encoding="utf-8-sig")
        except UnicodeDecodeError as exc:
            sys.stderr.write(
                f"cannot read {ns.check}: not UTF-8 ({exc.reason}); save it as UTF-8\n"
            )
            return 4
        except OSError as exc:
            sys.stderr.write(f"cannot read {ns.check}: {exc}\n")
            return 4
        problems = check_point(text)
        print("\n".join(ascii_only(p) for p in problems) if problems else "ok")
        for warning in length_warnings(text):
            print(warning)
        return 1 if problems else 0
    if not ns.lane:
        ap.error("a lane (S1, S2, ... or A1, A2) or --check FILE is required")
    try:
        return run_lane(ns.lane, ns.start, ns.wait, ns.every, ns.timeout)
    except GhError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    except NoLaneError as exc:
        sys.stderr.write(f"{exc}\n")
        return 1


def _run() -> int:
    try:
        return main()
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # a crash is not the verdict of exit 1 (FM-82)
        sys.stderr.write(f"unexpected {type(exc).__name__}: {exc}\n")
        return 4


if __name__ == "__main__":
    sys.exit(_run())
