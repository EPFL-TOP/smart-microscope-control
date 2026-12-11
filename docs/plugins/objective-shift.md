# `objective-shift`

The shift between the objective the cells are found with (the **origin**, the map's 10×)
and the one they are imaged with (the **target**, the scan's 40×), measured **on each
plate** from the walls of the wells you clicked. The value is the plate's: it lives in the
run document, and [`nis-export`](nis-export.md) adds it to every position of the list. The
profile's `[objectives]` is compared with it and never written. The design is
[`m3-plugins.md`](../design/m3-plugins.md) §34; this page is how to use it.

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

Each well's points are fitted as **two circles of one radius**, one per objective, and the
well's shift is the difference of the centres, target minus origin (what to add to a
position found at the origin to have it at the target). The fit, not the edges'
positions, because a wall is a curve and the two frames have two widths: an edge read as
its points' median is off by the arc (about 24 µm over the Ti2-E's 10× frame).

The plate's shift (`shift_xy_um`) is the wells' mean when they agree within
`max_spread_um` (5 µm). Past it there is **no shift** and `problem` names each well's:
nothing is averaged past the bound. With one well measured, its shift is used and a line
says no second well checked it.

## What it ends with

| The plate shows | The run |
|---|---|
| every edge found, the wells agree | `done`, `shift_xy_um` set |
| an edge not found, a wall lost, a fit refused | `done`; that well's `problem` names the objective and the side; the other wells go on |
| no well measured, or wells that disagree | `done`, `shift_xy_um` none, `problem` says why: the list is written **not corrected** |

A dry run, no `confirm_turns`, an objective not on the turret, a well not on the plate, a
calibration missing or of another objective are refused before anything turns. A turn the
layer refuses, a turret that reads another label after it, a Z still moving, **a Z that
does not come back** within 5 µm of that objective's first Z in the run, a move refused or
a frame of another shape fail the run where it is: nothing is turned or moved back, and two
WARNINGs say where the stage and the turret were left. A STOP does the same and ends
`stopped`; the next run measures afresh.

An engaged autofocus is switched off once, before anything moves, and not engaged again.
No Z is set and no light is touched. On success the target is in place at the end.

## Parameters

| Parameter | Default | |
|---|---|---|
| `origin` | | the map's objective, by turret label |
| `target` | | the scan's objective |
| `wells` | | 1 to 4 wells, JSON list |
| `sides` | `["+Y", "-X"]` | two stage directions, not opposite |
| `calibrations` | `[]` | run documents holding a `camera-calibration` of the origin or the target; an objective with none takes the run document's own when it is of that objective |
| `confirm_turns` | `false` | the stage is clear for the turns (never kept in a preset) |
| `search_um` | 300 | how far a wall may lie from where the plate puts it |
| `max_spread_um` | 5.0 | how far apart the wells' shifts may lie |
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
plate's is used (a plate that moved, a turret knocked, or a wall misread). With none, a
line says there is nothing to compare with.

## Not verified

At the Ti2-E (m3 §34.6): what a wall's edge looks like at the 40× on a wet well, at the Z a
turn leaves; that two wells agree within 5 µm and a cell chosen on a 10× frame lands within
20 µm of its 40× field's centre; that Z comes back within 5 µm over four turns. The frames
are saved for that visit.

**What no gate sees**: the fit takes both objectives' `find_wall` as reading the same
physical edge. A wall that the 40× reads a few micrometres away from where the 10× reads it
(a meniscus shadow, a threshold that differs with the magnification) moves the shift by as
much in every well alike: the wells agree, the rms stays small, and the run ends `done`.
Only the stand's check above, a cell chosen at the 10× and found at the 40×, shows it.
