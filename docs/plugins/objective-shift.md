# `objective-shift`

The shift between the objective the cells are found with (the **origin**, the map's 10×)
and the one they are imaged with (the **target**, the scan's 40×), measured **on each
plate** from the **texture inside the wells you clicked**, seen by both objectives near
their wall. The value is the plate's: it lives in the run document, and
[`nis-export`](nis-export.md) adds it to every position of the list. The profile's
`[objectives]` is compared with it and never written. The design is
[`m3-plugins.md`](../design/m3-plugins.md) §34 and §34.8; this page is how to use it.

**The walls place the frames; they do not give the shift.** The first run at the Ti2-E
(2026-12-15) took the shift from the walls' edges and got (-48.1, +51.2) µm, where the
droplets of the same frames put it at (+17, -38) µm: the wall is a soft dark band at the 10×
(phase contrast) and a sharp edge further out at the 40× (DIC), so the two objectives do not
see it at one place, and the difference of the two circles fitted to their walls is the
difference of the imaging modes. A record written by that code (it has no `measured_from`)
is **never applied** to a list: run `objective-shift` again. The recipe *From the plate to
the NIS list* does so by itself when its shift step starts again on such a record, and says why
while it measures (a step that already ended is not opened again).

**The tool turns the turret over a loaded plate, once per edge.** It refuses to turn
anything unless you give `confirm_turns=true`, on every stand: check that both objectives
clear the plate (their working distance, the plate's height) first. The recipe *From the
plate to the NIS list* gives it after its first question named the turns.

## What it does

For each well, two edges of its wall (`sides`, the top `+Y` and the side `-X` by default,
stage directions, never opposite):

1. The objective in place walks to the wall from where the plate puts it and centres its
   frame on the wall, as `plate-walls` does.
2. The turret turns, and the other objective takes **one frame where the stage is**: no
   move between the two frames, so the stage's repeatability does not enter the shift.
3. Only when that frame shows no wall (a shift larger than half the 40× field) does the
   second objective walk and centre too; the edge records how far its frames lie apart
   (`moved_um`) and a line of `assumed` says the stage's repeatability enters that well.

4. **The texture gives the shift of the edge** (`texture_shift`). Both frames are put on one
   grid aligned with the stage, at the coarser pixel size, and band-passed (1.5 to 6 µm: the
   droplets, the debris, the cells, not the illumination). The target's part **inside its own
   wall by 25 µm** is matched over the origin's by normalised cross-correlation: the wall
   itself is left out, because it is what the two objectives see apart. The shift is where
   the match lies, target minus origin (what to add to a position found at the origin to have
   it at the target). It stands only when the best match is **1.5 times** the next one
   outside 10 µm of it; otherwise the edge has **no shift** and says why (`texture.problem`,
   *the texture does not tell*, or *too little of the well inside the wall in the target's
   frame*). Each frame is read at its own readback, so an edge whose second objective had to
   walk is measured as well.

A well's shift is its edges' (`shift_xy_um`): the mean of the two when they lie within
`max_spread_um` (5 µm) of each other; **one edge's** when the other gave none, and a line of
`assumed` names the other edge and why it gave none; **none** when the two disagree or
neither tells, and the well's `problem` names each edge's value or reason. One edge's
texture gives both axes, which is why one is enough.

The walls' two circles of one radius are still fitted, as a **record**: the difference of
their centres is `walls_shift_xy_um` on the well, and is never applied. A fit refused, or
past its bounds (a radius 10 % off the plate's, an rms above 3 pixels of the coarser
objective), is a line of `assumed` and no longer the well's problem. When the walls' shift
lies more than 10 µm from the texture's, a line says so: the wall's edges do not lie at one
place under the two objectives.

The plate's shift (`shift_xy_um`) is the wells' mean when they agree within
`max_spread_um` (5 µm). Past it there is **no shift** and `problem` names each well's:
nothing is averaged past the bound. With one well measured, its shift is used and a line
says no second well checked it. The result's `measured_from` is `"texture"`.

### When an edge does not tell

A well that shows nothing near its wall that both objectives can see (clean glass, a well
with no droplets, no debris and no cells in the 40× field inside the wall) gives no
texture, and that is a finding, not a failure. Look at the frames the run saved
(`objective-shift/<token>/`): if the inside of the well is out of focus, or the light is
off, correct that and run again; the texture must lie in the part of the 40×'s frame that is
at least 25 µm inside its wall (and within 0.45 of the frame's width of its centre). If the
other edge told, the well's shift is that edge's and a line says so. If no edge of any well told, there is **no shift** and the list is
written **not corrected**, with the reason: choose a well that holds something to see, or
image the cells' own plane.

## What it ends with

| The plate shows | The run |
|---|---|
| every edge found and told, the wells agree | `done`, `shift_xy_um` set, `measured_from` `"texture"` |
| an edge's texture does not tell, the other's does | `done`; the well's shift is the other edge's, with a line naming the first and why |
| an edge not found, a wall lost | `done`; that well's `problem` names the objective and the side (its first edge's shift, if it had one, is used with a line); the other wells go on |
| the two edges of a well disagree, or neither tells | `done`; that well has no shift and its `problem` names each edge's value or reason |
| a walls' fit refused or past its bounds | `done`, the shift is the texture's; a line of `assumed` says the fit is a record only |
| no well measured, or wells that disagree | `done`, `shift_xy_um` none, `problem` says why: the list is written **not corrected** |

A dry run, no `confirm_turns`, an objective not on the turret, a well not on the plate, a
calibration missing or of another objective, an origin whose pixel is finer than the target's
are refused before anything turns. A turn the
layer refuses, a turret that reads another label after it, a Z still moving, **a Z that
does not come back** within 5 µm of that objective's first Z in the run, a move refused or
a frame of another shape fail the run where it is: nothing is turned or moved back, and two
WARNINGs say where the stage and the turret were left. A STOP does the same and ends
`stopped`; the next run measures afresh.

An engaged autofocus is switched off once, before anything moves, and not engaged again.
No Z is set and no light is touched. On success the target is in place at the end.

### The two matrices, and the picture the operator's tool draws from them

The record keeps the pixel-to-stage matrix of each objective **as the run measured with it**
(`origin_matrix_um_per_px` and `target_matrix_um_per_px`, m3 §34.9 D21): one for each
objective, the `matrix_um_per_px` of the calibration the run used for it. The two calibration
paths in the record only name documents, and a later `camera-calibration` replaces the
run document's own, so a picture drawn from the document afterwards could be drawn with other
numbers than the measure saw. A record written before #1056 has neither (`None`, left out of the
file), and the tool then says it cannot draw that run's frames: run `objective-shift` again.

`edge_overlay` (in `texture.py`, pure) is what the operator's tool draws on the choice screen when
*The shift* is pressed ([the tool's page](../ui/tool.md#looking-at-the-shift-between-the-objectives)):
for one edge, the origin's and the target's band-passed grids **on the measure's own grid**, the
target moved by the shift, from the saved frames, the matrices and the two readbacks. It does
the measure's own steps to the pixels (the same grid, smoothing and band-pass) and **searches
nothing**: it is given the shift, so it cannot disagree with the record about what was found, and
it draws no wall. The picture is the evidence that the shift coincides the texture, and the
*Without the shift* view of the same edge is the other half of it. It needs the run's frames
(`save_frames`, on by default).

## Parameters

| Parameter | Default | |
|---|---|---|
| `origin` | | the map's objective, by turret label; the one with the larger pixel (the 10×): the texture is cut from the target's frame and looked for in the origin's, which must be wider than the template, so an origin whose calibrated pixel is below 0.95 of the target's is **refused before anything turns or moves** (two objectives of one magnification pass) |
| `target` | | the scan's objective |
| `wells` | | 1 to 4 wells, JSON list |
| `sides` | `["+Y", "-X"]` | two stage directions, not opposite |
| `calibrations` | `[]` | run documents holding a `camera-calibration` of the origin or the target; an objective with none takes the run document's own when it is of that objective |
| `confirm_turns` | `false` | the stage is clear for the turns (never kept in a preset) |
| `search_um` | 300 | how far a wall may lie from where the plate puts it, and how far the texture may lie from where the two readbacks put it |
| `max_spread_um` | 5.0 | how far apart the wells' shifts may lie, and the two edges' texture shifts of one well |
| `settle_ms` | 0 | the wait after each move |
| `save_frames` | `true` | each wall's frames under `objective-shift/<token>/origin/` and `.../target/` |

```text
smc run objective-shift -p nikon-ti2 --run-doc run.json --param origin="2-Plan Fluor 10x" --param target="3-Plan Apo LmbdD0.25 40x" --param 'wells=["B2","C3"]' --param 'calibrations=["calibrations/position-3.json"]' --param confirm_turns=true
```

The command is written for a POSIX shell. In `cmd.exe` and PowerShell 5.1, escape each
inner double quote with a backslash, as the [`smc run`](README.md#running-a-plugin-smc-run)
page says; a Windows path's backslashes are doubled inside the JSON. That form was **not
tried on a Windows shell**.

## The profile's value

When the profile's `[objectives]` has both objectives' offsets, their difference is
`profile_xy_um`. A plate's shift more than 10 µm from it is said in `assumed`, and the
plate's is used (a plate that moved, a turret knocked, or a texture misread). With none, a
line says there is nothing to compare with.

## Not verified

At the Ti2-E (m3 §34.6, §34.8.6): the texture on another plate and another well (the
droplets of water on an old glass are what B3 showed; a fresh plate with medium and cells
may show less near the wall, and then there is no shift and the list is not corrected, with
the reason); that a list moved by the texture's shift lands on the objects within 20 µm, on
two wells (the January visit); that Z comes back within 5 µm over four turns; whether the
shift changes from plate to plate (#1052). The frames are saved for those visits.

The texture is tested on the frames of 2026-12-15 (cropped, `tests/data/objective-shift-ti2-2026-12-15/`):
(+16.9, -43.0) µm on the `+Y` edge and (+19.0, -40.3) µm on the `-X` edge, against the
(+17, -38) µm the droplets gave by eye, within 5 µm. **What no gate sees**: a pattern fixed
to the camera (dust on the sensor, hot pixels) is in both frames at the same pixel and not at
the same stage position; the ratio test (1.5 times the next match) is what refuses a field
where it wins. And a plate that moved between the two frames of an edge: the stage's
readbacks are what put the two frames on one grid.
