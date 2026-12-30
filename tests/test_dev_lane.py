"""scripts/dev/lane.py drives /lane: pin the grammar of a lane and the state it derives.

Every fact is a literal dict (no `gh`). The Point is the text of the 2026-11-11
afternoon Point on #51, copied as a string (FM-101).
"""

import importlib.util
import inspect
import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load() -> Any:
    spec = importlib.util.spec_from_file_location(
        "lane_script", ROOT / "scripts" / "dev" / "lane.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


lane = _load()

POINT = """## Point (design session, 2026-11-11, afternoon) — session 4 cancelled; the day goes to the UI and the scan, locally

**Where we are.** This morning's two lanes are merged: the plate's declared orientation (#422 as #438 and #440, design #435) and the searching autofocus at a seen floor (#421 as #436, design #433); #429 too. `main` is green, no PR is open. **Session 4 at the Ti2-E was cancelled** (note on #198); no date yet. Nothing below needs the stand.

**The next visit.** Yes: `/hardware-session nikon-ti2 before` (Opus) runs again, the evening before or the morning of the visit, **after the last merge**: it starts from today's checklist on #198 and updates it against what was merged since (the orientation choice on the page, D9, whatever the UI lane changes). A checklist older than the code it drives is how session 3 lost its registration.

**Today** (one session at a time inside a lane)

**S1 — the UI as one guided scan (#431)** — `docs/design/m5-web-ui.md`, then the page
S1.1 `/plan 431` (Opus), **with you**: it starts with a live walk on `demo-sample` (Claude in Chrome, `/ui-check` live mode) of the path as it is now, with the new orientation choice and the live cross; it folds in #373 (which objective a registration records) and #382 (the offsets step), and ends with a design PR: the screens, their texts, and the build cut into steps
S1.2 read the design PR with its snapshots or mock-ups; merge it: that is the decision on the UI
S1.3 `/develop 431` for the plan's first step (the plan's model) → `/review <pr>` (Sonnet; it runs `/ui-check`) → merge; the following steps the same way, one at a time

**S2 — the scan's data (#430), then the 40\N{MULTIPLICATION SIGN} across wells (#416)** — the `scan` plugin and m3 §8
S2.1 `/plan 430` (Sonnet; a frame's position in its well, in the record and the TIFF) → merge its design PR → `/develop 430` → `/review` (Sonnet) → merge
S2.2 `/plan 416` (Opus; a 40\N{MULTIPLICATION SIGN} scan of several wells that never lets PFS drive Z across a wall: PFS off and a first lock per well, from what session 3 measured) → read its design PR (a decision), merge it → `/develop 416` → `/review` (Opus) → merge

**S3 — the process (#432), then session 3's small fixes** — skills; then `camera_calibration`, the turret's errors
S3.1 `/plan 432` (Opus; `/lane`) → merge its design PR, if any → `/develop 432` → `/review` (Sonnet) → merge
S3.2 `/feature 408` (Sonnet; camera-calibration names a dark frame, and takes its default step from the profile's pixel size) → `/review` (Sonnet) → merge
S3.3 `/feature 406` (Sonnet; the error for a turret between positions) → `/review` (Sonnet) → merge

**End of the day**: `/point`.

**For you**: the walk of S1.1 · the design PRs of S1.2 and S2.2 · the date of the next visit · close #364, #404 and #414.

**Waiting on the stand**: #342 and #343 part 2 (frames with cells and a scan's run document) · #198 · #349 · #392 · #409, #411 · the objective offsets (#380's tool) · #333. **Backlog**: #221, #233, #358 and the p2 leftovers of the previous points.

**Housekeeping**: `status: in-review` removed from the closed #421, #422; `needs-decision` from #414 (decided and built; a note says what the stand must still confirm). `worktree.py clean` removed 5 worktrees and 7 merged branches.
"""

T0 = "2026-11-11T14:17:47Z"
AFTER = "2026-11-11T15:00:00Z"
BEFORE = "2026-11-11T09:00:00Z"


def _parse(*lines: str) -> dict:
    return lane.parse_point("\n".join(lines))


def _kinds(steps: list) -> list[list[str]]:
    return [[s.kind for s in step.segments] for step in steps]


# --- the grammar ------------------------------------------------------------------


def test_the_afternoon_point_of_2026_11_11_parses_into_three_lanes() -> None:
    lanes = lane.parse_point(POINT)
    assert list(lanes) == ["S1", "S2", "S3"]
    assert [len(lanes[k]) for k in lanes] == [3, 2, 3]
    s1 = lanes["S1"]
    assert [s.id for s in s1] == ["S1.1", "S1.2", "S1.3"]
    # "with you": the owner's, though it names `/plan 431`
    first = s1[0].segments[0]
    assert (first.kind, first.issue, first.model) == ("owner", 431, "opus")
    assert _kinds(s1) == [
        ["owner"],
        ["design-merge"],
        ["develop", "review", "merge"],
    ]
    assert [s.issue for step in s1 for s in step.segments] == [431] * 5
    # `/review <pr>` has no digits: no pr; (the plan's model) is no model
    develop, review, merge = s1[2].segments
    assert (develop.model, review.model, review.pr) == (None, "sonnet", None)
    assert merge.kind == "merge"
    s2 = lanes["S2"]
    assert _kinds(s2) == [
        ["plan", "design-merge", "develop", "review", "merge"],
        ["plan", "design-merge", "develop", "review", "merge"],
    ]
    assert [(s.kind, s.issue, s.model) for s in s2[0].segments] == [
        ("plan", 430, "sonnet"),
        ("design-merge", 430, None),
        ("develop", 430, None),
        ("review", 430, "sonnet"),
        ("merge", 430, None),
    ]
    assert [s.issue for s in s2[1].segments] == [416] * 5
    assert [s.model for s in s2[1].segments] == ["opus", None, None, "opus", None]
    s3 = lanes["S3"]
    assert [s.segments[0].issue for s in s3] == [432, 408, 406]
    assert [s.segments[0].kind for s in s3] == ["plan", "feature", "feature"]
    # the real Point is a Point `/point` could have posted
    assert lane.check_point(POINT) == []


def test_the_example_in_the_point_skill_is_a_point_the_check_accepts() -> None:
    # /point writes lanes in the grammar its own skill shows: the two must not drift
    skill = ROOT / ".claude" / "skills" / "point" / "SKILL.md"
    block = skill.read_text(encoding="utf-8").split("```markdown", 1)[1].split("```")[0]
    example = textwrap.dedent(block)
    lanes = lane.parse_point(example)
    assert list(lanes) == ["S1", "S2", "S3"]
    assert lane.check_point(example) == []
    kinds = [seg.kind for steps in lanes.values() for s in steps for seg in s.segments]
    assert {
        "plan",
        "design-merge",
        "develop",
        "feature",
        "review",
        "merge",
        "owner",
    } <= set(kinds)
    assert lanes["S3"][1].after == ("S1.2", "S2.1")


def test_a_lane_ends_at_the_next_bold_line_and_steps_outside_a_lane_are_ignored() -> (
    None
):
    lanes = _parse(
        "S0.1 `/plan 1` before any lane",
        "**S1 — a lane**",
        "S1.1 `/feature 2` (Sonnet)",
        "",
        "S1.2 `/review` (Sonnet) → merge",
        # a step of another lane, written inside this one, is nobody's
        "S2.1 `/feature 9` (Sonnet) inside S1",
        "**End of the day**: `/point`.",
        "S1.3 `/plan 3` after the lane ended",
        "S2.1 `/plan 4` of a lane that was never opened",
    )
    assert list(lanes) == ["S1"]
    assert [s.id for s in lanes["S1"]] == ["S1.1", "S1.2"]


def test_a_lane_head_does_not_inherit_the_issue_the_previous_lane_ended_on() -> None:
    draft = (
        "**S1 — a**\nS1.1 `/feature 5` (Sonnet)\n"
        "**S2 — b**\nS2.1 `/review` (Sonnet) → merge\n"
    )
    lanes = lane.parse_point(draft)
    assert [s.issue for s in lanes["S2"][0].segments] == [None, None]
    # so the check says it, instead of a lane that reviews another lane's PR
    problems = lane.check_point(draft)
    assert len(problems) == 2
    assert all(p.startswith("S2.1") for p in problems)


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("merge", "merge"),
        ("Merge it", "merge"),
        ("merge; the following steps the same way", "merge"),
        ("read the PR, then merge it", "owner"),
        ("read the design PR", "owner"),
        ("read the design PR; merge it", "design-merge"),
        ("merge its design PR, if any", "design-merge"),
        ("Merge its DESIGN PR", "design-merge"),
        ("something nobody can parse", "owner"),
        ("`/review` (Sonnet) then merge", "review"),
    ],
)
def test_a_segment_is_classified_by_what_it_says(text, kind) -> None:
    assert lane.classify(text) == kind


def test_the_model_is_read_from_the_parenthesis_after_the_command() -> None:
    lanes = _parse(
        "**S1 — models**",
        "S1.1 `/plan 1` (Opus; `/lane`) → `/develop 1` (the plan's model) → `/review` (haiku)",
        "S1.2 `/feature 2` for the thing (Sonnet; it reads the notes (twice) first)",
        "S1.3 `/plan 3` with no parenthesis",
        "S1.4 `/plan 4` (a note that mentions Opus later) and then (Haiku)",
        "S1.5 `/plan 5` (a note) and then (Sonnet)",
    )
    models = [[s.model for s in step.segments] for step in lanes["S1"]]
    assert models == [
        ["opus", None, "haiku"],
        ["sonnet"],
        [None],
        # the first parenthesis after the command decides: "a note that mentions Opus"
        ["opus"],
        # and it ends at its own closing parenthesis: the (Sonnet) after it is no model
        [None],
    ]


def test_a_segment_without_a_command_takes_the_issue_of_the_line_or_the_lane() -> None:
    lanes = _parse(
        "**S1 — issues**",
        "S1.1 merge before any issue",
        "S1.2 `/plan 21` (Sonnet) → merge its design PR → `/develop 21` → `/plan 22`"
        " → merge its design PR",
        "S1.3 `/review` (Sonnet) → merge",
        "S1.4 `/review 445` (Sonnet) → merge",
    )
    issues = [[s.issue for s in step.segments] for step in lanes["S1"]]
    assert issues == [[None], [21, 21, 21, 22, 22], [22, 22], [22, 22]]
    # digits give the pr of a review; nothing else has one
    assert [[s.pr for s in step.segments] for step in lanes["S1"]][2:] == [
        [None, None],
        [445, None],
    ]


def test_a_session_with_you_is_the_owners() -> None:
    lanes = _parse(
        "**S1 — who**",
        "S1.1 `/plan 5` (Opus), **with you**: a walk",
        "S1.2 `/hardware-session nikon-ti2 before` (Opus)",
        "S1.3 `/adr` a title",
        "S1.4 `/point`",
        "S1.5 something nobody can parse",
        "S1.6 `/plan 6` with your usual model",
        "S1.7 `/develop 7` WITH YOU",
    )
    kinds = [step.segments[0].kind for step in lanes["S1"]]
    assert kinds == ["owner"] * 5 + ["plan", "owner"]


def test_an_idea_session_is_the_owners_even_beside_the_plans_it_leads_to() -> None:
    # /idea converges with the lead, which a subagent cannot do. A step that names on
    # the same line the plan it leads to would read as a `/plan` a lane may start: the
    # plan would be written before the idea's form is chosen.
    lanes = _parse(
        "**S1 — who**",
        "S1.1 `/idea 733` (Opus)",
        "S1.2 `/idea 733` (Opus), then `/plan 733` for the issues it names",
        "S1.3 `/idea 733 check` (Opus) once `/develop 741` is merged",
    )
    assert [step.segments[0].kind for step in lanes["S1"]] == ["owner"] * 3


def test_after_names_the_steps_it_waits_for() -> None:
    lanes = _parse(
        "**S1 — after**",
        "S1.1 `/feature 1` (Sonnet)",
        "S1.2 after S1.1: `/feature 2` (Sonnet)",
        "S1.3 After S1.1 and S2.1: `/hardware-session nikon-ti2 before` (Opus)",
        "S1.4 after S1.1, S2.1 and S3.2: `/feature 4`",
    )
    assert [step.after for step in lanes["S1"]] == [
        (),
        ("S1.1",),
        ("S1.1", "S2.1"),
        ("S1.1", "S2.1", "S3.2"),
    ]
    assert lanes["S1"][1].segments[0].kind == "feature"


def test_check_flags_a_plan_without_a_develop_in_its_lane() -> None:
    incomplete = "**S1 — x**\nS1.1 `/plan 5` (Sonnet) → merge its design PR\n"
    (problem,) = lane.check_point(incomplete)
    assert "S1.1" in problem
    assert "#5" in problem
    assert "no develop or feature" in problem
    # a develop of another issue, or of the same issue in another lane, does not count
    other = (
        "**S1 — x**\nS1.1 `/plan 5` (Sonnet) → `/develop 6`\n"
        "**S2 — y**\nS2.1 `/develop 5`\n"
    )
    assert len(lane.check_point(other)) == 1
    # a develop or a feature later in the lane does
    assert lane.check_point("**S1 — x**\nS1.1 `/plan 5` → `/develop 5`\n") == []
    assert lane.check_point("**S1 — x**\nS1.1 `/plan 5`\nS1.2 `/feature 5`\n") == []
    # but not an earlier one
    assert lane.check_point("**S1 — x**\nS1.1 `/develop 5`\nS1.2 `/plan 5`\n")


def test_check_flags_an_after_that_names_no_step() -> None:
    draft = (
        "**S1 — x**\nS1.1 `/feature 1`\nS1.2 after S1.1 and S9.9: `/feature 2`\n"
        "**S2 — y**\nS2.1 after S1.2: `/feature 3`\n"
    )
    (problem,) = lane.check_point(draft)
    assert "S1.2" in problem
    assert "S9.9" in problem


