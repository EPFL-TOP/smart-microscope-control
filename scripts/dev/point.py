"""Facts for /point: what is open, ready, blocked, reported and surveyed.

The supervising (design) session reads this summary instead of crawling
GitHub: one command, a short Markdown report, no judgement. The decisions
are the session's.

    python scripts/dev/point.py [--track {stand,analysis}] [--since YYYY-MM-DD]

The first line of the output is ``Checkout: ...``: how far the checkout this script lives
in is behind ``origin/main`` (up to date, BEHIND by N commits, DIVERGED, or could not
tell). The issues and pull requests are read from GitHub and are always current; this
script, the skills, the ADR list and CODEOWNERS are the checkout's files, and a Point read
from a checkout 47 commits old listed no proposed ADR while two were (#1055).

The report is one track's (ADR-0010; ``--track`` defaults to the stand): the issues that
carry its label, the pull requests whose paths are its own (``.github/CODEOWNERS``, read by
``tracks.py``), its tracking issue, and a last section, *Asks to the other track*, which is
the only place where the other track's issues are named.

"Since" defaults to the last ``## Point`` comment on the track's open tracking issue
("Point: next steps", "Point (analysis): next steps"), or seven days ago when there is none:
a lane's note or a lead's note posted after the Point does not move it (FM-220). Stdlib only;
needs an authenticated ``gh``. ASCII output (#42).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


def _load_tracks() -> Any:
    """``tracks.py`` loaded once, under the name ``lane.py`` and the tests give it.

    The one reader of the two tracks (CODEOWNERS, labels, lane letters): it is not copied
    here. ``tracks.py`` loads this file only inside its command line, so there is no cycle.
    """
    name = "smc_dev_tracks"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).resolve().parent / "tracks.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _load_report() -> Any:
    """``scripts/ci/nightly_report.py`` loaded once: the one definition of a starved job.

    The nightly's report, ``rerun_starved.py`` and this file must agree on whether a
    nightly is red (FM-193): the predicate ``starved_only`` is the report's, never a copy.
    The report is stdlib only and loads nothing at import.
    """
    name = "smc_dev_nightly_report"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / "ci" / "nightly_report.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


tracks = _load_tracks()
report = _load_report()
# The stand's tracking issue: the other's title is `tracks.TRACKING_TITLES[tracks.ANALYSIS]`.
TRACKING_TITLE = tracks.TRACKING_TITLES[tracks.STAND]
STATUS = "status: "
MAX_LINE = 220
# Every `gh` child has a timeout (FM-31), and none shares the console, which can change
# its code page (FM-22): `gh api --paginate` walks several pages in one child.
GH_TIMEOUT_S = 120
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_DEPENDS = re.compile(r"\*\*Depends on\*\*:?\s*(.*)", re.IGNORECASE)
_REF = re.compile(r"#(\d+)")
# The lane a note belongs to: the `S<k>` or `A<k>` right after the header's opening parenthesis.
_LANE = re.compile(rf"^## Lane \(({tracks.LANE_ID})\b")
_ADR_STATUS = re.compile(r"\*\*Status\*\*:\s*(.+)")
_FAILING = {"FAILURE", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE"}
# A run that ended without a verdict on the code: a push to main cancels the older run of
# main (ADR-0009, `concurrency`), which is the usual fate of the older of two merges.
_NO_VERDICT = {"CANCELLED", "SKIPPED", "NEUTRAL"}
# The title of the nightly's issue (scripts/ci/nightly_report.py writes it; a test pins both).
NIGHTLY_TITLE = "CI nightly red"
# What a CI run's trigger is called in the report.
_EVENTS = {"push": "push", "schedule": "nightly", "workflow_dispatch": "manual"}


# -- pure helpers (tested) ----------------------------------------------------


def clip(text: str, limit: int = MAX_LINE) -> str:
    """One line, at most ``limit`` characters."""
    line = " ".join(text.split())
    return line if len(line) <= limit else line[: limit - 3] + "..."


_ASCII = {
    ord("\N{EM DASH}"): "-",
    ord("\N{EN DASH}"): "-",
    ord("\N{RIGHTWARDS ARROW}"): "->",
    ord("\N{MULTIPLICATION SIGN}"): "x",
    ord("\N{MIDDLE DOT}"): "-",
    ord("\N{HORIZONTAL ELLIPSIS}"): "...",
    ord("\N{LEFT SINGLE QUOTATION MARK}"): "'",
    ord("\N{RIGHT SINGLE QUOTATION MARK}"): "'",
    ord("\N{LEFT DOUBLE QUOTATION MARK}"): '"',
    ord("\N{RIGHT DOUBLE QUOTATION MARK}"): '"',
    ord("\N{NO-BREAK SPACE}"): " ",
}


def ascii_only(text: str) -> str:
    """The text with what a Windows console cannot encode transliterated (#42).

    A redirected stdout on Windows is cp1252 with strict errors (FM-20): a lane's
    note is written by a subagent, which uses arrows and dashes freely, and one
    arrow in it would end the whole report.
    """
    return text.translate(_ASCII).encode("ascii", "replace").decode("ascii")


def depends_on(plan: str) -> list[int]:
    """Issue or PR numbers on a plan's ``**Depends on**`` line; [] for none."""
    for line in plan.splitlines():
        m = _DEPENDS.search(line)
        if m:
            return [int(n) for n in _REF.findall(m.group(1))]
    return []


def latest(comments: list[dict[str, Any]], prefix: str) -> dict[str, Any] | None:
    """The newest comment whose body starts with ``prefix``."""
    hits = [c for c in comments if str(c.get("body", "")).lstrip().startswith(prefix)]
    return max(hits, key=lambda c: str(c.get("createdAt", "")), default=None)


def author_of(comment: dict[str, Any]) -> str:
    """The login that wrote a comment, or ``unknown``.

    A comment with no header is a person's note, and there are two people in the
    repository (the owner and a collaborator, ``docs/design/algorithms.md`` §7.5):
    the point names the author instead of guessing who the owner is. ``gh ... --json
    comments`` carries ``author.login``; a comment that has none says ``unknown``
    rather than being read as the owner's.
    """
    author = comment.get("author")
    login = author.get("login") if isinstance(author, dict) else None
    return str(login) if login else "unknown"


def last_point_time(comments: list[dict[str, Any]]) -> str | None:
    """The ``createdAt`` of the newest ``## Point`` comment, or ``None``.

    The window of a point opens at the last point, selected by its header: any
    other comment on the tracking issue (a lane's note, the owner's) is posted
    after the Point and would hide every report written before it (FM-220).
    """
    last = latest(comments, "## Point")
    return str(last["createdAt"]) if last else None


def lane_notes(comments: list[dict[str, Any]], stamp: str) -> list[str]:
    """The newest ``## Lane (S<k>, ...)`` or ``(A<k>, ...)`` note of each lane since ``stamp``.

    A lane session leaves a note whenever it ends or waits (`/lane`); the point
    reads where each lane stands, not its history. ISO strings compare as
    strings, so there is no date parsing to break on Python 3.10.
    """
    newest: dict[str, dict[str, Any]] = {}
    for c in comments:
        m = _LANE.match(str(c.get("body", "")).lstrip())
        if not m or str(c.get("createdAt", "")) < stamp:
            continue
        lane = m.group(1)
        if lane not in newest or str(c["createdAt"]) > str(newest[lane]["createdAt"]):
            newest[lane] = c

    def part(body: str, name: str) -> str:
        return clip(" ".join(field(body, name)) or "-", 110)

    return [
        ascii_only(
            f"- {lane} ({c['createdAt']}): {part(str(c['body']), 'Done')}"
            f" / {part(str(c['body']), 'Next')}"
        )
        for lane, c in sorted(newest.items(), key=lambda kv: (kv[0][0], int(kv[0][1:])))
    ]


def for_point_lines(comments: list[dict[str, Any]], stamp: str) -> list[str]:
    """The ``**For /point**`` lines of every lane note since ``stamp``, oldest first.

    A lane's newest note says where the lane stands; a ``For /point`` line is
    something the owner does not act on and the next point must turn into an
    issue, a housekeeping step or a line of its list. A lane that wrote one in an
    early note and a plain note after it would lose it in ``lane_notes``, which
    keeps the newest note of each lane only (#591). The line ends with the note's
    URL so that the point can read the whole note.
    """
    notes: list[tuple[str, str, dict[str, Any]]] = []
    for c in comments:
        match = _LANE.match(str(c.get("body", "")).lstrip())
        created = str(c.get("createdAt", ""))
        if match and created >= stamp:
            notes.append((created, match.group(1), c))
    out: list[str] = []
    for created, lane, c in sorted(notes, key=lambda n: n[0]):
        for item in field(str(c["body"]), "For /point"):
            line = f"- {lane} ({created}): {clip(item)}"
            url = str(c.get("url") or "")
            out.append(ascii_only(f"{line} {url}" if url else line))
    return out


def dependencies(issue: dict[str, Any]) -> list[int]:
    """What a blocked issue waits on: its plan's ``**Depends on**`` line, else its body's.

    An issue blocked on a decision or a later milestone has no plan yet; the
    line in its body is what lets the point notice when that wait is over.
    """
    plan = latest(issue.get("comments", []), "## Plan")
    text = plan["body"] if plan else issue.get("body")
    return depends_on(str(text or ""))


def verdict(texts: list[dict[str, Any]]) -> str:
    """The design session's latest verdict on a PR, from its reviews and comments."""
    review = latest(texts, "## Review (")
    if review is None:
        return "no design review yet"
    body = str(review["body"])
    if "Verdict: ready to merge" in body:
        found = "ready to merge"
    elif "Verdict: changes requested" in body:
        found = "changes requested"
    elif "merged before review" in body:
        found = "reviewed after merge"
    else:
        found = "review without a verdict"
    addressed = latest(texts, "## Review addressed")
    if addressed and str(addressed["createdAt"]) > str(review["createdAt"]):
        return f"{found}, then addressed: needs a re-review"
    return found


def field(body: str, name: str) -> list[str]:
    """The text of a ``**Name**:`` field of a report: its line and its bullets.

    ``**Name:**`` (the colon inside the bold) is read too: the notes are written
    by subagents, which drift between the two, and a field that is skipped
    leaves the owner no trace of what the note said.
    """
    lines = body.splitlines()
    for i, line in enumerate(lines):
        text = line.strip()
        if text.startswith((f"**{name}**", f"**{name}:**")):
            if text.startswith(f"**{name}:**"):
                head = text[len(f"**{name}:**") :].strip()
            else:
                head = text.split(":", 1)[1].strip() if ":" in text else ""
            out = [head] if head else []
            for nxt in lines[i + 1 :]:
                if nxt.strip().startswith("- "):
                    out.append(nxt.strip()[2:])
                else:
                    break
            return [x for x in out if x and x.lower() not in {"none", "none."}]
    return []


def checks(rollup: list[dict[str, Any]]) -> str:
    """``green``, ``running`` or ``failing: <names>`` for a PR's checks."""
    if not rollup:
        return "no checks"
    failing = [
        str(c.get("name") or c.get("context"))
        for c in rollup
        if str(c.get("conclusion") or c.get("state") or "") in _FAILING
    ]
    if failing:
        return "failing: " + ", ".join(failing)
    if any(str(c.get("status", "COMPLETED")) != "COMPLETED" for c in rollup):
        return "running"
    return "green"


def review_texts(pr: dict[str, Any]) -> list[dict[str, Any]]:
    """A PR's reviews and comments as one list: a design verdict can be either."""
    return [
        {"body": r.get("body", ""), "createdAt": r.get("submittedAt", "")}
        for r in pr.get("reviews", [])
    ] + list(pr.get("comments", []))


def closes(pr: dict[str, Any]) -> str:
    """The issues GitHub will close when this PR merges, as it parsed them.

    GitHub reads *close*, *fix* or *resolve* before ``#N`` anywhere in the
    body, even after "not": #127 closed #16 and #136 closed #13 by accident.
    The point shows the parsed list so that the owner sees it before merging.
    """
    refs = sorted(int(r["number"]) for r in pr.get("closingIssuesReferences") or [])
    return "closes " + " ".join(f"#{n}" for n in refs) if refs else "closes no issue"


def merged_lines(pr: dict[str, Any]) -> list[str]:
    """What the point must know of a PR merged since the last one.

    A merge with changes still requested leaves its blocking items without
    an owner (#72). The follow-ups a fix round names sit on the PR, where
    the issue scan below never looks, so they are listed until opened.
    """
    texts = review_texts(pr)
    found = verdict(texts)
    flag = "  -> MERGED WITH CHANGES REQUESTED" if found.startswith("changes") else ""
    ref = f"#{pr['number']}"
    out = [f"- {ref} {clip(str(pr['title']), 90)} | {found}{flag}"]
    for c in texts:
        body = str(c.get("body", ""))
        if body.lstrip().startswith("## Review addressed"):
            for name in ("Follow-ups", "Follow-ups to open"):
                out += [
                    f"- {ref} fix round, follow-up: {clip(i)}"
                    for i in field(body, name)
                ]
    return out


def main_ci(runs: list[dict[str, Any]], stamp: str) -> list[str]:
    """``main``'s CI: its latest run, then every run that failed since ``stamp``.

    A flake that fails ``main`` and passes on the next push leaves no trace
    on any PR: it failed ``main`` twice before anyone noticed (#90).
    """
    ci = sorted(
        (r for r in runs if r.get("workflowName") == "CI"),
        key=lambda r: str(r.get("createdAt", "")),
    )
    if not ci:
        return ["- no CI run on main"]
    last = ci[-1]
    state = str(last.get("conclusion") or last.get("status") or "unknown")
    out = [
        f"- latest: {state}, {event_label(last)} ({str(last.get('createdAt', ''))[:16]},"
        f" {clip(str(last.get('displayTitle', '')), 70)})"
    ]
    for r in ci:
        conclusion = str(r.get("conclusion") or "").upper()
        if conclusion in _FAILING and str(r.get("createdAt", "")) >= stamp:
            # A push run that a newer push cancelled is no verdict on the code
            # (ADR-0009): six of them read as six red mains on 2026-11-11.
            word = "cancelled, no verdict" if conclusion in _NO_VERDICT else "FAILED"
            out.append(
                f"- {word} {str(r['createdAt'])[:16]} {event_label(r)}"
                f" {clip(str(r.get('displayTitle', '')), 70)} {r.get('url', '')}"
            )
    return out


def event_label(run: dict[str, Any]) -> str:
    """``push``, ``nightly`` or ``manual`` for a run's trigger; ``?`` when it has none.

    The nightly and a dispatch are runs of main too (ADR-0009): a line that does
    not say which one failed sends the reader to the Actions tab.
    """
    event = str(run.get("event") or "")
    return _EVENTS.get(event, event or "?")


def red_main(runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The push run that makes ``main`` red, or ``None``.

    The latest *completed* push run of the workflow ``CI`` decides, and it is red
    when it failed. The nightly never decides: a red full matrix has its own issue
    and a green one does not clear a red push (only a later push does). A run
    still in progress, or cancelled by a newer push, is no verdict on the code.
    """
    pushes = sorted(
        (
            r
            for r in runs
            if r.get("workflowName") == "CI"
            and r.get("event") == "push"
            and str(r.get("conclusion") or "").upper() not in {"", *_NO_VERDICT}
        ),
        key=lambda r: str(r.get("createdAt", "")),
    )
    if pushes and str(pushes[-1].get("conclusion")).upper() in _FAILING:
        return pushes[-1]
    return None


def is_nightly_issue(issue: dict[str, Any]) -> bool:
    """``CI nightly red`` or ``CI nightly red (<branch>)``: the nightly's own issue."""
    title = str(issue.get("title", ""))
    return title == NIGHTLY_TITLE or title.startswith(NIGHTLY_TITLE + " (")


def nightly_issues(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The open issues the nightly opened, oldest first."""
    return sorted(
        (i for i in issues if is_nightly_issue(i)), key=lambda i: int(i["number"])
    )


def unreported_nightly(
    runs: list[dict[str, Any]], issues: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """The failed nightly (or dispatch) run of ``main`` that has no open issue, or ``None``.

    The report job opens the issue, and the issue is what ``merge_stoppers`` lists. A
    report job that crashed, or ended with no verdict while the run was red (#358), left
    a failed run and no issue, and the owner would read nothing. So the run itself is
    read: the latest ``schedule`` or ``workflow_dispatch`` run of the workflow ``CI``
    that has a verdict (a run in progress, or cancelled or skipped, decides nothing and
    clears nothing, as for ``red_main``) stands until a later one is green. Only the
    exact title covers it: ``CI nightly red (<branch>)`` is another ref's issue. An issue
    that the owner closed by hand before the next green nightly leaves the line up until
    then.
    """
    nightlies = sorted(
        (
            r
            for r in runs
            if r.get("workflowName") == "CI"
            and r.get("event") in ("schedule", "workflow_dispatch")
            and str(r.get("conclusion") or "").upper() not in {"", *_NO_VERDICT}
        ),
        key=lambda r: str(r.get("createdAt", "")),
    )
    if not nightlies or str(nightlies[-1].get("conclusion")).upper() not in _FAILING:
        return None
    if any(i.get("title") == NIGHTLY_TITLE for i in issues):
        return None
    return nightlies[-1]


def merge_stoppers(
    runs: list[dict[str, Any]],
    issues: list[dict[str, Any]],
    nightly_jobs: list[dict[str, Any]] | None = None,
) -> list[str]:
    """The lines of *CI that stops the merges*: a red ``main``, a failed nightly, an issue.

    Each stops the merges of the code it names until the lead whose merge turned it
    red has chosen to revert or to fix forward (ADR-0009, ADR-0010), so they come
    before anything else. A
    failed nightly whose issue is open is listed through its issue, once.

    ``nightly_jobs`` are the job records of the failed nightly that has no issue, read by
    ``main()`` (``None``: not read, or the call failed). When every job of it that did not
    succeed was starved (``nightly_report.starved_only``: cancelled, no runner, no step),
    no test of it ran: it is no verdict and not a stopper (FM-193), the same reading as
    the report's, and a line says so. Any other job that did not succeed, or no records,
    leaves the line as it was.
    """
    out: list[str] = []
    red = red_main(runs)
    if red is not None:
        out.append(
            f"- main is RED since {str(red.get('createdAt', ''))[:16]}:"
            f" {clip(str(red.get('displayTitle', '')), 70)} {red.get('url', '')}"
        )
    failed = unreported_nightly(runs, issues)
    if failed is not None:
        when = (
            f"{str(failed.get('createdAt', ''))[:16]}"
            f" {clip(str(failed.get('displayTitle', '')), 70)} {failed.get('url', '')}"
        )
        starved = report.starved_only(nightly_jobs) if nightly_jobs else []
        if starved:
            names = ", ".join(f"`{name}`" for name in starved)
            out.append(
                f"- no verdict: the {event_label(failed)} run of {when}: {names} cancelled"
                " before a runner took it (not a stopper; rerun-starved runs it again once,"
                f" else `gh run rerun {failed.get('databaseId', '<run id>')} --failed`)"
            )
        else:
            out.append(
                f"- the {event_label(failed)} run FAILED {when}"
                f' (no open "{NIGHTLY_TITLE}" issue: the report job opened none, read the run)'
            )
    out += [
        f"- #{i['number']} {clip(str(i['title']), 90)} (open: the full matrix is red)"
        for i in nightly_issues(issues)
    ]
    return out or ["- none"]


def work_issues(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The open issues that are work: not a tracking issue (either track's), not the nightly's."""
    pinned = set(tracks.TRACKING_TITLES.values())
    return [i for i in issues if i["title"] not in pinned and not is_nightly_issue(i)]


def status_groups(work: list[dict[str, Any]]) -> dict[str, list[str]]:
    """``#N`` numbers of ``work`` grouped by their ``status:`` label."""
    groups: dict[str, list[str]] = {}
    for issue in sorted(work, key=lambda i: i["number"]):
        groups.setdefault(status_of(issue), []).append(f"#{issue['number']}")
    return groups


def status_of(issue: dict[str, Any]) -> str:
    names = [str(label["name"]) for label in issue.get("labels", [])]
    found = [n[len(STATUS) :] for n in names if n.startswith(STATUS)]
    return found[0] if found else "no status"


# -- the two tracks (ADR-0010) ---------------------------------------------------


def pr_open_issue(
    pr: dict[str, Any], by_number: dict[int, dict[str, Any]]
) -> dict[str, Any] | None:
    """The first issue of a PR (what it closes, then its branch's) that is in the open listing."""
    for number in tracks.pr_issues(pr):
        if number in by_number:
            return by_number[number]
    return None


def crossing(
    pr: dict[str, Any], track: str, by_number: dict[int, dict[str, Any]]
) -> bool:
    """Whether a PR of ``track`` (by its paths) belongs to an open issue of the other track.

    The lead of the issue's track merges it, after the owner's approval when it touches a
    stand path (ADR-0010); the list says so, where a reader of one track would otherwise see
    a pull request with no issue of theirs.
    """
    issue = pr_open_issue(pr, by_number)
    return issue is not None and tracks.issue_track(issue) != track


def asks(
    track: str,
    issues: list[dict[str, Any]],
    prs: list[dict[str, Any]],
    rules: Any,
) -> list[str]:
    """What ``track`` waits for from the other one: the lines of *Asks to the other track*.

    Rule 5 of ADR-0010: a Point names no issue of the other track anywhere else. Two kinds
    of line, the dependencies first. An open issue of the other track that a ``Depends on``
    line of this track's open work names is awaited by those issues; an open PR of an issue
    of this track whose paths are the other track's is a crossing the other lead must
    approve. ``issues`` is the whole open listing, both tracks.
    """
    other = tracks.other(track)
    by_number = {int(i["number"]): i for i in issues}
    awaited: dict[int, list[int]] = {}
    for issue in work_issues(issues):
        if tracks.issue_track(issue) != track:
            continue
        for dep in dependencies(issue):
            target = by_number.get(dep)
            if target is not None and tracks.issue_track(target) == other:
                awaited.setdefault(dep, []).append(int(issue["number"]))
    out = [
        f"- #{dep} ({other} track, {status_of(by_number[dep])}): awaited by "
        + ", ".join(f"#{n}" for n in sorted(set(waiting)))
        for dep, waiting in sorted(awaited.items())
    ]
    for pr in sorted(prs, key=lambda p: int(p["number"])):
        if tracks.pr_track(pr, rules) != other:
            continue
        of = pr_open_issue(pr, by_number)
        if of is None or tracks.issue_track(of) != track:
            continue
        listed = [str(f["path"]) for f in pr.get("files") or []]
        theirs = [p for p in listed if tracks.path_track(p, rules) == other]
        if theirs:
            shown = ", ".join(theirs[:3])
            more = f" (+{len(theirs) - 3} more)" if len(theirs) > 3 else ""
        else:  # a cut listing is read as the stand's (FM-256): there is no path to name
            shown = (
                f"{len(listed)} of {pr.get('changedFiles')} files listed, the rest cut"
            )
            more = ""
        out.append(
            f"- PR #{pr['number']} of #{of['number']} is on the {other} track's paths:"
            f" {shown}{more}"
        )
    return out or ["- none"]


def blocked_line(
    issue: dict[str, Any],
    states: dict[int, str],
    track: str,
    by_number: dict[int, dict[str, Any]],
) -> str:
    """One line of *Blocked issues*: what each dependency's state is, and when it can move.

    Every dependency counts for "ALL MERGED", but an **open** issue of the other track is
    not named here (rule 5 of ADR-0010): it reads ``waits on the <other> track (see Asks)``,
    once, after the others. The ``Asks to the other track`` section names it.
    """
    other = tracks.other(track)
    ready = bool(states) and all(s in {"merged", "closed"} for s in states.values())
    foreign = [
        n
        for n, s in states.items()
        if s == "open" and n in by_number and tracks.issue_track(by_number[n]) == other
    ]
    parts = [f"#{n} {s}" for n, s in states.items() if n not in foreign]
    listed = ", ".join(parts)
    if foreign:
        wait = f"waits on the {other} track (see Asks)"
        listed = f"{listed}; {wait}" if listed else wait
    listed = listed or "no Depends-on line"
    return f"- #{issue['number']}: {listed}{'  -> ALL MERGED, can be unblocked' if ready else ''}"


# -- GitHub --------------------------------------------------------------------


def gh(*args: str) -> str:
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
    except subprocess.TimeoutExpired:
        raise SystemExit(
            f"gh {' '.join(args[:2])} timed out after {GH_TIMEOUT_S} s"
        ) from None
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr)
        raise SystemExit(f"gh {' '.join(args[:2])} failed ({proc.returncode})")
    return proc.stdout


def gh_json(*args: str) -> Any:
    return json.loads(gh(*args) or "null")


def _git_head(root: Path) -> tuple[str, str]:
    """``root``'s HEAD commit and the branch it is on (empty when detached).

    ``RuntimeError`` with the reason when ``git`` cannot say: the caller turns it into
    the report's first line, never into the end of the Point.
    """
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=GH_TIMEOUT_S,
            creationflags=_NO_WINDOW,
            check=False,
        )
        branch = subprocess.run(
            ["git", "branch", "--show-current"],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=GH_TIMEOUT_S,
            creationflags=_NO_WINDOW,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"git did not run: {exc}") from exc
    if sha.returncode != 0:
        raise RuntimeError(clip(sha.stderr or "git could not read HEAD", 100))
    return sha.stdout.strip(), branch.stdout.strip()


def checkout_head() -> tuple[str, str]:
    """The HEAD and the branch of the checkout this script lives in."""
    return _git_head(ROOT)


def compare_with_main(repo: str, sha: str) -> dict[str, Any]:
    """How ``sha`` stands against ``main`` on GitHub: ``status``, ``ahead_by``, ``behind_by``.

    Asked of the API, never of the checkout: an agent shell may have no SSH key to fetch
    with, and a worktree's refs cannot be refreshed (#837, as ``next_fm_id.py`` reads
    ``main``). Measured 2026-12-17: for a checkout three commits behind,
    ``{"ahead_by": 3, "behind_by": 0, "status": "ahead"}``: ``ahead_by`` is what ``main``
    has that the checkout lacks, ``behind_by`` what the checkout has that ``main`` lacks
    (a base that is the checkout, a head that is ``main``). A sha GitHub does not know is
    a 404, which ``gh`` turns into the end of the process: caught here (``SystemExit``,
    as ``failed_nightly_jobs`` does), because a detail must not end the Point.
    """
    try:
        answer = gh_json(
            "api",
            f"repos/{repo}/compare/{sha}...main",
            "--jq",
            "{status: .status, ahead_by: .ahead_by, behind_by: .behind_by}",
        )
    except (SystemExit, ValueError):
        raise RuntimeError(
            f"GitHub did not compare HEAD {sha[:7]} with main (a HEAD that was never"
            " pushed is one reason)"
        ) from None
    if (
        not isinstance(answer, dict)
        or not isinstance(answer.get("ahead_by"), int)
        or not isinstance(answer.get("behind_by"), int)
    ):
        raise RuntimeError("GitHub's answer to the comparison was not the expected one")
    return answer


def _commits(n: int) -> str:
    return f"{n} commit{'' if n == 1 else 's'}"


def checkout_line(sha: str, branch: str, compare: dict[str, Any]) -> str:
    """The first line of the report: how far the checkout is behind ``origin/main``.

    The Point of 2026-12-16 ran from a checkout 47 commits behind: the section *ADRs not
    accepted* was empty while two were proposed, and the skill text itself was the old
    one (#1055). Everything below that is read from files (this script, the ADR list,
    CODEOWNERS) is the checkout's, so the line says it, loudly, when the checkout is not
    the tip of ``main``.
    """
    where = f"HEAD {sha[:7]}, {'branch ' + branch if branch else 'detached HEAD'}"
    missing = int(compare["ahead_by"])  # on main, not in the checkout
    extra = int(compare["behind_by"])  # in the checkout, not on main
    if missing == 0 and extra == 0:
        return f"Checkout: up to date with origin/main ({where})."
    if missing == 0:
        return (
            f"Checkout: up to date with origin/main, plus {_commits(extra)} that"
            f" {'is' if extra == 1 else 'are'} not on it ({where})."
        )
    if extra == 0:
        return (
            f"Checkout: BEHIND origin/main by {_commits(missing)} ({where}): the script,"
            " the skills and the ADR list of this report are those of the older checkout."
            " Fast-forward it (step 1 of /point) and run this again."
        )
    return (
        f"Checkout: DIVERGED from origin/main, {_commits(missing)} behind it and"
        f" {_commits(extra)} not on it ({where}): the script, the skills and the ADR list of"
        " this report are those of this branch, not of main. Say so in the Point."
    )


def checkout_unknown_line(reason: str) -> str:
    """The first line when the checkout could not be compared with ``main``: unknown beats guessed."""
    return (
        "Checkout: could not tell how far it is behind origin/main"
        f" ({clip(reason, 160)}): treat the script, the skills and the ADR list of this"
        " report as possibly stale."
    )


def failed_nightly_jobs(
    repo: str, runs: list[dict[str, Any]], issues: list[dict[str, Any]]
) -> list[dict[str, Any]] | None:
    """The job records of the failed nightly that has no issue, or ``None``.

    One call, and only when there is such a run: ``merge_stoppers`` needs them to tell a
    nightly whose job no runner took (no verdict) from one that failed. ``None`` when
    there is no such run, when the call fails (``gh`` ends the process with
    ``SystemExit``, which must not end the Point for a detail), or when the answer is not
    the API's: the line is then the one that stops the merges, unknown beats guessed.
    """
    failed = unreported_nightly(runs, issues)
    if failed is None or not failed.get("databaseId"):
        return None
    try:
        # per_page: a run has a handful of jobs, and the default page is 30.
        answer = gh_json(
            "api", f"repos/{repo}/actions/runs/{failed['databaseId']}/jobs?per_page=100"
        )
    except (SystemExit, ValueError):
        return None
    if not isinstance(answer, dict) or not isinstance(answer.get("jobs"), list):
        return None
    return [job for job in answer["jobs"] if isinstance(job, dict)]


# `gh issue list` and `gh pr list` return at most this many comments (and reviews) of
# each item, and say nothing when there are more. Measured 2026-11-19, gh 2.103.3: 100 of
# the 182 comments of the tracking issue; `gh issue view` and `gh api --paginate` return
# all of them. On 2026-11-18 the point read #51 as of its 100th comment: its `since` was
# five days old and every Point and lane note after it was invisible (#591).
LISTING_CAP = 100


def paginated(path: str, get_json: Any) -> list[dict[str, Any]]:
    """Every item of a REST list, by ``gh api --paginate`` (gh joins the pages)."""
    data = get_json("api", "--paginate", f"{path}?per_page=100")
    if not isinstance(data, list):
        raise SystemExit(f"gh api {path}: expected a list, got {type(data).__name__}")
    return data


def normalise_comment(raw: dict[str, Any]) -> dict[str, Any]:
    """A REST issue comment in the shape ``gh ... --json comments`` has."""
    user = raw.get("user")
    login = user.get("login") if isinstance(user, dict) else None
    comment: dict[str, Any] = {
        "id": raw.get("node_id", ""),
        "body": raw.get("body") or "",
        "createdAt": raw.get("created_at", ""),
        "url": raw.get("html_url", ""),
    }
    if login:  # REST names the author `user`; the listing names it `author`
        comment["author"] = {"login": login}
    return comment


def normalise_review(raw: dict[str, Any]) -> dict[str, Any]:
    """A REST pull request review in the shape ``gh pr list --json reviews`` has."""
    return {
        "id": raw.get("node_id", ""),
        "body": raw.get("body") or "",
        "submittedAt": raw.get("submitted_at") or "",
        "state": raw.get("state", ""),
    }


def complete(
    repo: str, items: list[dict[str, Any]], kind: str, get_json: Any = None
) -> None:
    """Read again, in full, the comments (and a PR's reviews) a listing may have cut.

    ``kind`` is ``issue`` or ``pr``; an item with fewer than ``LISTING_CAP`` of
    them is complete and costs no call. ``items`` is changed in place.
    """
    get = get_json or gh_json
    for item in items:
        number = item["number"]
        if len(item.get("comments") or []) >= LISTING_CAP:
            item["comments"] = [
                normalise_comment(c)
                for c in paginated(f"repos/{repo}/issues/{number}/comments", get)
            ]
        if kind == "pr" and len(item.get("reviews") or []) >= LISTING_CAP:
            item["reviews"] = [
                normalise_review(r)
                for r in paginated(f"repos/{repo}/pulls/{number}/reviews", get)
            ]


def ref_state(repo: str, number: int) -> str:
    data = gh_json("api", f"repos/{repo}/issues/{number}")
    pr = data.get("pull_request")
    if pr:
        return "merged" if pr.get("merged_at") else str(data.get("state"))
    return str(data.get("state"))


# -- the report ------------------------------------------------------------------


def since_default(tracking: dict[str, Any] | None) -> datetime:
    last = last_point_time(tracking.get("comments", [])) if tracking else None
    if last:
        return datetime.fromisoformat(last.replace("Z", "+00:00"))
    return datetime.now(timezone.utc) - timedelta(days=7)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--since", help="YYYY-MM-DD (default: the last point)")
    ap.add_argument(
        "--track",
        choices=tracks.TRACKS,
        default=tracks.STAND,
        help="the track whose facts are listed (default: the stand's)",
    )
    ns = ap.parse_args(argv)
    track = str(ns.track)
    other = tracks.other(track)
    # Read once per run, from the repository the script is in (ADR-0010): a file that cannot
    # be read ends the run, and never reads as "every path is one track's".
    rules = tracks.read_rules()

    repo = str(gh_json("repo", "view", "--json", "nameWithOwner")["nameWithOwner"])
    issues = gh_json(
        "issue",
        "list",
        "--state",
        "open",
        "--limit",
        "300",
        "--json",
        "number,title,labels,milestone,comments,updatedAt,body",
    )
    complete(repo, issues, "issue")
    by_number = {int(i["number"]): i for i in issues}
    tracking = next(
        (i for i in issues if i["title"] == tracks.TRACKING_TITLES[track]), None
    )
    since = (
        datetime.fromisoformat(ns.since).replace(tzinfo=timezone.utc)
        if ns.since
        else since_default(tracking)
    )
    stamp = since.strftime("%Y-%m-%dT%H:%M:%SZ")
    closed = gh_json(
        "issue",
        "list",
        "--state",
        "closed",
        "--limit",
        "100",
        "--search",
        f"closed:>={since:%Y-%m-%d}",
        "--json",
        "number,title,comments,labels",
    )
    complete(repo, closed, "issue")
    # `files` and `changedFiles` say whose paths a PR touches (a `files` shorter than
    # `changedFiles` is a cut listing, read as the stand's, FM-256); `headRefName` finds
    # the issue of a PR that says `Refs #N` on purpose (#658).
    prs = gh_json(
        "pr",
        "list",
        "--state",
        "open",
        "--json",
        "number,title,mergeStateStatus,statusCheckRollup,reviews,comments,isDraft,"
        "closingIssuesReferences,files,changedFiles,headRefName",
    )
    complete(repo, prs, "pr")
    merged = gh_json(
        "pr",
        "list",
        "--state",
        "merged",
        "--limit",
        "100",
        "--search",
        f"merged:>={since:%Y-%m-%d}",
        "--json",
        "number,title,mergedAt,reviews,comments,files,changedFiles",
    )
    complete(repo, merged, "pr")
    runs = gh_json(
        "run",
        "list",
        "--branch",
        "main",
        "--limit",
        # 50 runs of main reach back four days (measured 2026-11-13); a failed nightly
        # stops the merges until a later one is green, so it must not scroll out.
        "100",
        "--json",
        "conclusion,status,displayTitle,createdAt,workflowName,url,event,databaseId",
    )
    nightly_jobs = failed_nightly_jobs(repo, runs, issues)

    # The very first line, above the heading: a Point written from a stale checkout says so.
    try:
        sha, branch = checkout_head()
        first = checkout_line(sha, branch, compare_with_main(repo, sha))
    except RuntimeError as exc:
        first = checkout_unknown_line(str(exc))
    out = [
        first,
        "",
        f"# Point facts ({track} track, {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC,"
        f" since {stamp})",
        "",
    ]
    # A PR is the track's by its paths; a PR of the other track's issue says so (crossing).
    mine = [p for p in prs if tracks.pr_track(p, rules) == track]

    # First, above everything: a red main and a red nightly stop the merges (ADR-0009).
    out.append("## CI that stops the merges")
    out.extend(merge_stoppers(runs, issues, nightly_jobs))
    out.append("")

    out.append("## Open pull requests")
    for pr in mine:
        line = (
            f"- #{pr['number']} {clip(pr['title'], 90)} | checks {checks(pr.get('statusCheckRollup') or [])}"
            f" | merge {pr['mergeStateStatus']} | {verdict(review_texts(pr))}"
            f" | {closes(pr)}"
        )
        if crossing(pr, track, by_number):
            line += f" | crossing: its issue is the {other} track's"
        out.append(line)
    if not mine:
        out.append("- none")
    out.append("")

    out.append("## Lanes since the last point")
    notes = lane_notes((tracking or {}).get("comments", []), stamp)
    out.extend(notes or ["- none"])
    out.append("")

    out.append("## For /point (every lane note since the last point)")
    out.extend(
        for_point_lines((tracking or {}).get("comments", []), stamp) or ["- none"]
    )
    out.append("")

    out.append("## CI on main")
    out.extend(main_ci(runs, stamp))
    out.append("")

    out.append("## Merged since the last point")
    recent = [
        p
        for p in merged
        if str(p.get("mergedAt", "")) >= stamp and tracks.pr_track(p, rules) == track
    ]
    for pr in sorted(recent, key=lambda p: int(p["number"])):
        out.extend(merged_lines(pr))
    if not recent:
        out.append("- none")
    out.append("")

    # The nightly's issue is listed above, and is not a piece of work to plan or review.
    work = [i for i in work_issues(issues) if tracks.issue_track(i) == track]
    groups = status_groups(work)
    out.append("## Open issues by status")
    for name in (
        "ready",
        "in-progress",
        "in-review",
        "blocked",
        "needs-decision",
        "needs-hardware",
        "no status",
    ):
        if name in groups:
            out.append(f"- {name}: {' '.join(groups[name])}")
    out.append("")

    out.append("## Blocked issues and their dependencies")
    for issue in (i for i in work if status_of(i) == "blocked"):
        deps = dependencies(issue)
        states = {n: ref_state(repo, n) for n in deps}
        out.append(blocked_line(issue, states, track, by_number))
    out.append("")

    out.append("## Since the last point: reports, deviations, reviews, notes")
    seen = False
    closed_here = [
        i for i in closed if not is_nightly_issue(i) and tracks.issue_track(i) == track
    ]
    for issue in [*work, *closed_here]:
        for c in issue.get("comments", []):
            if str(c.get("createdAt", "")) < stamp:
                continue
            body = str(c.get("body", "")).strip()
            head = body.splitlines()[0] if body else ""
            ref = f"#{issue['number']}"
            if head.startswith("## Report"):
                seen = True
                for name in (
                    "Follow-ups",
                    "Not verified",
                    "Deviations from plan",
                    "Beyond the plan",
                    "Friction",
                ):
                    for item in field(body, name):
                        out.append(f"- {ref} report, {name}: {clip(item)}")
            elif head.startswith("## Plan deviation"):
                seen = True
                out.append(f"- {ref} PLAN DEVIATION: {clip(body[len(head) :])}")
            elif head.startswith("## Idea check"):
                # Before "## Idea": the check's header starts like the brief's.
                for name in ("Verdict", "Left"):
                    for item in field(body, name):
                        seen = True
                        out.append(f"- {ref} idea check, {name}: {clip(item)}")
            elif head.startswith("## Idea"):
                # What /idea asks of the next point: its commands, to place in lanes.
                for name in ("Open decision", "Next"):
                    for item in field(body, name):
                        seen = True
                        out.append(f"- {ref} idea, {name}: {clip(item)}")
            elif head.startswith(
                (
                    "## Plan",
                    "## Review",
                    "## Point",
                    "## Lane",
                    "## Applied",
                    "## CI nightly",
                    "Starting",
                )
            ):
                continue
            elif not head.startswith("## "):
                seen = True
                out.append(f"- {ref} note ({author_of(c)}): {clip(body, 160)}")
    if not seen:
        out.append("- nothing new")
    out.append("")

    # Field feedback is the stand's: the analysis track reads data, not a microscope.
    if track == tracks.STAND:
        out.append("## Survey folders (local/surveys)")
        surveys = ROOT / "local" / "surveys"
        folders = (
            sorted(p for p in surveys.iterdir() if p.is_dir())
            if surveys.is_dir()
            else []
        )
        for folder in folders:
            curated = (ROOT / "docs" / "hardware" / f"{folder.name}.md").is_file()
            out.append(
                f"- {folder.name}: {'curated' if curated else 'NOT CURATED YET'}"
            )
        if not folders:
            out.append("- none")
        out.append("")

    out.append("## ADRs not accepted")
    for path in sorted((ROOT / "docs" / "adr").glob("0*.md")):
        m = _ADR_STATUS.search(path.read_text(encoding="utf-8"))
        status = m.group(1).replace("*", "").strip() if m else "?"
        if not status.lower().startswith("accepted"):
            out.append(f"- {path.stem}: {clip(status, 120)}")
    out.append("")

    out.append("## Milestones")
    for ms in gh_json("api", f"repos/{repo}/milestones?state=open&per_page=100"):
        out.append(
            f"- {ms['title']}: {ms['closed_issues']} closed, {ms['open_issues']} open"
        )
    out.append("")

    # Last, by rule 5 of ADR-0010: the other track's issues are named here and nowhere above.
    out.append("## Asks to the other track")
    out.extend(asks(track, issues, prs, rules))
    # One pass over the whole report: a Report, a review or a note is written by a
    # subagent or a person, who use arrows freely, and a redirected stdout on Windows is cp1252 with
    # strict errors, so one arrow in any of them would lose the whole report (FM-20, #591).
    print(ascii_only("\n".join(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
