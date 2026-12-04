---
name: plan
description: Design-session skill — turn an issue into an executable plan that a separate, clean /develop session can implement without further design decisions. Names the risk level, the failure modes the code must handle and the suggested model; writes the plan as an issue comment in the fixed hand-off format, links the design doc, sets dependencies and the "status: ready" label. Argument: the issue number.
---

# /plan <issue-number>

You are the **design session**. Your output is a plan good enough that
another session, starting from zero context and possibly on a cheaper model,
implements it correctly without asking a design question.

Run it in a **fresh session**, launched from the latest Point list (Opus for
risk `moves-hardware` or design-heavy work, Sonnet otherwise). Start from
`CLAUDE.md` and the issue or PR, not from a previous session's memory; post
the plan, do what it unlocks (labels, dependents), and end the session.

## Steps

1. Read the issue (`gh issue view N --comments`), `CLAUDE.md`, the ADRs it
   touches, and the design doc for its milestone (`docs/design/*.md`). If the
   interface the issue needs is not fixed in a design doc, fix it there first
   (a PR of its own): parallel executors depend on it. **The issue's track is
   its label** (ADR-0010): `track: analysis`, or the stand's with none. The
   plan is written for the lead of that track, who also reads the PR; the
   design documents and the ADRs stay the owner's whichever track asks.
2. **Think through the failure modes before writing the steps.** For code
   that reads or moves hardware, go through `docs/design/failure-modes.md`
   and name the entries this code must handle. A gap found later in review
   is a defect of the plan, not of the implementation.
3. Check dependencies: which issues must be merged first, which run in
   parallel and must not touch the same modules. Look at what is **in
   flight now**, not only at the backlog: `gh pr list` and the issues
   labelled `status: in-progress` or `status: ready`; name in **Do not run
   at the same time** every one that edits the files this plan edits (#264's
   plan missed #252's open PR on the same modules, and the branch conflicted).
   The in-flight PRs and issues are **both tracks'**: a PR of the other track
   can edit a file this plan edits (a shared file, `pyproject.toml`).
4. **Check the paths against the issue's track** (rule 2 of ADR-0010). Once
   *Files* is drafted, run `python scripts/dev/tracks.py <every path of
   Files>`; it prints the track of each path (`.github/CODEOWNERS` is the
   map). A path of the other track is one of two things:
   - a **crossing** of the two kinds that `/review` accepts: a small append to
     a shared file (`pyproject.toml`'s entry points,
     `docs/design/failure-modes.md`, `scripts/github/labels.json`), or an
     interface change on which both leads agree. Name it under *Risks*; for a
     stand path touched from an analysis issue, say it **needs the owner's
     approval** on GitHub before the lead merges;
   - **a need of the other track**: it becomes an issue for that track, labelled
     for it, named on **Depends on**, and never an edit of this plan. `docs/design/`
     and the ADRs stay the owner's.
5. Post the plan as a comment, exactly in this format:

   ```markdown
   ## Plan (design session, YYYY-MM-DD)

   **Design reference**: docs/design/<file>.md §N, §M
   **Depends on**: #a, #b — or "none"
   **Risk**: docs | pure | tooling | reads-hardware | moves-hardware
   **Failure modes to handle**: FM-xx, FM-yy — or "the defaults for this risk"
   **Suggested model**: sonnet — or opus, only for design-heavy or safety-critical work
   **In scope**: …  **Out of scope**: …

   ### Steps
   1. …  (ordered; each step small enough to be one commit)

   ### Files
   - `src/smc/…` (new|edit) — what it holds
   - `tests/…` (new) — what it proves

   ### Tests that prove it
   - `tests/unit/test_x.py::test_behaviour_or_failure_prevented`

   ### Definition of done
   - [ ] the issue's acceptance criteria, made concrete
   - [ ] `ruff check . && ruff format --check . && mypy && pytest` green; CI green
   - [ ] the PR carries the label ci: full   ← only when the failure class is platform-specific (see Rules)
   - [ ] adversarial review run for this risk level; confirmed findings fixed or deferred with a reason
   - [ ] what only the owner can run (`pytest -m hardware`, even with
         `--profile demo`, or anything at a stand) is listed under *Not
         verified*, never as a step: the develop harness denies it (#9)

   ### Decided here (do not re-decide)
   - defaults, names, edge-case behaviour the executor might otherwise guess

   ### Risks / watch for
   - …

   **Ready for /develop**: yes | blocked by #a
   ```

6. Labels: `status: ready` when unblocked (remove `status: blocked`),
   otherwise `status: blocked` and name the blocker. Set the milestone. Keep
   the issue's `track:` label (and give it to any issue the plan opens for the
   analysis track).

## Rules

- Plans name modules, classes, signatures and test names. "Implement the
  facade" is not a plan; "add `Microscope.require()` per design §7, test
  `test_require_missing_role_names_the_role`" is.
- **Risk** sets how hard the change is attacked before its PR and what may
  block its review: `docs` nothing; `pure` tests; `tooling` tests and
  Windows; `reads-hardware` failure modes, tests and Windows;
  `moves-hardware` all of that plus `/code-review` in the design review.
- **The label `ci: full`** (ADR-0009). A PR runs the light set (Linux py3.13
  and Windows py3.14) and the full matrix runs every night, so a failure that
  only another platform shows would be found the next morning, after the
  merge. A plan whose failure class is platform-specific (paths, encodings,
  subprocesses, file locking, a hardware bridge, the minimum Python) puts the
  line `- [ ] the PR carries the label ci: full` in its *Definition of done*;
  `/develop` then opens the PR with the label. There is no new field in the
  plan format: `point.py` and `/develop` read the format as it is.