def test_check_flags_a_lane_without_a_step_and_a_segment_without_an_issue() -> None:
    draft = (
        "**S1 — empty**\n"
        "**S2 — no issue**\nS2.1 `/review` (Sonnet) → merge → merge its design PR\n"
    )
    problems = lane.check_point(draft)
    assert problems[0].startswith("S1")
    assert "no step" in problems[0]
    assert len(problems) == 4
    assert all("names no issue" in p for p in problems[1:])
    assert lane.check_point("a Point with no lane at all") == []


# --- the state of a segment ---------------------------------------------------------


def _issue(
    number: int,
    comments: tuple = (),
    state: str = "OPEN",
    labels: tuple[str, ...] = (),
) -> dict:
    return {
        "number": number,
        "state": state,
        "labels": [{"name": name} for name in labels],
        "comments": list(comments),
    }


# What #673 carried: the labels that tell a docs issue (built on a `docs/<N>-<slug>` branch, with
# `Refs`) from a code issue, whose `docs/<N>-<slug>` PR is the design PR of its plan (#890).
DOCS_LABELS = ("type: docs", "area: docs", "priority: p2")
# What #838 carried, a code issue whose design PR was `docs/838-z-end-read` (#871).
CODE_LABELS = ("type: bug", "area: backend", "scope: nikon-ti2", "priority: p0")


def _plan(at: str, body: str | None = None) -> dict:
    text = body or (
        "**Depends on**: none\n**Risk**: tooling\n**Suggested model**: sonnet\n\n"
        "**Ready for /develop**: yes"
    )
    return {"body": f"## Plan (design session, 2026-11-11)\n\n{text}", "createdAt": at}


def _review(verdict: str, at: str) -> dict:
    return {
        "body": f"## Review (design session, 2026-11-11)\n\n**Verdict: {verdict}**",
        "createdAt": at,
    }


def _addressed(at: str) -> dict:
    return {
        "body": "## Review addressed (develop session, 2026-11-11)\n\n- 1. fixed",
        "createdAt": at,
    }


_CHECKS = {
    "green": [{"name": "lint", "status": "COMPLETED", "conclusion": "SUCCESS"}],
    "running": [{"name": "lint", "status": "IN_PROGRESS", "conclusion": ""}],
    "red": [{"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE"}],
    "none": [],
}


def _pr(
    number: int,
    closes: tuple[int, ...] = (),
    state: str = "OPEN",
    checks: str = "green",
    texts: tuple = (),
    at: str = "2026-11-11T16:00:00Z",
    branch: str = "",
) -> dict:
    return {
        "number": number,
        "state": state,
        "isDraft": False,
        "headRefName": branch,
        "createdAt": at,
        "closingIssuesReferences": [{"number": n} for n in closes],
        "statusCheckRollup": _CHECKS[checks],
        "reviews": [],
        "comments": list(texts),
    }


def _facts(issues=(), prs=(), refs=None, pr_numbers=(), building=()):
    return lane.Facts(
        {i["number"]: i for i in issues},
        list(prs),
        dict(refs or {}),
        frozenset(pr_numbers),
        frozenset(building),
    )


def _seg(kind: str, issue: int | None = 5, pr: int | None = None, model=None):
    return lane.Segment(kind, issue, pr, model, f"{kind} {issue}")


def _state(seg, facts) -> tuple[str, str]:
    return lane.segment_state(seg, facts, T0)


def test_a_plan_is_done_only_when_posted_after_the_point() -> None:
    seg = _seg("plan")
    assert _state(seg, _facts([_issue(5)])) == ("session", "plan 5")
    old = _facts([_issue(5, (_plan(BEFORE),))])
    assert _state(seg, old) == ("session", "plan 5")
    new = _facts([_issue(5, (_plan(BEFORE), _plan(AFTER)))])
    assert _state(seg, new)[0] == "done"
    # a deviation is not a plan, whenever it was posted
    deviation = {"body": "## Plan deviation (develop session)\n\nx", "createdAt": AFTER}
    assert _state(seg, _facts([_issue(5, (deviation,))])) == ("session", "plan 5")
    assert _state(seg, _facts([_issue(5, state="CLOSED")]))[0] == "done"


def test_the_design_merge_waits_for_the_pr_on_the_ready_line() -> None:
    # #421's case: Depends on none, and the design PR is on the Ready line
    body = "**Depends on**: none\n**Risk**: tooling\n\n**Ready for /develop**: blocked by PR #433"
    issue = _issue(5, (_plan(AFTER, body),))
    seg = _seg("design-merge")
    waiting = _facts([issue], refs={433: "open"}, pr_numbers=[433])
    assert _state(seg, waiting) == ("wait", "merge #433")
    assert _state(seg, _facts([issue], refs={433: "merged"}))[0] == "done"
    assert _state(seg, _facts([issue], refs={433: "closed"}))[0] == "done"
    # a decision issue on Depends on is named as an issue, not as a merge
    both = "**Depends on**: #434\n\n**Ready for /develop**: blocked by #433"
    issue = _issue(5, (_plan(AFTER, both),))
    facts = _facts([issue], refs={433: "open", 434: "open"}, pr_numbers=[433])
    assert _state(seg, facts) == ("wait", "#434, merge #433")


def test_a_design_merge_needs_a_plan_posted_since_the_point() -> None:
    # a plan older than the Point would let the lane skip the owner's walk
    seg = _seg("design-merge")
    assert _state(seg, _facts([_issue(5)]))[0] == "owner"
    assert _state(seg, _facts([_issue(5, (_plan(BEFORE),))]))[0] == "owner"


def test_a_design_pr_closed_unmerged_stops_for_the_owner() -> None:
    body = "**Depends on**: none\n\n**Ready for /develop**: blocked by PR #433"
    issue = _issue(5, (_plan(AFTER, body),))
    facts = _facts([issue], refs={433: "closed-unmerged"}, pr_numbers=[433])
    assert _state(_seg("design-merge"), facts) == (
        "owner",
        "design PR #433 was closed unmerged: re-plan or decide",
    )
    # a develop does not start on it either
    assert _state(_seg("develop"), facts)[0] == "owner"


def test_develop_and_feature_are_done_by_a_pr_and_develop_needs_a_ready_plan() -> None:
    assert _state(_seg("develop"), _facts([_issue(5)])) == ("owner", "no plan on #5")
    ready = _facts([_issue(5, (_plan(AFTER),))])
    assert _state(_seg("develop"), ready) == ("session", "develop 5")
    assert _state(_seg("feature"), _facts([_issue(5)])) == ("session", "feature 5")
    blocked_body = "**Depends on**: #9\n\n**Ready for /develop**: yes"
    blocked = _facts([_issue(5, (_plan(AFTER, blocked_body),))], refs={9: "open"})
    assert _state(_seg("develop"), blocked) == ("wait", "#9")
    merged = _facts(
        [_issue(5, (_plan(AFTER, blocked_body),))],
        [_pr(12, (5,), state="OPEN")],
        refs={9: "closed"},
    )
    for kind in ("develop", "feature"):
        assert _state(_seg(kind), merged) == ("done", "PR #12")


def test_a_develop_does_not_start_on_an_issue_a_session_is_already_on() -> None:
    # the label is set first and the PR last: an in-progress issue with no PR is a
    # session at work, or one that died; the lane leaves it to the owner
    busy = _issue(5, (_plan(AFTER),))
    busy["labels"] = [{"name": "status: in-progress"}]
    for kind in ("develop", "feature"):
        state, detail = _state(_seg(kind), _facts([busy]))
        assert state == "owner"
        assert "#5 is status: in-progress" in detail
    # once its PR exists, it is done whatever the label says
    assert _state(_seg("develop"), _facts([busy], [_pr(12, (5,))])) == (
        "done",
        "PR #12",
    )


# --- two lanes do not build side by side (#1173) -------------------------------------


def _not_with(line: str) -> str:
    return (
        f"**Depends on**: none\n{line}\n**Risk**: tooling\n\n"
        "**Ready for /develop**: yes"
    )


def _built(number: int, line: str | None = None) -> dict:
    """An issue another session is building, with a plan that may name others."""
    comments = (_plan(BEFORE, _not_with(line)),) if line else ()
    return _issue(number, comments, labels=("status: in-progress",))


def test_a_develop_waits_while_an_issue_its_plan_names_is_being_built() -> None:
    plan = _plan(AFTER, _not_with("**Do not run at the same time**: #1144, #1145"))
    mine = _issue(5, (plan,))
    one = _facts([mine, _built(1144), _built(1145)], building=[1144])
    assert _state(_seg("develop"), one) == (
        "wait",
        "#1144 is being built, not at the same time as #5",
    )
    two = _facts([mine, _built(1144), _built(1145)], building=[1144, 1145])
    assert _state(_seg("develop"), two) == (
        "wait",
        "#1144, #1145 are being built, not at the same time as #5",
    )
    lanes = lane.parse_point("**S1 \N{EM DASH} x**\nS1.1 `/develop 5`\n")
    rows = lane.lane_status(lanes, "S1", one, T0)
    view = lane.render("S1", rows, one, {"createdAt": T0, "id": "IC"}, 51)
    assert view.next_kind == "wait"
    assert (
        view.lines[-1] == "NEXT: wait #1144 is being built, not at the same time as #5"
    )


def test_a_develop_waits_for_a_build_whose_own_plan_names_it() -> None:
    mine = _issue(5, (_plan(AFTER),))
    other = _built(1144, "**Do not run at the same time**: #5")
    state, detail = _state(_seg("develop"), _facts([mine, other], building=[1144]))
    assert state == "wait"
    assert detail == "#1144 is being built, not at the same time as #5"


def test_a_feature_waits_for_a_build_whose_plan_names_it() -> None:
    other = _built(1144, "**Do not run at the same time**: #5")
    facts = _facts([_issue(5), other], building=[1144])
    assert _state(_seg("feature"), facts) == (
        "wait",
        "#1144 is being built, not at the same time as #5",
    )


def test_what_stops_a_develop_is_said_before_the_build_it_waits_for() -> None:
    # a closed design PR needs the lead: a wait would sit on it for hours
    body = (
        "**Depends on**: none\n**Do not run at the same time**: #1144\n\n"
        "**Ready for /develop**: blocked by PR #433"
    )
    facts = _facts(
        [_issue(5, (_plan(AFTER, body),)), _built(1144)],
        refs={433: "closed-unmerged"},
        pr_numbers=[433],
        building=[1144],
    )
    assert _state(_seg("develop"), facts)[0] == "owner"


def test_a_build_that_neither_plan_names_and_a_named_issue_not_being_built_hold_nothing() -> (
    None
):
    plan = _plan(AFTER, _not_with("**Do not run at the same time**: #1144"))
    mine = _issue(5, (plan,))
    # #1144 is named and not being built; #1150 is being built and nobody names it
    facts = _facts(
        [mine, _issue(1144), _built(1150, "**Do not run at the same time**: #9")],
        building=[1150],
    )
    assert _state(_seg("develop"), facts) == ("session", "develop 5")
    assert _state(_seg("feature"), facts) == ("session", "feature 5")
    # an issue is never held by itself, even when its own plan names it
    own = _issue(5, (_plan(AFTER, _not_with("**Do not run at the same time**: #5")),))
    assert lane.concurrent_builds(5, _facts([own], building=[5])) == []


@pytest.mark.parametrize(
    ("plan", "want"),
    [
        ("**Do not run at the same time**: #1169, #1215", [1169, 1215]),
        ("- **Do not run at the same time**: #1066", [1066]),
        ("* **Do not run at the same time:** #1066", [1066]),
        ("**Do not run at the same time**:**#1066**", [1066]),
        ("**Do not run at the same time: #1066**", [1066]),
        ("Do not run at the same time: #1066 and #1067", [1066, 1067]),
        ("**do not run at the same time**: #7", [7]),
        ("   **Do not run at the same time**: #1066", [1066]),
        ("**Do not run at the same time**: none. Checked (#342 is merged)", []),
        ("**Do not run at the same time**: nothing in flight edits it (#729)", []),
        ("**Do not run at the same time**: **None**, see #3", []),
        ("**Depends on**: #9", []),
        ("**Do not run at the same time**: #5\nas #9 edits the same file", [5]),
        ("The plan's Do not run at the same time line names #9", []),
    ],
)
def test_the_concurrency_line_is_read_in_the_forms_plans_write_it(
    plan: str, want: list[int]
) -> None:
    assert lane.not_with_refs(plan) == want


def test_a_fix_round_is_not_held_by_a_build() -> None:
    plan = _plan(AFTER, _not_with("**Do not run at the same time**: #1144"))
    pr = _pr(12, (5,), texts=(_review("changes requested", AFTER),))
    facts = _facts([_issue(5, (plan,)), _built(1144)], [pr], building=[1144])
    assert _state(_seg("review"), facts) == ("session", "develop 5 fix-round")


def test_the_plan_format_has_the_line_lane_py_reads() -> None:
    path = ROOT / ".claude" / "skills" / "plan" / "SKILL.md"
    block = path.read_text(encoding="utf-8").split("```markdown", 1)[1]
    lines = [
        line
        for line in block.split("```", 1)[0].splitlines()
        if lane._NOT_WITH.match(line)
    ]
    assert len(lines) == 1
    assert lane.not_with_refs(lines[0].replace("#a, #b", "#3, #4")) == [3, 4]


def test_review_waits_while_the_checks_run_and_stops_on_red_or_no_checks() -> None:
    seg = _seg("review")
    for checks, want in (
        ("running", ("wait", "CI of #12")),
        ("red", ("owner", "#12 is red: tests")),
        ("none", ("owner", "#12 has no checks: it may conflict with main")),
    ):
        # the verdict is not looked at before the checks: even a ready PR waits or stops
        texts = (_review("ready to merge", AFTER),)
        facts = _facts([_issue(5)], [_pr(12, (5,), checks=checks, texts=texts)])
        assert _state(seg, facts) == want


