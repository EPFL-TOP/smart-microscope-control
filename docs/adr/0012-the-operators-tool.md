# 0012 — The operator's tool: a simple page beside the bench

- **Status**: proposed
- **Date**: 2026-12-03
- **Issue**: #768
- **Amends**: [0006](0006-user-interface.md) (the shell is the whole
  interface; every plugin plugs into it)

## Context

- **The chain works.** Ti2-E session 7 (#737) and the demo of 2026-12-02 took
  a plate with cells from the stage to a position list loaded in
  NIS-Elements at the 40×: registration, scan, detection, route, export.
- **The set-up does not.** From the page's first drive to the list in NIS:
  **52 min**, of which acquisition and computation took about 4 (#733,
  from `run.json`'s stamps). The rest went to steps that failed and their
  fallbacks (the walls of C3, the 40× calibration on a field of 2 cells,
  `objective-offsets`) and to manual steps: centring wells by eye,
  capturing, focusing, turning the objective from a console line. The
  owner, at the stand: "far too long: the users are in a hurry to start
  their experiment, because the cells age fast". Plate 2, with the
  calibrations reused and the wells known, went from `plate-walls` to the
  turn to the 40× in 2 min.
- **What the stand's measurements do between sessions.** The 10× camera
  calibration moved by +0.13° and +0.11 % in pixel size in a week (0.45 µm
  at a 40× frame's edge). Between sessions 5 and 6 the camera was turned by
  0.9°, after work on the stand. A calibration is kept today only inside a
  run folder (`<run>/calibrations/position-<n>.json`) and is reused from a
  named run document (`from_run_doc`), with the date of its measurement
  kept through any chain of reuses (#735). The objective offsets are the
  only measurement kept per stand, in the profile. There is no store per
  stand and objective, and no age rule.
- **The owner's direction** (2026-12-02, on #733): consolidate the chain
  into **a simple tool**: the camera calibration, the plate, the wells, the
  scan, the detection and the NIS export, "hyper simple". The operator sees
  live the scan's frames in a large window, the stage's position in the
  well, the cells found, then the chosen route. Detection is asynchronous,
  served by imaging-server-kit on the stand's PC first, on the rack later
  (ADR-0011, #686). **The present page stays, as the bench** where the
  project tests live and keeps learning: fluorescence, time lapse,
  segmentation, live decisions, a DMD (#743).
- **What the page is.** `smc ui plate` serves one route (`/`) from one
  process. A process-wide controller (`smc.ui.controller.PlatePage`, about
  8 400 lines) holds the stand between Connect and Disconnect, runs one
  activity at a time, and owns Live, STOP, the run document and every
  plugin run; `plate_page.py` (about 6 100 lines) draws it. The page has
  five guided screens (Stand, Plate, Wells, Scan, Results; #431, m5 §17)
  and the expert view, which holds every plugin's form. A chain runner
  exists (`run_chain`); two chains are wired, the results' (*Run all that
  are left*: cells, density, route, report, nis-export) and *Measure the
  time*. No chain covers the stand, the plate and the scan.
- **The components exist.** `ImageView` (`smc/ui/image_view.py`) and
  `PlateMap` (`smc/ui/plate_map.py`) are Panel components that a second
  page or a notebook can embed (#631, #728). Live, Snap and smoothing are
  page code over the controller, not part of `ImageView`. Detection as the
  scan goes is `LiveCells` (`smc/plugins/cells/live.py`, #635, #716),
  fed by the scan's frames, never blocking it.
- **One process holds a stand.** The driver accepts one connection; there
  is no cross-process lock. A second `smc ui` on the same stand fails at
  Connect.
- **ADR-0006** chose one interface whose shell "is the whole UI; it does
  not grow new regions", into which every plugin plugs with the same form,
  Run, progress and result card. **ADR-0010** allows an alternative
  interface only through an ADR that amends 0006, and names "taking the
  session object out of `smc.ui.controller`" as a design issue of the
  stand track. The notebook of #632 (the analysis track's working surface)
  needs that object too.

## Decision

### Two pages: the tool and the bench

- **The tool** is the operator's page. It runs **one recipe**, from the
  plate on the stage to the position list in NIS-Elements, and nothing
  else. It shows no plugin form, no expert view, no checklist, no command
  line in the way. Its screens are the recipe's steps; what each shows is
  the plan's (#733), within this record.
- **The bench** is today's page, unchanged in what it does: the shell of
  ADR-0006, every plugin, the guided screens and the expert view. New work
  is tried there first.
- **Both are smc's interface** in the sense of ADR-0006: identical on every
  microscope (principle 1); the strip, what moves, the light, the autofocus
  and STOP on screen at all times (principle 4); every action a plugin run
  or a capability call that the CLI can do, through the layer's guards and
  `--dry-run` (principle 5). Principle 2 (radically simple) is the tool's
  bar; principle 3 (scales with plugins) is the bench's.

### One process, one stand session

- **`smc ui` serves both pages from one process**: the tool at `/`, the
  bench at `/bench`. The operator who opens the stand's address meets the
  tool; the bench is one link away on the same server.
- **The stand session comes out of the controller**: one object that holds
  the facade between Connect and Disconnect, runs one activity at a time,
  owns STOP, Live and its frames, the run document and the plugin runs and
  chains. The bench's controller and the tool are both built on it; neither
  page holds stand state of its own, only view state. The extraction
  changes no behaviour of the bench and is the first step of the build.
  It is also the object a notebook uses to drive a stand (#632, ADR-0010).
- **What one page does, the other sees**: one activity at a time across
  both pages; STOP on either stops it; a result of the recipe is a record
  of the run document that the bench shows, and the reverse.

### One fixed recipe

- **The recipe is the chain that session 7 proved**: the stand ready (its
  calibrations reused and checked), the plate (its type, the way it lies,
  its registration), the wells, the scan with the cells counted as it goes,
  the route, the export to NIS. Which plugins, objectives and parameters
  make each step is the plan's (#733); the order is fixed.
- **The recipe is data in a pure module**, tested without a browser and
  run end to end on the demo stand: its steps, the plugins of each, their
  defaults (from the profile's suggestions and the preset), and what is
  reused. Every step is a plugin run with its record and its command, as
  on the bench. A command for the whole recipe is not required: the plate
  on the stage and the focus by eye need the operator.
- **One recipe, not a recipe engine.** A second workflow (a time lapse, a
  fluorescence scan) enters the tool through its own decision, not through
  a file format of recipes.

### What is reused by default

- **A measurement of the stand is kept per stand**, on the stand's PC,
  outside any run folder and outside the repository: the camera
  calibration per objective, and the measurements the plan adds (the
  objective offsets stay in the profile). A reuse copies it into the run
  document with the **date of its measurement** (#735), so that a run
  folder stays complete on its own and the operator sees the true age.
- **A reuse is checked, not trusted.** Before the recipe uses a kept
  calibration, a short check on the plate tells whether it still holds;
  the check must catch a turn of the camera like that of sessions 5 to 6
  (0.9°), and must not need a dense field. A failed check asks for a new
  measurement and says why. What the check measures is the plan's.
- **A registration needs no centring.** The tool registers the plate from
  the holder's estimated centres with one focus, and refines it from
  images if the plan shows that is needed; the operator does not centre
  wells by eye. The plugin work this asks for is the stand track's, issue
  by issue.

### Failures say what to do next

- **A failure on the tool names one next action** in the operator's words:
  retry, use the kept value, choose another well, or open the bench at the
  step that failed. The tool never asks for a console. The bench is the
  fallback, and the run document carries the operator back to the tool
  where they left it.
- **Detection follows ADR-0011**: asynchronous during the scan; a model
  that does not answer marks frames as missed and never stops the scan.

### What enters the tool

- **Something enters the tool only after it worked at a stand on the
  bench**, by the owner's decision on an issue. The bench grows freely;
  the tool grows by decision. A change of the recipe is reviewed with the
  question "does this add a decision for the operator?", as ADR-0006
  asks "does this add a new kind of screen?" of the bench.

### The time budget

- **About 20 min from the plate on the stage to the list in NIS**, with
  the stand's calibrations kept (the aim of the demo procedure of
  2026-12-02). The tool's run document records the stamps that measure it,
  and each hardware session reports the time against the budget.

## Alternatives considered

- **Simplify the bench's guided screens further (#431) and keep one
  page.** No second route and no extraction. It was tried: the five guided
  screens exist and session 7 still took 52 min, because the failures and
  the manual steps were the cost, not the screens. And every addition to
  the bench (fluorescence, time lapse, a DMD) lands in the page the
  operator uses, so the operator's path grows with the bench.
- **The tool as a separate process (`smc tool`).** Clean isolation, but
  only one process can hold a stand: going to the bench in the middle of a
  plate would mean Disconnect, Connect and another run document, at the
  moment a failure needs the bench.
- **A marimo notebook in app view as the tool** (#632's prototype). Close
  to the owner's "simple" and quick to change; but it adds a framework and
  a kernel on the stand's PC, the components are Panel's, and the
  operator would work in an editor's surface. The notebook stays the
  analysis track's working surface (#632, position 1), over the same stand
  session when it drives a stand.
- **Another framework for the tool** (NiceGUI, a JavaScript front). Two
  frameworks for one stand; ADR-0006's revisit clause (a limit Panel
  cannot pass) has not been met.
- **A recipe engine** (recipes as files, several workflows, a step
  language). Only one workflow is known; an engine designed from one
  example would be designed wrong, and a file format would be a new
  surface to keep safe.
- **The tool without the session's extraction**, built over
  `PlatePage` as it is. Faster to start; but the tool would depend on an
  8 400-line controller that grows with the bench, and the notebook would
  still wait for the same extraction.

## Consequences

- **Easier**: the operator meets one page with one path and no console;
  the bench can grow without making that path longer; a failure on the
  tool has the bench beside it in the same process and the same run
  document; the notebook (#632) gets the stand session it needs.
- **Harder**: two pages to keep consistent on every microscope; the
  extraction of the stand session touches the largest module of
  `smc.ui` and must change nothing of the bench (the bench's tests and
  `/ui-check` are its proof); a kept measurement of the stand is state
  outside the run folder, which a failed check must be able to override.
- **What the plan of #733 designs**, each as an issue of the stand track:
  the stand session out of the controller; the store of the stand's
  measurements and the reuse's check; the registration with no centring
  (a plugin change, m3); the tool's page and its screens (the live frame
  large, the stage in the well, the cells, the route), read with #719;
  how the tool starts a new run folder for the next plate without
  restarting the server; `/ui-check` states for the tool; `docs/ui/`
  pages for the tool, and the service note's routes.
- **#431's guided screens stay on the bench.** Whether the bench keeps
  them once the tool is used at the stand is decided after the sessions
  that use it.
- **#632** is answered for the operator by this record; the notebook stays
  position 1 for the analysis track.
- `CLAUDE.md` (*Where things are*) and `docs/architecture.md` name the two
  pages and the stand session when the build lands.
- **Once accepted**, the status line of 0006 reads `accepted (amended in
  part by 0012)`.