- Do not write the implementation here. Keep the plan consistent with the
  design doc; if reality contradicts the doc, update the doc in a PR.
- **Measured beats assumed, in plans too.** A fact the plan states about
  the demo devices or a library (a pixel size, whether a device reports
  busy, what a call blocks on) is checked first with a one-off script on
  `open_core(None)`, and the plan says it was measured. #5's plan said the
  demo reports a pixel size of 0; it reports 1.0. The same holds for what
  the plan says about our own code (what a lock guards, what a flag
  means) and for every test mechanism it prescribes (a monkeypatch, a
  subclass, a fake): run it once in that script. #80's plan misread
  `_nested`; #77's plan prescribed setting an attribute that `CMMCorePlus`
  refuses, and missed that pymmcore-plus reverses the search-path order.
  Two checks on the tests a plan names: every test module's basename is
  unique under `tests/` (it has no packages, so pytest refuses a second
  `test_autofocus.py`), and every decided test value differs from the
  tolerance it is compared with (a 0.5 change against a 0.5 tolerance
  cannot fail). #13's plan met both. Run `ruff check` and `mypy` on the
  prototype too: #148's plan prescribed a `del` of a closure variable,
  which ruff rejects (F821).
  A library's behaviour holds for the version measured only: CI's
  py3.10 job resolves older releases than a 3.13 venv, so a plan that
  relies on one names the version and is checked on the oldest release
  the project allows, too (`tifffile`'s `TiffFileError` is not a
  `ValueError` in 2025.5.10, #23; `argparse` differed across 3.13 and
  3.14, #177). A formula the design fixes is copied from it, not re-typed
  (#21's grid size disagreed with §7.2).
- **A plan that adds a field to `ScanParams`** names
  `tests/unit/test_preset_from_document.py` in its *Files*: the full suite
  fails until a line for the field is added there (#731).
- **A walk with the cell model needs torch**, which the worktree's `.venv`
  lacks and `../nikon-control/.venv` has. Run the worktree's `.venv/bin/python`
  with that venv's `site-packages` **appended** to `sys.path` (`sys.path.append(
  "<nikon-control>/.venv/lib/python3.13/site-packages")` first in the script:
  smc's own dependencies win, and its entry points are there: measured,
  `torch 2.13.0` and the plugin `cells` found). Never that venv's python with
  `PYTHONPATH=src` for a probe that loads a plugin by name: smc is not
  installed in it, so no entry point exists and the run ends `no plugin named
  'cells'` (#741). A script that imports the modules directly, like
  `scripts/dev/cells_check.py`, needs no entry point and keeps its own recipe.
- **A new checklist entry is named by its text, never by a number.** The
  develop session takes the next free id when it writes the entry
  (`scripts/dev/next_fm_id.py`): #131's plan named FM-85, which #130 had
  taken by the time the code was written.
- **One plan per issue, always complete.** `/develop` and `point.py` read
  only the latest comment starting with `## Plan`, so a partial
  `## Plan amendment` hides the plan it amends. Correct a posted plan by
  editing its comment in place
  (`gh api -X PATCH repos/{owner}/{repo}/issues/comments/<id> -F body=@plan.md`),
  or post a complete revised `## Plan`.
- **A plan never edits `.claude/settings.json`.** The allow list and the
  denies are the owner's: the auto-mode classifier refuses an edit of the
  permission settings in a develop session (#432's PR could not add the two
  `lane.py` lines), so a step that needs it cannot be done. Name the lines to
  add in the plan, under *Not verified* or *Risks*, and say the owner adds
  them.
- **A design PR's body closes nothing, in any wording.** Before `gh pr
  create`, read the body for *close*, *fix* or *resolve* (any ending) within
  a few words of a `#N`: "the build closes #447" in #460's body closed #447
  at the merge, although the line began with `Refs`. Write "the build's PR
  ends #447's work" or name the issue without the verb. If `gh pr checks`
  shows *closing references* red, fix the body before you report.
- **A plan that opened a design PR names it on its Ready line**:
  `**Ready for /develop**: blocked by #<pr>`, until that PR is merged (a
  design PR is not a dependency of the issue, so **Depends on** may say
  `none`). `lane.py` and `/develop` read the line: the lane waits for the
  merge, and the develop does not start before it.

## In a lane

When `/lane` runs this skill (its brief says so), you are a **subagent** in
your own worktree (`isolation: "worktree"`), and you cannot ask the owner
anything: where this skill would ask (a design choice the issue leaves open),
stop and say what you need. A design PR is opened from that worktree: `git
branch -m docs/<N>-<slug>`, then `/develop`'s step 5 fetch and fast-forward
(`git fetch origin main`, `git merge --ff-only origin/main`; a worktree
session may refuse the `git -c url…insteadOf` form: write the https URL out),
because the worktree starts at the main checkout's local `HEAD`, which can lag
`origin/main`. A plan that needs a live walk with the owner is not a lane
step: `/point` writes it "with you".

## Before you end

A plan session that the owner opened (not a lane's subagent: the lane cleans
when it ends) finishes with `python scripts/dev/worktree.py clean` from the
main checkout, after the plan is posted. It removes the worktrees and
branches of merged pull requests; the worktree of the design PR this session
opened stays until that PR is merged.