def test_review_runs_on_a_green_pr_closing_the_issue() -> None:
    seg = _seg("review")
    green = _facts([_issue(5)], [_pr(12, (5,))])
    assert _state(seg, green) == ("session", "review 12")
    # no PR, or a PR that closes another issue
    assert _state(seg, _facts([_issue(5)]))[0] == "owner"
    assert _state(seg, _facts([_issue(5)], [_pr(12, (6,))]))[0] == "owner"
    # a PR closed without a merge is not the issue's PR; the newest of two is
    closed = _pr(11, (5,), state="CLOSED", at="2026-11-11T17:00:00Z")
    assert _state(seg, _facts([_issue(5)], [closed]))[0] == "owner"
    two = [_pr(10, (5,), at="2026-11-11T15:00:00Z"), _pr(12, (5,)), closed]
    assert _state(seg, _facts([_issue(5)], two)) == ("session", "review 12")
    # digits name the PR directly; a merged PR is done; a ready verdict is done
    by_number = _seg("review", issue=5, pr=12)
    assert _state(by_number, _facts([_issue(5)], [_pr(12, ())])) == (
        "session",
        "review 12",
    )
    missing = _seg("review", issue=5, pr=99)
    assert _state(missing, _facts([_issue(5)], [_pr(12, (5,))])) == (
        "owner",
        "PR #99 is not among the last 100 pull requests",
    )
    assert (
        _state(seg, _facts([_issue(5)], [_pr(12, (5,), state="MERGED")]))[0] == "done"
    )
    ready = _pr(12, (5,), texts=(_review("ready to merge", AFTER),))
    assert _state(seg, _facts([_issue(5)], [ready])) == ("done", "ready to merge")


def test_changes_requested_sends_one_fix_round_then_the_owner() -> None:
    seg = _seg("review")
    first = _review("changes requested", "2026-11-11T16:10:00Z")
    one = _pr(12, (5,), texts=(first,))
    assert _state(seg, _facts([_issue(5)], [one])) == (
        "session",
        "develop 5 fix-round",
    )
    # the second "changes requested", after the first was addressed: the owner
    second = _review("changes requested", "2026-11-11T16:30:00Z")
    both = (first, _addressed("2026-11-11T16:20:00Z"), second)
    twice = _pr(12, (5,), texts=both)
    state, detail = _state(seg, _facts([_issue(5)], [twice]))
    assert state == "owner"
    assert "changes requested twice" in detail


def test_an_addressed_review_is_reviewed_again() -> None:
    texts = (
        _review("changes requested", "2026-11-11T16:10:00Z"),
        _addressed("2026-11-11T16:20:00Z"),
    )
    pr = _pr(12, (5,), texts=texts)
    assert _state(_seg("review"), _facts([_issue(5)], [pr])) == ("session", "review 12")


def test_a_review_without_a_verdict_is_the_owners() -> None:
    odd = {"body": "## Review (design session)\n\nno verdict here", "createdAt": AFTER}
    pr = _pr(12, (5,), texts=(odd,))
    assert _state(_seg("review"), _facts([_issue(5)], [pr]))[0] == "owner"


def test_a_merged_pr_completes_the_merge() -> None:
    seg = _seg("merge")
    merged = _facts([_issue(5)], [_pr(12, (5,), state="MERGED")])
    assert _state(seg, merged) == ("done", "PR #12 merged")
    assert _state(seg, _facts([_issue(5)], [_pr(12, (5,))])) == ("wait", "merge #12")
    assert _state(seg, _facts([_issue(5)]))[0] == "owner"


# --- a PR is the issue's by its branch too (#658, the lane of 2026-11-25 on #614) ---------


def _refs_only(number: int, issue: int, **kw: Any) -> dict:
    """A PR that says ``Refs #<issue>`` on purpose, so GitHub lists no closing reference."""
    kw.setdefault("branch", f"feat/{issue}-the-slug")
    return _pr(number, (), **kw)


def test_a_merged_pr_from_the_issues_branch_that_only_says_refs_ends_the_develop_and_the_merge() -> (
    None
):
    # The case of #614: its PR said `Refs #614` (item 2 of the issue stays open), so after the
    # merge `lane.py` printed `no PR for #614` and `NEXT: session feature 614` again, and the
    # lane's note said the lane must not be relaunched.
    merged = _facts([_issue(5)], [_refs_only(12, 5, state="MERGED", at=AFTER)])
    for kind in ("develop", "feature"):
        assert _state(_seg(kind), merged) == ("done", "PR #12")
    assert _state(_seg("merge"), merged) == ("done", "PR #12 merged")
    assert _state(_seg("review"), merged) == ("done", "PR #12 merged")
    # ... and the whole lane of that Point reads as done, with nothing left to start
    lanes = lane.parse_point(
        "**S2 \N{EM DASH} one issue**\n"
        "S2.1 `/feature 5` (Sonnet) \N{RIGHTWARDS ARROW} `/review` (Sonnet)"
        " \N{RIGHTWARDS ARROW} merge\n"
    )
    rows = lane.lane_status(lanes, "S2", merged, T0)
    assert [state for _, _, state, _ in rows] == ["done", "done", "done"]
    view = lane.render("S2", rows, merged, {"createdAt": T0, "id": "IC_1"}, 51)
    assert view.lines[-1] == "NEXT: done"


def test_an_open_pr_from_the_issues_branch_is_the_merge_to_wait_for_and_the_one_to_review() -> (
    None
):
    facts = _facts([_issue(5)], [_refs_only(12, 5, at=AFTER)])
    assert _state(_seg("merge"), facts) == ("wait", "merge #12")
    assert _state(_seg("review"), facts) == ("session", "review 12")
    assert _state(_seg("develop"), facts) == ("done", "PR #12")


def test_a_branch_of_another_issue_or_a_decision_branch_is_not_the_issues_pr() -> None:
    # Only `<type>/<N>-<slug>` for this very number: `feat/55-x` is not #5's (a prefix of the
    # digits), and neither are a number with no slug of its own, a branch with no number, another
    # issue's `docs/` branch and an `adr/` branch, which is a decision and never a develop's PR
    # (scripts/ci/check_closing_refs.py reads the branch the same way). A `docs/<N>-<slug>`
    # branch is the issue's own only for a docs issue, by the rules of the tests below; the
    # loop holds for a docs issue too, which is the one that reads a `docs/` branch at all.
    for labels in ((), DOCS_LABELS):
        for branch in (
            "feat/6-the-slug",
            "feat/55-the-slug",
            "feat/the-slug",
            "docs/6-the-slug",
            "docs/55-the-slug",
            "docs/the-slug",
            "adr/5-the-slug",
            "",
            "worktree-agent-a25c2fd155f236077",
        ):
            facts = _facts(
                [_issue(5, labels=labels)], [_pr(12, (), branch=branch, at=AFTER)]
            )
            assert _state(_seg("merge"), facts)[0] == "owner", (branch, labels)
            assert _state(_seg("feature"), facts) == ("session", "feature 5"), (
                branch,
                labels,
            )
    for branch in ("feat/5-x", "fix/5-x", "chore/5", "perf/5-x"):
        facts = _facts([_issue(5)], [_pr(12, (), branch=branch, at=AFTER)])
        assert _state(_seg("feature"), facts) == ("done", "PR #12"), branch
    # a PR closed without a merge is no one's, by its branch either
    closed = _refs_only(12, 5, state="CLOSED", at=AFTER)
    assert _state(_seg("merge"), _facts([_issue(5)], [closed]))[0] == "owner"


# --- a docs issue is built on a `docs/` branch (#718, the lane of 2026-11-26 on #673) ---------


def _docs_pr(number: int, issue: int, **kw: Any) -> dict:
    """The PR of a docs issue's build: it says ``Refs #<issue>``, as the CI check requires."""
    kw.setdefault("branch", f"docs/{issue}-the-slug")
    kw.setdefault("at", AFTER)
    return _pr(number, (), **kw)


def test_a_docs_branch_of_the_issue_is_the_feature_and_develop_steps_pr_unless_the_plan_names_it_as_its_design_pr() -> (
    None
):
    # The case of #673: a docs issue is done on `docs/673-...` with `Refs #673` (the closing
    # references check refuses `Closes` there), so the lane never saw its PR: it started the
    # `/feature` again after the merge and the review and the merge read `no PR for #673`.
    # The body of the PR is not read (the listing has none): its design PR is told by the plan.
    open_pr = _facts([_issue(5, labels=DOCS_LABELS)], [_docs_pr(12, 5)])
    for kind in ("feature", "develop"):
        assert _state(_seg(kind), open_pr) == ("done", "PR #12"), kind
    assert _state(_seg("review"), open_pr) == ("session", "review 12")
    assert _state(_seg("merge"), open_pr) == ("wait", "merge #12")
    merged = _facts([_issue(5, labels=DOCS_LABELS)], [_docs_pr(12, 5, state="MERGED")])
    assert _state(_seg("merge"), merged) == ("done", "PR #12 merged")
    assert _state(_seg("review"), merged) == ("done", "PR #12 merged")
    lanes = lane.parse_point(
        "**S2 \N{EM DASH} one docs issue**\n"
        "S2.1 `/feature 5` (Sonnet) \N{RIGHTWARDS ARROW} `/review` (Sonnet)"
        " \N{RIGHTWARDS ARROW} merge\n"
    )
    rows = lane.lane_status(lanes, "S2", merged, T0)
    assert [state for _, _, state, _ in rows] == ["done", "done", "done"]
    view = lane.render("S2", rows, merged, {"createdAt": T0, "id": "IC_1"}, 51)
    assert view.lines[-1] == "NEXT: done"

    # A plan's design PR is on the Ready line, and is not the develop's PR: the develop
    # still waits for its merge, as before.
    plan = _plan(
        AFTER,
        "**Depends on**: none\n\n**Ready for /develop**: blocked by #12",
    )
    designed = _facts(
        [_issue(5, (plan,), labels=DOCS_LABELS)], [_docs_pr(12, 5)], pr_numbers=[12]
    )
    assert _state(_seg("develop"), designed) == ("wait", "merge #12")
    assert _state(_seg("feature"), designed) == ("session", "feature 5")
    assert _state(_seg("merge"), designed)[0] == "owner"
    assert _state(_seg("review"), designed) == ("owner", "no PR for #5")
    assert _state(_seg("design-merge"), designed) == ("wait", "merge #12")
    # ... while a second `docs/5-...` PR, not on the Ready line, is the build's
    both = _facts(
        [_issue(5, (plan,), labels=DOCS_LABELS)],
        [_docs_pr(12, 5, state="MERGED"), _docs_pr(13, 5)],
        refs={12: "merged"},
        pr_numbers=[12, 13],
    )
    assert _state(_seg("develop"), both) == ("done", "PR #13")
    assert _state(_seg("merge"), both) == ("wait", "merge #13")
    assert _state(_seg("design-merge"), both) == ("done", "design PR merged")

    # A `/plan` step does not read a PR at all: a design PR with no plan posted is not "done".
    assert _state(
        _seg("plan"), _facts([_issue(5, labels=DOCS_LABELS)], [_docs_pr(12, 5)])
    ) == (
        "session",
        "plan 5",
    )


def test_a_docs_pr_older_than_the_point_or_closed_or_of_another_issue_is_not_this_steps() -> (
    None
):
    # The date guard of the branch link holds for `docs/` too: an earlier cycle's merged docs PR
    # must not read as done when this Point lists the issue again (a silent skip, #614).
    old = _docs_pr(12, 5, state="MERGED", at=BEFORE)
    assert _state(_seg("feature"), _facts([_issue(5, labels=DOCS_LABELS)], [old])) == (
        "session",
        "feature 5",
    )
    on_time = _docs_pr(12, 5, at=T0)
    assert _state(
        _seg("feature"), _facts([_issue(5, labels=DOCS_LABELS)], [on_time])
    ) == ("done", "PR #12")
    closed = _docs_pr(12, 5, state="CLOSED")
    assert (
        _state(_seg("merge"), _facts([_issue(5, labels=DOCS_LABELS)], [closed]))[0]
        == "owner"
    )
    other = _docs_pr(12, 6)
    assert _state(
        _seg("feature"), _facts([_issue(5, labels=DOCS_LABELS)], [other])
    ) == (
        "session",
        "feature 5",
    )
    # the newest of a code PR and a docs PR wins, as it does for two code PRs, whatever the
    # numbers say: the lower number is the newer here, and then the older
    later = "2026-11-11T16:30:00Z"
    docs_newer = [_refs_only(13, 5, at=AFTER), _docs_pr(12, 5, at=later)]
    assert _state(
        _seg("merge"), _facts([_issue(5, labels=DOCS_LABELS)], docs_newer)
    ) == (
        "wait",
        "merge #12",
    )
    code_newer = [_refs_only(13, 5, at=later), _docs_pr(12, 5, at=AFTER)]
    assert _state(
        _seg("merge"), _facts([_issue(5, labels=DOCS_LABELS)], code_newer)
    ) == (
        "wait",
        "merge #13",
    )


