---
name: ui-check
description: Look at the plate page like a user does — serve it on a demo stand, drive it with headless Chromium through the states of the bench and of the operator's tool at / (the screens, the questions, the end of a dry run, the choice and editor of the fields, the time-lapse marks), and read the PNGs and summary.txt it writes; the states, the stands that reach them and the window sizes are listed in the skill. Use it on every area:ui issue, in /develop before the adversarial review and in /review of an area:ui PR, on both demo stands (`--stand demo-sample` and `--stand demo-zeiss`); it also says how a session drives the served page through a Chrome MCP (tried once: screenshots and clicks, no page reading). Never an assertion or a baseline.
---

# /ui-check

The tests build the plate page and click on it without ever opening it in a
browser, so a defect that only a real Bokeh session shows passes all of them (#277: a
range typed in the Wells box raised on the server, and every test was green;
FM-161). This skill is how a session *looks* at the page: one script, a handful
of PNGs, a text summary and the server's log. A PNG is for looking and for citing;
it is never a baseline, because PNGs differ across systems, fonts and Chromium
builds.

## When

- **Every `area: ui` issue**, in `/develop`, after the tests are green and before
  `/adversarial-review`: on the states the change touches.
- **`/review` of an `area: ui` PR**: the same run, from the PR's own worktree.
- **On both demo stands** (*Both demo stands*, below): a change of the page is photographed on
  `demo-sample` (53 states, 50 reached) and on `demo-zeiss` (30 of the 53, twenty-three named), two
  runs, and the Report says what was read on each.
- Always from the worktree of the change and **its own `.venv`**, never by switching
  the main checkout (other sessions share it). The script serves the code it sits
  in: `sys.executable -m smc.cli` of the venv that runs it.

## Once per PC

```text
pip install -e ".[dev,ui]"                  # a worktree's `worktree.py setup` does it
python -m playwright install chromium       # about 290 MB, in the user's cache
```

