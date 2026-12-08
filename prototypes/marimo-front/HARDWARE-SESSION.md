# Hardware session: FOV experiment on the Ti2-E (throwaway prototype)

Date: 2026-12-08. Operator: you (analysis-track lead). Commit: `git rev-parse --short HEAD` = ______
Items marked **(check)** were not verified against the code; confirm before relying on them.
The notebook never drives the stand: every stand step below is a command you type in a terminal.

Placeholders used below (set them in EVERY console; a variable from another console is not there):

```bat
chcp 65001
set SMC_PROFILE=nikon-ti2
set RUN=D:\smc\runs\2026-12-08\run.json
set RUNFOV=D:\smc\runs\2026-12-08\run-fov.json
title RUN=D:\smc\runs\2026-12-08
```

Objectives: 10X = `2-Plan Fluor 10x`, 40X = `3-Plan Apo LmbdD0.25 40x`. In PowerShell use `$env:RUN=...` and
quote values that contain spaces or JSON with single quotes outside: `--param 'objective=3-Plan Apo LmbdD0.25 40x'`
(**check** quoting at the stand; `cmd` with double quotes is the one the project has used).

## 1. Goal, pass/fail, abandon (thresholds are PROPOSALS: change them)

**Principle 1: 10x scan -> candidate 40x fields by user criteria -> route in a copy of the run doc -> 40x images.**
- Pass: >= 70 % of the 40x fields hold the wanted cells fully inside the frame, edge margin (15 um) respected; the
  chain from 10x scan to 40x frames runs with no hand-editing of JSON.
- Abandon if: < 40 % of fields hold their cells in view (selection is not reliable enough to be a principle), or a
  field lands at the wrong place (landing refusal on most fields: registration/offset problem, not the idea).

**Principle 2: review of 40x frames in marimo (field good/bad/unsure, per-box verdicts, conflicts, NIS export).**
- Pass: a field and its conflicts judged in < ~10 s each; judgements saved to `<run>\review\fov-experiment-<reviewer>.json`;
  `<run>\nis-export\fov-experiment-<reviewer>.xml` loads in NIS-Elements.
- Abandon if: > 30 s per field on average, or the XML does not load in NIS (then the idea is dead as built).

If the stand part fails for hardware reasons (PFS, plate, offsets), principle 2 can still be tried on the existing
40x run folders: see section 4, step 13.

## 2. Before leaving (on the stand PC, or on the laptop you carry)

```bat
git fetch origin && git switch proto/marimo-workflow && git pull
.venv\Scripts\activate
pip install -e ".[detect]" marimo anywidget
```
- [ ] `smc version` printed; note commit hash above.
- [ ] Weights `cell_classes_model-cat-v2.pth` in `local\models` of the checkout, or `set SMC_MODELS=<folder>`.
- [ ] `marimo edit prototypes\marimo-front\fov_experiment.py` opens in the browser. If its cells show nothing, the PC's
      marimo config has `auto_instantiate = false`: press **Run all** (the play button, bottom right) once. After any
      restart of the server, reload the tab (Ctrl-Shift-R): an old tab talks to the old server and nothing runs.
      The notebook (try it now, on a finished run folder
      or the synthetic one: `synth_40x.py` is in the folder). Note port: ______
- [ ] Detection speed (40x only): v2 ~2.4 s per 40x frame on a laptop CPU. 180 fields is ~7 min on the laptop:
      press **Detect on every frame** as soon as the 40x scan is done.
- [ ] Windows: ASCII-only paths without spaces; one console per run folder (title says which). Every rerun of a
      redirected command writes a NEW log name (`scan1.log`, `scan2.log`): `>` overwrites.
- [ ] Ask yourself what is on the stage: plate type ______, which wells hold cells ______, wet/dry ______.
      Cells in the wells is a precondition: no cells, no experiment.