def test_the_design_pr_is_told_by_the_latest_plan_of_this_issue_only() -> None:
    # A re-plan after a deviation can drop or add the design PR on its Ready line, and a plan
    # of another issue names its own: only the newest `## Plan` of the issue itself counts.
    names = _plan(
        AFTER, "**Depends on**: none\n\n**Ready for /develop**: blocked by #12"
    )
    drops = _plan(
        "2026-11-11T16:00:00Z", "**Depends on**: none\n\n**Ready for /develop**: yes"
    )
    pr = _docs_pr(12, 5)
    # the old plan named it, the newest does not: it is the build's PR
    replanned = _facts(
        [_issue(5, (names, drops), labels=DOCS_LABELS)], [pr], pr_numbers=[12]
    )
    assert _state(_seg("develop"), replanned) == ("done", "PR #12")
    # the old plan did not, the newest does: it is the design PR
    newer = _plan(
        "2026-11-11T17:00:00Z",
        "**Depends on**: none\n\n**Ready for /develop**: blocked by #12",
    )
    named_last = _facts(
        [_issue(5, (drops, newer), labels=DOCS_LABELS)], [pr], pr_numbers=[12]
    )
    assert _state(_seg("develop"), named_last) == ("wait", "merge #12")
    # another issue's plan naming #12 says nothing about issue 5's PR
    other = _facts(
        [_issue(6, (names,)), _issue(5, labels=DOCS_LABELS)], [pr], pr_numbers=[12]
    )
    assert _state(_seg("develop"), other) == ("done", "PR #12")


def test_a_pr_from_the_issues_branch_older_than_the_point_is_the_last_points_work() -> (
    None
):
    # An issue that an earlier cycle left open (a `Refs` PR merged, the rest waits for the stand)
    # and that this Point lists again must not read as done: a silent skip. The date guard is
    # for the branch link only, a PR that closes the issue was never dated.
    old = _refs_only(12, 5, state="MERGED", at=BEFORE)
    assert _state(_seg("develop"), _facts([_issue(5, (_plan(AFTER),))], [old])) == (
        "session",
        "develop 5",
    )
    assert _state(_seg("feature"), _facts([_issue(5)], [old])) == (
        "session",
        "feature 5",
    )
    assert _state(_seg("merge"), _facts([_issue(5)], [old]))[0] == "owner"
    # the review segment reads the PR through the same link: an earlier cycle's merged PR is not
    # "PR merged" for this Point's review either (the review of #614's lane, the same skip)
    assert _state(_seg("review"), _facts([_issue(5)], [old])) == (
        "owner",
        "no PR for #5",
    )
    # a PR created at the very second of the Point counts: "at or after"
    on_time = _refs_only(12, 5, state="MERGED", at=T0)
    assert _state(_seg("feature"), _facts([_issue(5)], [on_time])) == ("done", "PR #12")
    closing = _pr(12, (5,), state="MERGED", at=BEFORE, branch="feat/5-x")
    assert _state(_seg("feature"), _facts([_issue(5)], [closing])) == ("done", "PR #12")
    # the newest of two wins, by either link
    both = [_refs_only(13, 5, at=AFTER), _pr(12, (5,), at=BEFORE)]
    assert _state(_seg("merge"), _facts([_issue(5)], both)) == ("wait", "merge #13")


def test_an_owner_segment_is_never_done_by_itself() -> None:
    seg = lane.Segment("owner", 5, None, None, "`/plan 5` with you: a walk")
    state, detail = _state(seg, _facts([_issue(5, (_plan(AFTER),), state="CLOSED")]))
    assert state == "owner"
    assert detail.startswith("`/plan 5` with you")


# --- a lane ---------------------------------------------------------------------------

LANE = lane.parse_point(
    "**S1 — one issue**\n"
    "S1.1 `/plan 5` (Sonnet) → merge its design PR → `/develop 5` → `/review` (Sonnet)"
    " → merge\n"
)


def _rows(facts, start=None, lanes=LANE, lane_id="S1"):
    rows = lane.lane_status(lanes, lane_id, facts, T0, start)
    return [(seg.kind, state) for _, seg, state, _ in rows]


def test_a_later_done_segment_marks_the_earlier_ones_done() -> None:
    # the owner merged by hand before anything was recorded: nothing is left to run
    merged = _facts([_issue(5)], [_pr(12, (5,), state="MERGED")])
    assert _rows(merged) == [
        ("plan", "done"),
        ("design-merge", "done"),
        ("develop", "done"),
        ("review", "done"),
        ("merge", "done"),
    ]
    # an owner segment before a done one is done too
    owner = lane.parse_point(
        "**S1 — o**\nS1.1 `/plan 5` (Opus), **with you**: a walk\nS1.2 `/develop 5`\n"
    )
    facts = _facts([_issue(5)], [_pr(12, (5,))])
    assert _rows(facts, lanes=owner) == [("owner", "done"), ("develop", "done")]
    # with nothing done, the first segment is the next action
    assert _rows(_facts([_issue(5)]))[0] == ("plan", "session")


# --- #890: the S1 lane of 2026-12-08 ended while #870 was open, and took #871 for #838's develop ---
#
# The S1 lane of the evening Point of 2026-12-07, cut to its last two steps, and the PRs as GitHub
# gave them on 2026-12-08: #870 (S1.2's develop, open, unreviewed), #871 (the design PR of #838,
# on `docs/838-z-end-read`, merged, it closes nothing), #874 (the develop of #838, built later).

POINT_1207 = "2026-12-07T17:28:54Z"
S1_1207 = lane.parse_point(
    "**S1 — the registration**\n"
    "S1.2 `/plan 846` (Opus) → merge its design PR → `/develop 846` (the plan's model)"
    " → `/review <pr>` (Opus) → merge\n"
    "S1.3 `/develop 838` (the plan's model) → `/review <pr>` (Opus) → merge\n"
)


def _pr_870(**kw: Any) -> dict:
    kw.setdefault("state", "OPEN")
    return _pr(
        870,
        (846,),
        at="2026-12-08T07:34:09Z",
        branch="feat/846-register-at-lowest-objective",
        **kw,
    )


def _pr_871() -> dict:
    return _pr(
        871,
        (),
        state="MERGED",
        at="2026-12-08T07:34:47Z",
        branch="docs/838-z-end-read",
    )


def _pr_874(**kw: Any) -> dict:
    kw.setdefault("state", "OPEN")
    return _pr(
        874,
        (838,),
        at="2026-12-08T10:18:32Z",
        branch="feat/838-z-landing-end-read",
        **kw,
    )


def _facts_1208(prs: list, ready: str = "yes") -> Any:
    """#846 and #838 with the plans they had (``ready``: #838's Ready line, `yes` as it was)."""
    body = "**Depends on**: none\n**Risk**: moves-hardware\n**Suggested model**: sonnet\n\n"
    plan_846 = _plan("2026-12-07T18:00:00Z", body + "**Ready for /develop**: yes")
    plan_838 = _plan("2026-12-08T07:36:37Z", body + f"**Ready for /develop**: {ready}")
    return _facts(
        [
            _issue(846, (plan_846,), labels=("type: feature", "area: ui")),
            _issue(838, (plan_838,), labels=CODE_LABELS),
        ],
        prs,
        refs={871: "merged"},
        pr_numbers=[871],
    )


def _lane_1208(facts: Any) -> list[tuple[str, str, str]]:
    rows = lane.lane_status(S1_1207, "S1", facts, POINT_1207)
    return [
        (f"{step.id}/{seg.kind}", state, detail) for step, seg, state, detail in rows
    ]


def test_a_review_and_a_merge_of_an_open_pr_are_not_done_because_a_later_segment_is() -> (
    None
):
    # The later segment is done for a right reason: #838's develop PR (#874) is merged, #870
    # (S1.2's) is not. The propagation of "a later segment is done" marked #870's review and merge
    # done and the lane ended with #870 open and unreviewed (the note of S1 of 2026-12-08, 08:05).
    facts = _facts_1208([_pr_870(), _pr_874(state="MERGED")])
    assert _lane_1208(facts) == [
        ("S1.2/plan", "done", "plan of #846 posted since the point"),
        ("S1.2/design-merge", "done", "design PR merged"),
        ("S1.2/develop", "done", "PR #870"),
        ("S1.2/review", "session", "review 870"),
        ("S1.2/merge", "wait", "merge #870"),
        ("S1.3/develop", "done", "PR #874"),
        ("S1.3/review", "done", "PR #874 merged"),
        ("S1.3/merge", "done", "PR #874 merged"),
    ]
    rows = lane.lane_status(S1_1207, "S1", facts, POINT_1207)
    view = lane.render("S1", rows, facts, {"createdAt": POINT_1207, "id": "IC_1"}, 51)
    assert view.next_kind == "session"
    assert view.lines[-2] == "NEXT: session review 870 opus"
    assert view.lines[-1].startswith("BRIEF: ")


def test_an_open_pr_keeps_its_review_and_its_merge_whatever_state_the_pr_is_in() -> (
    None
):
    # Each state of the open PR is the segment's own answer, as when nothing later is done:
    # the review is reviewed, running, red, or has no checks; the merge waits for the owner.
    later = _pr_874(state="MERGED")
    reviewed = _pr_870(texts=(_review("ready to merge", "2026-12-08T08:30:00Z"),))
    for pr_870, review in (
        (reviewed, ("done", "ready to merge")),
        (_pr_870(checks="running"), ("wait", "CI of #870")),
        (_pr_870(checks="red"), ("owner", "#870 is red: tests")),
        (
            _pr_870(checks="none"),
            ("owner", "#870 has no checks: it may conflict with main"),
        ),
    ):
        got = _lane_1208(_facts_1208([pr_870, later]))
        assert got[3][1:] == review, review
        assert got[4][1:] == ("wait", "merge #870"), review
        assert [state for _, state, _ in got[5:]] == ["done", "done", "done"], review
    # a draft PR (a review sent it back) is open too
    draft = {**_pr_870(), "isDraft": True}
    assert _lane_1208(_facts_1208([draft, later]))[4][1:] == ("wait", "merge #870")
    # merged, both are done by their own state, and the lane has nothing left
    both = _facts_1208([_pr_870(state="MERGED"), later])
    got = _lane_1208(both)
    assert got[3][1:] == ("done", "PR #870 merged")
    assert got[4][1:] == ("done", "PR #870 merged")


def test_a_segment_with_no_open_pr_is_still_done_by_a_later_one() -> None:
    # The owner did it by hand, or its PR was closed: no open PR holds the segment back, so the
    # rule "a later segment is done marks the earlier ones done" still reads it as done.
    lanes = lane.parse_point(
        "**S1 — x**\n"
        "S1.1 `/plan 5` → merge its design PR → `/develop 5` → `/review <pr>` → merge\n"
        "S1.2 `/develop 6`\n"
    )
    closed = _pr(12, (5,), state="CLOSED", branch="feat/5-x", at=AFTER)
    later = _pr(13, (6,), state="MERGED", branch="fix/6-y", at=AFTER)
    for prs in ([later], [closed, later]):
        facts = _facts([_issue(5), _issue(6)], prs)
        rows = lane.lane_status(lanes, "S1", facts, T0)
        assert [state for _, _, state, _ in rows] == ["done"] * 6
        assert rows[3][3] == "done: a later segment is done"


def test_two_open_prs_of_two_issues_are_both_held_by_a_later_done_step() -> None:
    # Each issue has its own open PR: the rule "a later step waits for the same PR" must not
    # let one open PR's segment stand for another's (the review of #12 and of #13 are two).
    lanes = lane.parse_point(
        "**S1 — x**\n"
        "S1.1 `/develop 5` → `/review <pr>` → merge\n"
        "S1.2 `/develop 6` → `/review <pr>` → merge\n"
        "S1.3 `/develop 7`\n"
    )
    prs = [
        _pr(12, (), branch="feat/5-a", at=AFTER),
        _pr(13, (), branch="feat/6-b", at=AFTER),
        _pr(14, (), state="MERGED", branch="fix/7-c", at=AFTER),
    ]
    facts = _facts([_issue(5), _issue(6), _issue(7)], prs)
    rows = lane.lane_status(lanes, "S1", facts, T0)
    assert [(s.id, seg.kind, state, detail) for s, seg, state, detail in rows] == [
        ("S1.1", "develop", "done", "PR #12"),
        ("S1.1", "review", "session", "review 12"),
        ("S1.1", "merge", "wait", "merge #12"),
        ("S1.2", "develop", "done", "PR #13"),
        ("S1.2", "review", "session", "review 13"),
        ("S1.2", "merge", "wait", "merge #13"),
        ("S1.3", "develop", "done", "PR #14"),
    ]


def test_an_open_design_pr_does_not_hold_its_merge_when_a_later_segment_is_done() -> (
    None
):
    # Only a `review` and a `merge` are held: `/develop` refuses to start before the design PR
    # is merged, so a develop PR that exists means the owner did it by hand, and the merge of
    # the design PR (#12, open on the Ready line) is read as done by the later segment.
    body = "**Depends on**: none\n\n**Ready for /develop**: blocked by #12"
    facts = _facts(
        [_issue(5, (_plan(AFTER, body),))],
        [_pr(13, (), branch="feat/5-x", at=AFTER)],
        refs={12: "open"},
        pr_numbers=[12],
    )
    lanes = lane.parse_point(
        "**S1 — x**\nS1.1 `/plan 5` → merge its design PR → `/develop 5`\n"
    )
    rows = lane.lane_status(lanes, "S1", facts, T0)
    assert [(seg.kind, state, detail) for _, seg, state, detail in rows] == [
        ("plan", "done", "plan of #5 posted since the point"),
        ("design-merge", "done", "done: a later segment is done"),
        ("develop", "done", "PR #13"),
    ]
    # the design merge on its own still waits for the PR it names
    assert _state(_seg("design-merge"), facts) == ("wait", "merge #12")