It is **once per Playwright version**, not once per PC: each version wants its
own chromium build, a fresh worktree's `.venv` may hold a newer Playwright than
the cache was filled for, and the install then **removes the older build** from
the shared cache, which breaks `/ui-check` in every worktree that still has the
older Playwright (#410, #382).

**So a worktree never installs into the shared cache** (#1155). When the script
says the browser is missing in a worktree, install into a folder of that
worktree, and give the same `PLAYWRIGHT_BROWSERS_PATH` to **each later run**
there (a variable does not last from one call to the next):

```text
env PLAYWRIGHT_BROWSERS_PATH=<worktree>/.venv/ms-playwright .venv/bin/python -m playwright install chromium
env PLAYWRIGHT_BROWSERS_PATH=<worktree>/.venv/ms-playwright .venv/bin/python scripts/dev/ui_snap.py --out <scratchpad>/ui-check
```

(PowerShell: `$env:PLAYWRIGHT_BROWSERS_PATH = "$PWD\.venv\ms-playwright"`
before both.) The folder goes with the worktree. A run that finds its browser in
the shared cache needs none of this: run first, install only when it says so.

On a bare Linux add `--with-deps` to the second command. The script says what to run
when the package or the browser is missing, and does not start a server before it
has both.

## Both demo stands

A change of the page is photographed on **both** demo stands whose camera images a sample, one
run each (#893):

```text
.venv/bin/python scripts/dev/ui_snap.py --out <scratchpad>/ui-check-sample
.venv/bin/python scripts/dev/ui_snap.py --stand demo-zeiss --out <scratchpad>/ui-check-zeiss
```

A third, `--stand demo-sample-rough --out <scratchpad>/ui-check-rough`, is the same stand with the
Ti2-E's known misbehaviours switched on at once (below); the two above stay the rule for a change of
the page. It reached 47 of 48 (measured 2026-12-27), and `tool-lock-refused` (#1169) is reached on
it alone. Its XY takes time to travel (m1 §8 D23), so the STOP catches the map's scan and the states
that go on from it are taken. Read its `summary.txt` and `tool-server.log` for what the walk did with a late read, a refused
STOP, a turn that reads 500 and a first lock that does not come. A fourth, `--stand demo-zeiss-rough
--out <scratchpad>/ui-check-zeiss-rough`, is `demo-zeiss` with the Zeiss's measured misbehaviours on
(m1 §8 D24) and reaches 30 of the 53: `demo-zeiss`'s but for `tool-lapse-imaging` (#1073), and `tool-lapse-plate` (#1233), which it alone draws. On macOS the first takes about 8 minutes
and the second about two and a half (2026-12-27). Where a state's row below names `demo-zeiss`,
`demo-zeiss-rough` does the same, except where the row says otherwise.

**A person looks at a rough stand** (or at its plain demo) with `python scripts/dev/walk_stand.py
<stand>` (in a worktree `.venv/bin/python`), never with `smc ui -p <stand>` alone: nothing is kept
there, and the first recipe ends at `calibrate-map` with *no camera calibration is kept* (#1215).
The command prepares the stand by the same functions as this script (the profile copy and the kept
calibrations, without the step times made up for the pictures), in a new folder under
`local/walks/`, checks first that the interpreter registers what `pyproject.toml` declares, prints
the address and that folder, and serves until Ctrl-C. The port is a free one unless `--port N`
says otherwise, so a walk runs beside a check.

| Stand | Reached | Named `not reached` |
|---|---|---|
| `demo-sample` (the default: the Ti2-E's shape, an autofocus that engages and holds, one light source, a 96-well plate) | 50 of 53 (measured 2027-01-01, exit 3, 0 server error lines, 0 browser errors) | `tool-lacks`: this stand lacks nothing a recipe needs, so no card is drawn and the state says `demo-sample lacks nothing the recipe needs` (`NOTHING_LACKS`, #868); `tool-lock-refused`: its first lock comes, so there is no refused lock to photograph (`LOCK_COMES`, #1169); and `tool-lapse-plate`: its Z is absolute, so the plate's card asks for no turn (`Z_IS_SET`, #1233) |
| `demo-zeiss` (the Zeiss's own Python devices over a fake MTB, Definite Focus 2 that holds focus one shot at a time, the Colibri, a 1200 x 1200 camera, a 24-well plate: m1 §8, #867) | 30 of 53 (measured 2027-01-01, exit 3, 0 server error lines, 0 browser errors) | `tool-lapse-plate`, as on `demo-sample` (`Z_IS_SET`); `wells-timed`: a one-shot autofocus has no lock time to measure, so the Time line reads the same under the three modes (`ONE_SHOT_NO_TIME_LINE`); and the **twenty-one tool states of the first two servers from `tool-focus-enlarged` and `tool-wells` on**, each `the recipe is refused before its first step on this stand (#868)` (`NEEDS_REFUSED`): the Zeiss-like stand lacks the autofocus that holds focus the first recipe (`plate-to-nis`) needs, so the tool's card says so, offers no button (`tool-lacks` is reached and photographs it), and no screen of that recipe past it can be drawn. The **time-lapse recipe is not refused there** (timelapse §4.3 D44, #1067: the operator focuses by eye and the wells are scanned at that focus), so its third server is started and its states but `tool-lapse-plate` are reached (`LAPSE_REFUSED_STANDS`: only `demo`). Reached on it, besides the bench's: `tool-closed`, `tool-closed-short`, `tool-recipe`, `tool-lacks`, `tool-lapse-focus`, `tool-lapse-going`, `tool-halted`, `tool-marks`, `tool-marks-620`, `tool-mark-visited`, `tool-mark-keys`, `tool-mark-driven`, `tool-lapse-imaging` and `tool-lapse-end` |
| `demo-sample-rough` (`demo-sample` over a `FakeCore` that misbehaves as the Ti2-E's devices do: a late Z read one move in 8, a stale one in 31, a turn that reads 500, a stop that is refused...; no adapter is loaded; m1 §8, #1066; a run on it is for the **walk with the misbehaviours on**, not a second look at the page: run it when a change touches what the tool does with a read or a stop) | 51 of 53 (measured 2027-01-01; exit 3, 0 server error lines, 0 browser errors; the first lock did not come and the walk pressed *Lock the autofocus* once more, `FIRST_LOCK_REFUSED_STANDS`; the walk presses *Z +1* ten times before it answers the 40x's focus question, since its 40x is sharp only near the plane, `FORTY_SHALLOW_STANDS`; the STOP of `tool-going-scan` halts the stand while the map's scan runs, the XY and Z stops being refused as the profile declares, and *Resume* scans on (`tool-server.log`); `tool-dry-end` ends on the recipe's own dry-run line, since the map's engage that only repeats a lock is not refused in a dry run, m2 §12.15 D35. A late read may be consumed by another page tick, so a run can differ from the one before it. `tool-lock-refused` is reached on it, #1169) | `tool-lacks` and `tool-lapse-plate`, as on `demo-sample` |
| `demo-zeiss-rough` (`demo-zeiss` over fakes that misbehave as the Zeiss does, all four on: the plate's rows run toward +Y, the XY origin restarted at the last power-on, a login to the MTB server hangs every second open, Z is in a frame of its own until the first objective turn; m1 §8 D24; a run on it is the walk with the misbehaviours on, not a second look at the page) | 30 of 53 (measured 2027-01-01; exit 3, 0 server error lines, 0 browser errors; `tool-lacks` is reached only because `tool-recipe` chooses the first recipe again after its photograph, since the page opens on the time-lapse there (m5 §45 D1); its Z is in doubt, `Z_IN_DOUBT_STANDS`: `tool-lapse-plate` is reached on it alone and `tool-lapse-end` is the refusal at the marks, #1233, `tool-lapse-imaging` is named (`NO_LAPSE_IN_DOUBT`, #1073); the walk answers the recipe's plate finding with the page's own arrows before the marks, `FINDS_PLATE_STANDS`; the login hang was not met) | `wells-timed` and the **twenty-one tool states** of the first two servers, as on `demo-zeiss` (`ONE_SHOT_NO_TIME_LINE`, `NEEDS_REFUSED`); and `tool-lapse-imaging`: no time-lapse starts while the frame of Z is in doubt (`NO_LAPSE_IN_DOUBT`, #1073) |
| `demo` (the plain demo, no sample) | 9 of 53 | the chain, the guided states and the tool's states past its card: `tool-closed`, `tool-closed-short` and `tool-recipe` are `not reached` with `LACKS_AT_THE_START` (the page opens on the card of the three things the profile's `[recipe]` lacks, which has no *Connect the stand* to press), `tool-lacks` is reached, the later ones are named `NEEDS_REFUSED` or `NO_SAMPLE_TO_REGISTER` |

Why two: the tools and the page were written for the Nikon, and a page that is Nikon-shaped (an
*Autofocus on* that every click refuses, a lock asked for that the stand cannot take) is seen on
`demo-zeiss` before it reaches the Zeiss. Its drive bar says `the autofocus holds focus one shot at a
time, so there is nothing to switch on`, and the tool says before any step that its recipe cannot run
there (`tool-lacks.png`: the card, the select to choose another recipe, no button) instead of asking
for a lock that the stand cannot take (#868). Since #1067 the time-lapse recipe runs with that
autofocus (the operator focuses by eye, nothing is locked): the states of the time-lapse recipe are
photographed on `demo-zeiss`, and its walk there presses no *Lock the autofocus*
(`Stand.holds_a_lock`, `ONE_SHOT_STANDS`), and clicks no mark: the wells hold embryos and the recipe
proposes them (#1068); the first recipe's later screens are still photographed
on `demo-sample` only.
What `demo-zeiss` is not: its optics are not the Zeiss's (the pixel sizes are assumed, a snap is the
synthetic plate rendered where the stage is), so read its PNGs for the page and its texts, not for the
image. The states walk the stand's **own plate** (`StandSample` in the script): `demo-zeiss`'s 24
wells are registered from A1 and D6 and scanned on B2 and B5, so the Scan screen's title is `Scan B2
and B5` there and the tool's *Plate* list takes `24-well`; a state that cannot be taken on a stand is
**named in `summary.txt` with its reason**, never dropped. A change that touches only the bench's
Stand screen or a text that no stand's autofocus changes may say in the Report that the second run
showed the same; the PNGs of both are read all the same.

## Run

```text
.venv/bin/python scripts/dev/ui_snap.py --out <scratchpad>/ui-check
```

(Windows: `.venv\Scripts\python`.)

**Waiting for it** (a foreground call ends at 120 s, and a subagent is not woken
by a background command): `rm -f <out>/progress.log` (PowerShell: `Remove-Item
-Force -ErrorAction SilentlyContinue <out>\progress.log`; the script removes it
too, but a wait started before that would read the old end line), start the run with
`run_in_background`, and wait with `python scripts/dev/wait_for_run.py --log
<out>/progress.log --every 5 --timeout 100`, again while it says `still`. The
script writes one line there as each state ends and, last, `ui-check: exit
<code>`: the wait exits 0 for code 0 only, so a run that names a state not
reached (exit 3, below) ends the wait with exit 1, under the line that counts the
states. A silent two minutes is not a hang (the longest silence of two
`demo-sample` runs of 2026-12-24 was 116 s, before `tool-marks`, while the third
server walks the recipe to its marks, measured before #1144 put two states in that
walk): `pgrep -fl "ui_snap[.]py"` says whether it
still runs (Windows: the `Get-CimInstance` line of `/develop` step 10, with
`ui_snap.py` in a command line).

**A chosen set** (`--states NAME[,NAME...]`, #1173; in PowerShell write `--states "a,b"`, since it
reads an unquoted list as two arguments): the walk takes the named states and every
state they go on from (`wells-timed` brings `wells-laid-out`; `results-all` brings `with-route`,
`after-density` and `wells-selected`; `tool-mark-visited` brings `tool-marks`, `tool-halted`,
`tool-lapse-going` and `tool-lapse-focus`), starts each of the tool's three servers only when one of its states is in
the set, and says so twice: `summary.txt` opens with `chosen states (not a whole walk): ...` and the
count line of `progress.log` carries `(chosen states, not a whole walk)`. `ui_compare.py` names a
state that only one summary holds and compares the rest. It costs what its states cost: on
`demo-sample` on macOS (2026-12-27), `results-all,scanned,wells-timed` took under a minute (7
states) and `tool-mark-visited` about 2 minutes (4 states, their waits included), against 7 to 12
for the whole walk. It is for the looks in between and for the run after a fix; the run a Report
cites for a change of the page stays the **whole** walk on both demo stands, once.

About 7 to 12 minutes on macOS for `demo-sample` (the 53 states, 50 reached; 7 min 20 s for the 47 of 2026-12-24, `tool-edit-cells` of #1075 adds a few seconds; on 2026-12-21 #1074's three editor states add about half a minute after the choice; under 12 minutes with #1068's `tool-mark-visited` and #1067's `tool-mark-driven`, which add a few seconds each to the time-lapse server; the one of #868 adding nothing there, the two of #1042 adding a few seconds each beside the walk, the two of #1056 a few seconds each as well: they press two buttons on the choice the previous state left; with the time-lapse server's walk of about 1 minute added on 2026-12-15;
measured on 2026-12-14: the choice states wait for the recipe to go from the map to the question of the
fields, about two minutes, and `tool-choice-band` for a second choice; 205 s with 29 states on
2026-12-11, `tool-well-mosaic` not reached since #988; 206 s on 2026-12-09, all 26 states, with three
reviewer agents running beside it; 171 s for the 25 states before `tool-well-mosaic`, which takes about
35 s of its own, the resumed scan's end and the clicks; the bench's alone took 60 s on 2026-11-23, 19 s
of them the `scan` of the chain) and about two to four minutes for `demo-zeiss` (27 of 48 on 2026-12-25; 27 of 47 on 2026-12-24, about 2 min; 23 of 43 with #1074 and #1068, not run with both; 22 of 42 with #1074, measured 2026-12-21, whose three states are the first server's; 23 of 40 with #1068, measured 2026-12-21; 22 of 39 with #1056, whose two states are the first server's; 22 of 37 with #1067, measured 2026-12-21: the bench's states, the dry-run server's four and the time-lapse server's two, with its seed, its walk of the focus by eye and its scan of two wells; the first server, without `--dry-run`, is not started there, since the first recipe is refused before its first step; it was 20 of 36 with #868, about 60 s on 2026-12-18, 26 of 35 with #1042, 26 of 33 on 2026-12-15, 25 of 31 on 2026-12-14; and `wells-timed` is not taken). A run that names a state `not reached` ends **exit 3**, whatever the reason:
the three of `demo-sample` (`tool-lacks`, `tool-lock-refused`, `tool-lapse-plate`), the two of `demo-sample-rough` (`tool-lacks`, `tool-lapse-plate`), the twenty-three of `demo-zeiss` and of `demo-zeiss-rough` are the stands', and a run that ends with any other state named, a server error
line or a browser error is the one to read first; `--no-results` skips the chain when the change has nothing to do with
results, and then `after-density`, `with-route`, `results-all`, `well-framed` and `turned` are named as not reached. `--stand demo-zeiss`
serves the Zeiss-like demo, and `--stand demo` the demo whose camera images no sample. Nothing
beyond `--stand` chooses what is served: there is no `--profile`, because the page can move a stage,
and the script serves only
`demo-sample`, `demo`, `demo-zeiss`, `demo-sample-rough` and `demo-zeiss-rough`, the repository's own files (a `.cfg` only where every device it
loads is a fake's: `[fake_mtb]` and `[sample]` in the profile, the `.cfg` beside it), and the bench always
with `--dry-run`.
The 36 `tool-*` states (the operator's tool at `/`) are served by **three more servers**, one
after the other, each on a port of its own, with its own run document and stand data (never the
developer's). After the bench's 17, on the stand that images a sample **and whose first
recipe can run** (`demo-sample`; on `demo-zeiss` that recipe is refused, #868, so this server is
not started and its states are named, while the third one is, for the time-lapse recipe is not
refused there, #1067; m5 §30.8 D22, #888): a **server without `--dry-run`** (the repository's profile by its
absolute path: `demo-sample.toml`'s `[micromanager] config` is `""`, `demo-zeiss.toml`'s `.cfg` runs
its devices over a fake MTB, so the stage is simulated on both and there is nothing real to move), `<work>/tool/run.json`
and `<work>/tool/stand-data`, a `camera-calibration` seeded there first, its log `tool-server.log`,
for `tool-focus-enlarged`, `tool-lock-refused` (on `demo-sample-rough` only), `tool-ask-plane`, `tool-going-scan`, `tool-well-mosaic`, `tool-going-offline`, `tool-choice`, `tool-choice-band`, `tool-shift`, `tool-shift-620`, `tool-edit`, `tool-edit-cells`, `tool-edit-moved` and `tool-edit-620`. On
`demo-sample` that server is **`scripts/dev/ui_snap_dark.py serve ...`** over a copy of the profile
(`<work>/tool/demo-sample-dark.toml`, `[sample] cell_radius_um = 6.0`, `cell_intensity = -2500.0` and
`objective_shift_um = { "Nikon 40X Plan Fluor ELWD" = [16.0, -40.0] }`, the shift of m5 §37 D9 that the
two shift states have to apply; the repository's profile has none), and
the seed is `ui_snap_dark.py seed`: a camera calibration at the map objective **and** at the scan objective
(the recipe checks the scan objective's kept one), times of a finished run made up for the picture (60 s a
step, two wells: no run took them, so that the rail of `tool-going-scan` draws a time, m5 §40.4), over a
smoother glass than the demo's own
(`texture_std` 20 over `noise_std` 55, #1044: the demo's glass makes the survey ban every field, `chose no
field in any well`, measured, #947) on the 10x's frames, the ones the survey reads; the 40x's frames keep the
demo's own glass, so that the check of the scan objective's kept calibration at B2 reads its field with room
(over the smooth glass its peaks stood at the bound on 8 draws in 120, #1025). The cells then read dark on the 10x frames, `dark-objects` finds
them and `low-mag-survey` keeps fields: the recipe goes on by itself after the map to the question of the
fields. The same process answers the cell model's calls from a **fake model server** (m5 §41 D11): the
editor's cells are the dark discs of its 40x frames, through the real client, thread and page, with no torch
(`child_env` drops a developer's `SMC_MODEL_SERVER` and `SMC_MODEL_TIMEOUT_S`). `demo-zeiss` serves its own
profile and glass as they were. It adds about 4 minutes (the map's scan at the
demo's speed, which the third resumes and ends, then the recipe up to the choice and a second choice). Then (m5 §30.2 D11, #859): a **server in dry run**, like the bench's, in `<work>/tool-dry/`,
its log `tool-dry-server.log`, for the eleven others (`tool-recipe` and `tool-lacks` among them): a `camera-calibration` seeded there first on
`demo-sample` and `demo-zeiss` (a dry run's recipe needs a kept one, measured: without it the recipe ends on its
first step), and on `--stand demo` only `tool-lacks` (its profile names no `[recipe]` objectives, so
the page opens on the card of what it lacks and there is no *Connect the stand* to press: the three closed
screens are `not reached` with `LACKS_AT_THE_START`, the other seven `NEEDS_REFUSED` or
`NO_SAMPLE_TO_REGISTER`). On `demo-zeiss` this server serves the four states before the refusal
(`tool-closed`, `tool-closed-short`, `tool-recipe` and `tool-lacks`; the others are `NEEDS_REFUSED`). It adds
about 25 s. Last (timelapse D36, #861), a **third server** without `--dry-run`, in `<work>/tool-lapse/`,
its log `tool-lapse-server.log`, with a `camera-calibration` seeded there first (no dark profile: on
`demo-sample` the recipe stops at the marks, which need a frame under the click and no objects
found; on `demo-zeiss` the profile is a copy whose scan-plan suggestion is the pair of the
`zeiss-embryos` preset, so that the wells are scanned whole and the embryos are on the mosaics),
for the eleven states of the time-lapse recipe, `tool-lapse-plate` (`demo-zeiss-rough` only),
`tool-lapse-focus`, `tool-lapse-going`, `tool-halted`, `tool-marks`, `tool-marks-620`, `tool-mark-visited`,
`tool-mark-keys`, `tool-mark-driven`, `tool-lapse-imaging` and `tool-lapse-end`: it
chooses the recipe, walks it by its own controls (Connect, B2 and B3, the lock, the plane of B3, the
map's scan; on a stand of `ONE_SHOT_STANDS` (`demo-zeiss`) no lock and no plane, the one *In focus:
go on* of the focus by eye), photographs the focus question and the scan going on the way, and, on
`demo-sample`, clicks a mark in each well; on `demo-zeiss` it waits for the sheet of the proposals
instead. Then it loads the marks screen at 1280 x 620, ticks a card in each well and presses *Next*,
sends `N`, `K` and `D` from a focused checkbox, then presses `Escape`, arms *Drive* and clicks B2's
mark (or its first circle) again (#1067, #1068, #1144). It adds about 1 minute.

| State | What the script does | Reached on |
|---|---|---|
| `empty` | nothing: the page as it opens, with the stand closed (#264) | all three stands |
| `wells-selected` | clicks Connect (when enabled) and waits for the strip, then the *3. Wells* step (its button is found by the name that starts with its number, `^3\. Wells`, since the label gains a `✓` when the step is done), then types `A1:B2` in the Wells box, Enter. The box's label is one match now that the step panel shows one screen, which ended #395 | all three |
| `snap` | the Snap button, always in view beside the map: no tab, and the screen does not change. `summary.txt` says `condenser row:` (m5 §31 D12, #745): what the bench's *Condenser* select in the drive bar shows and offers (`shows '1-OPEN' of 1-OPEN, 2-Ph1, ...`), or `not on the page` / `not drawn` on a stand with no condenser (none is expected on `demo`); read it with `on screen: drive bar`, which the row pushes down | all three |
| `enlarged` | the image's *Enlarge* toggle (m5 §24.6, #631), a wait for its `bk-active` class on the button that now reads *Reduce*, the photograph at 1280 x 800 with the image over the whole window, then *Reduce* (after a wait for the class to go and one settling pause). `summary.txt` says `canvas before Enlarge:`, `canvas enlarged:` (its box, then whether it **spans the page's width**, within 10 px, and is **at least 400 px high**) and `canvas after Reduce:` (its box, then **`same box as before`**, within 1 px: `yes`, `NO` or `?`), and for the **second STOP** (the bar's own, the last button of that name), the image and the drive bar's last control whether each is wholly inside the page. A state that fails while enlarged presses *Reduce* before the next one, so that no state after it reads a covered page. Measured on Panel 1.11.1, Chromium 1255, `demo-sample` (2026-11-26): the canvas goes from 440 x 360 to 1280 x 433 at 1280 x 800 (the drive bar under it takes the rest) and comes back to the same box | all three stands (after `snap`, before the chain's states) |
| `expert` | the *Expert view* switch, a wait for its `bk-active` class (a pressed Toggle's button is `bk-btn bk-btn-light bk-active`), the photograph, then the switch off again | all three (it is the fifth, before the chain's states, so that `demo` reaches it) |
| `after-density` | runs the workflow while the page is up (`plate-registration`, `scan-plan`, `scan`, `cells`, `density`, on the demo's simulated stage), then a Snap (the page reads the run document again when it ends: #297, **no Refresh**), then the *5. Results* step and a wait for the density row's state line (the second `Done <date> UTC`; the checklist's `✓ density` is the expert view's now). Read the map for the **whole plate** and **plain tick labels** (−60000 to 60000, not `5.000e+4`: FM-174) | `demo-sample`, `demo-zeiss` |
| `with-route` | `route`, then Refresh (in the map's header row) | `demo-sample`, `demo-zeiss` |
| `results-all` | the *5. Results* step, a wait for the density row's `Done`, then **the screen's own *Run all that are left*** (found by its whole name, so no row's *Run* answers to it) and a wait for the strip's `run all done`. After `with-route` the run document holds a real `cells`, `density` and `route`, so on the dry-run page the chain runs `report` and `nis-export`, which move nothing (measured, m5 §17.11.1). Read the **five rows** (state lines, *Run* or *Again*, a wait under a button that has one), *Run all that are left* with its line, the files block (`Where the files are`) and the colour bar's title on the map (`<class> cells per mm²`). `summary.txt` says `row <name>:` for each of the five rows' state lines, `chain:` and `files:`, and for the frame's parts and the screen's **title** (`Results`) and **first action** (*Run all that are left*) whether each is wholly inside the 800 px page. The five rows are taller than the page: say in the Report what is below the fold (`results-all-full.png`; the screen's own panel scrolls) | `demo-sample`, `demo-zeiss` |
| `well-framed` | the chain's scan's first frame, read from the chain's run document with `smc.data.load_scan` (its well, its name, its **readback** and its well's outline), then a **double-click at that readback** on the map, placed through BokehJS (the figures are named `smc-plate-map` and `smc-image-view`: `Bokeh.index.get_one(map)`, its `canvas_view.el`'s box and `frame.x_scale.compute(x)`, m5 §24.5), and a wait for the map's x range to narrow to under half its width; the photograph at 1280 x 800, the well framed with its fields at the camera's size and the route over them; then a **click at the same stage point** (placed again: the map has zoomed), a wait for the image's title to name the frame, and ***Whole plate*** with a wait for the map to widen back (m5 §24.6, #680). The double-click's first click is a tap on a field, so the frame is in the image already in the photograph (D11), and the selection is as it was. `summary.txt` says `frame clicked:`, `map before:`, `map framed:` (its ranges, then **`holds the well`**: `yes`, `NO` or `?`), `image title after the click:` (`<well> <name>; <n> cells`) and `map after Whole plate:` (its ranges, then **`same ranges as before`**, within 1 µm: `yes`, `NO` or `?`). A state that fails presses *Whole plate* before `turned`. Measured on Panel 1.11.1, Chromium 1255, `demo-sample` (2026-11-30): B11 framed from `x -52700 to 52700` to `x 36660 to 44340`, the well held, and *Whole plate* gave the same ranges back | `demo-sample`, `demo-zeiss` |
| `turned` | the *2. Plate* step, then the *Plate lies* select set to its **second** option, whatever its words (the choices are A1's corner alone, `A1 at the back left` and `A1 at the front right`, the usual pose first on every stand, m5 §26 D3 and D4; on `demo-sample` the second is the plate turned 180°), after a wait for the select: the server draws the screen, then a wait for the strip's `plate-orientation done` line (m5 §16.4). Compare it with `with-route` by eye: the **same cross, other names** (the density and the route are stale after the turn, so they are gone) | `demo-sample`, `demo-zeiss` |
| `stand-620` | **a real `smc run camera-calibration` beside the page first** (the page is in dry run and "cannot measure the camera"; 0.2 s on the simulated stage: pixel size 1.0, rotation 0.0, not mirrored, the 10X; #658), then Connect (when enabled), *Refresh* (it forgets the outcome the earlier states left under the strip: D12 measures the header with its outcome lines empty, and the page reads the run document again, so it has the calibration), the viewport **resized to 1280 x 620**, then the *1. Stand* step and a wait for the screen's title and for the numbers pane's first line (`Camera calibration at <objective>, measured <when>.`, m5 §23.2); the viewport goes back to the run's after the photograph. `summary.txt` says for the strip's STOP, the step bar, the screen's **title** and its **first action** (the preset's *Load*) whether each is wholly inside the 620 px page (m5 §17.2 D12), and for the numbers pane **`calibration numbers, first line`**: whether its **first line** is inside (the pane is three lines and the box of the whole pane would say `NO` for a pane whose first line is in view: it is read by the first character's own box), then `calibration seed: seeded by a real camera-calibration on the simulated stage`. The calibration stays in the run document, so the states after this one (`plate-620`, the guided ones) are a calibrated stand's: the arrows' note says which way the image moves, and the plan's `assumed` lines have no `no camera calibration ... rotation 0 and no mirror assumed` line | all three stands, last (no chain); the seed on the stands that image a sample only: on `demo` the same run fails (its camera images no sample), nothing is seeded, the pane is `not on the page` and the seed line says `not seeded (the demo camera images no sample: it cannot be measured)`. A seed that fails on `demo-sample` is a state **not reached**, named |
| `plate-620` | The same, with the *2. Plate* step. Its first action is the first row's *Go to*. On `--stand demo` the screen is in its worst case (the placeholder plate, the confirmation, the orientation note of a stand that does not say its sides): read it there too, since `demo-sample` is registered by the chain's end | all three stands, last (no chain) |
| `wells-laid-out` | the guided path to a plan, by the screens' own buttons: Connect (when enabled), the *2. Plate* step, *Register the plate* (a wait for the strip's `plate-registration done`), the *3. Wells* step, `B2,B11` in the Wells box, *Lay out the fields* (a wait for `scan-plan done` and for the known block's `Fields: <n> in 2 wells`). At 1280 x 800. Read the **orange fields** on the map (a field is 512 µm on a plate of 127 mm: a pixel or two) and the Wells screen's known block: `Time: not known …` on a page with no timing. `summary.txt` says for the STOP, the step bar, the map, the image, the drive bar and the screen's **title** (`Which wells?`) and **first action** (*Lay out the fields*) whether each is wholly inside the 800 px page | `demo-sample`, `demo-zeiss`, last |
| `wells-timed` | goes on from `wells-laid-out`, on the Wells screen (m5 §17.12.12 D42, #592): a real `smc run timing --param repeats=1` beside the dry-run page (`timing` refuses a dry run, so it cannot be a click of the page; the simulated stage, as the chain's steps), *Refresh* in the map's header row, *Lay out the fields* again (the plan before read no timings, so it is out of date), a wait for `Time: about`, which only the new plan says. It then reads the known block's `Time` line three times, with the scan's `autofocus` field left empty (the tool's default, `if-engaged`), typed `off` and typed `required` (Enter each time, a wait for the line to change, never a delay: FM-162), and puts the field back before the photograph. `summary.txt` says `time (autofocus default): …`, `time (autofocus off): …` and `time (autofocus required): …`, and for the STOP, the step bar, the map, the image, the drive bar and the screen's **title** (`Which wells?`) and **first action** (*Lay out the fields*) whether each is wholly inside the 800 px page. The three lines on the demo (the figures vary by a second with the run's own timing): `Time: about 15 s, with the autofocus locked again in each well; about 14 s if it is off at the start`, `Time: about 14 s, with the autofocus not used`, `Time: about 15 s, with the autofocus locked again in each well`. A `timing` that fails is named as every chain failure is | `demo-sample` (on `demo-zeiss` named `not reached`: its one-shot autofocus has no lock time to measure, so the line is the same under the three modes), with or without `--no-results` (it needs no result of the chain), after `wells-laid-out` |
| `scanned` | then the *4. Scan* step and *Start the scan* (a wait for `scan done`). The page is a dry run, which walks the fields and takes **no frame**: the bar is full, the lines say `Field <n> of <n>` and `Elapsed`, the result line says `Scanned in a dry run: no frame was taken`, and the map has **no green field**. `summary.txt` says the progress lines and the result line (`progress:`, `result:`), and whether the title (`Scan B2 and B11`) and the first action (*Start the scan*) are inside the page. It also says `count cells:` (m5 §27.6): the check *Count the cells as the scan goes* as read (`unchecked, disabled` on this dry-run page), the line under it (`In a dry run the scan takes no frame: no cells are counted.`) and whether *Start the scan* is still **wholly** inside the 800 px page with the check under it. A scan in motion, counting its cells, is the one-off session below | `demo-sample`, `demo-zeiss`, last |
| `scan-focus-map` | after `scanned`, on the Scan screen (m5 §25 D2, D3, #634): the *4. Scan* step (idempotent), `map` typed in the scan's `cell_focus` field (its label is the field's name), Enter, and a wait for the focus map pane's own words (`No focus map kept yet` on the dry-run page, where no 10x scan was kept as the map; never a delay: FM-162). The field is left as it is: nothing after this state scans. Read the **focus block above *Start the scan***: the words (`How the scan focuses on the cells`), the field with its *from* line, then the pane's two lines (the focus map line and `Before you start: with Live, focus by eye on the cells near the centre of B11. …`); the anchor names the first well of the plan's visiting order, which is not the one the title says first. `summary.txt` says `focus map:` (the pane's lines joined by ` \| `, or `not on the page`) and whether the title (`Scan B2 and B11`) and the first action (*Start the scan*) are inside the 800 px page: the block pushes the action down, so read **`first action:`** before anything else. The 40x Scan screen is not photographed (a dry-run facade does not turn the turret): #667 decides | `demo-sample`, `demo-zeiss`, last |
| `stand-failed-620` | **a `camera-calibration` that must fail** beside the page first (`step_um=2000`, the tool's own largest probe: `the frames barely correlate ... a step over 40 % of the field may wrap` on `demo-sample`, `the two moves gave parallel shifts` on `demo`, both exit 1, measured; its record ends `failed` and **replaces** the good calibration, which is why this state is the last of all: #658), then the same as `stand-620` (Connect, *Refresh*, 1280 x 620, the *1. Stand* step) and a wait for the line under *Calibrate the camera* (`The last calibration failed: <the tool's words>`, m5 §22.2). `summary.txt` says the Stand screen's four parts as `stand-620` does, then **`calibration failed, first line`** (its first line only: the sentence wraps to several lines below it) and `failing calibration seed: camera-calibration exited 1: <the tool's own line>`. A seed that passes, hangs or exits with another code than 1 is a state **not reached**, named | all three stands, last, with or without `--no-results` (it reads no result of the chain) |
| `tool-focus-enlarged` | the **operator's tool** at `http://localhost:<port>/`, on the second, non-dry server, at 1280 x 800, by its own controls: *Connect the stand*, `96-well` in the *Plate* list, **B2 and B3 tapped** on the large map (each tap placed through BokehJS from the map's `wells_source` and its frame's scales, `smc-tool-big-map`, and a settling pause before each: two quick taps are a double tap, which frames a well), *The plate is on: go on*, a wait for *In focus: go on* (the recipe turns to the map objective and drives to the first well), *Live*, a new frame, *Enlarge* and a wait for its `bk-active` class, then the **mouse wheel** over the frame's middle. The photograph is the frame over the window with the Z row and *Lock the autofocus* under it. `summary.txt` says `canvas enlarged:`, `screen px per camera px after the wheel:` (the frame's width on screen over its camera pixels shown, from the image's ranges), whether **Z +1** and **Lock the autofocus** are wholly in the window, then after two new frames `screen px per camera px after two new frames:` and **`wheel zoom kept across two new frames:`** (`yes`, `NO` or `?`). After the photograph: *Reduce*, *Lock the autofocus*, a **poll** until the strip reads `autofocus locked` (Live runs, so the lock is handed to the live worker and *In focus: go on* is not disabled meanwhile: pressed at once, it ended Live, dropped the engage and the recipe refused the answer, #1045's review; no poll on `demo-zeiss`, `ONE_SHOT_STANDS`, whose one-shot autofocus never reads locked and whose press is refused at once; on `demo-sample-rough` the first lock does not come, so this state leaves the lock to `tool-lock-refused`, `FIRST_LOCK_REFUSED_STANDS`, #1070), *In focus: go on*, and a poll until the question of the second well's plane is drawn (the walk's B3: the card's headline starts `Check the focus in B3 at`), which `tool-ask-plane` photographs and answers | `demo-sample`, after `stand-failed-620`, with or without `--no-results`; on `demo` named `not reached` (no sample); on `demo-zeiss` named `not reached`, `NEEDS_REFUSED` (the recipe is refused before its first step: `tool-lacks` photographs the card) |
| `tool-lock-refused` | goes on from `tool-focus-enlarged` (#1169): *Lock the autofocus* pressed, a **poll** until the warning line says `autofocus did not lock; it is off` (the rough stand's first lock, `FIRST_LOCK_REFUSED_STANDS`), then at 1280 x 800 and at **1280 x 620** whether **Live**, **Z +1** and **Lock the autofocus** are wholly in the window: `summary.txt` says `warning line:` and `<button> in the window at 1280 x <height>:`. The photograph is at 620: the header's strip on three lines (the refused STOP), the warning line, and the frame **27 px shorter** so that the row under it stays in the window. After it the viewport goes back, *Lock the autofocus* is pressed again, a poll until the strip reads `autofocus locked` (a walk that needs a second press reads the warning line, never the strip's `autofocus off`), *In focus: go on* and a poll for the plane question | `demo-sample-rough` only; on `demo-sample` named `not reached`, `LOCK_COMES` (its first lock comes), on `demo-zeiss` and `demo-zeiss-rough` `NEEDS_REFUSED` |
| `tool-ask-plane` | goes on from `tool-focus-enlarged` (m5 §30.15 D98 to D100, D107, D108, #1042): B3's plane question, drawn when the recipe has measured it at B2's offset, **before it is answered**. The viewport goes to **1280 x 620** and the state reads the header's **state chip** (`smc is waiting for you`, amber), the **request card** line by line (the headline `Check the focus in B3 at <map objective>`, the numbered steps, `Press "In focus: go on" ...`, the `Why:` line) and both buttons (*In focus: go on*, *Focus B2 again*, the other-well button of that question). `summary.txt` says `chip:`, `card:`, `In focus: go on:`, `Focus B2 again:` and for STOP, the chip, the card, both buttons, the two maps, the frame, **Z +1** and **Lock the autofocus** whether each is wholly in the 620 px window: the card, its buttons and the maps must lie in it with no scroll (measured 2026-12-17, macOS: the card's panel y 44 to 163, the two buttons y 168 to 216, the maps y 330 to 535 and the Z row y 560 to 592 of 620). After the photograph the viewport goes back and *In focus: go on* answers the question, so that the scan follows. A recipe that ended before the question draws *Try again*: the state is **not reached**, with the ended screen's words, and the PNG written is `tool-ask-plane-FAILED.png` | `demo-sample`, second of the first tool server; on `demo-zeiss` named `not reached`, `NEEDS_REFUSED` |
| `tool-going-scan` | goes on from `tool-ask-plane`: the going screen while the recipe registers the plate and scans the focus map, a **poll** of the page's texts (never a delay, FM-162) until the working panel's words read `<n> of 72: <frame> (<m:ss> so far)` with `n` at least 10 and the image's title begins with `scan`, within `TOOL_SCAN_TIMEOUT_S` (240 s). The photograph: the two halves, the whole plate and the zoom on the left with the **imaged fields** green and the cross over the stage's well (`over B3`), the scan's last frame on the right. `summary.txt` says `note:`, `image title:` and `zoom map ranges:`. The zoom's ranges are read after a short rest (`TOOL_SHORT_SETTLE_MS`): the note and the zoom's reframing come from one tick of the server and the browser applies the reframing after it has drawn the note. After the photograph the screen is **read at 1280 x 620** while the scan goes (a second photograph of a scan of about seven seconds cannot be taken): `Whole plate buttons:` (one), `at 1280 x 620 the note:` and `at 1280 x 620:` for the header's STOP, *Whole plate*, *Enlarge*, the two maps and the image, each wholly in the window or not; then the viewport is put back and the header's **STOP** halts the simulated stand (`tool-well-mosaic` goes on from it) | `demo-sample`, third of the first tool server; on `demo-zeiss` named `not reached`, `NEEDS_REFUSED` |
| `tool-well-mosaic` | goes on from `tool-going-scan` (m5 §30.11 D49, #927): the STOP left the tool on its ended screen, so **Resume** then **Try again** (the map's scan continues from its checkpoint, which is the stop and resume path of D48), then a **poll** of what the page draws (never a delay, FM-162) until *In focus: go on* is drawn and the *Frames / Well* radio reads `Well`, within `TOOL_SCAN_TIMEOUT_S` (the recipe has turned to the scan objective and asks its focus, version 9's `focus-scan`, so the well is on the right half beside the focus screen: #988, m5 §30.14 D77); the ended screen again is a failure said with its words. The photograph: the well on the right half whole, its fields placed on the dark grey of the pixels no frame reached, the radio and the well select (`B3, B2`) over it, the scale bar. `summary.txt` says `right view:`, `well select:`, `image title:`, `picture sent:` (2000 px wide once finished) and **`picture in view:`** (`yes`, `NO` or `?`: the figure's ranges hold the whole picture; the wheel zoom of `tool-focus-enlarged` is still on the figure when the state starts, and a `NO` here is that zoom over the well: FM-330). After the photograph the picture is clicked from its middle until a field opens its frame whole (`click <n> opened:`, `the field's frame in view:`), *Back to the well* is pressed (`after Back to the well:`, `the well in view after Back to the well:`). No STOP: the recipe waits at the question of the scan objective's focus, which the next state answers before it photographs the choice of the fields (the drive presses the STOP once, after the server's last state) | `demo-sample`, fourth of the first tool server; on `demo-zeiss` named `not reached`, `NEEDS_REFUSED` |
| `tool-going-offline` | goes on from `tool-well-mosaic` (m5 §30.15 D103, D108, #1042): *In focus: go on* **pressed** to answer the question of the scan objective's focus (version 9's `focus-scan`; on `demo-sample-rough` after *Z +1* ten times, `FORTY_SHALLOW_STANDS`, and the same before `tool-choice`'s own press), then a **poll** (never a delay, FM-162) until the going screen of the **fields' step** says `The stand does not move: smc is working on what it already measured.` and its title names `fields and their route` (`route` takes about 11 s on the demo). The photograph is the **working panel**: the recipe's line, the still line, the progress bar (indeterminate: `value=-1`) and the words with the time it has run, under the blue `smc is working` chip, and no button. `summary.txt` says `chip:`, `panel:` (the lines, joined by ` \| `) and, after the photograph, `panel a tick later:` (the lines again: a step that ended meanwhile leaves none and says `none`) | `demo-sample`, fifth of the first tool server; on `demo-zeiss` named `not reached`, `NEEDS_REFUSED` |
| `tool-choice` | goes on from `tool-well-mosaic` (m5 §34 D13, #947): *In focus: go on* **pressed only if the page still draws it** (`tool-going-offline` answered the scan objective's focus question, version 9's `focus-scan`, m5 §30.14 D77, #988), then a **poll** (never a delay, FM-162) until the question of the fields is drawn: *Save the list for NIS-Elements* drawn and enabled and the counts line `At <band> um: <n> fields holding <n> objects in <n> wells` on the page, within `TOOL_SCAN_TIMEOUT_S` (the recipe checks the 40x's calibration, measures the plate's shift, finds the objects and chooses the fields: about two minutes on the demo); the ended screen again is a failure said with its words. The photograph: the narrow left column (the question, *Save the list*, the band's box with 800, *Choose again*, the band's line `In use: 800 um, measured on ...`, the counts, the shift's line) and the well on the right, **as tall as the figure's frame**, with its four layers (the orange band along the wall, the cyan objects, the green fields, the yellow route) over the mosaic. `summary.txt` says `counts:`, `band in use:`, `band typed:`, `well select:` (every well with its counts), `figure title:`, `figure inner:`, **`picture fills the inner height:`** (`yes (drawn 620 x 620 px in an inner frame 885 x 620 px)`: the drawn size is the picture's extent over the ranges' span; `NO` with the numbers when the height is not within 2 px of the frame's, or when the picture is stretched, which one padded range alone does: 564 x 620) and `shift:` (`... the list adds the shift measured on this plate, (+0.0, +0.0) um, ...`, never a `-0.0`) | `demo-sample`, fourth of the first tool server; on `demo-zeiss` named `not reached`, `NEEDS_REFUSED` |
| `tool-choice-band` | goes on from `tool-choice` (m5 §34 D13): **1500** typed in the band's box with `fill` (no Enter) and *Choose again* **pressed as a hand does** (`page.mouse.move`, `down`, a rest of `TOOL_PRESS_MS`, `up`), never with `click()`: the typed number reaches the server when the press takes the box's focus, and a button drawn disabled at that moment swallows the click, which is how this state's first run found the lost first click (FM-345). Then a poll until the counts line reads `At 1500 um:` and *Save* is enabled again (a second choice: about 10 s on the demo). The photograph: the same screen at the new band (`In use: 1500 um, changed from the stand's 800 um`, the orange ring wider, no field with a corner in it). `summary.txt` says the same keys as `tool-choice`. The fields stay the same ones on the demo at 1500 um (the demo's cells lie in the middle of its wells: the walks of `tests/test_tool_choice_demo.py` show fewer fields at 2500 um) | `demo-sample`, seventh of the first tool server; on `demo-zeiss` named `not reached`, `NEEDS_REFUSED` |
| `tool-shift` | goes on from the choice screen that `tool-choice-band` leaves (it needs `tool-choice`; m5 §37 D9, #1056): the choice screen's **second view**. *The shift* is **pressed** once the switch is drawn (a poll, never a delay, FM-162: the switch is there when the record the recipe measured has a shift from the texture; one that is not drawn within `TOOL_DRY_TIMEOUT_S` is a failure said with the page's shift line), then a **poll** until the figure's title is the picture's, `... (magenta) and ... (green), shift (+16.2, -40.0) um applied` (`nothing to overlay` is a failure said with the edge's words). Then **another edge** with a shift is picked in the edge select (the only way to a well's other edges), its picture waited for by the well and side its title names, and the first picked again, so that the photograph and `tool-shift-620` are of the same edge (`summary.txt` says `another edge:`, `its title:` and `its words:`; a select that offers no other fails the state, #1154). The photograph: the image's bar with the switch (*The shift* shown), the **edge select** (the first edge with a shift, `B2 +Y (wall at the top): +16.2, -40.0 um`) and the **toggle** (*With the shift*), the two frames of that edge overlaid in magenta and green on the neutral grey of the pixels only one frame holds, the legend, the hint and the edge's words under it, and the choice's left column unchanged (*Save the list*, the band, *Choose again*, the list's own shift line). `summary.txt` says `switch:`, `edge select:` (the four edges of B2 and B3 with their shifts), `toggle:`, `figure title:`, `legend:`, `edge words:` (the shift, the match as `2.8 times the next (1.5 asked)`, the correlation, and how far the list's own shift lies from this edge's), `hint:`, `picture drawn:`, **`picture fills the inner height:`** and `figure inner:`, `shift:` (the list's line), and for each part (STOP, the left column's three, the switch, the select, the toggle, the picture and the three lines) whether it lies **wholly in the window**: a `NO` is the layout regression `SHIFT_ROOM_BELOW_PX` keeps away. Without a shift to apply (the repository's profile has none: the scan server serves a copy, above) the switch is not drawn and the state fails with that line | `demo-sample`, eighth of the first tool server; on `demo-zeiss` named `not reached`, `NEEDS_REFUSED` |
| `tool-shift-620` | goes on from `tool-shift`, on the same screen (it needs `tool-choice` too; m5 §37 D9): the same view at the **stand's 1280 x 620 window**, with *Without the shift* pressed. *The shift* is pressed first when the previous state did not leave it so, then the viewport **shrinks** (so that the view is laid out short and never resized under the photograph; the box is `calc(100vh - 210px)` high there, `SHIFT_ROOM_BELOW_PX` less than the fields' view's), the toggle's second button is pressed, a poll waits for the title `... as the stage read them, no shift applied`, and the mouse rests by the corner. The photograph: the same screen with each wall band **a magenta one and a green one side by side** where the shifted picture's coincide. `summary.txt` says the same keys as `tool-shift`, each part against the 620 px window. The viewport is put back after the state (and at once when the state fails) | `demo-sample`, ninth of the first tool server; on `demo-zeiss` named `not reached`, `NEEDS_REFUSED` |
| `tool-edit` | goes on from the choice screen (it needs `tool-choice`; m5 §36 D15, #1074): the **field editor at the 40x**. *The fields* is pressed first when the shift's states left the second view up, then *Look at the fields at the 40x*; a **poll** (every `TOOL_EDIT_POLL_MS`, never a delay, FM-162) waits for the frame's title to name a field (`B2_r000, field 1 of 14 in B2: as proposed`), then **`N` is pressed six times** with Playwright's keyboard, a rest of `TOOL_SHORT_SETTLE_MS` before each (a key while a field still goes is dropped, D9), each timed from the press to the title naming the next field (`P` at the list's last field). Then **`L`**, a wait for the frame's title `...; Live: L ends it` and for the light line `Light: Live takes one frame after another` (what the sample is lit by while the operator focuses, #1154), **`L` again** (`; Live ended`), **`T`** (the field's frame again), and a **small wheel notch in and one out over the well's picture** (`TOOL_MAP_WHEEL_DELTA`, so that it is left within 1 % of where it was for the photograph and for the states after), whose toolbar is hidden (its x range, read through BokehJS, narrows and widens; a wheel that does nothing fails the state). The photograph: the editor's column (the card `Look at each field at the 40x`, then *Save the list for NIS-Elements* in the blue and *Back to the band*, then the well's picture with the fields and the stage, no Bokeh toolbar and no scale bar, as high as the window leaves between 150 and 340 px, the field's line, the eight buttons in two rows of four, the problems' line, the step as three buttons with its words on their left, and the time, light and focus lines in small grey, m5 §38 D3.4 and §39) and the 40x frame on the right with *Others* and *Allowed*. `summary.txt` says `first field:` (the title and the seconds from the press), **`key to image in the browser:`** (the first press cold, then the median of the five others warm: D15's figures), `each press:`, `L: Live:`, `light line under Live:`, `L: Live ended:`, `T: the field's frame:`, `wheel over the well's picture, x range:`, `frame title:`, `card:` (the card's headline, the keys and the press, joined by ` | ` and ` / `), `field line:`, `problems line:`, `time line:` (the server's own key to image), `light line:`, `focus line:`, and for each part whether it lies wholly in the window | `demo-sample`, tenth of the first tool server; on `demo-zeiss` named `not reached`, `NEEDS_REFUSED` |
| `tool-edit-cells` | goes on from `tool-edit` (m5 §41 D11, #1075): the **cell classes** of a 40x frame, from the fake model server of the scan server (`ui_snap_dark.py serve` answers the model's calls with `DarkCellsDetector`, the blob detector over the inverted frame, so that no torch is needed). `N` (`P` at the list's last field) until the frame has boxes, then `C`, a **click on a box**, a **click off every box** (its screen point read through BokehJS, as `tool-edit-moved`'s), `V`, and `C` again so that the mode is off for the next state. `summary.txt` says `field walked to:`, **`image to boxes in the browser:`**, the cells line after each step (`the model's:`, `in the mode:`, `after a click on a box:`, `after a click off every box:`, `after V:`, `mode off:`), `boxes:` (their texts), **`title after the clicks: unchanged`** (a click in the mode never moves the field; one that does fails the state), then the same lines as `tool-edit`. A model that gives no classes is a state **not reached**, with the line's words. A box at the frame's top edge has its class text above the picture, where it is cut off: read the line, not only the picture | `demo-sample`, `demo-sample-rough`, eleventh of the first tool server; on `demo-zeiss` named `not reached`, `NEEDS_REFUSED` |
| `tool-edit-moved` | goes on from `tool-edit` (m5 §36 D15): `N`, a **click 60 camera pixels right of the frame's centre** (its screen point read through BokehJS: the frame's centre plus 60 times `dw` over the width sent), a poll for the title's `moved by (...)`, `D` (the field deleted, the next one shown), `A` (a field added where the stage is, beside the one `D` went to: an **overlap**, drawn red), then `P` until the title says `field 1 of`; last the step's button `50 um` is clicked, `ArrowRight` pressed **while that button has the focus** (a focused select swallowed the arrows: only a browser has a focus, FM-161), then `Z` and `10 um` put the field and the step back. `summary.txt` says the title after each step (`N:`, `click:`, `D:`, `A:`, `P to the first:`, **`arrow after the step:`**, which says `moved by (...)` **50 um long**: a move by 10 um, the default step, fails the state, since the click on the button did not reach the server), then the same lines as `tool-edit`; the problems' line names the overlap | `demo-sample`, twelfth of the first tool server; on `demo-zeiss` named `not reached`, `NEEDS_REFUSED` |
| `tool-edit-620` | goes on from `tool-edit`: the editor as `tool-edit-moved` left it, at the **stand's 1280 x 620 window**, the mouse by the corner. `summary.txt` says the same lines and each part against the 620 px window: D15 asks that the time line be reachable, #1072 that the card, *Save the list for NIS-Elements* and *Back to the band*, now first in the column, read `yes` here (Save lay at y 813 and *Back* at y 871 of 800 before), and #1150 (m5 §39) that the eight buttons, the problems' line, the step's words and the step's `50 um` button (the buttons end lower than the words beside them) read `yes` too (the time, light and focus lines stay a scroll away). The viewport is put back after the state (and at once when it fails) | `demo-sample`, last of the first tool server; on `demo-zeiss` named `not reached`, `NEEDS_REFUSED` |
| `tool-closed` | the operator's tool on the **dry-run tool server**, at 1280 x 800, as it opens (m5 §30.2 D11, #859): the strip `demo-sample \| not connected \| DRY RUN`, the lead *Connect the stand to begin*, the one button *Connect the stand*, the *Plate* list, *Clear the wells*, *Whole plate*, the large map and `No well chosen yet.`. Nothing is clicked. `summary.txt` says `button: Connect the stand (enabled)` and for the header's STOP, the button and the map whether each is wholly inside the page | `demo-sample`, `demo-zeiss`; on `demo` named `not reached`, `LACKS_AT_THE_START` (the page opens on the card, which has no *Connect the stand* to press) |
| `tool-closed-short` | the same page at **1280 x 620**, the height of the owner's walk (m5 §17.2 D12), the viewport back to the run's after the photograph. The lead and the button are inside; the map's box runs under the fold (`on screen: map: NO`, y 314 to 644 of 620 measured 2026-12-17 under #1042, with the state chip and the request card above it; y 228 to 668 before), which is what the photograph shows: its first rows only | `demo-sample`, `demo-zeiss`; on `demo` named `not reached`, `LACKS_AT_THE_START` (the page opens on the card, which has no *Connect the stand* to press) |
| `tool-recipe` | goes on from the page as it opens (timelapse D35, D36, #861): the plate screen's **Recipe** select (`smc-tool-recipe`, over the *Plate* list) with the time-lapse recipe chosen (`From the plate to a tracked time-lapse`), read back after a rest for the server: a choice the server refuses puts the select back to the recipe it holds, and the state fails with both names. `summary.txt` says `recipe options:` (the two titles) and `recipe shown:`, then the button. The state **chooses the first recipe again after its photograph**, so that `tool-wells` and every state after it walk `plate-to-nis` as before. The select is a Panel widget in a shadow root: it is read through the locator, never `document.querySelector` (the first run of #861 timed out on that) | `demo-sample`, `demo-zeiss`; on `demo` named `not reached`, `LACKS_AT_THE_START` (the page opens on the card, which has no *Connect the stand* to press) |
| `tool-lacks` | what the tool says of a stand that lacks something a recipe needs (m5 §35 D6, D9, #868), at 1280 x 800, on the dry-run server: *Connect the stand* is pressed when the page draws it (the lacks of a stand's own devices are judged on the **held** stand, so the first press connects and judges; the lacks of its profile are judged at once, and on `demo` the page opens on the card), then a wait for the card's headline, `<recipe's title> cannot run on this stand`. The photograph: the state chip, the card (the headline, one numbered line per lack, the closing step `Choose "<title>" in the Recipe list` when the stand can run **another** recipe, m5 §38 D3.5, `Why: Choose another recipe in the list, or ask an expert to complete the stand: nothing of this recipe has run.`), **no button**, the *Recipe* select still offered (a lack of one recipe is not a lack of the other) and the map. `summary.txt` says `lacks card:` (the card's lines, joined by ` \| ` and ` / `), `button: none`, `recipe select: shown` and for STOP, the chip, the panel, the headline, the select and the map whether each is wholly inside the page. Measured 2026-12-18 on `demo-zeiss` (one lack: `No autofocus that holds focus`, the autofocus device of a stand whose Definite Focus 2 holds one shot at a time) and on `demo` (three: `No map objective`, `No scan objective`, `No position of the plate holder`). The press that is refused no longer writes the same words in red above the card (`Run the recipe: ...`, #1072's F5): the card is the only place they are, and a red line on this state is a finding. On `demo-zeiss` the closing step names the time-lapse recipe, which that stand can run | `demo-sample` reaches nothing to photograph and says `demo-sample lacks nothing the recipe needs` (`NOTHING_LACKS`); reached on `demo-zeiss` and `demo` |
| `tool-wells` | goes on from the page as it opens: *Connect the stand*, a wait for *The plate is on: go on*, `96-well` in the *Plate* list, **B5 and C5 tapped** on the large map (each point placed through BokehJS, a settling pause before each tap and a wait for the wells line to name the well: two quick taps are a double tap, which frames a well), and the **mouse moved off the map** (a hover tooltip over the last well hides its ring). The lead says what to do (*Choose the plate, put it on the stage with A1 at the back left and click the wells to scan; the recipe then turns to ...*), the button reads *The plate is on: go on*, the two wells are ringed in blue and the line under the map says `Wells chosen: B5, C5`. A state of the dry-run server needs no wait longer than `TOOL_DRY_TIMEOUT_S` (30 s): the stage does not move | `demo-sample`; on `demo-zeiss` and `demo` named `not reached`, `NEEDS_REFUSED` |
| `tool-folder-refused` | goes on from `tool-wells`, on the plate screen (m5 §33 D13, #950): the **folder row** (the text input labelled `Folder for this plate's files, on this PC`, and *Use this folder*) and the line under it. It types **the stand's own data folder** (the one the seeded calibration lives in) **without Enter**, as an operator does, so that the text that reaches the server is the input's `value_input`, and presses *Use this folder*. The folder holds files, so the check refuses it: a **red** line (`<folder> already holds files: a plate is written in a folder of its own. Type a new folder, for example <folder>/plate-<day>-1.`), the folder in use unchanged, *The plate is on: go on* still enabled, and no `run.json` made in the folder typed. `summary.txt` says `typed:`, `folder line:` (whole), `run.json made in it: no`, `button:`, `folder row:` (the text the row shows after the press), `Use this folder button:`, `suggestion button:` (the light button `Use plate-<day>-1` that the refusal draws under the line, m5 §38 D3.3, #1072's F4) and, for STOP, the row, *Use this folder*, the line, the plate's button and the map, whether each is wholly inside the page. Read the line's colour in the PNG. **After the photograph the state presses the suggestion button** through the browser (FM-161: a handler that works on a direct call can still fail in a session): it waits for the line of a folder used that names the suggestion and for `<folder>/plate-<day>-1/run.json` (FM-162), then `summary.txt` adds `suggestion pressed:` and `suggestion button after:` (`not on the page`). A refusal that draws no button is a state **not reached**: the walk cannot press what the page does not draw | `demo-sample`; on `demo-zeiss` and `demo` named `not reached`, `NEEDS_REFUSED` |
| `tool-folder-used` | goes on from `tool-wells`, after the refusal: a **new** folder inside the run folder (`plate-folder-used`) typed without Enter and used. The line turns to the neutral colour (`This plate's files go to <folder>. <n> GB free.`: the disk's free space, from the nearest folder that exists), the row shows the folder, *Use this folder* is disabled (nothing left to apply), and the plate's document is made **there** (a wait for `<folder>/run.json`, never a delay: FM-162): the document switches with the folder, the wells stay chosen, so `tool-focus` goes on in the new folder. `summary.txt` says the same keys as the refusal (without its two suggestion readings, and `suggestion button:` is `not on the page`), with `run.json made in it: yes`. It waits for the line that names **its own** folder: the suggestion's line, left by the state before, names another. **The colour is the thing to read**: the line after a refusal is red and the next success line must not be (a Bokeh browser keeps an inline style whose key the server dropped, so the page sets the colour on every call: `_NEUTRAL = "inherit"`, found by this state's first run, FM-161's class) | `demo-sample`; on `demo-zeiss` and `demo` named `not reached`, `NEEDS_REFUSED` |
| `tool-focus` | goes on from `tool-wells`: *The plate is on: go on*, a poll of the page's own texts until *In focus: go on* is drawn, *Live* and a wait for a new frame, the mouse moved off. The two halves: the lead, the button, one *Whole plate*, then the whole plate and the zoom side by side on the left (B5 ringed), the frame on the right with *Enlarge*, *Live*, *End Live*, the Z buttons and *Lock the autofocus* under it. A dry run's frame is **noise** (the stage does not move: `512x512 uint16, exposure 10 ms, min 649, max 950`): it shows that a frame is drawn, not what cells look like. `summary.txt` says `image title:`, `button:`, `Whole plate buttons:` (the number the screen draws: one) and for the header's STOP, the button, *Whole plate*, *Enlarge*, the three **drawn** figures (`whole plate`, `zoom`, `image`), **Z +1** and **Lock the autofocus** whether each is wholly inside the page. Measured 2026-12-09, macOS, before #911, at 1280 x 800: the zoom's box ran y 515 to 815 of 800 (`zoom: NO`, its lower part was below the fold) | `demo-sample`; on `demo-zeiss` and `demo` named `not reached`, `NEEDS_REFUSED` |
| `tool-focus-short` | goes on from `tool-focus`: the same screen at **1280 x 620**, the stand's height (m5 §30.9 D27, #911), Live still going, the viewport back to the run's after the photograph. The parts and the facts are `tool-focus`'s: every one of them is to read `yes` at this height. Before #911 the two maps and the button ended 195 px under it | `demo-sample`; on `demo-zeiss` and `demo` named `not reached`, `NEEDS_REFUSED` |
| `tool-focus-condenser` | goes on from `tool-focus` (m5 §31 D12, #745): the same screen at **1280 x 620** again, in which the focus screen's condenser row (*Condenser*, a select, *Set condenser*) is read: a position other than the one the select shows is picked, *Set condenser* is pressed, and the page is polled until the line under the row reads `condenser set: [dry-run] would set the condenser to '<chosen>'` (never a delay: FM-162); the viewport goes back to the run's after the photograph. `summary.txt` says `condenser pick:` (the position chosen over the one shown, and what the select shows after: the pick stays, since a dry run changes no reading), `condenser line:` (the line whole), `strip condenser:` (the strip's condenser part before and after, and `unchanged: yes`), the parts `condenser select`, *Set condenser*, `condenser line`, `whole plate` and `zoom` wholly in the window or not, and the `button:` and `Whole plate buttons:` facts of the focus screen. The row, the button, the line and the two maps must read `yes` together: the line takes its height only once it holds a text. A stand whose focus screen draws no select, or one with a single position, is a state **not reached**, named | `demo-sample`; on `demo-zeiss` and `demo` named `not reached`, `NEEDS_REFUSED`; a stand without a condenser select is named with its reason |
| `tool-dry-end` | goes on from `tool-focus`: *In focus: go on* (the tool ends Live itself) and a poll until the recipe's own done line, which says what a dry run leaves to the stand (`A dry run ends after the focus map: it takes no frame, so the map, the ... scan, the cells, the route and the list need the stand`; about 1.5 s). The page is the strip, that one sentence (it ends with a full stop), a second line `Written to <the folder>` (the full path of where the plate's files went: the folder `tool-folder-used` chose, m5 §33 D9, #950) and the done screen's own button *Start a new plate*, no other. `summary.txt` says `done line:`, `button:` (`Start a new plate (enabled), the done screen's own button, not the recipe's`: the tool has no recipe button on this screen, and the line says that the one it reads is the screen's own, #910), `written line:` and for STOP, the line, the written line and *Start a new plate* whether each is inside the page. A recipe that ends on its ended screen (*Try again*) first is a state **not reached**, with the screen's words (a calibration that was not kept, a profile with no objectives) | `demo-sample`, last; on `demo-zeiss` and `demo` named `not reached`, `NEEDS_REFUSED` |
| `tool-lapse-plate` | on the **third server** (timelapse §4.9 D83, #1233), at **1280 x 620**, before anything is answered: the time-lapse recipe chosen, *Connect the stand*, and a wait for the card's headline, `Before the plate goes on, turn the objective once`, which the page says while the frame of Z is in doubt. The photograph: the card with the turn's two steps before the question's three, the button and the top of the map. `summary.txt` says `card:`, `The plate is on: go on:` (disabled until the wells are clicked), **`The plate is on: go on in the window:`** (it must be `yes`: the card is two steps taller than `tool-wells`') and the parts (the map ends below the window at this height, by design) | `demo-zeiss-rough` only (`Z_IN_DOUBT_STANDS`), first of the third server; on `demo-sample` and `demo-zeiss` named `not reached`, `Z_IS_SET`; on `demo`, `NO_SAMPLE_TO_REGISTER` |
| `tool-lapse-focus` | on the **third server** (timelapse §4.6 D72, #1144), at 1280 x 800: the time-lapse recipe chosen, *Connect the stand*, `96-well` and **B2 and B3 tapped**, *The plate is on: go on*, then the focus question photographed **before any press**: the card (`Focus on the cells in B2 at <objective>`; on a stand of `ONE_SHOT_STANDS` the focus by eye), *In focus: go on* and the image. `summary.txt` says `card:`, `In focus: go on:` and for STOP, the chip, the panel, the button and the image whether each is wholly inside the page | `demo-sample`, `demo-zeiss`, first of the third server (after `tool-lapse-plate` on `demo-zeiss-rough`, which has connected already); on `demo` named `not reached`, `NO_SAMPLE_TO_REGISTER` |
| `tool-lapse-going` | goes on from `tool-lapse-focus`: it answers the focus (on `demo-sample` the lock, *In focus: go on* and the plane of B3; on `demo-zeiss` *In focus: go on*), then a **poll** (never a delay, FM-162) until the going screen is drawn and the image's title begins with `scan`, so that the scan is caught while it goes; the marks question or the ended screen first is a state **not reached**. The photograph: the working panel with its progress words, the whole plate and the zoom, the scan's last frame. `summary.txt` says `note:`, `image title:`, `note after:` (a tick later) and for STOP, the chip, the panel and the image whether each is wholly inside the page | `demo-sample`, `demo-zeiss`, after `tool-lapse-focus` |
| `tool-halted` | goes on from `tool-lapse-going`, at once, on the same third server (m5 §45 D3, D4, #1204): the header's **STOP** is pressed while the wells' scan runs (13 s on `demo-zeiss`, 26 s for the two wells on `demo-sample-rough`, so the STOP lands in the first well), then a **poll** (FM-162) until the ended screen draws *Try again*. The photograph: the chip *smc stopped*, *Resume* beside STOP, and the card *STOP was pressed* over the button. `summary.txt` says `halted card:` (the card's lines), and after the photograph `after try again:` (the chip and the scan's count, not above the one before, since the first well is scanned again) and `warning line:`, **which must read `none`**. A scan that ended before the STOP is said (`halted card: the scan ended before it was read`) and nothing is pressed. The parts: STOP, the chip, the panel and *Try again* | `demo-sample`, `demo-zeiss`, after `tool-lapse-going`; on `demo` named `not reached`, `NO_SAMPLE_TO_REGISTER` |
| `tool-marks` | goes on from `tool-halted`, on the same third server (timelapse D27, D28, D36, #861): the map's scan waited for, then a **poll** (never a delay, FM-162) until the well select of the mosaic is drawn and the question `Click each object to follow` is on the page, within `TOOL_SCAN_TIMEOUT_S`. The well select picks B2 and a click on the picture, then B3 and a click: each click is a settle apart and tried at a few offsets from the picture's middle (a field is not under every point) until the status line reads `<well>_1 marked at ...`. The photograph: *Chosen: go on*, the row of *Drive*, *Previous (P)* and *Next (N)*, the keys line, the status line, the sheet's cards in the left column and the mosaic with its circle beside them; the maps come last and are under the window when the sheet is long (`whole plate: NO`, timelapse §4.6 D64). The parts: STOP, the button, the well select (in plate order, `B2, B3`), the whole plate, the picture and the sheet's **first card**. `summary.txt` says `image figure inner:` (the picture's frame in pixels). **On `demo-zeiss`** (`ONE_SHOT_STANDS`, timelapse §4.3 D44, #1067) the walk is shorter: after *The plate is on: go on* the recipe asks the **focus by eye** (no *Lock the autofocus* beside *Live*), so the state waits for *In focus: go on*, presses it once (no lock, no plane of B3: the second well's plane is not asked) and the wells are scanned at that focus (`autofocus=off`); the click that placed each well's mark is kept (`Stand.mark_taps`) for `tool-mark-driven`. **On `demo-zeiss-rough`** (`FINDS_PLATE_STANDS`, m1 §8 D24) the recipe first asks for the plate to be found, its XY having restarted: the walk waits for *Back*, picks `5000 µm` in the arrows' step list, presses *Left* four times and *Back* three times, 2000 ms after each, and answers *The well is there: go on*, then goes on as on `demo-zeiss`. **Also on `demo-zeiss`, where the wells hold embryos** (`embryos_per_well = 3`, timelapse §4.4 D50, #1068), the state clicks **no mark**: the recipe's `proposals` step finds the objects of each well on its stitched picture (`well-objects`), so the state polls (FM-162) until the sheet holds a card of each well (the cards are found by the words of their checkbox, `B2_1: image it`, with Playwright's text engine: a Panel checkbox is no label and its text is in a shadow root, so `get_by_label` and `inner_text` found none) and reads `proposals (cards in the sheet)` and `line over the sheet` (`0 of 6 ticked`). The photograph is the screen as the operator first sees it: the proposals circled in **amber** on the mosaic (not ticked), the sheet of cards in the left column, the button disabled with `Tick at least one object to image` for its hint. The tool has no preset control, so the walk serves a profile copy with the preset's scan pair (`embryo_profile`) | `demo-sample`, `demo-zeiss` (#1067, #1068); on `demo` named `not reached`, `NO_SAMPLE_TO_REGISTER` |
| `tool-marks-620` | goes on from `tool-marks` (timelapse §4.6 D72, #1144): the window goes to **1280 x 620** and the **page is loaded again**, so that the picture is drawn for that height, then back to 800 and loaded again after the readings. The photograph: the same screen at the stand's height, the picture and the first card inside the window. `summary.txt` says the parts of `tool-marks` against 620 and `image figure inner:`; a plate list of wells keeps plate order after the reload | `demo-sample`, `demo-zeiss`, after `tool-marks`; on `demo` named `not reached`, `NO_SAMPLE_TO_REGISTER` |
| `tool-mark-visited` | goes on from `tool-marks`, on the same third server (timelapse §4.4 D52, D53, #1068): the first card of each well is **ticked** where it is not yet (a click on the card's checkbox, `input[type=checkbox]`, then a poll for the line over the sheet to change), *Next (N)* is pressed and a poll waits for the status line `B2_1: 1 of 6, to image` (the stage went to the first object; a drive that ends done leaves no words of its own, timelapse §4.6 D69). On `demo-sample` the two clicked marks are ticked already and no box is pressed (`boxes ticked by the walk: 0`). The photograph: the first object's circle **cyan and bracketed** (`[B2_1]`) on the mosaic, the other two amber, the first card with the border of the current one, two boxes ticked, the line over the sheet `2 of 6 ticked`, the button enabled (blue). `summary.txt` says `boxes ticked by the walk:`, `line of the visit:`, `line over the sheet:` and the well select. The parts: STOP, *Next (N)*, the well select, the whole plate, the picture and the sheet's first card. Read it for the current object (the brackets and the border agree), the colours of the circles and the first card in the window | `demo-sample`, `demo-zeiss` (#1068), after `tool-marks`; on `demo` named `not reached`, `NO_SAMPLE_TO_REGISTER` |
| `tool-mark-keys` | goes on from `tool-mark-visited` (timelapse §4.6 D66, D68, D72, #1144): a card's **checkbox focused** (a click on a checkbox must not keep the keys), then `N`, the status line waited for until it names another object, `K`, until `<name> will be imaged`, `D`, until `<name> will not be imaged`, each a poll (FM-162) with the box focused again before the key. `summary.txt` says `line after N:`, `line after K:`, `line after D:` and the line over the sheet. The photograph: the object of the last key with its border, its box unticked, its circle amber. After it the walk reads where the current card stands (timelapse §4.8, #1185): the last card's *Go to*, `N` at the end with the sheet scrolled to the top, a new load of the page and `P` at 1280 x 620, each as `card after ...: in view (...)` or `OUT of view (...)` with the rows, and the well the select shows after the load (the current object's) | `demo-sample`, `demo-zeiss`, after `tool-mark-visited`; on `demo` named `not reached`, `NO_SAMPLE_TO_REGISTER` |
| `tool-mark-driven` | goes on from `tool-marks`, on the same third server (timelapse §4.3 D44, #1067): `Escape` is pressed from a focused card checkbox and the status line waited for until `press N to go to the first object` (no object is current, so that the line after the drive is this drive's), the well select goes back to B2, ***Drive* (a click on a mark moves the stage there)** is pressed and read armed (`bk-active`), a rest of `SETTLE_MS` for the server to take the toggle (the page says nothing when Drive is armed, so there is no line to wait for; a click that reaches the server first unmarks the mark as with Drive off, `B2_1 removed`: the first run of #1067 found it, and the state now fails at once on that line), and the click on the picture is made at **the same point that placed B2's mark** (kept by `tool-marks`), then a **poll** (never a delay, FM-162) until the status line says where the stage is, `B2_1: 1 of N, to image` (a drive that ended done leaves the line saying that, never a `Go to a mark done` with its `assumed:` words, timelapse §4.6 D69), and *Drive* has gone off again; a click that misses every mark leaves `Drive is on: click a mark to go to it` and fails the state at once, and a drive that ends stopped or failed fails it with the page's words. The photograph: the marks screen after the drive: *Drive* off, the well select on B2, the whole plate and the mosaic with B2's circle. `summary.txt` says `Drive after the press:` (`armed`), `Drive after the click:` (`disarmed`), `line after the click on B2's mark:` (the status line), the *Chosen: go on* button, `right view:`, `well select:`, `cards in the sheet:` and `line over the sheet:`. On `demo-zeiss` there is no kept click (the marks were proposed, not clicked), so the click is made on **the first circle of the mosaic**, at the place BokehJS draws it (`_first_spot_offset`, `spot_offset`). On `demo-zeiss-rough`, whose frame of Z is in doubt, the drive that asks for the Z it already reads is made without moving Z and the server's log says so (`Z was not moved: it already reads ...`). The parts: STOP, *Drive*, the well select, the whole plate and the picture. Read it for the line that says the stage went to the mark: that line and the picture are what an operator reads | `demo-sample`, `demo-zeiss` (#1067), after `tool-marks`; on `demo` named `not reached`, `NO_SAMPLE_TO_REGISTER` |
| `tool-lapse-imaging` | goes on from `tool-mark-visited` (an object ticked in each well), before `tool-lapse-end` (timelapse §4.10, #1073), at 1280 x 800: *Chosen: go on*, then a **poll** (never a delay, FM-162) until the progress line says a time point is going (`time point 1 of 3, B2_1, followed by the tracker synthetic`), so that the words an operator reads while it runs are photographed. A time-lapse that ended before it was read is no failure (D96): `note:` says `the time-lapse ended before it was read`, and `tool-lapse-end` still reads how it ended. `summary.txt` says `note:` and `note after:` (after the picture; `the time-lapse ended while it was photographed` when the done screen is up). Read it for the tracker's name and the position in the line. **On `demo-sample`** a whole walk's `tool-mark-keys` has dropped one of the two marks (`D`), and one object at `interval_s=0` is over in less than a second: expect the done screen in the PNG, the words in `note:`; read the picture on `demo-zeiss`, or with `--states tool-lapse-imaging` (both marks, still running) | `demo-sample`, `demo-zeiss`, after `tool-mark-visited`; on `demo-zeiss-rough` named `not reached`, `NO_LAPSE_IN_DOUBT` (no time-lapse starts while the frame of Z is in doubt); on `demo` named `not reached`, `NO_SAMPLE_TO_REGISTER` |
| `tool-lapse-end` | goes on from `tool-mark-visited` (an object ticked in each well), last of the third server, since the press leaves the marks screen (timelapse §4.9, #1233), at 1280 x 800: *Chosen: go on*, then a **poll** (never a delay, FM-162) until the press ended as it must on the stand. On `demo-sample` and `demo-zeiss` the time-lapse runs on the simulated stand and the photograph is its done screen (`chip: smc is done`); on `demo-zeiss-rough`, in doubt, it is the marks screen with the refusal in red over the card (`refusal: the time-lapse cannot start: smc cannot set the stand's height ...`), the objects still ticked. Any other end is a state not reached, with the page's words: a done screen in doubt is what #1233 was. `summary.txt` says `said:` (every line of the page past the strip), `Chosen: go on:` and `Start a new plate:`. Read it for an exception's class, a command or a profile key: there must be none | `demo-sample`, `demo-zeiss`, `demo-zeiss-rough`, last; on `demo` named `not reached`, `NO_SAMPLE_TO_REGISTER` |

The 11 dry-run tool states (`tool-closed` to `tool-dry-end`) are one page walked in order on one server:
a state that goes on from another (`tool-folder-refused`, `tool-folder-used` and `tool-focus` from `tool-wells`, `tool-focus-short`, `tool-focus-condenser` and `tool-dry-end` from `tool-focus`) is
named `not reached: needs <state>` when that one was not reached, and the others stand alone, so that a
failed `tool-closed-short` does not stop `tool-wells`. On `--stand demo` the seven that go on from *Connect the
stand* are named `not reached: the demo profile names no [recipe] objectives: ...`.

The calibration that `stand-620` seeds is the only one of the dry-run page's states that
comes from a run beside it other than the chain's: the page cannot measure, and the Stand screen
says a calibration's numbers (m5 §23.2) only from a record. The failed one needs no sample.

The four guided states register the plate from the sample themselves and read none of the
chain's results (`wells-timed` runs one `timing` of its own), so they are reached with
`--no-results` and after a chain that failed. On `--stand demo` they are named: `not
reached: the demo has no sample to register from`. On `--stand demo-zeiss` three are reached and
`wells-timed` is named (*Both demo stands*).

A state it cannot reach is **named, never skipped**: `<state>: not reached: <why>`,
on stdout and in `summary.txt`. It never clicks a tool's own Run button, Drive, STOP or
Resume. The buttons of the **guided screens** (*Register the plate*, *Lay out the fields*,
*Start the scan*, and the Results screen's *Run all that are left*) are clicked, on the
dry-run page only, by the four guided states (`wells-timed` clicks *Refresh* and *Lay out
the fields* again, and types in the scan's `autofocus` field; `scan-focus-map` types in its
`cell_focus` field and presses no button) and by `results-all`: each is a
run that moves nothing in a dry run. `turned` starts a run from the page too, its `plate-orientation`,
which moves nothing either.

**A scan in motion** (the progress bar, `Field n of 72`, *Elapsed* and *Left*, the green
fields growing) cannot be photographed on the dry-run page: its scan ends at once. It is a
**one-off browser session**, in the develop session's scratch directory, cited in its Report
and never committed: `demo-sample` served **without** `--dry-run` (a simulated stand, see
*Live mode* below for the check of the profile) on a scratch run folder, driven by Playwright
through the Plate, Wells and Scan screens, with PNGs taken while the scan runs (#445). Since #716
that scan **counts the cells as it goes** (the check is on by default off a dry run): photograph
it mid-scan (the `Cells as the scan goes:` lines under the progress, the pink dots on the map) and
after its `cells` (the strip's `; Count the cells done in ...`, the map's dots the cells file's).

**The Wells screen's note at the 40X** (*Lay out the fields* will use the 40X's own calibration, or
says that none has been made, m5 §18.6 D24 to D26, #617) is not a state either, and cannot be one
on this page (#658): it needs a plate registered **from its walls** under another objective than
the one in place. The dry-run page cannot turn the turret (a confirmed move, refused in a dry run),
a registration from walls is a tool run that needs three wall captures, and each `smc run` opens
its own simulated stage at the default objective, so no run beside the page registers at another
one. What is left is a record written by hand with another objective's label (a fabricated state)
or serving without `--dry-run`, which this skill's guard forbids and the owner decides. It stays a
**one-off browser session** like the offsets block's below: the 10X registered from walls, the page
served without `--dry-run` on a simulated stand, the turret turned to the 40X on the Stand screen;
the note with no document, then after *Calibrate the camera*, then *Lay out the fields* (#617's
Report has the numbers).

**The offsets block** (*Measure the offsets between objectives*, m5 §18, #382) is not one of the
states above and must not appear in them: the script serves `demo-sample` always with `--dry-run`,
the tool refuses a dry run, and the dry-run page's plate is registered from the sample's centres,
not from walls, so the block is **hidden** there (the regression to read in `summary.txt`). It is
checked in a **one-off browser session** of the same kind: a scratch copy of `demo-sample.toml`
with `[sample]` turned as m3 §20.1 (`rotation_deg`, `camera_rotation_deg`, `mirrored`) and
`objective_shift_um` set for the 10X, 20X and 40X (m3 §20.8); a scratch run folder holding
**only** `run.json`, with the 10X's calibration and `plate-walls` on A1, H12 and A12, built through
`run_plugin` (since #501 the page makes the other calibrations itself, m5 §18.6 D18: no document
of the 40X or the 20X is made beforehand); the page served **without** `--dry-run` on that profile
and folder, on a free port; and Playwright at 1280 x 800: the Stand screen with the turret turned
to the 40X (*Change objective*, confirmed), the note under *Calibrate the camera* that says where
its calibration goes (the 40X's own document `calibrations/position-1.json`, the plate's
calibration staying as it is, m5 §18.6 D19) and its *Command* disclosure (the routed call and the
note that the page makes the folder); the click, then `calibrations/position-1.json` made and
`run.json` byte-identical; the Plate screen's block offered with its lead and its list of
documents (empty, every objective `no calibration yet`) and the button naming the 40X; the list
after the click; the same for the 20X, and a second click at the 20X (`Calibrate the camera again
at ...` and its note); the field left empty, *Measure the offsets* and its confirmation, the block
while it measures (twice, so that `Objective in place` shows two turns; at the demo's default
10 mm/s a run takes about a minute), the card and the preview, the session typed, the write, the
written line and the profile file read. One more with a missing path typed and one with the
plate's own document, for the waits. The light of the demo has no switch (`is_on()` reads
`None`), so the refusal for a light that reads off (D20) is not walked: the tests hold it. The
dry-run states above still show the block **hidden** or off the screen: read the `offsets block:`
line of `summary.txt` (below). The PNGs are cited in the develop session's Report and never
committed.

**A chain in motion** (*Run all that are left* with a step running and the others waiting:
`Running now`, `after <step>`, the chain's line `Running <step> (k of 5).`) is the same kind
of session, through the Plate, Wells, Scan and Results screens, with PNGs of Results before the
click, right after it and after it (#446). On the demo the five tools take about 2 s in all
after the scan (`cells` is cold for about 2 s, and a row may read `Running now` then): a chain
that is too fast to photograph is said so in the Report, and `results-all` above is what
the script reads.

## Read

1. **The exit code and the last line** of the output. `0` nothing to read; `3` the
   PNGs are written and something needs reading (a state not reached, a server or a
   browser error, a server that did not stop on Ctrl-C); `1` the job could not be
   done (no browser, the server never served: its log's tail is printed); `2`
   refused. Exit 3 is "read", not "broken".
2. **`<state>.png`**, the viewport (1280 x 800, the floor the layout is designed for: `--width` and `--height` change it), with the Read tool, for each
   state the change touches. Start here. `<state>-full.png` is the whole page and is
   shown too small to read: use it for the part below the fold only.
3. **`summary.txt`** for what a PNG cannot give: the strip, the outcome, the
   checklist and the result cards as text, the step shown (`step:`, the button of the class `smc-step-shown`; with the expert view on, none is), what is on screen (`on screen:` says for the strip's STOP, the step bar, the map, the image and the last control of the drive bar whether each is wholly in the viewport and where; for `stand-620`, `plate-620` and `stand-failed-620` it says it for STOP, the step bar, the screen's title and its first action (and the two Stand states for the **first line** of their calibration pane, `calibration numbers, first line` or `calibration failed, first line`, then the seed they ran: `calibration seed:` or `failing calibration seed:`), and for `wells-laid-out`, `wells-timed`, `scanned` and `results-all` for the frame's parts and the screen's title and its first action; `wells-timed` also says `time (autofocus default|off|required):`, the Wells screen's `Time` line read under each mode, `scanned` says `progress:` and `result:`, the progress lines and the result line, and `results-all` says `row <name>:` for each of the five rows, then `chain:` and `files:`; the `tool-*` states say it for the header's STOP, the screen's button, its figures (the **drawn** ones: the page holds the plate map hidden on the focus screen), **Z +1**, **Lock the autofocus**, the folder row and its line, or the done line and the written line, as the table says (`tool-shift` and `tool-shift-620` say it for the choice's left column, the switch, the edge select and the toggle of the image's bar, the picture, the legend, the edge's words and the hint), and the 11 dry-run ones add `button:` (the tool's one button as the page draws it; on the dry run's end the done screen's own *Start a new plate*, said to be the screen's own and not the recipe's, #910; `none` on `tool-lacks`, whose card offers no button, #868); **every `tool-*` state** says `page width: <scrollWidth> of <innerWidth>` (the document's width against the window's, read before the state's own after-hook: `1280 of 1280` is a page that fits, a larger first number is a page wider than its window, a finding, m5 §38 D1.5, #1072's F1) and `rail: <words>` (the header's rail, `Step 9 of 17: The focus map at Nikon 10X S Fluor`, `From the plate to the NIS list: 17 steps` before the first press, `Done: 17 of 17 steps`, or `not on the page`; the PNG shows its bar), `rail time: <words>` (the time left on the rail's bar line, `about 17 min left (last run: 2 wells)` or `time left not known yet`, `none` on the done screen, `not on the page`; the times behind it are **made up for the picture** by the scan server's seed, `ui_snap_dark.py seed`, so a time on the simulated stand says nothing of a real run, and the states of the other servers read `time left not known yet` since no run of theirs is kept, m5 §40.4), `tab title: <title>` (`smc: working`, `smc: waiting for you`, `smc: stopped` or `smc: done`; `Panel Application` would be a `TurnNotice` that did not run) and `header row: <h> px` (the header row's height to a tenth of a pixel, or `not on the page` / `not drawn`: a pixel more there moves every screen down, #1179; the sticky `header:` line of the bench's states is left out of the tool's, which has no sticky header); **every** state ends its `on screen:` lines with `offsets block: shown`, `hidden`, `not on this screen` or `?` (the browser refused the read), from the block's *Measure the offsets* button counted with the hidden ones: `hidden` is the block on a screen that draws it while the page does not offer it, `not on this screen` a screen that does not draw it at all (Panel draws only the screen shown), and the dry-run states of the Plate and expert screens are `hidden`: a `shown` there would be the regression, m5 §18.6 D23; never an assertion, read it), the Wells box, how the
   server stopped, the server's error lines and the browser's. The map and the image
   are **canvas**: they are in the PNGs only.
4. **`server.log`** (the server's stdout and stderr as it wrote them) when the
   summary counts `server errors`, and `chain.log` when a step failed.
5. **Before and after a change**, or two stands: `python scripts/dev/ui_compare.py
   <before>/summary.txt <after>/summary.txt` (`--texts` for the text panes too):
   the states whose reached changed, and the lines of each state that differ, with
   paths, dates, times and free disk masked. Exit 0 no difference, 1 a
   difference, 2 a file it cannot read. It compares what the two files say; the
   PNGs are still to be looked at.

## Cite a finding

`ui-check <state>.png: what the picture shows`, and the summary line when there is
one: `ui-check wells-selected.png: the box shows A1:B2 and no well is outlined;
summary.txt: server errors: 4 (Callback failed for object named 'Wells')`. Say which
stand and which commit. A finding that only a human can judge (a layout the owner
would not choose) is reported as what it shows, not as a defect.

## Known today (#268, macOS)

- `wells-selected` ends exit 3 with **4 server error lines** until **#277** is fixed:
  the typed range raises in `on_select_text` (`_pending_writes should be non-None…`)
  and draws nothing. That is the script doing its job; do not work around it.
- At 1280 x 620 (#658, macOS, `demo-sample`): the numbers pane of `stand-620` has its first line
  at y 559 to 573 and its second and third (the pixel size, the rotation, the file) **under the
  fold**; the failed line of `stand-failed-620` starts at y 600 to 614 of 620 and its sentence wraps
  below the page. Both first lines are inside; the rest is the owner's to judge.
- At 1280 x 800 the **drive bar is under the fold** (m5 §17.3 wants it on screen; #443
  measured its last control at y 927 to 958 with figures of 460 px and shortened them to
  400 px, the floor): `summary.txt` says `on screen: drive bar: NO`. That is a finding
  for the owner, not for the change you are making.
- `snap` shows noise and the strip says `DRY RUN`: in dry run the stage does not
  move, so every frame of `demo-sample` is plastic. The chain runs *without*
  `--dry-run` on the simulated stage for that reason, and the page, which is in dry
  run, only **reads** its results: a `Refresh` redraws it from the file.
- On `demo-zeiss` (#893, macOS): the operator's tool is Nikon-shaped. `tool-focus.png` leads with
  `lock the autofocus there` and offers *Lock the autofocus*, and *In focus: go on* then ends
  the recipe at `autofocus engage: AutofocusUnsupportedError`, which is why `tool-ask-plane` and
  `tool-dry-end` are named `not reached` with the ended screen's words (and `tool-going-scan`,
  `tool-well-mosaic`, `tool-going-offline`, `tool-choice`, `tool-choice-band`, `tool-shift` and
  `tool-shift-620` each with `needs <the one before>`: the two shift states, `needs tool-choice`). Before #1042 `tool-going-scan` carried the ended screen's words itself:
  its `needs tool-ask-plane` now sends the reader to `tool-ask-plane-FAILED.png`. That is the tool's focus
  question on a one-shot autofocus (a follow-up issue, not this script's to work around): a tool that
  answers it turns the two states green with no change here.
- `tool-well-mosaic` was **not reached** between 2026-12-11 and #947 (#988 item 6): the state waited for the
  40x focus question that plate-to-nis version 7 removed, and the tool's recipe ended on `calibrate-scan` with
  `no camera calibration is kept for demo-sample at Nikon 40X Plan Fluor ELWD`. The scan server's seed now keeps
  a calibration at both objectives (`ui_snap_dark.py seed`), and the state no longer waits for the button, so
  `demo-sample` is `31 of 31` again. The seed is the demo's own simulated stage and glass: a state named `not
  reached` with `no camera calibration is kept ...` is the seed not having kept one, and a finding.
- **The choice states' glass is not the demo's own**: the scan server of `demo-sample` runs through
  `scripts/dev/ui_snap_dark.py` (a smoother glass and dark cells, above), so the frames of `tool-going-scan`
  and `tool-well-mosaic` are the same as before except that the cells are dark. `tool-choice` and
  `tool-choice-band` read the page, never the survey: a change of the survey's thresholds is
  `tests/test_recipe_ten_x_end_demo.py`'s.
- **The shift states' profile is not the repository's either** (#1056): the scan server's copy of
  `demo-sample.toml` gives the 40x `objective_shift_um = { "Nikon 40X Plan Fluor ELWD" = [16.0, -40.0] }`
  (`dark_profile` writes it and reads it back), so that the recipe's `objective-shift` step measures a
  shift from the texture on the four edges of B2 and B3 and the choice screen offers *The shift*. Read the
  `edge words:` of the two states for the shift each edge measured (about +16, -40 um) and the
  `figure title:` for the state asked (`shift (+16.2, -40.0) um applied` or `as the stage read them, no
  shift applied`). The picture is the texture of the demo's glass: with the shift the interior is a grey
  speckle that looks like noise, and the wall is two bands of one colour each; without it the wall's two
  bands are a magenta and a green one side by side. **Every control and line of the view lies inside the
  window, at 800 and at 620 high**: the box gives up `SHIFT_ROOM_BELOW_PX` of its height for the
  legend, the hint and the edge's words (the first run of these states read the words 46 px under the
  window at both heights, and the hint 2 px under: `on screen: edge words: NO (y 632 to 666 of 620 ...)`);
  a `NO` on one of the three lines is that regression.
- **Every picture of the tool is drawn edge to edge** (since #947: `ImageView(range_padding=0.0)`, both ranges):
  the 5 % that Bokeh leaves empty on each side is gone, so a frame or a mosaic is up to 10 % larger in the
  dimension that binds than in the photographs of before. Read a `picture in view:` of `tool-well-mosaic` as
  `x 0 to 6528`, no longer `x -326 to 6854`.
- A **colour is read, not assumed** (#950): a Bokeh browser keeps an inline style whose key the server
  dropped from `styles` (the folder line went red after a refusal and stayed red under a success: FM-161's
  class, found by `tool-folder-used`'s first run, where a unit test on `styles` could not see it). A text
  that changes colour is photographed in both of its colours, in the order that would show the stale one.
- Not measured: Windows (the stop is `terminate()`, and the summary says that the
  Ctrl-C path was not exercised), Linux, Python 3.10, Panel 1.9, Playwright before
  1.64.

## Never

- Run a tool from its own section, drive the stage or press STOP through the page (the
  guided screens' three buttons, in the four guided states, and the Results screen's *Run all
  that are left*, in `results-all`, are the one thing it presses, on the dry-run page; the
  scan `tool-*` states press the tool's own button and its STOP, on a simulated stand only,
  `demo-sample`'s or `demo-zeiss`'s (or their rough copies'), and `tool-marks` on `demo-zeiss-rough` presses the page's arrows to find the plate (at most 20 mm on a fake stage); the dry-run `tool-*` states press its one button, *Live*, *Set condenser* and, in the two
  folder states, *Use this folder* with a folder typed, in dry run, where the stage does not move: the folder it
  writes is a folder of the run's own scratch directory, never a folder of the developer's); start the page on any
  other stand, or without `--dry-run` (the exceptions: the first tool server, of the 14 scan
  `tool-*` states, and below, a simulated stand in a live walk where the owner wants the Run
  buttons pressed); run two sessions on the same page.
- Compare a PNG with another, or put one in a test.
- Put a browser in `pytest` or in CI.

## Live mode through a Chrome MCP — tried once

For a design session with the owner, who watches the page change while the
session drives it. **What one session learned** (Claude in Chrome, `demo-sample`,
dry run, 2026-10-30, Report on #293): the MCP's page reading (`read_page`,
`find`, `get_page_text`) returns **nothing** on a Panel page, because its
widgets live in a shadow DOM; everything was done from **screenshots and clicks
at coordinates**, and the Wells box was filled by clicking it and typing. The
chain (`plate-registration`, `scan-plan`, `scan`, `cells`, `density`,
`route`) ran from a terminal beside the page, as the procedure says, and the
page was redrawn with Refresh; no Run button was pressed. It found #297 and the
seven first-run findings on #293.

**The walk of 2026-11-03** (Claude in Chrome, macOS, `demo-sample`, `main` at
9b9cc75, findings on #310): a newcomer's Connect and then the Next step each time, to
the export, with **the Run buttons pressed** at the owner's request. Screenshots and
clicks again; the Wells box was filled by **clicking the wells on the map** (B2, B11),
which the page echoes into the box. The page had been served with `--dry-run`, as the
guard says, and the path **ended at `cells`**: a dry-run `scan` takes no frame, `cells`
fails on it, and the step said `cells` again, advice the page cannot follow (#310). The
page now stops the step at `scan` on a dry run and says why; the guard below is the
other half of that decision.

**The walk of 2026-11-11** (Claude in Chrome from the VS Code extension, macOS,
`demo-sample`, B1's shell at 8549b4f, findings on #431):

- **Connecting.** The extension stayed `Not detected` until Claude Code had written
  its native-messaging host. That host is the file
  `com.anthropic.claude_code_browser_extension.json` in Chrome's
  `NativeMessagingHosts` folder. It was written by running the extension's bundled
  binary with `--chrome` in a terminal (`claude` was not on the PATH). Chrome then
  had to be quit and reopened. The tools appeared once the owner's message used
  `@browser`.
- **Clicking by name.** A script in the page (the MCP's `javascript_tool`) walked the
  shadow roots for `button` and `pre` elements. It clicked buttons by their text and
  read the strip and the outcome lines. That replaced clicks at coordinates, which
  missed as soon as an outcome line pushed the layout down by about 28 px.
- **The window.** A 1280 x 800 window is a 1280 x 623 page. The mouse wheel over a
  figure zooms the figure instead of scrolling the page. The window once changed size
  under the session (a 1568 x 565 page), and the map drew squeezed wells until the
  page was reloaded.
- **Live and Drive.** A drive click is refused while Live runs, with the refusal at
  the top of the page, out of view. A refused or missed click disarms *Drive*, so the
  next click only selects a well.

**Every later session adds what it learns here** (another MCP, keyboard use, a narrow
window, Live, Drive).

1. **The owner installs** Claude in Chrome or a Chrome DevTools MCP server on the
   machine. No such MCP is configured today; without one this section does not apply
   and the snapshots above are what there is.
2. **The session starts the page itself**, in a background shell, on the same demo
   stands and always with `--dry-run` (the same guard, by hand):

   ```text
   .venv/bin/python -m smc.cli ui plate -p profiles/demo-sample.toml --run-doc <tmp>/run.json --dry-run --port <free port>
   ```

   with `SMC_PROFILE` and `SMC_PROFILES` unset in that shell, and the profile given
   by path: a name is looked up in the working directory. At the end it stops the
   server with SIGINT (never `kill -9`) and reads the exit code.

   **When the owner wants the Run buttons pressed** (a newcomer's walk to the export),
   serve a profile whose `[micromanager] config` is `""` **without** `--dry-run`: such a
   profile (`demo.toml`, `demo-sample.toml`) loads only Micro-Manager's own demo
   devices, so its stage is simulated and there is nothing real to move. In a dry run
   `scan` takes no frame and the path ends at `cells` (#310). Check it first, with one
   line of Python in that shell, and read the answer before serving:

   ```text
   .venv/bin/python -c "from smc.hardware.profile import Profile; print(repr(Profile.load('profiles/demo-sample.toml').micromanager.config))"
   ```

   (Windows: `.venv\Scripts\python`.) It must print `''`. **Every other profile keeps
   `--dry-run`**, and so does every walk that only reads: `scripts/dev/ui_snap.py`
   never presses a tool's own Run (only the guided screens' three buttons and the Results
   screen's *Run all that are left*, in dry run) and always serves in dry run.
3. **It opens `http://localhost:<port>/bench`**, the plate page (the bench), as the
   command prints it: the websocket accepts `localhost` only, not `127.0.0.1`. The
   operator's tool is at `http://localhost:<port>/` (`docs/ui/tool.md`); `ui_snap.py`
   walks 36 states of it (the table's `tool-*` rows, on a simulated stand
   and in dry run), so a live walk of the tool starts from what they photograph.
4. **It drives the page with the MCP's own tools.** What can be inspected: buttons,
   inputs, selects, tabs and the `pre` text panes, in Panel's shadow DOM (whether
   Claude in Chrome's page snapshot does not pierce it; see above). What cannot: the plate map and
   the image are two canvases, pixels only. There are no tabs: Snap is always in view,
   and the step bar's buttons (`1. Stand` to `5. Results`) switch the screens.
5. **One session on the page at a time.** The page owns the stand; a second would
   open a second one. Use a port of its own.

The MCP is for designing. What a change must pass is still the script's run.
