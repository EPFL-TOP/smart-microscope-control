# 0012 — The operator's tool: a simple page beside the bench

- **Status**: accepted
- **Date**: 2026-12-03
- **Issue**: #768
- **Amends**: [0006](0006-user-interface.md) (the shell is the whole
  interface; every plugin plugs into it; Panel for every view)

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
- **The owner's list** (2026-12-03, on this record's PR): the tool guides
  the user through steps done one after the other, that cannot be missed.
  It must fix the plate on the screen to the plate on the stage, simplify
  the camera calibration (a scan that looks for fields on which it
  works), register the plate without asking for wells (the plate lies
  close to the assumed one), lay out the fields simply with a ring that
  avoids the well's centre and its glued edge, detect while scanning,
  scan several wells at the 40× (and focus in each), show the scanned
  wells stitched with their cells (single, doublet, debris) and their
  density, choose the route by density and doublets (some experiments
  need doublets first), and merge wells into one NIS list. A calibration
  too old is redone by an expert. 20 min is right for a whole well, 15 is
  the aim, with few interventions.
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

- **The tool** is the operator's page. It runs **a recipe**, the first
  one from the plate on the stage to the position list in NIS-Elements,
  and nothing else. **Everything it shows is useful to the experiment in
  progress, at its current step**: no plugin form, no expert view, no
  checklist, no command line in the way, no control of a step not reached.
  Its screens are the recipe's steps; what each shows is the plan's
  (#733), within this record.
- **The bench** is today's page: the shell of ADR-0006, every plugin. New
  work is tried there first. Once the tool has served at a hardware
  session, **the bench becomes the expert view alone**: its five guided
  screens (#431, m5 §17) are removed, since the tool does their path
  better (the owner, 2026-12-03).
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
- **Both routes are views of one page model** (the owner, 2026-12-08, m5 §30
  D2): one plate, one selection, one orientation, so the bench opened after
  a failure on the tool shows what the tool was doing.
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

### One guided recipe, one step after the other

- **The tool leads the operator through its steps in order**, one at a
  time, so that a step cannot be missed or done wrong. A step asks one
  thing of the operator, checks what was done, and only then opens the
  next one. The operator can go back to redo a step, never skip ahead. This
  is the opposite of the bench's free steps (m5 §17.2 D2), on purpose: the
  bench is for people who know the stand, the tool for those who do not.
- **The recipe is the chain that session 7 proved**: the stand ready, the
  plate on the stage and registered, the wells and their fields, the scan
  at the 40× with the cells counted as it goes, the cells reviewed, the
  route, the export to NIS. Which plugins, objectives and parameters make
  each step is the plan's (#733); the order is fixed.
- **The recipe is data in a pure module**, tested without a browser and
  run end to end on the demo stand: its steps, the plugins of each, their
  defaults (from the profile's suggestions and the preset), the check that
  closes each step, and what is reused. Every step is a plugin run with its
  record and its command, as on the bench. A command for the whole recipe
  is not required: the plate on the stage needs the operator.
- **One recipe now, a shape for more.** Experiments will need their own
  steps and their own plugins, and the tool must not show one
  experiment's controls to another. So a recipe is a Python module of the
  same shape (its steps; for each, the plugins it runs, the check that
  closes it and what the operator sees), and the tool shows only the
  steps of the recipe chosen. A second recipe (a time lapse, a
  fluorescence scan) is written, reviewed and tested like code, by the
  owner's decision; there is no file format of recipes to edit at the
  stand, and no general step language. Only the first recipe is built
  now; the second one tests the shape.

### What the recipe must do (the owner, 2026-12-03)

How each is built is the plan's; that the tool does it is decided here.

1. **The plate on the screen is the plate on the stage.** The operator
   always puts the plate with **A1 at the back left** (the owner,
   2026-12-03); the tool shows it so and the operator confirms, without
   being asked which way it lies. The map is drawn as the operator sees
   the plate from their place at the stand, which on the Ti2-E is the
   stage's axes turned by 180°, as the bench already draws it (#750). The
   turn is the stand's, in its profile; what the screen shows is the same
   on every stand. This settles #613 for the tool.
2. **The camera calibration needs no field chosen by hand.** smc searches
   the plate for fields on which the calibration succeeds (at the 40×, a
   field of 2 cells failed in session 7) and calibrates there. The
   calibration is kept per stand and objective (below), so the operator
   meets it only when it must be redone.
3. **The registration needs no well chosen and no centring.** The plate on
   the stage lies close to the pose the holder predicts (the registered
   centres were 110 to 190 µm from it in session 7), so smc knows where it
   is: it chooses the wells it measures, focuses, registers and shows the
   residual. The operator chooses nothing for it.
4. **The fields are laid out simply**, in the wells the operator clicks,
   with two options: **avoid the centre** of the well and **avoid the
   edge**, where the glue is, so that the fields fill a ring. Both are
   distances in µm with defaults from the profile, and the fields are drawn
   on the map before the scan.
5. **Detection runs while the scan goes**, asynchronous (ADR-0011,
   `LiveCells`): the cells appear as the frames arrive, and a slow or
   absent model never holds the scan.
6. **Several wells are scanned at the 40× in one run.** smc finds the
   focus in each well without the operator. How (the PFS locked again per
   well, a focus measured per well, the registration's focus map) is the
   open design question of this list; the plan answers it, with a
   hardware session if it needs one (#742).
7. **The scanned wells are seen stitched, with their cells**: each cell
   drawn by its class (single, doublet, debris) and the density of each
   well, so that the operator judges the wells before choosing the route.
8. **The route is built from the whole scan, with a few constraints**:
   the cell density, the share of doublets ("at least 20 % doublets", the
   owner's example), and which class goes first, since some experiments
   need doublets and pick them first. The scan of the whole well is there
   before the route, so the constraints are judged on every field, and
   the tool says how many fields meet them before the route is drawn.
   Whether a constraint holds per field or over the route is the plan's,
   with the collaborator. The selector behind these controls
   lives in `smc.selection`, on the analysis track: it is asked for there
   by an issue (ADR-0010 rule 2), and the tool's controls are the stand
   track's.
9. **One list for NIS over several wells**: the wanted fields of every
   scanned well merged into one position list, in the route's order.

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
  (0.9°), and must not need a dense field. What the check measures is the
  plan's.
- **A kept measurement has an age limit**, per kind, in the profile.
  Past it, or after a failed check, the tool does not go on with it: it
  says that an expert must redo it, and why.

### The operator and the expert

- **The operator** runs the tool and needs to know nothing of the stand.
- **The expert** (the owner, or someone the owner trained) keeps the
  stand's measurements, redoes a calibration that is too old or failed its
  check, and works on the bench. A step the operator cannot do right is
  the expert's, and the tool names it so rather than letting the operator
  try.

### Failures say what to do next

- **A failure on the tool names one next action** in the operator's words:
  retry, choose another well, or call an expert for this step. The tool
  never asks for a console. The bench is the expert's fallback, in the
  same process and on the same run document, which carries the operator
  back to the tool where they left it.
- **Detection follows ADR-0011**: a model that does not answer marks frames
  as missed and never stops the scan; `cells` finishes them after.

### What enters the tool

- **Something enters the tool only after it worked at a stand on the
  bench**, by the owner's decision on an issue. The bench grows freely;
  the tool grows by decision. A change of the recipe is reviewed with the
  question "does this add a decision for the operator?", as ADR-0006
  asks "does this add a new kind of screen?" of the bench.

### The tool's framework: chosen by looking

- **The owner doubts that Panel suits the tool** (2026-12-03): it is not
  flexible enough to build an experiment's own page from its own plugins
  without pages of things the experiment does not need. Part of what was
  seen is the bench's build (one controller and one page for every
  plugin), which this record changes either way; part may be Panel's.
- **So the tool's framework is chosen by a time-boxed spike**, the one
  ADR-0006 planned and did not run (#35), now on the tool: the recipe's
  first two steps (the plate on the stage, the registration with the map
  and the live frame) built in **Panel** and in **NiceGUI**, over the same
  stand session and the same recipe module, on the demo stand. The owner
  decides by looking, on: the look with little styling, how simply a
  screen is composed from a recipe's steps, the live frame at 5 to 10 fps,
  the plate map's clicks, the tests without a browser, and the Windows
  service.
- **Nothing else waits for it.** The stand session, the recipe module, the
  store of the stand's measurements and every plugin change of the list
  above are framework-free, and are built first. Only the tool's views
  wait for the spike. The bench stays on Panel whatever it decides; if the
  tool goes to another framework, the plate map and the image are
  rewritten for it (their models, `plate_drawing` and `frames`, are pure
  and stay).
- **Decided: Panel** (the owner, 2026-12-08, from the Report of #781): the
  same Live rate, the bench's map and image reused, nothing added over
  `smc[ui]`, and the two routes in one server, which NiceGUI beside the Panel
  bench would have had to solve first. The tool's look is its own (m5 §30 D9).

### The time budget

- **20 min from the plate on the stage to the list in NIS, for a whole well
  scanned at the 40×; the aim is 15** (the owner, 2026-12-03), with the
  stand's measurements kept. The recipe runs by itself between the
  operator's few actions (the plate on the stage, the wells clicked, the
  route's choices), and the count of those actions is a measure as much as
  the minutes. The tool's run document records the stamps and the
  operator's actions, and each hardware session reports both against the
  budget.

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
- **Panel for the tool, without a spike.** The components exist in Panel,
  and one framework is less to keep; but the owner doubts it fits, and a
  choice by argument was what ADR-0006 meant to avoid.
- **Another framework chosen now** (NiceGUI, or a JavaScript front over an
  API). NiceGUI is the spike's candidate rather than a choice made blind;
  a JavaScript front gives the most freedom at the highest cost and the
  least familiarity, and is not tried unless both Python candidates fail.
- **A recipe engine** (recipes as files edited at the stand, a step
  language). Only one workflow is known; an engine designed from one
  example would be designed wrong, and a file format would be a new
  surface to keep safe. Recipes as Python modules of one shape give the
  flexibility the owner asks for and stay reviewed code.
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
- **What the plan of #733 designs**, each as an issue: the stand session
  out of the controller; the store of the stand's measurements, its age
  limits and the reuse's check; the calibration's search for a field that
  works and the registration that chooses its own wells (plugin changes,
  m3); the fields in a ring; the focus in each well at the 40×; the
  stitched wells with their cells by class; the route's controls and, on
  the analysis track, the selector with a class first; one NIS list over
  several wells (#723 is its neighbour); the tool's page and its steps in
  order (the live frame large, the stage in the well, the cells, the
  route), read with #719; how the tool starts a new run folder for the
  next plate without restarting the server; `/ui-check` states for the
  tool; `docs/ui/` pages for the tool, and the service note's routes. The
  plan may split this list over more than one design PR.
- **The spike comes before the tool's views**: an issue of its own, which
  the plan of #733 orders after the stand session and the recipe module.
  If NiceGUI wins, ADR-0006's *Technology* reads "Panel for the bench" and
  a `[tool]` extra carries the second framework.
- **The bench loses its guided screens** once the tool has served at a
  hardware session; until then they stay, as the fallback of a tool not
  yet proven. Their removal is an issue of its own, which also simplifies
  `guide.py`, `/ui-check` and m5 §17.
- **#632** is answered for the operator by this record; the notebook stays
  position 1 for the analysis track.
- `CLAUDE.md` (*Where things are*) and `docs/architecture.md` name the two
  pages and the stand session when the build lands.
- **Once accepted**, the status line of 0006 reads `accepted (amended in
  part by 0012)`.
