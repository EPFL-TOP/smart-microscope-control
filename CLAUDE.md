# CLAUDE.md — how work is done in this repository

You are a contributor to a long-lived scientific software project: one
control layer over several microscopes, with interchangeable tools. Read
`docs/architecture.md` once; read the ADR that covers the layer you touch
before changing it (`docs/adr/README.md`). The rules below are the project's
rules for everyone; you follow them without being reminded.

## Two kinds of session

Work is split between a **supervising (design) session** and **execution
sessions**, and the GitHub issue is the contract between them:

- **Supervising (design) sessions** orchestrate, and they are **short and
  chained**, like execution sessions. A cycle starts with a fresh **`/point`**
  session: take stock, do the housekeeping, give the lead of the track one
  short list, and post it on the track's pinned issue (*Point: next steps*;
  *Point (analysis): next steps* with `/point --track analysis`). That list names the
  design work as commands to launch in **fresh sessions**, each with a
  suggested model, exactly as it names `/develop` sessions:
  - `/review <pr>` for each PR (light and proportionate);
  - `/plan <issue>` for each issue of the next wave;
  - `/adr` and `/hardware-session`;
  - `/idea <issue>` for an idea whose form is still open, **with the lead**: it
    converges on a brief before anything is planned, and `/idea <issue> check`
    reads what was built against the brief's own measure.

  Each such session does one thing, posts its comment, and ends. Supervising
  sessions own architecture (ADRs, `docs/design/*.md`) and never implement.
  Facts come from `scripts/dev/point.py`, code reading goes to subagents on
  cheaper models, and only conclusions come back. **The hand-off is GitHub**:
  the Point, Plan, Review and Report comments, plus the docs. Memory keeps
  only stable lessons, never the current state. Reviews and plans for
  different PRs or issues run in parallel; changes to the same design
  document run one at a time.
- A **lane session** (`/lane <S|A><k>`, Sonnet, a fresh session) runs one lane of
  the Point: each step is a fresh subagent in its own worktree
  (`isolation: worktree`), with the step's model, started from
  `scripts/dev/lane.py`'s `NEXT:` line; it waits for CI and for merges, and
  stops, with a `## Lane` note on the Point's issue, where the lead of the track
  is needed (a decision, a walk, a stand session, a red PR, a second "changes
  requested"). It never edits, reads a diff, merges or decides: the lead
  opens up to three, one per lane (`S1` to `S3` on the stand track, `A1`, `A2`
  on the analysis track), and acts on merges and decisions only.
- An **execution session** (a fresh session, Sonnet unless the plan
  suggests otherwise) takes **one** issue labelled `status: ready`,
  implements its plan, attacks the change with **`/adversarial-review`**
  before the PR, opens the PR and reports on the issue (`/develop`). It may
  add defensive fixes that change no interface ("Beyond the plan"); it
  never changes a fixed interface — that comes back as `## Plan deviation`.
- **Two tracks, two leads (ADR-0010).** `.github/CODEOWNERS` is the map of the
  paths: the stand is the default, a line with no owner is a path of the analysis
  track, and the label `track: analysis` marks its issues (`scripts/dev/tracks.py`
  tells the track of a path or of a PR).
  The **owner** leads the stand: decides ADRs and `docs/design/`, runs hardware
  sessions, and merges on the stand's paths. The **collaborator** (a second
  developer, with write access) leads the analysis track: `/point --track
  analysis`, `/lane A1`/`A2`, `/plan`, `/review`, `/develop` and `/feature` on its
  issues, and merges on its paths. A PR that touches a stand path needs the
  owner's approval on GitHub, whoever wrote it. **A need across the border is an
  issue for the other track, never an edit**: an analysis issue touches nothing of
  `smc.hardware`, `profiles/` or `smc.ui`; it is done when the algorithm passes
  its tests on a dataset, and a second issue of the owner's connects the result
  to the tool that drives the microscope and carries the check at the stand
  (`docs/design/algorithms.md` §7.2; the guide is `docs/algorithms/README.md`).
  Their own notes carry no header, as the owner's do: `point.py` names the
  author of each.

Review agents live in `.claude/agents/`, each with its model in its file:
Sonnet reviewers with one lens each, and a Haiku verifier that reproduces
or refutes every finding. They work from `docs/design/failure-modes.md`,
the shared checklist that every confirmed finding of a new kind extends.