def test_a_review_that_names_its_pr_is_held_by_that_pr_alone() -> None:
    # `/review 12` reads PR #12, not the issue's newest PR: what holds the segment is the PR the
    # segment reads. #12 is open and unreviewed, #13 (the issue's newest) is merged, S1.2 is done.
    lanes = lane.parse_point(
        "**S1 — x**\nS1.1 `/develop 5` → `/review 12` → merge\nS1.2 `/develop 6`\n"
    )
    open_12 = _pr(12, (5,), branch="feat/5-x", at=AFTER)
    merged_13 = _pr(
        13, (5,), state="MERGED", branch="fix/5-y", at="2026-11-11T16:30:00Z"
    )
    later = _pr(14, (6,), state="MERGED", branch="fix/6-y", at=AFTER)
    facts = _facts([_issue(5), _issue(6)], [open_12, merged_13, later])
    rows = lane.lane_status(lanes, "S1", facts, T0)
    assert [(seg.kind, state, detail) for _, seg, state, detail in rows] == [
        ("develop", "done", "PR #13"),
        ("review", "session", "review 12"),
        ("merge", "done", "PR #13 merged"),
        ("develop", "done", "PR #14"),
    ]
    # a PR closed without a merge holds nothing: its review is the owner's and is done by a
    # later segment, as a review with no PR at all
    closed_12 = _pr(12, (5,), state="CLOSED", branch="feat/5-x", at=AFTER)
    rows = lane.lane_status(
        lanes, "S1", _facts([_issue(5), _issue(6)], [closed_12, later]), T0
    )
    assert [state for _, _, state, _ in rows] == ["done"] * 4
    assert rows[1][3] == "done: a later segment is done"


def test_an_issue_listed_in_two_steps_runs_the_later_steps_review_as_it_always_did() -> (
    None
):
    # `issue_pr` reads the issue's newest PR (#13, open) for both steps, so both reviews and both
    # merges read it. Holding the earlier step's review too would run it on Sonnet, the earlier
    # step's model: the later step's segment is the one waited for, the earlier one is done by it.
    lanes = lane.parse_point(
        "**S1 — x**\n"
        "S1.1 `/develop 5` → `/review <pr>` (Sonnet) → merge\n"
        "S1.2 `/develop 5` → `/review <pr>` (Opus) → merge\n"
    )
    first = _pr(12, (), state="MERGED", branch="feat/5-a", at=AFTER)
    second = _pr(13, (), branch="feat/5-b", at="2026-11-11T16:30:00Z")
    facts = _facts([_issue(5, (_plan(AFTER),))], [first, second])
    rows = lane.lane_status(lanes, "S1", facts, T0)
    assert [(s.id, seg.kind, state) for s, seg, state, _ in rows] == [
        ("S1.1", "develop", "done"),
        ("S1.1", "review", "done"),
        ("S1.1", "merge", "done"),
        ("S1.2", "develop", "done"),
        ("S1.2", "review", "session"),
        ("S1.2", "merge", "wait"),
    ]
    view = lane.render("S1", rows, facts, {"createdAt": T0, "id": "IC_1"}, 51)
    assert "NEXT: session review 13 opus" in view.lines


def test_a_merged_design_pr_on_a_docs_branch_is_not_the_develop_pr_of_a_code_issue() -> (
    None
):
    # #871 (`docs/838-z-end-read`, merged, closes nothing) read as #838's develop PR when the
    # plan's Ready line said `yes` and named no design PR: S1.3 ended before its develop ran.
    design = _pr_871()
    for ready in ("yes", "blocked by #871"):
        facts = _facts_1208([design], ready)
        assert _state(_seg("develop", 838), facts) == ("session", "develop 838"), ready
        assert _state(_seg("feature", 838), facts) == ("session", "feature 838"), ready
        assert _state(_seg("review", 838), facts) == ("owner", "no PR for #838"), ready
        assert _state(_seg("merge", 838), facts) == ("owner", "no PR for #838"), ready
    # the same PR on a docs issue (`type: docs` or `area: docs`, #718's case): the build's PR
    # when the plan does not name it, the design PR when it does
    for labels in (("type: docs",), ("area: docs",), DOCS_LABELS):
        plan_yes = _plan("2026-12-08T07:36:37Z")
        facts = _facts([_issue(838, (plan_yes,), labels=labels)], [design])
        assert _state(_seg("develop", 838), facts) == ("done", "PR #871"), labels
        assert _state(_seg("merge", 838), facts) == ("done", "PR #871 merged"), labels
        body = "**Depends on**: none\n\n**Ready for /develop**: blocked by #871"
        plan_named = _plan("2026-12-08T07:36:37Z", body)
        named = _facts(
            [_issue(838, (plan_named,), labels=labels)],
            [design],
            refs={871: "merged"},
            pr_numbers=[871],
        )
        assert _state(_seg("develop", 838), named) == ("session", "develop 838"), labels
    # a decision branch is nobody's develop PR, whatever the labels
    decision = _pr(
        872, (), state="MERGED", at="2026-12-08T07:34:47Z", branch="adr/838-x"
    )
    for labels in ((), DOCS_LABELS, CODE_LABELS):
        plan = _plan("2026-12-08T07:36:37Z")
        facts = _facts([_issue(838, (plan,), labels=labels)], [decision])
        assert _state(_seg("develop", 838), facts) == ("session", "develop 838"), labels


def test_the_lane_of_2026_12_08_stops_at_the_open_review_and_then_runs_the_develop() -> (
    None
):
    # What `lane.py S1` printed at 08:05 and 10:20 UTC on 2026-12-08 was `NEXT: done`, twice.
    comment = {"createdAt": POINT_1207, "id": "IC_1"}

    def next_lines(prs: list) -> list[str]:
        facts = _facts_1208(prs)
        rows = lane.lane_status(S1_1207, "S1", facts, POINT_1207)
        lines = lane.render("S1", rows, facts, comment, 51).lines
        return [ln for ln in lines if ln.startswith(("NEXT:", "BRIEF:"))]

    # #870 open, #871 merged: the review of #870 comes first
    first = next_lines([_pr_870(), _pr_871()])
    assert first[0] == "NEXT: session review 870 opus"
    # #870 reviewed: the merge is the owner's, the lane waits for it
    reviewed = _pr_870(texts=(_review("ready to merge", "2026-12-08T08:30:00Z"),))
    assert next_lines([reviewed, _pr_871()]) == ["NEXT: wait merge #870"]
    # #870 merged: S1.3's develop has not run, whatever #871 says
    second = next_lines([_pr_870(state="MERGED"), _pr_871()])
    assert second[0] == "NEXT: session develop 838 sonnet"
    assert second[1].startswith("BRIEF: You are a fresh session that `/lane S1`")
    assert "skill `develop` and args `838`" in second[1]
    # #874 open: the review of #874
    third = next_lines([_pr_870(state="MERGED"), _pr_871(), _pr_874()])
    assert third[0] == "NEXT: session review 874 opus"
    # all merged: nothing is left
    done = next_lines([_pr_870(state="MERGED"), _pr_871(), _pr_874(state="MERGED")])
    assert done == ["NEXT: done"]


def test_from_takes_the_steps_before_it_as_done() -> None:
    two = lane.parse_point(
        "**S1 — two**\nS1.1 `/plan 5` (Opus), **with you**: a walk\n"
        "S1.2 `/develop 5` → `/review` (Sonnet)\n"
    )
    facts = _facts([_issue(5, (_plan(AFTER),))])
    assert _rows(facts, lanes=two) == [
        ("owner", "owner"),
        ("develop", "session"),
        # no PR yet: the review is not a session to start, and the lane stops here
        # only after the develop has run
        ("review", "owner"),
    ]
    rows = lane.lane_status(two, "S1", facts, T0, "S1.2")
    assert rows[0][2:] == ("done", "before --from")
    assert [r[2] for r in rows][1:] == ["session", "owner"]
    with pytest.raises(ValueError, match=r"S1\.9"):
        lane.lane_status(two, "S1", facts, T0, "S1.9")


def test_a_step_waits_for_the_steps_it_follows_in_other_lanes() -> None:
    lanes = lane.parse_point(
        "**S1 — first**\nS1.1 `/feature 5` (Sonnet) → `/review` (Sonnet) → merge\n"
        "**S2 — second**\nS2.1 after S1.1: `/feature 6` (Sonnet)\n"
        "S2.2 after S2.1 and S1.1: `/feature 7`\n"
    )
    pending = _facts([_issue(5), _issue(6), _issue(7)], [_pr(12, (5,))])
    rows = lane.lane_status(lanes, "S2", pending, T0)
    assert rows[0][2:] == ("wait", "after S1.1")
    done = _facts([_issue(5)], [_pr(12, (5,), state="MERGED")])
    rows = lane.lane_status(lanes, "S2", done, T0)
    assert [r[2] for r in rows] == ["session", "wait"]
    assert rows[1][3] == "after S2.1"
    # a step that names no step is the owner's, not an endless wait
    lonely = lane.parse_point("**S1 — x**\nS1.1 after S9.9: `/feature 5`\n")
    assert lane.lane_status(lonely, "S1", _facts([_issue(5)]), T0)[0][2] == "owner"


def test_two_lanes_that_follow_each_other_are_the_owners_not_an_endless_wait() -> None:
    cyclic = lane.parse_point(
        "**S1 — x**\nS1.1 after S2.1: `/feature 5`\n"
        "**S2 — y**\nS2.1 after S1.1: `/feature 6`\n"
    )
    facts = _facts([_issue(5), _issue(6)])
    for lane_id in ("S1", "S2"):
        rows = lane.lane_status(cyclic, lane_id, facts, T0)
        assert rows[0][2] == "owner"
        assert "leads back to" in rows[0][3]
        view = lane.render(lane_id, rows, facts, {"createdAt": T0, "id": "IC_1"}, 51)
        assert view.next_kind == "owner"
    # a step that follows a later step of its own lane is the owner's too
    later = lane.parse_point(
        "**S1 — x**\nS1.1 after S1.2: `/feature 5`\nS1.2 `/feature 6`\n"
    )
    rows = lane.lane_status(later, "S1", _facts([_issue(5), _issue(6)]), T0)
    assert rows[0][2:] == ("owner", "after S1.2 is not an earlier step of S1")


def test_check_flags_an_after_cycle_and_an_after_on_a_later_step() -> None:
    draft = (
        "**S1 — x**\nS1.1 after S2.1: `/feature 1`\n"
        "**S2 — y**\nS2.1 after S1.1: `/feature 2`\n"
    )
    problems = lane.check_point(draft)
    assert [p.split(":")[0] for p in problems] == ["S1.1", "S2.1"]
    assert all("a lane that waits forever" in p for p in problems)
    assert "S1.1 -> S2.1 -> S1.1" in problems[0]
    later = "**S1 — x**\nS1.1 after S1.2: `/feature 1`\nS1.2 `/feature 2`\n"
    (problem,) = lane.check_point(later)
    assert "after S1.2 is not an earlier step of S1" in problem
    assert (
        lane.check_point(
            "**S1 — x**\nS1.1 `/feature 1`\nS1.2 after S1.1: `/feature 2`\n"
        )
        == []
    )


def test_after_holds_back_only_the_first_segment_of_a_step() -> None:
    lanes = lane.parse_point(
        "**S1 — a**\nS1.1 `/feature 5` (Sonnet) → `/review` (Sonnet) → merge\n"
        "**S2 — b**\nS2.1 after S1.1: `/feature 6` (Sonnet) → `/review` (Sonnet)\n"
    )
    # #6 already has its PR (done by hand): only the first segment of S2.1 would wait
    facts = _facts([_issue(5), _issue(6)], [_pr(12, (5,)), _pr(13, (6,))])
    rows = lane.lane_status(lanes, "S2", facts, T0)
    assert [r[2] for r in rows] == ["done", "session"]
    assert rows[1][3] == "review 13"


def test_a_step_follows_every_segment_of_a_step_of_its_own_lane() -> None:
    lanes = lane.parse_point(
        "**S1 — a**\nS1.1 `/feature 5` (Sonnet) → `/review` (Sonnet)\n"
        "S1.2 after S1.1: `/feature 6`\n"
    )
    # the feature of S1.1 is done, its review is not: S1.2 still waits
    facts = _facts([_issue(5), _issue(6)], [_pr(12, (5,))])
    rows = lane.lane_status(lanes, "S1", facts, T0)
    assert [r[2] for r in rows] == ["done", "session", "wait"]
    assert rows[2][3] == "after S1.1"


def _model(seg, skill, facts) -> str:
    return lane.session_model(seg, skill, facts)


def test_the_model_falls_back_to_the_plans_then_sonnet_and_opus_for_a_moves_hardware_review() -> (
    None
):
    plan = _plan(AFTER, "**Risk**: moves-hardware\n**Suggested model**: Opus, only for")
    facts = _facts([_issue(5, (plan,)), _issue(6)])
    # the segment's own model first
    assert _model(_seg("develop", model="haiku"), "develop", facts) == "haiku"
    # else the plan's first word, else Sonnet
    assert _model(_seg("develop"), "develop", facts) == "opus"
    assert _model(_seg("develop", 6), "develop", facts) == "sonnet"
    assert _model(_seg("feature", 6), "feature", facts) == "sonnet"
    assert _model(_seg("plan"), "plan", facts) == "sonnet"
    odd = _plan(AFTER, "**Suggested model**: maybe\n")
    assert _model(_seg("develop"), "develop", _facts([_issue(5, (odd,))])) == "sonnet"
    # a review: Opus for moves-hardware, Sonnet otherwise, never the develop's model
    assert _model(_seg("review"), "review", facts) == "opus"
    assert _model(_seg("review", 6), "review", facts) == "sonnet"
    reads = _plan(AFTER, "**Risk**: reads-hardware\n**Suggested model**: opus\n")
    reads_facts = _facts([_issue(5, (reads,))])
    assert _model(_seg("review"), "review", reads_facts) == "sonnet"
    assert _model(_seg("review", model="haiku"), "review", facts) == "haiku"
    # a fix round is a develop session started from a review segment: the review's
    # own model is not the develop's
    fix = _seg("review", model="haiku")
    assert _model(fix, "develop", facts) == "opus"


# --- the brief, the output ------------------------------------------------------------

REVIEW_BRIEF = (
    "You are a fresh session that `/lane S1` runs for one step. Invoke the Skill tool"
    " with skill `review` and args `445`, and follow it as a top-level session would,"
    " with its section *In a lane*: you run as a subagent in your own worktree"
    " (`isolation: worktree`); EnterWorktree and ExitWorktree are refused there; you"
    " cannot ask the owner anything, so where the skill would ask, stop and say what"
    " you need. End with at most five lines: the URL of what you posted (comment or"
    " PR), the verdict or state, and anything that stops the lane."
)


