---
name: feature
description: Single-session shortcut that runs /plan then /develop on one issue when no separate execution session is available. Prefer the split (design session plans and reviews; a clean session develops) for anything non-trivial. Argument: the issue number.
---

# /feature <issue-number>

The project's normal loop is **/plan** (design session) → **/develop**
(clean execution session) → **/review** (design session) → the lead of the
track merges (ADR-0010).
Use this shortcut only for small, self-contained issues where a hand-off
costs more than it saves.

1. Run the steps of `/plan $ARGUMENTS`; post the plan comment.
2. Run the steps of `/develop $ARGUMENTS` in the same session — including
   the worktree isolation, the Report comment and the PR.
3. Tell the owner the PR is open and that it was planned and built in one
   session — so they review it more carefully than a split-session PR.

An `area: docs` issue is built on a `docs/<N>-<slug>` branch: the PR says `Refs
#N`, not `Closes`, and the Report says the lead closes the issue at the merge
(`/develop` step 13; `lane.py` sees that PR as this step's, #718). The plan of
step 1 says so first: its *Definition of done* carries the `Refs #N` line and no
line of it writes `Closes #N` (#742's plan, written in a `/feature` session,
did, and the *closing references* check failed on #811).

A test that failed on CI only is run where it failed before the PR is called done
(`repeat-test.yml`: the paragraph *A test that failed on CI only* of `/develop`
step 10, which your plan's *Definition of done* carries as `/plan` says).

You write the plan and you build it, so nobody reads the plan between the two.
Hold it to the rules of `/plan` that exist for that: a step two issues need has
one owner (never "whichever merges second"), a docs issue's closing, a dry
run's behaviour measured before a decision rests on it, and the stop and the
resume of a step that runs a scan named in *Tests that prove it*. A step that
the other issue's plan left to "whichever merges second" is yours to wire when
that issue is already merged.

## In a lane

In a lane: the *In a lane* sections of `/plan` and `/develop`.