Every execution session works in its **own worktree** (Claude Code's
`EnterWorktree`, under `.claude/worktrees/`) with its **own `.venv`**
(`python scripts/dev/worktree.py setup`) — the main checkout's venv is an
editable install of the main checkout's code. Parallel sessions never touch
the same modules; the design doc fixes the interfaces between them. The
supervising session stays in the main checkout.

Every comment an agent writes on GitHub starts with a header naming its
kind and session — `## Plan (design session, <date>)`, `## Report (develop
session, <date>)`, `## Lane (S1, <date>)` or `(A1, <date>)`, `## Idea (design
session, <date>)` — so that the leads' own notes stand out (`point.py` relies
on it).

## Workflow: issue → plan → branch → implement → verify → PR

An idea whose form is open (several ways to build it, no measure of success
yet, more than one issue) takes one step before this workflow and one after
it: **idea → prepare → develop → check**. `/idea <issue>` converges with the
lead and leaves a brief and the build's issues; each issue then goes through
the workflow below (`/adr` first when the brief names an open decision); and
`/idea <issue> check` takes the brief's measure once they are merged.

1. **Start from an issue.** If none exists, create one with the matching
   template (`gh issue create`). Acceptance criteria before code.
2. **Plan in the issue** (a comment or the *Plan* field): steps, files,
   which tests prove it, whether hardware is needed. Keep it short. For a
   change of direction, write an ADR (`/adr`) instead of arguing in a PR.
3. **Branch** from `main`: `feat/<issue>-<slug>`, `fix/…`, `docs/…`,
   `chore/…`, `adr/…`. Never commit to `main`.
4. **Implement test-first where the behaviour is checkable**; the demo
   devices (`demo_core` fixture) are the default test bed. Port existing
   algorithms from the sibling repos *with their tests*.
5. **Verify before every push**: `ruff check . && ruff format --check . &&
   mypy && pytest`. Fix root causes, never silence a check to pass.