def test_the_brief_is_built_from_the_skill_and_its_argument_only() -> None:
    # nothing but the skill, its argument, the lane and the fix round goes in
    names = list(inspect.signature(lane.brief).parameters)
    assert names == ["skill", "arg", "lane_id", "fix_round"]
    assert lane.brief("review", 445, "S1", False) == REVIEW_BRIEF
    fix = lane.brief("develop", 5, "S2", True)
    assert "skill `develop` and args `5`" in fix
    assert "this is the fix round" in fix
    assert "this is the fix round" not in lane.brief("develop", 5, "S2", False)
    for text in (REVIEW_BRIEF, fix):
        assert text.isascii()
        assert "In a lane" in text
        assert "  " not in text
        assert "\n" not in text
    # two different sets of facts give the same brief for the same review
    lanes = lane.parse_point("**S1 — r**\nS1.1 `/feature 5` → `/review 445` (Sonnet)\n")
    point_comment = {"createdAt": T0, "id": "IC_1"}
    briefs = []
    for texts in ((), (_review("ready to merge", BEFORE),)):
        pr = _pr(445, (5,), texts=texts[:0])
        facts = _facts([_issue(5)], [pr])
        rows = lane.lane_status(lanes, "S1", facts, T0)
        briefs.append(lane.render("S1", rows, facts, point_comment, 51).lines)
    noisy = _facts([_issue(5, (_plan(AFTER, "**Risk**: moves-hardware"),))], [pr])
    rows = lane.lane_status(lanes, "S1", noisy, T0)
    briefs.append(lane.render("S1", rows, noisy, point_comment, 51).lines)
    wanted = f"BRIEF: {REVIEW_BRIEF}"
    assert [next(x for x in b if x.startswith("BRIEF:")) for b in briefs] == [
        wanted
    ] * 3


def test_the_output_has_a_header_one_line_per_segment_and_one_next_line() -> None:
    lanes = lane.parse_point(
        "**S1 — r**\nS1.1 `/feature 5` (Sonnet) → `/review` (Sonnet) → merge\n"
    )
    point_comment = {"createdAt": T0, "id": "IC_kw"}
    facts = _facts([_issue(5)], [_pr(12, (5,))])
    rows = lane.lane_status(lanes, "S1", facts, T0)
    view = lane.render("S1", rows, facts, point_comment, 51)
    assert view.lines[0] == f"lane S1 | point {T0} (comment IC_kw) | tracking #51"
    assert view.lines[1] == "S1.1 [1] feature (sonnet)  done  PR #12"
    assert view.lines[2] == "S1.1 [2] review (sonnet)  session  review 12"
    assert view.lines[3] == "S1.1 [3] merge  wait  merge #12"
    assert view.lines[4] == "NEXT: session review 12 sonnet"
    assert view.lines[5].startswith("BRIEF: You are a fresh session")
    assert len(view.lines) == 6
    assert view.next_kind == "session"
    assert [x for x in view.lines if x.startswith("NEXT:")] == [view.lines[4]]


@pytest.mark.parametrize(
    ("prs", "want", "kind"),
    [
        ([_pr(12, (5,), checks="running")], "NEXT: wait CI of #12", "wait"),
        ([_pr(12, (5,), state="MERGED")], "NEXT: done", "done"),
        (
            [_pr(12, (5,), checks="red")],
            "NEXT: owner #12 is red: tests",
            "owner",
        ),
    ],
)
def test_the_next_line_is_a_wait_an_owner_step_or_done(prs, want, kind) -> None:
    lanes = lane.parse_point(
        "**S1 — r**\nS1.1 `/feature 5` → `/review` (Sonnet) → merge\n"
    )
    facts = _facts([_issue(5)], prs)
    rows = lane.lane_status(lanes, "S1", facts, T0)
    view = lane.render("S1", rows, facts, {"createdAt": T0, "id": "x"}, 51)
    assert [x for x in view.lines if x.startswith("NEXT:")] == [want]
    assert view.next_kind == kind


def test_an_owner_step_says_where_to_resume() -> None:
    lanes = lane.parse_point(POINT)
    facts = _facts([_issue(431)])
    point_comment = {"createdAt": T0, "id": "IC_1"}
    view = lane.render(
        "S1", lane.lane_status(lanes, "S1", facts, T0), facts, point_comment, 51
    )
    nxt = [x for x in view.lines if x.startswith("NEXT:")]
    assert len(nxt) == 1
    assert nxt[0].startswith("NEXT: owner `/plan 431` (Opus), **with you**")
    # the owner's walk is done by the owner: the lane resumes after it
    assert view.lines[-1] == "RESUME: /lane S1 from S1.2"
    # the Point has em dashes and arrows: the output is ASCII (#42)
    assert all(line.isascii() for line in view.lines)
    # a red PR is fixed by the owner and the same step runs again
    one = lane.parse_point("**S1 — r**\nS1.1 `/feature 5` → `/review` (Sonnet)\n")
    red = _facts([_issue(5)], [_pr(12, (5,), checks="red")])
    rows = lane.lane_status(one, "S1", red, T0)
    view = lane.render("S1", rows, red, point_comment, 51)
    assert view.lines[-1] == "RESUME: /lane S1 from S1.1"


def test_the_last_owner_step_has_no_step_to_resume_at() -> None:
    lanes = lane.parse_point("**S1 \N{EM DASH} o**\nS1.1 `/plan 5` with you: a walk\n")
    facts = _facts([_issue(5)])
    rows = lane.lane_status(lanes, "S1", facts, T0)
    view = lane.render("S1", rows, facts, {"createdAt": T0, "id": "IC_1"}, 51)
    assert view.lines[-1].startswith("NEXT: owner `/plan 5` with you")
    assert not any(line.startswith("RESUME:") for line in view.lines)


def test_the_fix_round_is_a_develop_session_on_the_develops_model_with_its_brief() -> (
    None
):
    lanes = lane.parse_point(
        "**S1 \N{EM DASH} r**\nS1.1 `/feature 5` (Sonnet) \N{RIGHTWARDS ARROW}"
        " `/review` (haiku) \N{RIGHTWARDS ARROW} merge\n"
    )
    plan = _plan(AFTER, "**Risk**: tooling\n**Suggested model**: opus\n")
    review = _review("changes requested", "2026-11-11T16:10:00Z")
    facts = _facts([_issue(5, (plan,))], [_pr(12, (5,), texts=(review,))])
    rows = lane.lane_status(lanes, "S1", facts, T0)
    view = lane.render("S1", rows, facts, {"createdAt": T0, "id": "IC_1"}, 51)
    # a develop session, on the plan's model: the haiku of the review segment is the
    # review's, and the brief says it is the fix round
    assert "NEXT: session develop 5 opus" in view.lines
    assert f"BRIEF: {lane.brief('develop', 5, 'S1', True)}" in view.lines
    assert "this is the fix round" in view.lines[-1]
    assert "S1.1 [2] review (haiku)  session  develop 5 fix-round" in view.lines


def test_the_output_of_a_run_is_ascii_whatever_the_point_says(tmp_path, capsys) -> None:
    text = (
        "**S1 \N{EM DASH} x**\nS1.1 `/plan 5` with you: a 40\N{MULTIPLICATION SIGN}"
        " scan\N{RIGHTWARDS ARROW}\N{GREEK SMALL LETTER MU}m\n"
    )
    lanes = lane.parse_point(text)
    facts = _facts([_issue(5)])
    rows = lane.lane_status(lanes, "S1", facts, T0)
    view = lane.render("S1", rows, facts, {"createdAt": T0, "id": "IC_1"}, 51)
    assert all(line.isascii() for line in view.lines)
    assert any("a 40x scan->?m" in line for line in view.lines)
    # and what --check prints: a problem line quotes the segment as written
    draft = tmp_path / "draft.md"
    draft.write_text(
        "**S1 \N{EM DASH} x**\nS1.1 merge the 40\N{MULTIPLICATION SIGN} thing\n",
        encoding="utf-8",
    )
    assert lane.main(["--check", str(draft)]) == 1
    out = capsys.readouterr().out
    assert out.isascii()
    assert "merge the 40x thing" in out


def test_ascii_only_transliterates_what_a_console_cannot_encode() -> None:
    text = "a \N{EM DASH} b \N{RIGHTWARDS ARROW} c 40\N{MULTIPLICATION SIGN} \N{GREEK SMALL LETTER MU}m"
    assert lane.ascii_only(text) == "a - b -> c 40x ?m"
    # one transliteration for the two scripts that print the Point's text
    assert lane.ascii_only is lane.point.ascii_only


def test_a_draft_saved_with_a_bom_or_in_utf16_is_read_or_named(
    tmp_path, capsys
) -> None:
    # Notepad and PowerShell 5.1 save a BOM, or UTF-16: a BOM must not hide the first
    # lane (the check would print "ok"), and UTF-16 must name the file (FM-80)
    text = "**S1 \N{EM DASH} x**\nS1.1 `/review` (Sonnet) \N{RIGHTWARDS ARROW} merge\n"
    bom = tmp_path / "bom.md"
    bom.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
    assert lane.main(["--check", str(bom)]) == 1
    assert "S1.1" in capsys.readouterr().out
    wide = tmp_path / "wide.md"
    wide.write_bytes(text.encode("utf-16"))
    assert lane.main(["--check", str(wide)]) == 4
    err = capsys.readouterr().err
    assert str(wide) in err
    assert "save it as UTF-8" in err


# --- the wait and the command line -----------------------------------------------------


def _view(kind: str, point_id: str = "IC_1") -> Any:
    return lane.View([f"NEXT: {kind} x"], kind, point_id)


def _clock(monkeypatch) -> list[float]:
    slept: list[float] = []
    now = [0.0]

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(lane.time, "sleep", sleep)
    monkeypatch.setattr(lane.time, "monotonic", lambda: now[0])
    return slept


def test_wait_returns_when_the_next_action_is_no_longer_a_wait(
    monkeypatch, capsys
) -> None:
    views = iter([_view("wait"), _view("wait"), _view("session")])
    monkeypatch.setattr(lane, "collect", lambda lane_id, start: next(views))
    slept = _clock(monkeypatch)
    assert lane.run_lane("S1", None, True, 120, 28800) == 0
    assert slept == [120, 120]
    assert capsys.readouterr().out == "NEXT: session x\n"


def test_without_wait_a_wait_is_printed_once(monkeypatch, capsys) -> None:
    monkeypatch.setattr(lane, "collect", lambda lane_id, start: _view("wait"))
    slept = _clock(monkeypatch)
    assert lane.run_lane("S1", None, False, 120, 28800) == 0
    assert slept == []
    assert capsys.readouterr().out == "NEXT: wait x\n"


def test_wait_gives_up_at_the_timeout_with_exit_3(monkeypatch, capsys) -> None:
    monkeypatch.setattr(lane, "collect", lambda lane_id, start: _view("wait"))
    slept = _clock(monkeypatch)
    assert lane.run_lane("S1", None, True, 100, 250) == 3
    assert slept == [100, 100, 100]
    assert capsys.readouterr().out == "NEXT: wait x\n"


def test_a_new_point_ends_the_wait(monkeypatch, capsys) -> None:
    views = iter([_view("wait", "IC_1"), _view("wait", "IC_2")])
    monkeypatch.setattr(lane, "collect", lambda lane_id, start: next(views))
    slept = _clock(monkeypatch)
    assert lane.run_lane("S1", None, True, 120, 28800) == 0
    assert slept == [120]
    assert capsys.readouterr().out == "NEXT: wait x\n"


def test_check_cli_exits_1_and_names_the_problem(tmp_path, capsys) -> None:
    draft = tmp_path / "draft.md"
    draft.write_text(
        "**S1 — x**\nS1.1 `/plan 5` (Sonnet) → merge its design PR\n", encoding="utf-8"
    )
    assert lane.main(["--check", str(draft)]) == 1
    out = capsys.readouterr().out
    assert "S1.1" in out
    assert "#5" in out
    draft.write_text(POINT, encoding="utf-8")
    assert lane.main(["--check", str(draft)]) == 0
    assert capsys.readouterr().out == "ok\n"
    # a file that cannot be read is a usage error, not the verdict "problems found"
    assert lane.main(["--check", str(tmp_path / "missing.md")]) == 4


# --- the length of a Point (#1235) ------------------------------------------------------