- [ ] Note: no model at the 10x. The 40x fields are chosen on the 10x pixels (low-mag-survey's dark objects, ~80 s a well the first time on this laptop, cached); the model runs on the 40x frames only

## 3. Pre-flight at the stand

**Lessons of session 8 (2026-12-07, #836) that apply today** (the branch carries `main` at `d8b5d3b`, with #874 and #854):
- **Step 1 gates the sample, never dropped**: what each well holds (cells and medium, medium only, dry; lid on or off) ______;
  who worked on the stand since 2026-12-07 ______; Windows Update history since 2026-12-01 ______ (the camera turned by
  0.93 deg between sessions 7 and 8 with no answer).
- **Z end reads**: session 8 read 19 of 163 Z moves 7.3-8.1 um off their target, silently. smc now says so: a WARNING
  `Z <z> um, <d> um from the <t> um asked: read Z again before relying on it`. On such a warning: `smc z get` twice,
  write both values, and do not turn or scan on that read. A turn's step outside its band brings Z back with a WARNING:
  paste it.
- **The plate**: session 8's was a Greiner 24 Well SensoPlate, glass bottom: `plate=greiner-662892-24-well` for
  `plate-walls` and `search_plate`, if it is the one on the stage today ______. `plate-walls` now reads a dim inside
  beside a bright rim (#854): session 8 lost every +X wall before it.
- **The 10x PFS lock needed the knob and the console** in session 8: set the offset by the knob on the stand, then
  `smc autofocus engage`; write the offset read ______.

- [ ] NIS-Elements / Ti2 Control closed. Power: stand before controller.
- [ ] Stage clear: ask who used the stand last (the stand is shared; another plate and any objective may be in place).
      Take their plate off before any turn; objective in place now: ______ (`smc objective get`).
- [ ] Condenser module per objective (Ti2-E: Ph1 for 10x, N2 for 40x, turned by hand): set ______.
- [ ] `smc doctor --config profiles\nikon-ti2.cfg` passes (**check**: `-c/--config` exists; with `--config` it test-loads
      the cfg as is; `smc doctor -p nikon-ti2` opens the profile and prints roles and state). Load the cfg only if
      `findstr /n /i "ConfigGroup,System,Startup" profiles\nikon-ti2.cfg` prints nothing.
- [ ] Objective clearance under the 40x checked with the plate ON before the first turn (m2 section 15.9).
- [ ] PFS: read `smc autofocus get` and `smc autofocus offset`; if NIS was last on the stand, PFS is ON with its own
      offset: `smc autofocus disengage` and write the offset down (10x stand value 9370; 40x 17794): ______ / ______.
- [ ] Z read and the by-eye focus compared right after any PFS switch-on. If Z jumped: PFS off with the stand's
      button, write both values, stop.
- [ ] 40x by-eye focus vs 10x by-eye at the same field: the 40x glass plane lies BELOW the 10x focus (23 um in
      session 7, 60 um in session 5). A 40x focus ABOVE the 10x focus is a STOP (session 7 scanned 47 um above glass).
      10x Z ______  40x Z ______  difference ______
- [ ] Start a console log: `smc run ... > logs\step03.log 2>&1` for long runs; save each console before closing it.

## 4. The run (fill the Time column; look at the "Look at" column)

All commands: `--profile nikon-ti2 --run-doc %RUN%` (omit `-p` only if `SMC_PROFILE` is set; `-p` is an option of the
command, not of `smc`). First time unsure of a step: add `--dry-run` (logs the move, sends nothing).

| # | Step (command) | Time | Look at |
|---|---|---|---|
| 1 | Plate on, 10x in place, wells centred by eye. `smc objective get` | | 10x in the path |
| 2 | `smc run camera-calibration --param from_kept=true -p nikon-ti2 --run-doc %RUN%` | | refusal "too old" -> measure instead (`search_well=<a well with cells> search_plate=<plate>` finds a field with cells) |
| 3 | `smc run plate-walls --param plate=<plate: 24-well or 96-well, what is ON the stage> --param orientation=not-turned -p nikon-ti2 --run-doc %RUN%` | | residuals under 100 um; a refused well: read its text, paste verbatim |
| 4 | 40x offsets: the profile table `[objectives.offsets]` is commented out in `profiles/nikon-ti2.toml`, so the 40x offset is probably absent (**check** `smc objective offset`). If absent: calibrate at 40x, then `smc run objective-offsets --param targets=["2-Plan Fluor 10x"] --param calibrations=[...] --param confirm_turns=true` (JSON lists; flags per `--show-params`: targets, calibrations, confirm_turns). Write with `smc objective offset --from-run-doc %RUN% --write`. This is long and can be dropped only if the 40x fields land within `landing_tolerance`: say so in the notes | | whole step is the first thing to cut if the visit is short |
| 5 | Lock PFS at 10x: focus by eye, then `smc autofocus engage` (engage drives Z to the stored offset's plane: compare Z with the by-eye focus at once, see section 3) | | locked, Z unchanged |
| 6 | `smc run scan-plan --param wells=B2-B4 -p nikon-ti2 --run-doc %RUN%` (pick 2-3 wells with cells; `wells` is required) | | number of 10x fields: ______ |
| 7 | `smc run scan --param autofocus=required -p nikon-ti2 --run-doc %RUN%` | | landing/locking refusals; time ______ |
| 8 | (no 10x detection) notebook section 4: **Load the 10x scan**; the survey reads the 10x pixels (~80 s a well the first time) | | survey time per well ______; objects of cell size per well ______ |
| 9 | Notebook sections 2 and 4: criteria (defaults: objects `cell` 8-25 um; max other 5; max in edge band 10; edge margin 15 um; wall margin 800 um; allocation *most cells overall*, 180 in all, 90 per well max: check it spreads over the wells you want, else *equal per well* or a lower cap). Look at the plate overview (the whole trajectory) and browse the fields with <- / ->; remove bad ones with `x`. Screenshot the overview and one well map. "Write the selection" writes `%RUNFOV%` (a COPY; never the original) | | fields chosen ______ ; seconds from open to written ______ |
| 10 | Clear the stage first, then `smc z move <number> && smc objective set "3-Plan Apo LmbdD0.25 40x" --confirm` (a turn lowers Z first; the drop sits on the turn's own line. The number is the Z you read at the 10x focus minus a drop you choose at the stand, e.g. 200 um lower; never a placeholder) | | objective seated; PFS offset after the turn (the stand restores one per objective): ______ |
| 11 | `smc run camera-calibration --param from_kept=true -p nikon-ti2 --run-doc %RUN%` (at 40x) | | |
| 12 | `smc run scan-plan --param fields_from=%RUNFOV% --param objective="3-Plan Apo LmbdD0.25 40x" -p nikon-ti2 --run-doc %RUN%` then `smc run scan --param cell_focus=map --param focus_map=%RUNFOV% --param autofocus=off -p nikon-ti2 --run-doc %RUN%` (redirect to `scan40-1.log`; verified: both run on the original run document, given the copy: `fields_from` and `focus_map` are the `-fov.json` copy, which holds the 10x scan and the chosen fields) | | start plane check (`check_start_plane`) passes; frames taken ______ of ______; time ______; landing refusals ______ |
| 13 | Notebook section 6: **Load the 40x scan**, **Detect on every frame**; review fields (g/b/u keys, <- / -> to browse), per-box verdicts (click a box), conflicts view sorted by overlap (single inside doublet, overlap ~1.0). Section 6b: goal (most singles / most doublets / weights), constraints, final count. Section 7: **Export the final selection to NIS**. Time ten fields with a watch | | seconds per field ______; conflicts found ______ resolved ______ |
| 14 | Release the stand: PFS off (`smc autofocus disengage`), 40x PFS offset back to the stand's own value (17794), objective as found, plate off. Close smc. THEN open NIS-Elements and load `<run>\nis-export\fov-experiment-<reviewer>.xml` | | list loads: yes / no; N points: ______; positions plausible on the plate |

Frames of a field are checked against the selection: count the chosen fields vs fields with cells fully in view at 40x
(the denominator of the 70 % criterion), at the notebook or by eye in the 40x frames.

## 5. What to record

- [ ] Timings of every step (table above) and total wall-clock.
- [ ] Screenshots: the map with margins and chosen fields; one good 40x field with the margins overlaid; one failure.
- [ ] Chosen fields vs fields with cells fully in view at 40x: ___ / ___ (___ %).
- [ ] Conflicts found / resolved; time per field judged.
- [ ] The review JSON and the XML (copy them out), and whether NIS loaded the XML and where the points fall.
- [ ] Any failure or refusal text VERBATIM (a run document keeps only the last attempt per tool: paste each refusal
      into the notes at once). Save each console (title bar, Edit -> Select All, Enter, paste into `terminalN.log`).
- [ ] The commit hash, `smc version`, the exact criteria values used in the notebook.

## 6. Safety and hand-over

- Never `--force`. A refusal from the layer is a finding, not an obstacle: paste it, do not work around it.
- Clearance before every Z or turret move; clear the stage and lower Z before each turn (`--confirm` is the turn's
  own gate). Jog guard stays on. Never use `smc run` against the stand with NIS open: one holder of the stand at a time.
- Unsure of a step: run it with `--dry-run` first (no move is sent). `--resume` continues the last attempt of a stage.
- Z far from the glass at 40x, a PFS jump, or a 40x focus above the 10x focus: stop, PFS off with the button, note values.
- Hand-over: plate off, objective and its PFS offset back to the stand's own value (10x 9370, 40x 17794), PFS off if
  NIS left it so, nothing left running, smc closed before NIS is opened. If sshd was opened, close it (`Stop-Service sshd`,
  firewall rule disabled).
- Cut order if time is short: step 4 (offsets) last-resort drop, steps 12-13 matter most. Principle 2 can be tried on an
  existing 40x run folder without the stand.

## 7. After

- [ ] Copy the whole run folder (`%RUN%` folder, `-fov.json`, `review\`, `nis-export\`, logs, notes) to the laptop into a
      NEW folder; do not overwrite an earlier copy.
- [ ] File a **Hardware session report** issue the same day (CLAUDE.md rule): raw outputs, timings, failures verbatim,
      the pass/fail per principle, friction and deviations. Use `/hardware-session nikon-ti2 after`.
- [ ] Decision: both pass -> `/idea` for the real feature (selection in the tool, route in the run document,
      review UI); principle 1 fails -> abandon the 10x-to-40x selection, keep what the review taught; principle 2 fails ->
      abandon the notebook review, keep the export format question for NIS. Delete the branch if abandoned.