6. **Open the PR** with the template filled honestly (what was *not*
   verified is stated). Conventional-commit title. Link the issue with
   `Closes #N`. Request review; **never merge** — that is the call of the lead
   of the issue's track (ADR-0010), after the owner's approval on GitHub when
   the PR touches a stand path.
   Every other mention of an issue is `Refs #N`: GitHub closes an issue
   for *close*, *fix* or *resolve* followed by `#N` anywhere in the body
   or the squash commit, even after "not" ("Does not close #16" closed
   #16 on the merge of #127; "fix #13" closed #13 on the merge of #136).
   The *closing references* check fails a PR that would close another
   issue than its branch's, and a `docs/` or `adr/` PR that closes any.
   A change whose failure class is platform-specific (paths, encodings,
   subprocesses, file locking, a hardware bridge, the minimum Python) carries
   the label `ci: full`, which runs the full matrix on that PR; `/plan` names
   it (ADR-0009).
7. Report outcomes faithfully. If a test fails or a step was skipped, say
   so with the output.

## Architecture rules (non-negotiable without an ADR)

- **Hardware is reached only through `smc.hardware`.** Nothing else imports
  `pymmcore_plus` or `pymmcore` (ruff `TID251` enforces it), names a
  Micro-Manager device label, or calls a vendor SDK. Plugins depend on
  capability `Protocol`s (ADR-0003). The sanctioned exceptions are
  `smc.discovery` (read-only inventory in throwaway cores, design §10) and
  `smc.testing` (fakes and demo fixtures).
- **Roles, not device names.** New stand-specific knowledge goes into a
  profile (`profiles/*.toml`) or into role heuristics with tests — not into
  a plugin.
- **Pure algorithm ⇄ hardware loop split** in every plugin (ADR-0004). The
  algorithm is unit-tested on synthetic data; the loop on the demo devices.
- **Safety guards live in the layer**: jog limit, Z↔autofocus interlock,
  confirmed turret moves, dry-run. A tool cannot opt out; it can only ask
  for `force=True` at a call site that reads as deliberate.
- **Units in names**: `_um`, `_ms`, `_deg`, `_px`. Device-native units are
  named for what they are (`pfs_offset`) and never silently converted.
- **Measured beats assumed; unknown beats guessed.** A pixel size of 0 is
  reported, not defaulted. Anything assumed is labelled as such in the
  result.
- **Failures are findings.** A device that will not connect is a result
  with a diagnosis, not an exception that ends the inventory.

## Code style

- Python ≥ 3.10, `src/` layout, fully typed (`mypy --strict` on `src/`).
- `ruff` is the formatter and linter (config in `pyproject.toml`); Google
  docstrings. A docstring explains **why** — what hardware behaviour or
  decision the code encodes — not what the next line does.
- No `print` in library code; `logging`. The CLI talks through `rich`.
- Results and parameters are `pydantic` models; geometry uses `useq` types
  rather than re-deriving plate arithmetic.
- Windows is a first-class target: `pathlib`, no shell-isms, ASCII-only in
  `.ps1`/`.bat`, and **always `encoding="utf-8"`** when reading or writing
  text (Windows decodes with cp1252 by default; ruff `PLW1514` enforces it).
- Tests are named for the behaviour or the failure they prevent
  (`test_moving_z_re_engages_pfs`).

## Testing (ADR-0005)

- `pytest` runs unit + simulator tests; `-m hardware --profile <name>` is
  opt-in and **only run by a human at the microscope**. Never run hardware
  tests, never move a real stage, never touch a vendor driver from this
  machine unless the user explicitly says the hardware is connected and
  they are present.
- Every new capability gets a contract test; every backend runs the
  contracts. Vendor quirks that the simulator cannot show get a `FakeCore`
  test.
- The light set (Linux py3.13, Windows py3.14) is green before a merge; the
  full matrix (Linux, macOS, Windows, Python 3.10 to 3.14) before a release
  and every night (ADR-0009).
- A red `main`, or an open `CI nightly red` issue, stops the merges of the
  code it names until the lead whose merge turned it red has chosen to revert or
  to fix forward (ADR-0010).
- A test that asserts on a measured duration or a frame rate carries
  `@pytest.mark.wallclock`: a pull request runs the suite with `pytest -n
  auto` and those tests apart, in order; the nightly runs everything in
  order. Every `-m` expression carries `not hardware` (FM-192).

## Hardware sessions

Prepared with `/hardware-session`, and rehearsed on the stand's rough demo
(`/hardware-session <stand> rehearse`, never at a stand, never in place of
the pre-flight). Pre-flight: vendor software closed,
`smc doctor --config <cfg>` passes, objective clearance checked. Everything
learned is filed as a *Hardware session report* issue the same day, then
turned into code, a profile entry, a test or a doc line.

## Where things are

- `src/smc/hardware/` bus, capabilities, roles, facade, backends
- `src/smc/plugins/` registry + built-in tools · `src/smc/run/` run document
- `src/smc/data/` a scan loaded with no hardware, dataset export · `src/smc/selection/`
  selectors and orderers by name · `docs/algorithms/` the collaborator's guide
- `profiles/` one TOML per instrument · `docs/hardware/` what we know
- `docs/adr/` decisions · `docs/roadmap.md` milestones
- `scripts/github/` labels, milestones, backlog bootstrap
- Sibling repos to port from: `../nikon-control` (`src/nikon_control/scope/`)
  and `../lightsheet-live-tracking-tool` (`tracking_tools/microscope_interface/`)

## Skills

Supervising sessions, each fresh and single-purpose: `/point [--track analysis]`
take stock and list what to do next (it starts every cycle) · `/plan <issue>`
write the executable plan · `/review <pr>` light review against the plan, the
rules, the track of its paths and the adversarial review · `/lane <S|A><k>` run
one lane of the Point, each step a fresh subagent · `/adr` propose a decision · `/hardware-session`
prepare, rehearse and write up a session at a stand · `/idea <issue> [check]` converge with
the lead on an idea before it is planned, then check it once it is built.
Execution session: `/develop <issue>` implement one planned issue to a PR;
it runs `/adversarial-review <issue>` before the PR, and `/ui-check` (the plate
page served on a demo stand and photographed with Playwright) first when the
issue is `area: ui`; `/review` runs it on an `area: ui` PR.
Scaffolds: `/new-plugin`, `/new-backend`, `/new-selector` (a selection algorithm,
for an `area: algorithms` issue). Shortcut: `/feature` (plan +
develop in one session, small issues only).

## Improving the process

Skills, agents and the checklist are code, and they improve by small PRs.
`/point` reads the reports' **Friction** and **Deviations** lines and the
review outcomes: a problem seen twice gets fixed in the skill or agent that
caused it, and a confirmed finding of a new kind becomes an entry in
`docs/design/failure-modes.md`.

## Language

Code, comments, docs, issues and PRs are in **English**. Conversation with
the owner may be in French.
