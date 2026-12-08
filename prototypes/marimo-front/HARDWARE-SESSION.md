# Hardware session: FOV experiment on the Ti2-E (throwaway prototype)

The same checklist is posted as a note on #198.


Written against branch **`proto/marimo-workflow` at `5701bd2`**, which carries `main` at `d8b5d3b` (#874's Z end reads, #854's `plate-walls`). Every expected text below is copied from the code at that commit, from the notebook, or from session 8's notes (`docs/hardware/nikon-ti2.md`, *Session 8*; #836). A line marked **(first at the stand)** has never run on the Ti2-E. The checklist is also in the branch: `prototypes/marimo-front/HARDWARE-SESSION.md`.

**What this is.** A **throwaway prototype** of the analysis track (#785's question, #632): a marimo notebook, `prototypes/marimo-front/fov_experiment.py`. **The notebook never drives the stand**: every stand step is an `smc` command in C1, or the page for Live. Nothing is merged; a principle that fails is dropped the same day, one that holds goes through `/idea`.

**Goal, in the order of what it unblocks:**
1. **The 10× chooses the 40× fields.** On the 10× pixels only (no model at the 10×): `low-mag-survey`'s dark objects of a cell's size (8–25 µm), counted inside each 40× frame shrunk by the **edge margin** (15 µm), the frame kept off the wall by the **wall margin** (800 µm), the densest fields first, a budget over the wells, fields removed by hand. Written as a `route-prototype` record in a copy of the 10× run document, `run-fov.json`. **Pass**: ≥ 70 % of the 40× frames hold their counted cells in view, and the chain runs with no hand-edited JSON. **Abandon if** < 40 %, or the fields land in the wrong place on most frames.
2. **The 40× frames reviewed, then a final list.** v2 on each 40× frame (raw boxes), fields judged good/bad, boxes judged, v2's class conflicts resolved largest overlap first, a final selection by goal, the list in NIS-Elements. **Pass**: about 10 s a field, and the list loads in NIS with its stops on cells. **Abandon if** > 30 s a field, or NIS refuses the XML.

The thresholds are proposals: the operator changes them before step 1.

**Time** (`T0` = the power-on): 0: 15 min · 1: 10 · 2: 10 · 3 (10× set-up): 20 · 4 (lock): 10 · 5 (10× scan): 10 · 6 (the choice): 20 · 7 (40× set-up): 20 · 8 (40× scan): 15 · 9 (review): 35 · 10 (NIS): 15 · 11 (end): 20. About 3 h 20.
- **At `T0 + 2 h 30`, whatever is under way, go to step 9's export, then 10.**
- **Never dropped**: 0, 1, 11; the export and NIS (9.6, 10).
- **Dropped first**, in this order: 9.3 (box verdicts), 9.4 (conflicts), the second well (scan one well only).

## Rules for the day
- **Stop at the first blocking finding.** Copy the raw lines into the notes. Never work around a refusal of the layer, never widen a bound, never `--force`.
- **One program holds the stand at a time**: the page (between *Connect* and *Disconnect*), one `smc` command in C1, or NIS-Elements. The notebook (M) never holds it.
- **A Z end-read WARNING stops the step** (#874): `Z <z> µm, <d> µm from the <t> µm asked: read Z again before relying on it`. Then `smc z get` twice, both values written down, no turn and no scan on that read (session 8: 19 of 163 end reads 7.3–8.1 µm off).
- **Every turn lowers Z to 3700 µm itself** and sets the condenser (#776, #753). **Watch the objective from the side at every turn with a plate on**, and copy the turn's whole line. `the condenser reads …, although … follows`: stop, turn it by hand.
- **At the 40×, never move Z above the cells**: come up from below, stop at the first sharp plane. Session 8 in C3: the 40×'s cells 13–17 µm **under** the 10×'s. Rings and small round objects about 80 µm under the cells are the glass bottom's lower face, not the cells (session 8, `b1`).
- **The stand restores its own offsets at every turn**: 9370 at the 10×, 17794 at the 40×. A floor written at the 10× is undone by a turn away and back.
- **After NIS-Elements has held the stand**, the next smc lines are `smc autofocus get` and `smc autofocus offset`: NIS leaves PFS on. If on: `smc autofocus disengage`, write the offset down.
- **Every log has a new name** (`>` overwrites): `page1.log`, `page2.log`, …
- Rows B and C, columns 2–5 only (the soft limits).

## Consoles
Three consoles (Win+R, `conhost.exe cmd`). In **each**, this block, then its own title:
```bat
cd C:\Tools\smart-microscope-control
.venv\Scripts\activate
chcp 65001
set SMC_PROFILE=nikon-ti2
set PYTHONUTF8=1
set S=local\surveys\nikon-ti2\fov-2026-12-08
set SC=local\scans\2026-12-08\fov
set RUN=local\scans\2026-12-08\fov\run.json
set FOV=local\scans\2026-12-08\fov\run-fov.json
set PLATE=greiner-662892-24-well
```
- **`title C1 stand`**: every command that reaches the stand.
- **`title P page`**: the page, for Live only (focus by eye, the knob under the lock).
- **`title M notebook`**: the notebook's server. Holds no stand.
- Before a console is closed: title bar, *Edit → Select All*, Enter, paste into `%S%\terminal-C1.log` (or `-P`, `-M`).

## 0. The code and the set-up, before power-on (15 min). C1
```bat
git status
git branch --show-current
git log --oneline -1
```
Write down the branch and the commit found: **the stand is put back on them at step 11**. Expected: `main`, and ` M profiles/zeiss-observer7.cfg` only (left as found since session 7). Anything else modified: stop.
```bat
git fetch origin
git switch proto/marimo-workflow
git pull
git log --oneline -1
pip install -e ".[dev,ui,detect]" marimo anywidget
if exist %S% echo STOP: %S% exists
mkdir %S%
mkdir %SC%
git log --oneline -3 > %S%\version.txt
smc version >> %S%\version.txt
smc run --list >> %S%\version.txt
python -c "import marimo, anywidget, torch; print('marimo', marimo.__version__, 'anywidget', anywidget.__version__, 'torch', torch.__version__)" >> %S%\version.txt
type %S%\version.txt
dir local\models\cell_classes_model-cat-v2.pth
dir %USERPROFILE%\.smc\stand-data\nikon-ti2
```
- `git switch` keeps ` M profiles/zeiss-observer7.cfg` as it is. If it refuses (a conflict): stop.
- HEAD is **`5701bd2` or later**, on `proto/marimo-workflow`.
- `smc run --list` includes `camera-calibration`, `plate-walls`, `scan-plan`, `scan`. The python line prints three versions. Fewer: `pip install` again.
- **The weights**: the file is listed. If not: `set SMC_MODELS=<the folder that holds it>` in **M**.
- **The kept calibrations** (session 8, 2026-12-07, 14 days allowed): `camera-calibration@2-Plan_Fluor_10x.json` and `camera-calibration@3-Plan_Apo_LmbdD0.25_40x.json`. If missing, steps 3.2 and 7.2 measure instead (on a field with many cells; the 40× with `--param search_well=<W1> --param search_plate=%PLATE%`).

**M** (the notebook; it holds no stand, so it starts now):
```bat
set FOV_RUN10=%RUN%
set FOV_RUN40=%RUN%
set FOV_REVIEWER=<your first name>
set FOV_PROFILE=nikon-ti2
marimo edit prototypes\marimo-front\fov_experiment.py --port 2718
```
The browser opens it. **If the cells show nothing**, the PC's marimo config has `auto_instantiate = false`: press **Run all** (bottom right) once. Sections 0–3 and 5 show; 4 waits for its button. After any restart of the server, reload the tab (Ctrl-Shift-R).

Then power on (the stand before the controller), wait for the stand, and in C1:
```bat
smc doctor > %S%\doctor.txt 2>&1
type %S%\doctor.txt
```
Ends `✓ nikon-ti2 loads and answers.`; it now also prints the focus drive's and the XY stage's `Speed` and `Tolerance` (#874): copy them.

## 1. The state at arrival, then the sample (10 min). C1. Never dropped
```bat
smc stage get
smc z get
smc objective get
smc condenser get
smc autofocus get
smc autofocus offset
```
Expected: the 10× with 9370 or the 40× with 17794; `autofocus off`. If on: `smc autofocus disengage`, `smc z get`, write the offset down.
1. **Take any plate off the stage.**
2. Write down: who worked on the stand since 2026-12-07 ______ (the camera turned 0.93° between sessions 7 and 8 with no answer); Windows Update history since 2026-12-01 ______.
3. **The sample, well by well**: the plate's type ______ (`set PLATE=…` in every console if it is not the Greiner), which wells hold cells in medium ______, medium only ______, dry ______, lid on/off ______. Choose **W1** (cells, dense and even) and **W2** (cells): default **W1 = C3, W2 = B3** (both registered well in session 8).

## 2. The 10× and the plate on (10 min). C1
If `smc objective get` named the 40×: `smc objective set "2-Plan Fluor 10x" --confirm` first (no plate: nothing to watch). Then, to W1's centre as the holder puts it (A1 at the back left). Holder estimates: B2 (29650, −10075) · **B3 (10150, −10075)** · B4 (−9350, −10075) · B5 (−28850, −10075) · C2 (29650, 9425) · **C3 (10150, 9425)** · C4 (−9350, 9425) · C5 (−28850, 9425) µm.
```bat
smc stage move 10150 9425
smc z move 4100
```
**Put the plate on, A1 at the back left.**

## 3. The 10× set-up: focus, calibration, registration (20 min)
1. **P**:
   ```bat
   smc -v ui --run-doc %SC%\page\run.json > %S%\page1.log 2>&1
   ```
   Open `http://localhost:5006/bench` (the bench page; the operator's tool at `/` is not used today). **Connect**. *Live*: focus **up** to the cells. Write down **Z_eye10** ______, expected about **4211–4216** (session 8, C3). *End live*. **Disconnect**.
2. **C1**, the kept 10× calibration checked on the plate:
   ```bat
   smc -v run camera-calibration --run-doc %RUN% --param from_kept=true > %S%\cal10.log 2>&1
   type %S%\cal10.log | more
   ```
   Expected done, with `checked on the plate: turned …°, pixel size … % since measured (0.5° and 1.5 % allowed)` (session 8: −0.09° and −0.20 %). Refused (too old, or the check): drop `from_kept=true` and run it again on a field with many cells; it measures and keeps.
3. **C1**, the registration from the walls, wells chosen by smc (#775, with #854's fix for this plate's +X walls):
   ```bat
   smc -v run plate-walls --run-doc %RUN% --param plate=%PLATE% --param orientation=not-turned > %S%\walls.log 2>&1
   type %S%\walls.log | more
   ```
   Expected done, `wells chosen by smc from the holder's estimate, not centred by eye: …`, residual about 23–25 µm, rotation about 179.92° (session 8). A well passed over is replaced by a spare. Refused: copy its last lines (its next action is in its own words), stop the step.

## 4. The 10× lock (10 min)
The tested path of session 8: the floor, a first lock from it, then the **knob** (under a lock the page's Z buttons relock to the offset's plane: do not use them).
1. **C1**: `smc autofocus offset --floor` then `smc autofocus offset` (reads the floor; Z does not move).
2. **P**: *Connect*, *Live* at W1. **Autofocus on** (under the image). **Read the header's Z at once**: it **drops** about 1100 µm (session 8: three times, 2.4–2.5 s). If it rose: the stand's button off, write both values, stop.
3. Locked, bring the cells back **with the knob at the stand**, until sharp. *End live*. **Disconnect**.
4. **C1**: `smc autofocus get` (locked), `smc autofocus offset` → write it down ______ (session 8: about 7550; Z ≈ 3020.3 + 0.1575 × offset). `smc z get` ______, about Z_eye10.

## 5. The 10× scan of W1 and W2, locked (10 min). C1
```bat
smc -v run scan-plan --run-doc %RUN% --param wells=C3,B3 > %S%\plan10.log 2>&1
type %S%\plan10.log | more
cmd /v:on /c "echo !time! & smc -v run scan --run-doc %RUN% --param autofocus=required > %S%\scan10.log 2>&1 & echo !time!"
type %S%\scan10.log | more
```
(With other wells, the same `wells=<W1>,<W2>`.) Expected: about 109 fields a well, all `locked`, about 0.47 s a field (session 8: 109 fields in 68.3 s). **(first at the stand: a 10× scan from the console after a lock made on the page.)** If the scan refuses the lock: copy the line, stop; the page's own scan of these wells is the fallback (then put its run document in the notebook's section 0).

## 6. The choice of the 40× fields, in the notebook (20 min). M
1. **Section 0**: the 10× run document reads `local\scans\2026-12-08\fov\run.json` (from `FOV_RUN10`).
2. **Section 2**, defaults: objects `cell` · min cells 1 · max other 5 · max in the edge band 10 · **edge margin 15 µm** · **wall margin 800 µm** · allocation *most cells overall* · **180 fields in all, 90 a well at most** · step 0.25. Set the wells to W1, W2.
3. **Section 4**: **Load the 10× scan / choose the fields**. The survey reads the pixels: *low-mag-survey on the 10x pixels (~80 s a well the first time, cached after)*. ⏱ ______ s.
4. The **plate overview**: every chosen field and the **whole trajectory** (yellow ring: the start). With 180/90 the densest two wells take everything: if W2 gets nothing and you want it, *equal per well* or a lower cap. Write down: fields ______ per well ______, cell-size objects counted ______.
5. The **well map**: wheel to zoom, drag to pan. Look at a field: the dashed inner frame is the edge margin, filled dots are counted cells. **← / →** browse the trajectory; **x** removes a field (its place goes to the next best), **x** again restores it. Screenshot the overview and one zoomed field.
6. **Write the selection for the 40×**. Expected: `Wrote **…\run-fov.json** (<n> fields) and …\selection\fov-experiment.json`. Write down n ______.
7. **Do not press section 4's load button again after step 8**: `run.json` then holds the 40× scan; the 10× is kept in `run-fov.json`.

## 7. The 40× set-up (20 min)
1. **C1**, the turn (**watch from the side**, plate on):
   ```bat
   smc objective set "3-Plan Apo LmbdD0.25 40x" --confirm
   smc autofocus get
   smc z get
   ```
   Expected: `Z went down to 3700.00 µm for the turn and came back …` (session 8: step −47.34 to −47.46 µm), `17794`, `; the condenser is at '7-N2'`; `autofocus off`.
2. **C1**, the kept 40× calibration checked on the plate:
   ```bat
   smc -v run camera-calibration --run-doc %RUN% --param from_kept=true > %S%\cal40.log 2>&1
   type %S%\cal40.log | more
   ```
   Expected done with its `checked on the plate` line. On a sparse field: `the check could not read this field (…): move to a field with cells and run again`: move (page arrows, then *Disconnect*), run again.
3. **The start anchor.** The notebook's **section 5** names the first well of the trajectory and its first field: `smc stage move <x> <y> --profile nikon-ti2`. Run that line in **C1**.
4. **P**: *Connect*, *Live*. Come **up** from about 3650 µm: Z + at 50 µm up to Z_eye10 − 100, then 5 µm, then 1 µm, **to the first sharp plane of cells**. Write down **Z_eye40** ______: **13–17 µm under Z_eye10** (session 8); above it is a stop. *End live*. **Disconnect**. Do not move XY or Z after this.

## 8. The 40× scan of the chosen fields (15 min). C1
```bat
smc -v run scan-plan --run-doc %RUN% --param fields_from=%FOV% --param objective="3-Plan Apo LmbdD0.25 40x" > %S%\plan40.log 2>&1
type %S%\plan40.log | more
cmd /v:on /c "echo !time! & smc -v run scan --run-doc %RUN% --param cell_focus=map --param focus_map=%FOV% --param autofocus=off > %S%\scan40.log 2>&1 & echo !time!"
type %S%\scan40.log | more
```
- **(first at the stand)** `fields_from` on a route the notebook wrote. Expected: as many fields as step 6.6's n. **If scan-plan refuses**: copy its whole text, stop; principle 1 ends there (a finding), principle 2 runs on an earlier 40× run folder in step 9.
- The scan: the start plane checked against the map (#731), one anchor sweep per well (26–68 s a well), then about 0.35–0.5 s a field. A well no sweep anchored is skipped and said (`MapNotAnchored: …`): copy it. Write down frames taken ______ of ______, time ______.

## 9. The review and the final list, in the notebook (35 min). M
1. **Section 6**: **Load the 40× scan and the model** (the same `run.json`). Then **Detect on every frame**: about 0.84 s a frame on this CPU (session 8, at the 10×), so about 3 min for 180. ⏱ ______.
2. **Fields**: ← / → browse, **g / b / u** good, bad, unsure (keys act on the view under the pointer). **Time ten fields** with a watch: ______ s.
3. *(droppable)* **Boxes**: click a box, then *right*, *wrong class →* (with the true class) or *not an object*.
4. *(droppable)* **Conflicts**: *browse* → `conflicts`, largest overlap first. *A is right*, *B is right*, *two objects*, *neither*. Write down: found ______, resolved ______.
5. **Section 6b**, the final selection: goal (*most singles* by default), min objects of the goal's classes, max debris, how many in all and per well. Write down the choice and the count ______.
6. **Section 7**: **Export the final selection to NIS**. Expected: `Wrote **…\nis-export\fov-experiment-<you>.xml**: <n> positions, mode `z``. Mode `z`: the list carries Z, not a PFS offset (the 40× scan ran with the autofocus off). ⏱ **done**.

## 10. NIS-Elements (15 min). Never dropped
1. **C1**: `smc autofocus get` (off). **Close P** (Ctrl-C) and nothing else holds the stand. Close M's browser tab is not needed (it holds no stand).
2. Open NIS-Elements, load `C:\Tools\smart-microscope-control\local\scans\2026-12-08\fov\nis-export\fov-experiment-<you>.xml` in the XY position list. Write down: loads yes/no ______, points ______.
3. Visit three stops (the first, one in the middle, the last): cells in the field and sharp? ______ / ______ / ______. A stop off by a field's width: note which way.
4. Close NIS-Elements. **C1**: `smc autofocus get`, `smc autofocus offset` (the after-NIS reads); if on: `smc autofocus disengage`.

## 11. The end (20 min). Never dropped
1. **C1**, the put-back (the stand's own values: 17794 at the 40×, 9370 at the 10×):
   ```bat
   smc autofocus get
   smc autofocus disengage
   smc objective get
   smc autofocus offset
   ```
   At the 40×: `smc autofocus offset --to 17794`. Then `smc objective set "2-Plan Fluor 10x" --confirm` (watch from the side) and `smc autofocus offset` reads 9370; if not, `smc autofocus offset --to 9370`. **Plate off.**
2. **M**: Ctrl-C (the notebook's server ends).
3. **The code back as found** (step 0's branch and commit):
   ```bat
   git status --short
   git switch main
   git log --oneline -1
   pip install -e ".[dev,ui,detect]"
   git status --short
   ```
   Expected: only ` M profiles/zeiss-observer7.cfg`, on `main`. (`git pull` on main is the owner's call, not today's.)
4. Save the consoles: `%S%\terminal-C1.log`, `-P`, `-M`.
5. Copy to the lab share, into a **new** folder: `local\scans\2026-12-08\` (the run, `run-fov.json`, `selection\`, `review\`, `nis-export\`) and `%S%`.

**What to bring back**: `version.txt`, `doctor.txt`, every turn's line, the cards of 3.2, 3.3 and 7.2, Z_eye10, Z_eye40 and the lock's offset, the notebook's counts and screenshots (6.4, 6.5), `plan40.log` and `scan40.log`'s last lines, the review file and the XML, ten fields' time, the NIS notes. Then a *Hardware session report* issue the same day, and the decision per principle: abandon, or `/idea`.

## Left for later (not in this checklist)
- #838's protocol P1–P4 and the PFS protocol (#539, #621): session 9, as written above.
- Round 1 of #733's baseline through *Run the recipe*.
- Model v3 (#736): the conflicts between two models.

Refs #198, #785, #632, #836.