def _draft(tmp_path, *lines: str) -> str:
    path = tmp_path / "draft.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def test_a_point_longer_than_the_skill_allows_is_warned_about_and_still_ok(
    tmp_path, capsys
) -> None:
    lane_lines = ["**S1 — x**", "S1.1 `/feature 5` (Sonnet)"]
    facts = ["- a fact"] * (lane.POINT_MAX_LINES - len(lane_lines) + 1)
    assert lane.main(["--check", _draft(tmp_path, *lane_lines, *facts)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("ok\nwarning: ")
    assert f"{lane.POINT_MAX_LINES + 1} lines" in out
    assert str(lane.POINT_MAX_LINES) in out.split("more than the")[1]
    assert out.isascii()
    # one line less, and nothing is said: the limit is the last length that passes
    assert lane.main(["--check", _draft(tmp_path, *lane_lines, *facts[1:])]) == 0
    assert capsys.readouterr().out == "ok\n"


def test_a_long_line_counts_as_the_lines_it_takes_on_a_screen() -> None:
    # A paragraph of history is one line of the file and many of the screen: a count of
    # the file's lines alone would pass the Point the owner could not follow.
    width = lane.POINT_LINE_CHARS
    assert lane.screen_lines("x" * width) == 1
    assert lane.screen_lines("x" * (width + 1)) == 2
    assert lane.screen_lines("x" * (2 * width)) == 2
    assert lane.screen_lines("x" * (2 * width + 1)) == 3
    # a blank line is a line of the screen; the trailing ones of a file are not
    assert lane.screen_lines("a\n\nb\n\n\n") == 3
    # one long line past the limit warns, and the file's own count is said beside
    (warning,) = lane.length_warnings("x" * (width * lane.POINT_MAX_LINES + 1))
    assert f"{lane.POINT_MAX_LINES + 1} lines" in warning
    assert "(1 in the file)" in warning
    assert lane.length_warnings("x" * (width * lane.POINT_MAX_LINES)) == []


def test_a_long_point_with_a_broken_lane_says_both_and_exits_1(
    tmp_path, capsys
) -> None:
    # A warning must not hide a problem, nor a problem the warning.
    broken = ["**S1 — x**", "S1.1 `/plan 5` (Sonnet) → merge its design PR"]
    filler = ["- a fact"] * lane.POINT_MAX_LINES
    assert lane.main(["--check", _draft(tmp_path, *broken, *filler)]) == 1
    out = capsys.readouterr().out
    assert "no develop or feature" in out
    assert "\nwarning: " in out
    assert "ok" not in out.splitlines()


def test_the_point_skill_names_the_length_the_check_warns_at() -> None:
    skill = " ".join(
        (ROOT / ".claude" / "skills" / "point" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    assert f"At most {lane.POINT_MAX_LINES} lines" in skill
    assert f"longer than {lane.POINT_LINE_CHARS} characters" in skill


def test_the_exit_codes_tell_a_gh_failure_an_unknown_lane_and_a_crash_apart(
    monkeypatch, capsys
) -> None:
    def failing(lane_id, start):
        raise lane.GhError("gh pr list failed (1): nope")

    monkeypatch.setattr(lane, "collect", failing)
    assert lane.main(["S1"]) == 2
    assert "nope" in capsys.readouterr().err

    def unknown(lane_id, start):
        raise lane.NoLaneError("the point has no lane S9: S1, S2")

    monkeypatch.setattr(lane, "collect", unknown)
    assert lane.main(["S9"]) == 1
    assert "no lane S9" in capsys.readouterr().err

    def crash(lane_id, start):
        raise KeyError("boom")

    monkeypatch.setattr(lane, "collect", crash)
    monkeypatch.setattr(sys, "argv", ["lane.py", "S1"])
    assert lane._run() == 4
    assert "KeyError" in capsys.readouterr().err
    # usage errors are 4 as well: 2 means `gh` failed
    with pytest.raises(SystemExit) as caught:
        lane.main([])
    assert caught.value.code == 4
    with pytest.raises(SystemExit) as caught:
        lane.main(["S1", "--every", "0"])
    assert caught.value.code == 4


# --- one run, end to end on canned `gh` replies --------------------------------------------


def _canned_gh(monkeypatch) -> None:
    """A tracking issue behind a decoy, two Points and a lane note after the newer one."""
    old_point = (
        "## Point (design session, 2026-11-10)\n\n"
        "**S9 \N{EM DASH} yesterday**\nS9.1 `/feature 9` (Sonnet)\n"
    )
    point_text = (
        "## Point (design session, 2026-11-11)\n\n"
        "**S1 \N{EM DASH} today**\n"
        "S1.1 `/plan 5` (Sonnet) \N{RIGHTWARDS ARROW} `/develop 5`\n"
    )
    comments = [
        {"id": "IC_old", "createdAt": "2026-11-10T10:00:00Z", "body": old_point},
        {"id": "IC_new", "createdAt": T0, "body": point_text},
        {
            "id": "IC_lane",
            "createdAt": "2026-11-11T15:30:00Z",
            "body": "## Lane (S1, 2026-11-11)\n\n**Done**: x\n**Next**: y\n",
        },
    ]

    def fake(*args: str) -> Any:
        if args[:2] == ("repo", "view"):
            return {"nameWithOwner": "o/r"}
        if args[:2] == ("issue", "list"):
            if "--label" in args:
                return []  # nothing is being built
            # the decoy comes first: the tracking issue is found by its title
            return [
                {"number": 7, "title": "feat: something else"},
                {"number": 51, "title": "Point: next steps"},
            ]
        if args[:2] == ("issue", "view"):
            number = int(args[2])
            if number == 51:
                return {"number": 51, "comments": comments}
            if number == 5:
                # a plan posted before the Point: not this Point's plan
                return _issue(5, (_plan(BEFORE),))
            return {"number": number, "comments": []}
        if args[:2] == ("pr", "list"):
            return []
        raise AssertionError(args)

    monkeypatch.setattr(lane, "gh_json", fake)


def test_a_run_reads_the_newest_point_by_its_header_and_dates_the_plans_from_it(
    monkeypatch, capsys
) -> None:
    _canned_gh(monkeypatch)
    assert lane.main(["S1"]) == 0
    out = capsys.readouterr().out.splitlines()
    # the newest `## Point`, not the lane note posted after it, and the tracking issue
    assert out[0] == f"lane S1 | point {T0} (comment IC_new) | tracking #51"
    # the plan on #5 is older than that Point: it is not this Point's plan
    assert out[1] == "S1.1 [1] plan (sonnet)  session  plan 5"
    assert "NEXT: session plan 5 sonnet" in out
    assert out[-1].startswith("BRIEF: ")


def test_an_unknown_lane_or_step_ends_with_exit_1_and_names_what_exists(
    monkeypatch, capsys
) -> None:
    _canned_gh(monkeypatch)
    # S9 is in the older Point only
    assert lane.main(["S9"]) == 1
    err = capsys.readouterr().err
    assert "no lane S9" in err
    assert "S1" in err
    assert lane.main(["S1", "--from", "S9.9"]) == 1
    assert "S9.9" in capsys.readouterr().err
    assert lane.main(["S1", "--from", "S1.1"]) == 0


# --- GitHub ---------------------------------------------------------------------------------


def test_every_gh_child_has_no_console_a_timeout_and_utf8(monkeypatch) -> None:
    seen: dict[str, Any] = {}

    def fake_run(cmd, **kwargs):
        seen.update(kwargs, cmd=cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="[1]", stderr="")

    monkeypatch.setattr(lane.subprocess, "run", fake_run)
    assert lane.gh_json("issue", "list") == [1]
    assert seen["cmd"] == ["gh", "issue", "list"]
    assert seen["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert seen["encoding"] == "utf-8"
    assert seen["errors"] == "replace"
    assert seen["timeout"] == lane.GH_TIMEOUT_S
    assert seen["stdin"] == subprocess.DEVNULL


def test_a_gh_failure_carries_its_stderr(monkeypatch) -> None:
    _clock(monkeypatch)  # a 502 and a timeout are tried again: no real pause

    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="HTTP 502\n")

    monkeypatch.setattr(lane.subprocess, "run", fake_run)
    with pytest.raises(lane.GhError, match="HTTP 502"):
        lane.gh("pr", "list")

    def hang(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(lane.subprocess, "run", hang)
    with pytest.raises(lane.GhError, match="timed out"):
        lane.gh("pr", "list")

    def missing(cmd, **kwargs):
        raise FileNotFoundError("gh")

    monkeypatch.setattr(lane.subprocess, "run", missing)
    with pytest.raises(lane.GhError, match="not installed"):
        lane.gh("pr", "list")


# --- a short GitHub failure is tried again (#591) -------------------------------------------

# The three that stopped three lanes on 2026-11-18, as the notes on #51 quote them.
FAILURES_OF_2026_11_18 = [
    "HTTP 504: 504 Gateway Timeout (https://api.github.com/graphql)",
    "gh: Server Error (HTTP 502)",
    "unexpected end of JSON input",
]


class _Gh:
    """A stand-in for the `gh` child: answers in order, then repeats the last."""

    def __init__(self, *answers: tuple[int, str, str]) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, cmd, **kwargs):
        self.calls.append(tuple(cmd[1:]))
        code, out, err = (
            self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        )
        return subprocess.CompletedProcess(cmd, code, stdout=out, stderr=err)


@pytest.mark.parametrize("stderr", FAILURES_OF_2026_11_18)
def test_the_three_failures_of_2026_11_18_are_transient(stderr) -> None:
    assert lane.is_transient(stderr)


# One text per row of the classifier that no other row matches (a rule table held as data:
# break each row, FM-43): the three above each match several rows and hide a dropped one.
ONE_ROW_EACH = [
    "HTTP 503",
    "502 Bad Gateway",
    "Service Unavailable",
    "Gateway Time-out",  # mixed case, and a hyphen: neither is the row of `timeout`
    "gh: Server Error",
    "unexpected EOF",
    'Post "https://api.github.com/graphql": EOF',
    "request timed out",
    "net/http: TLS handshake timeout",
    "context deadline exceeded",
    "read tcp 10.0.0.2:5555: connection reset by peer",
    # Go's wording on Windows (documented, not measured there)
    "wsarecv: An existing connection was forcibly closed by the remote host.",
    "connectex: A connection attempt failed because the connected party did not respond",
    "wsasend: An established connection was aborted by the software in your host machine.",
]


@pytest.mark.parametrize("stderr", ONE_ROW_EACH)
def test_every_row_of_the_classifier_catches_its_own_text(stderr) -> None:
    assert lane.is_transient(stderr)


def test_every_row_of_the_classifier_has_a_text_that_only_it_catches() -> None:
    # the table is `_TRANSIENT`'s alternatives: each has its own text above, so that a
    # row dropped from the pattern loses one, and a text that two rows catch is a bug here
    rows = lane._TRANSIENT.pattern.split("|")
    owned = set()
    for text in [*ONE_ROW_EACH, FAILURES_OF_2026_11_18[2]]:
        hits = [r for r in rows if re.search(r, text, re.IGNORECASE)]
        assert len(hits) == 1, (text, hits)
        owned.add(hits[0])
    assert owned == set(rows)


@pytest.mark.parametrize(
    "stderr",
    [
        "HTTP 404: Not Found (https://api.github.com/repos/o/r/issues/5)",
        "HTTP 403: API rate limit exceeded",
        "HTTP 401: Bad credentials",
        "GraphQL: Could not resolve to an Issue with the number of 502.",
        "",
    ],
)
def test_a_4xx_is_not_a_hiccup(stderr) -> None:
    assert not lane.is_transient(stderr)


def test_a_gh_call_that_fails_twice_with_a_502_and_then_answers_does_not_end_the_run(
    monkeypatch, capsys
) -> None:
    real = lane.gh_json
    _canned_gh(monkeypatch)
    canned = lane.gh_json  # the answers of the canned run, behind the real function
    monkeypatch.setattr(lane, "gh_json", real)
    slept = _clock(monkeypatch)
    failing = 0

    def child(cmd, **kwargs):
        nonlocal failing
        args = tuple(cmd[1:])
        if args[:2] == ("pr", "list") and failing < 2:
            failing += 1
            return subprocess.CompletedProcess(
                cmd, 1, stdout="", stderr="gh: Server Error (HTTP 502)\n"
            )
        return subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps(canned(*args)), stderr=""
        )

    monkeypatch.setattr(lane.subprocess, "run", child)
    assert lane.main(["S1"]) == 0
    assert failing == 2
    assert slept == [5, 15]
    assert "NEXT: session plan 5 sonnet" in capsys.readouterr().out


def test_a_gh_call_that_keeps_failing_ends_the_run_with_exit_2_after_three_tries(
    monkeypatch, capsys
) -> None:
    slept = _clock(monkeypatch)
    child = _Gh(
        (1, "", "HTTP 504: 504 Gateway Timeout (https://api.github.com/graphql)")
    )
    monkeypatch.setattr(lane.subprocess, "run", child)
    assert lane.main(["S1"]) == 2
    err = capsys.readouterr().err
    assert "504 Gateway Timeout" in err
    assert "after 3 tries" in err
    assert len(child.calls) == 3  # not two, not four
    assert slept == [5, 15]  # a pause between two tries, none after the last


def test_a_body_that_is_not_json_is_tried_again(monkeypatch) -> None:
    slept = _clock(monkeypatch)
    child = _Gh((0, "", ""), (0, '{"number": 5, "comm', ""), (0, '{"number": 5}', ""))
    monkeypatch.setattr(lane.subprocess, "run", child)
    assert lane.gh_json("issue", "view", "5") == {"number": 5}
    assert len(child.calls) == 3
    assert slept == [5, 15]
    # and a body that stays broken ends with exit 2's error, not with the crash of exit 4
    child = _Gh((0, "<html>", ""))
    monkeypatch.setattr(lane.subprocess, "run", child)
    with pytest.raises(lane.GhError, match=r"not JSON.*after 3 tries"):
        lane.gh_json("issue", "view", "5")
    assert len(child.calls) == 3


def test_a_gh_call_that_returns_text_is_tried_again_too(monkeypatch) -> None:
    slept = _clock(monkeypatch)
    child = _Gh((1, "", "gh: Server Error (HTTP 502)"), (0, "plain text", ""))
    monkeypatch.setattr(lane.subprocess, "run", child)
    assert lane.gh("run", "view") == "plain text"
    assert len(child.calls) == 2
    assert slept == [5]


def test_a_gh_call_that_times_out_is_tried_again(monkeypatch) -> None:
    slept = _clock(monkeypatch)
    calls = 0

    def slow(cmd, **kwargs):
        nonlocal calls
        calls += 1
        if calls < 3:
            raise subprocess.TimeoutExpired(cmd, lane.GH_TIMEOUT_S)
        return subprocess.CompletedProcess(cmd, 0, stdout="[1]", stderr="")

    monkeypatch.setattr(lane.subprocess, "run", slow)
    assert lane.gh_json("pr", "list") == [1]
    assert calls == 3
    assert slept == [5, 15]


def test_a_4xx_or_a_missing_gh_is_not_tried_again(monkeypatch) -> None:
    slept = _clock(monkeypatch)
    child = _Gh((1, "", "HTTP 404: Not Found (https://api.github.com/repos/o/r)"))
    monkeypatch.setattr(lane.subprocess, "run", child)
    with pytest.raises(lane.GhError, match="HTTP 404") as caught:
        lane.gh_json("api", "repos/o/r")
    assert "tries" not in str(caught.value)
    assert len(child.calls) == 1

    def missing(cmd, **kwargs):
        child.calls.append(tuple(cmd))
        raise FileNotFoundError("gh")

    monkeypatch.setattr(lane.subprocess, "run", missing)
    with pytest.raises(lane.GhError, match="not installed"):
        lane.gh_json("api", "repos/o/r")
    assert len(child.calls) == 2  # one more, not three
    assert slept == []


def test_a_wait_poll_that_hits_a_502_goes_on(monkeypatch, capsys) -> None:
    slept = _clock(monkeypatch)
    child = _Gh((1, "", "gh: Server Error (HTTP 502)"), (0, "[]", ""))
    monkeypatch.setattr(lane.subprocess, "run", child)
    views = iter([_view("wait"), _view("session")])

    def collect(lane_id, start):
        lane.gh_json("pr", "list")  # the first poll's call meets the 502
        return next(views)

    monkeypatch.setattr(lane, "collect", collect)
    assert lane.run_lane("S1", None, True, 120, 28800) == 0
    assert slept == [5, 120]  # the retry's pause, then the poll's
    assert capsys.readouterr().out == "NEXT: session x\n"


def test_the_facts_read_a_prs_reviews_past_the_listing_cap(monkeypatch) -> None:
    ready = "## Review (design session, 2026-11-11)\n\n**Verdict: ready to merge**"
    listed = _pr(433, ())
    listed["reviews"] = [
        {"body": f"r{i}", "submittedAt": "2026-11-11T08:00:00Z"} for i in range(100)
    ]
    calls: list[tuple[str, ...]] = []

    def fake(*args: str) -> Any:
        calls.append(args)
        if args[:2] == ("pr", "list"):
            return [listed]
        if args[:2] == ("api", "--paginate"):
            assert args[2] == "repos/o/r/pulls/433/reviews?per_page=100"
            return [{"body": ready, "submitted_at": "2026-11-11T09:00:00Z"}]
        if args[:2] == ("issue", "list"):
            return []
        if args[:2] == ("issue", "view"):
            return _issue(int(args[2]), ())
        raise AssertionError(args)

    monkeypatch.setattr(lane, "gh_json", fake)
    lanes = lane.parse_point("**S1 \N{EM DASH} x**\nS1.1 `/feature 6`\n")
    facts = lane.fetch_facts("o/r", lanes)
    assert point_verdict(facts.prs[0]) == "ready to merge"
    assert sum(1 for c in calls if c[:2] == ("api", "--paginate")) == 1


def point_verdict(pr: dict[str, Any]) -> str:
    return str(lane.point.verdict(lane.point.review_texts(pr)))


def test_a_ref_is_open_closed_merged_or_closed_unmerged(monkeypatch) -> None:
    data = {
        1: {"state": "open"},
        2: {"state": "closed"},
        3: {"state": "open", "pull_request": {"merged_at": None}},
        4: {"state": "closed", "pull_request": {"merged_at": "2026-11-11T10:00:00Z"}},
        5: {"state": "closed", "pull_request": {"merged_at": None}},
    }
    monkeypatch.setattr(lane, "gh_json", lambda *a: data[int(a[1].rsplit("/", 1)[1])])
    got = {n: lane.ref_state("o/r", n) for n in data}
    assert got == {
        1: ("open", False),
        2: ("closed", False),
        3: ("open", True),
        4: ("merged", True),
        5: ("closed-unmerged", True),
    }


def test_the_facts_are_one_listing_of_prs_the_named_issues_and_the_plans_refs(
    monkeypatch,
) -> None:
    calls: list[tuple[str, ...]] = []
    body = "**Depends on**: #9\n\n**Ready for /develop**: blocked by PR #433"
    plan = _plan(AFTER, body)

    def fake(*args: str) -> Any:
        calls.append(args)
        if args[:2] == ("issue", "list"):
            return []
        if args[:2] == ("issue", "view"):
            return _issue(int(args[2]), (plan,))
        if args[:2] == ("pr", "list"):
            return [_pr(433, ())]
        if args[0] == "api":
            number = int(args[1].rsplit("/", 1)[1])
            if number == 433:
                return {"state": "open", "pull_request": {"merged_at": None}}
            return {"state": "closed"}
        raise AssertionError(args)

    monkeypatch.setattr(lane, "gh_json", fake)
    lanes = lane.parse_point(
        "**S1 — x**\nS1.1 `/plan 5` → `/develop 5`\n**S2 — y**\nS2.1 `/feature 6`\n"
    )
    facts = lane.fetch_facts("o/r", lanes)
    assert sorted(facts.issues) == [5, 6]
    assert facts.refs == {9: "closed", 433: "open"}
    assert 433 in facts.pr_numbers
    pr_calls = [c for c in calls if c[:2] == ("pr", "list")]
    assert len(pr_calls) == 1
    assert "--state" in pr_calls[0]
    assert pr_calls[0][pr_calls[0].index("--state") + 1] == "all"
    fields = pr_calls[0][pr_calls[0].index("--json") + 1].split(",")
    # `headRefName` is how a PR that says `Refs #N` is found (#658).
    assert {
        "closingIssuesReferences",
        "headRefName",
        "statusCheckRollup",
        "reviews",
    } <= set(fields)
    # each ref is asked once, though two plans name it
    assert sum(1 for c in calls if c[0] == "api") == 2


def test_the_facts_list_the_issues_being_built_and_read_their_plans(
    monkeypatch,
) -> None:
    calls: list[tuple[str, ...]] = []
    plans = {
        5: _plan(AFTER, _not_with("**Do not run at the same time**: #1144")),
        1144: _plan(BEFORE, "**Depends on**: #77\n\n**Ready for /develop**: yes"),
    }

    def fake(*args: str) -> Any:
        calls.append(args)
        if args[:2] == ("issue", "list"):
            return [{"number": 1144}, {"number": 5}]
        if args[:2] == ("issue", "view"):
            return _issue(int(args[2]), (plans[int(args[2])],))
        if args[:2] == ("pr", "list"):
            return []
        raise AssertionError(args)

    monkeypatch.setattr(lane, "gh_json", fake)
    lanes = lane.parse_point("**S1 \N{EM DASH} x**\nS1.1 `/develop 5`\n")
    facts = lane.fetch_facts("o/r", lanes)
    assert facts.building == {5, 1144}
    assert sorted(facts.issues) == [5, 1144]
    (listing,) = [c for c in calls if c[:2] == ("issue", "list")]
    assert listing[listing.index("--state") + 1] == "open"
    assert listing[listing.index("--label") + 1] == "status: in-progress"
    # an issue that is the lane's and being built is viewed once
    assert sum(1 for c in calls if c[:2] == ("issue", "view")) == 2
    # #77 is on the building issue's plan, not the lane's: it is not asked
    assert facts.refs == {}
    assert not [c for c in calls if c[0] == "api"]
    assert lane.concurrent_builds(5, facts) == [1144]


# --- the analysis track's lanes (ADR-0010, #653) ----------------------------------------

ANALYSIS_POINT = (
    "## Point (analysis, 2026-11-26)\n\n"
    "**A1 \N{EM DASH} the ten-to-forty plan (#636)** \N{EM DASH} the selection kit\n"
    "A1.1 `/plan 636` (Sonnet) \N{RIGHTWARDS ARROW} merge its design PR"
    " \N{RIGHTWARDS ARROW} `/develop 636` \N{RIGHTWARDS ARROW} `/review` (Sonnet)"
    " \N{RIGHTWARDS ARROW} merge\n"
    "A1.2 after A1.1: `/feature 700` (Sonnet) \N{RIGHTWARDS ARROW} `/review` (Sonnet)"
    " \N{RIGHTWARDS ARROW} merge\n\n"
    "**A2 \N{EM DASH} the models (#600)**\n"
    "A2.1 `/plan 600` (Sonnet) \N{RIGHTWARDS ARROW} `/develop 600`"
    " \N{RIGHTWARDS ARROW} `/review` (Sonnet) \N{RIGHTWARDS ARROW} merge\n\n"
    "**Asks to the other track** \N{EM DASH} #599 (awaited by #600)\n"
    "A2.2 `/feature 701` is a line of no lane: the Asks line ended A2\n"
)


def test_an_analysis_point_parses_into_its_a_lanes() -> None:
    lanes = lane.parse_point(ANALYSIS_POINT)
    assert list(lanes) == ["A1", "A2"]
    assert [s.id for s in lanes["A1"]] == ["A1.1", "A1.2"]
    assert lanes["A1"][1].after == ("A1.1",)
    # the Asks line ends A2: the step written under it belongs to no lane
    assert [s.id for s in lanes["A2"]] == ["A2.1"]
    assert lane.check_point(ANALYSIS_POINT) == []


def test_an_after_of_one_lane_can_name_a_step_of_another_of_the_same_point() -> None:
    body = (
        "**A1 \N{EM DASH} x**\nA1.1 `/feature 5`\n"
        "**A2 \N{EM DASH} y**\nA2.1 after A1.1: `/feature 6`\n"
    )
    assert lane.check_point(body) == []
    assert lane.parse_point(body)["A2"][0].after == ("A1.1",)
    # a step of the other track's Point is no step of this one
    several = (
        "**A1 \N{EM DASH} x**\nA1.1 `/feature 5`\nA1.2 `/feature 6`\n"
        "**A2 \N{EM DASH} y**\nA2.1 after A1.1, A1.2: `/feature 7`\n"
        "A2.2 after A1.1 and A2.1: `/feature 8`\n"
    )
    assert lane.check_point(several) == []
    steps = lane.parse_point(several)["A2"]
    assert [s.after for s in steps] == [("A1.1", "A1.2"), ("A1.1", "A2.1")]
    assert steps[0].segments[0].kind == "feature"
    other = "**A1 \N{EM DASH} x**\nA1.1 after S1.1: `/feature 5`\n"
    assert lane.check_point(other) == ["A1.1: after S1.1 names no step"]


def test_check_flags_a_point_that_mixes_the_lanes_of_two_tracks() -> None:
    body = (
        "**S1 \N{EM DASH} x**\nS1.1 `/feature 5`\n"
        "**A1 \N{EM DASH} y**\nA1.1 `/feature 6`\n"
    )
    (problem,) = lane.check_point(body)
    assert problem == "a Point holds the lanes of one track: S1, A1"
    assert lane.check_point("**S1 \N{EM DASH} x**\nS1.1 `/feature 5`\n") == []
    assert lane.check_point(POINT) == []


def _two_tracking_issues(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Two tracking issues behind a decoy, each with a Point of its own track."""
    stand = (
        "## Point (design session, 2026-11-26)\n\n"
        "**S1 \N{EM DASH} today**\nS1.1 `/feature 5` (Sonnet)\n"
    )
    analysis = (
        "## Point (design session, 2026-11-26)\n\n"
        "**A1 \N{EM DASH} today**\nA1.1 `/feature 6` (Sonnet)\n"
    )
    comments = {
        51: [{"id": "IC_stand", "createdAt": T0, "body": stand}],
        670: [{"id": "IC_analysis", "createdAt": T0, "body": analysis}],
    }
    calls: list[tuple[str, ...]] = []

    def fake(*args: str) -> Any:
        calls.append(args)
        if args[:2] == ("repo", "view"):
            return {"nameWithOwner": "o/r"}
        if args[:2] == ("issue", "list"):
            if "--label" in args:
                return []
            return [
                {"number": 7, "title": "feat: something else"},
                {"number": 670, "title": "Point (analysis): next steps"},
                {"number": 51, "title": "Point: next steps"},
            ]
        if args[:2] == ("issue", "view"):
            number = int(args[2])
            return {"number": number, "comments": comments.get(number, [])}
        if args[:2] == ("pr", "list"):
            return []
        raise AssertionError(args)

    monkeypatch.setattr(lane, "gh_json", fake)
    return calls


def test_lane_a1_reads_the_newest_point_of_the_analysis_tracking_issue(
    monkeypatch, capsys
) -> None:
    _two_tracking_issues(monkeypatch)
    assert lane.main(["A1"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"lane A1 | point {T0} (comment IC_analysis) | tracking #670"
    assert "NEXT: session feature 6 sonnet" in out
    assert lane.main(["S1"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"lane S1 | point {T0} (comment IC_stand) | tracking #51"
    assert "NEXT: session feature 5 sonnet" in out
    # each Point holds the lanes of its own track only
    assert lane.main(["A2"]) == 1
    assert "no lane A2: A1" in capsys.readouterr().err


def test_a_lane_whose_tracking_issue_is_missing_names_its_title(
    monkeypatch, capsys
) -> None:
    def fake(*args: str) -> Any:
        if args[:2] == ("repo", "view"):
            return {"nameWithOwner": "o/r"}
        if args[:2] == ("issue", "list"):
            return [{"number": 51, "title": "Point: next steps"}]
        raise AssertionError(args)

    monkeypatch.setattr(lane, "gh_json", fake)
    assert lane.main(["A1"]) == 1
    assert "Point (analysis): next steps" in capsys.readouterr().err


@pytest.mark.parametrize("lane_id", ["X1", "S", "s1", "A1.2", "1"])
def test_a_lane_of_an_unknown_track_ends_with_exit_1_before_any_gh_call(
    monkeypatch, capsys, lane_id
) -> None:
    def boom(*args: str) -> Any:
        raise AssertionError(f"gh was called: {args}")

    monkeypatch.setattr(lane, "gh_json", boom)
    assert lane.main([lane_id]) == 1
    err = capsys.readouterr().err
    assert "S<k>" in err
    assert "A<k>" in err
