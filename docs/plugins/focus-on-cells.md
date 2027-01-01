# `focus-on-cells`

Sweeps Z a few micrometres around where the stage is, takes a frame at each plane,
scores each frame's sharpness and finds the sharpest plane. Every frame of the sweep
is kept as a TIFF with its Z, so a run is also a **Z-stack** that
[`scripts/dev/focus_scores.py`](#scoring-the-stacks-offline) scores offline. The design
is [`m3-plugins.md`](../design/m3-plugins.md) §21; this page is how to use it.

PFS locks on the plate's bottom and holds the plane its offset names. The cells sit a
few micrometres above it, by an amount that differs from well to well. This tool finds
that plane at one place; [`scan`](scan.md#the-focus-on-the-cells-cell_focus) runs the
same sweep at every field (or once per well) with `cell_focus`.

## At the stand

1. Put the objective you will image with in place (40× for the cells), move to a field
   with cells, and **lock PFS on the cells** by eye (m2 §12.10.7). With PFS locked, the
   sweep is centred on the plane PFS holds; with PFS off, on the Z where the stage is.
2. Run it:

   ```text
   smc run focus-on-cells -p nikon-ti2 --run-doc run.json
   smc run focus-on-cells -p nikon-ti2 --run-doc run.json --param range_um=5 --param step_um=0.5
   ```

3. Copy the run's `cell-focus/<token>/` folder to `local/` and score it (below).

It never moves XY: it sweeps where the stage is.

| Parameter | Default | Meaning |
|---|---|---|
| `range_um` | 10 | The sweep's half-range, in µm (above 0, at most 50, and at most the stand's Z jog limit). Measured at the Ti2-E's 40×, m3 §21.11.6: the cells' focus curve is 9-11 µm wide at half its rise, and ±10 µm at 1 µm finds 17 of 24 cell peaks where ±5 µm finds 3. |
| `step_um` | 1 | The distance between two planes, in µm (0.1 to 10, and at most `range_um`). At least 9 planes and at most 101: the sweep measures its noise between neighbouring planes. |
| `score` | `brenner` | `brenner`, `normalized-variance`, `gradient-energy` or `laplacian-variance`. |
| `relock` | true | Lock PFS again after the sweep, when it was locked at the start. |

**`range_um` is measured; the other defaults are chosen.** `brenner` is chosen from the
literature and the step is chosen (the rule against the noise was measured at 1 µm);
the range is the sweep session 6 measured (m3 §21.11.6).

## What it does

1. **Checks, before anything moves** (a dry run too). PFS, when the stand has one and it
   is on, must be locked (`the autofocus is on and not locked: lock it on the sample, or
   switch it off to sweep around the Z where it is`); its offset is then read. The
   profile must set `[safety] z_soft_limits_um` (`focus-on-cells moves Z: the profile
   must set [safety] z_soft_limits_um`: unknown limits are not no limits). `range_um`
   must not exceed the Z jog limit (`[safety] max_z_jog_um`, else 100 µm): the sweep's
   moves are absolute, so the layer's jog guard does not see them, and the tool bounds
   their reach by the same number. Every plane must lie inside the soft limits (`the
   focus sweep around 4195.2 µm would reach 4201.2 µm, outside the soft limits …`). On
   Windows, the longest frame path must be shorter than 260 characters while it is
   written, as for [`scan`](scan.md#what-is-checked-before-anything-moves).
2. **Switches PFS off** for the sweep and reads it back off. A Z move under a lock is
   undone by the relock before the frame, and stepping the PFS offset needs the 40×'s
   offset factor, which is not measured (m2 §12.10.9).
3. **Sweeps**: for each plane in increasing Z, a move with the readback compared with
   the command, a frame, its score, and the frame written as
   `cell-focus/<token>/<k>.tif`, `<k>` being the plane's number in the sweep. A Z read
   more than a quarter step off its command is read **once again** after 0.3 s (the Ti2-E
   returned the plane before on one move in 504): the second read is the readback, and an
   INFO line says the first was stale. Read off again, **that plane is left out** (the
   Ti2-E also read 8 µm off, m3 §21.13): it takes no frame, a WARNING names both reads,
   `sweep.left_out_um` lists its target, the file numbers have a gap, and the sweep goes
   on. The run ends only when fewer than 9 planes landed, or when two of them are missing
   next to the peak, so a sweep planned with exactly 9 planes has none to spare.
4. **Finds the peak**: the scores are smoothed over three neighbouring planes, and the
   sweep's own noise is read between its neighbouring planes (hence at least 9 planes).
   Only a sweep with **one clear interior maximum** is taken. It is **flat** (an empty
   field, or noise) unless the smoothed rise stands ten times that noise; a smoothed best
   on the second or second-to-last plane is **at an edge** (the focus may be outside the
   sweep); and a second maximum that reaches half the best's rise and stands ten noises
   above the dip between the two makes **two peaks** (brightfield of unstained cells can
   lose contrast exactly at focus and show a maximum on either side). Otherwise the best
   plane is refined through a parabola on its two smoothed neighbours. Flat, at an edge
   and two peaks **keep the centre**, and the result says which. The bound is read against
   the noise, not against a fixed rise: no fixed rise told an empty field from one with a
   cell on session 6's 49 real sweeps (m3 §21.11).
5. **Goes where the run leaves Z**, with one move after the sweep: back to the centre
   when PFS is to be locked again (so that it starts from the plane it held) or when
   there is no peak, else to the refined plane. No picture is taken there: `best_file` is
   the sweep's own frame of its best plane. A miss on this move (the Z read off twice)
   does not lose the result: a WARNING says where Z did not read, the run goes on to the
   relock, and, unless PFS then locked, `assumed` also says `check Z before imaging: it
   did not read <the best plane|the centre> after the sweep (…)`. A STOP pressed during
   the last plane is seen before this move.
6. **Locks PFS again** (`relock=true`): PFS takes Z back to the plane it holds. When the
   lock does not come, `assumed` says `the autofocus did not lock again: it is off`.
   With `relock=false`, `assumed` says `the autofocus was left off, at the best plane`
   (or `at the centre`; with no place after a miss, since Z was not read there), and Z
   stays where it is.

An autofocus that holds focus one shot at a time (Definite Focus 2 on the Zeiss
Observer 7: `Autofocus.can_engage()` is `False`) is `none` for this tool: it is never used
and never relocked, and the tool switches nothing off itself (`autofocus` is `none`,
`pfs_offset` and `relocked` are `null`). A periodic mode that another program left on is
not refused: the layer's Z interlock suspends it at each move of the sweep. The tool reads
that mode before the sweep, and `assumed` says what became of it:

- `the autofocus's periodic mode, which another program had switched on, was switched off
  during the focus sweep; smc does not switch it on again`;
- `… still reads on after the focus sweep: switch it off before imaging`;
- `check the autofocus's periodic mode before imaging: … could not be read (…)` when a
  read failed, before the sweep (`whether another program had switched it on`) or after it
  (`another program had switched it on, and whether it is off now`). What to do comes
  first, because the page's strip cuts a line's end.

A dry run sends nothing, so it switches nothing off and says nothing of the mode.

## What you get

The slot `cell-focus` holds a `CellFocusResult` (`smc.plugins.slots`):

- `folder`: `cell-focus/<token>`; `files`, one TIFF per plane that landed, in the
  sweep's order (the planes of `sweep.z_um`); `best_file`, the one of them at the best
  plane, within half a step of `best_z_um` (`null` without a peak). No `best.tif` is
  written; a record from an older smc names one and still reads.
- `sweep`: the `score`, the `centre_um`, the Z **readbacks** (`z_um`), the `scores`,
  the `outcome` (`peak`, `flat`, `at-edge`, `two-peaks`), `best_z_um` (set only for a
  peak) and, when planes were left out, their targets (`left_out_um`).
- `autofocus` at the start (`locked`, `off`, `none`), its `pfs_offset` when it was used,
  `relocked` (`null` when it was not used or not relocked), the `objective`, the XY
  readback, and `z_um`, read at the end.

Each TIFF is the frame in the camera's own dtype, with `{"z_um", "z_command_um",
"score", "score_name"}` as its JSON metadata.

## What each refusal and failure means

- **A refusal before anything moves** (above) moves nothing and writes nothing.
- **A failure during the sweep** keeps the frames taken and says where it ended: `the
  focus sweep ended at plane 3 of 11 (SafetyRefusedError: …); the 2 frames taken are kept
  in cell-focus/<token>/; the autofocus was left off; Z was left where it stopped`. A
  failure after the sweep names that step instead of a plane (`the move to the best
  plane`, `the move back to the centre`) and, when the sweep had found its peak, says
  where (`the sweep had found its peak at 15.00 µm`): the curve is in the frames, each
  with its Z and score. A PFS that still reads on after its switch-off names `the
  switch-off of the autofocus`. Nothing moves to put anything back: Z stays where it
  stopped and PFS stays off. Lock PFS again yourself before you image.
- **Too few planes, or a peak not bracketed**, end the run the same way, with nothing
  moved after the sweep: `the focus sweep ended (only 7 of 11 planes of the sweep landed
  on their target, fewer than 9); …`, or `the focus sweep ended (2 planes next to the
  peak at 17.00 µm did not land (12.00, 14.00 µm): the peak is not bracketed); …`. One
  plane left out, anywhere, costs only that plane.
- **A frame that cannot be written** (a full disk, a share that dropped, a file a viewer
  holds open) ends the run with the OS's reason; the frames before it are kept, and,
  when PFS had been switched off, the text ends `; the autofocus was left off; Z was
  left where it stopped`.
- **A halt or a stop** is not a failure: the run ends where it is. When PFS had been
  switched off, a WARNING says it was left off and Z where it stopped.

There is no checkpoint: a run is one sweep, and `--resume` starts it again.

## Scoring the stacks offline

```text
python scripts/dev/focus_scores.py local/cell-focus/* --csv scores.csv --plot plots
```

Each folder is one stack: the TIFFs whose metadata has `z_um` (the `best.tif` of a run
from an older smc is left out).
It prints one row per plane (Z, the four scores) and, per score, the outcome and the
refined Z of the same peak finder the tool uses, with its prominence (the smoothed rise
over the noise; a peak needs more than 10). `--csv` writes every row with its
folder; `--plot` writes one PNG per stack (each score divided by its maximum, against Z)
when `matplotlib` is installed, and says so when it is not. The script expands a pattern
such as `local/cell-focus/*` itself, since cmd.exe and PowerShell do not. A folder with
fewer than 9 frames is reported and skipped; a TIFF without `z_um` is left out and
counted; a frame Windows refuses to read for a moment is read again, and one that stays
unreadable skips its stack (a curve with a hole in it would mislead). Exit 0 when one
stack was scored and every output asked for was written, else 1.

What to read from it at the stand: which score peaks within 1 µm of the focus you set by
eye, whether the curves show two maxima, and what range and step the sweep needs.

## What it does not do

- It does not change the PFS offset, and neither does the scan with it (m3 §21.2 D1): a
  frame keeps the lock's offset, a reading. The [`route`](route.md) derives, for its
  stops, the offset of the cells' plane from the frame's distance from the lock's plane
  and the profile's factor for the objective (the 40×'s is in the profile since session
  3), or leaves it out and says why (m3 §26); the NIS-Elements export says when an offset
  was derived. Carrying the cells' plane into the offset while scanning is a later
  change.
- It never moves XY, turns the turret, or returns to a start position.
- It does not choose the score or the defaults: session 3 does (§21.10).

## Trying it without a microscope

On the `demo-sample` stand, the frames blur by `|z| / 10` pixels around Z = 0, a
stand-in for defocus: a sweep from 10 µm with `range_um=25` and `step_um=5` finds Z = 0
within a few hundredths of a micrometre (from 20 µm the sharp plane is the sweep's second
and the sweep is at an edge, as it should be). The demo's autofocus is off when it opens.

```text
smc run focus-on-cells -p demo-sample --run-doc run.json --param range_um=25 --param step_um=5
```

## Not verified

Nothing here was run at a microscope. At the Ti2-E, 40× on a plate with cells, PFS locked
on them (m3 §21.10): the sweep on a few wells and `focus_scores.py` on their stacks (which
score peaks at the by-eye focus within 1 µm, whether the curves have two maxima, the
defaults of range and step); the PFS lock held after the relock (`smc autofocus get`) and
how far Z moved in it; the time per plane and per field; whether a Z readback lands within
a quarter step of its command. The 40×'s offset factor at the offsets the route uses, and
that NIS-Elements engages PFS at a derived offset on the cells' plane, are for the route's
own check (m3 §26.9).

The rule against the noise (m3 §21.11.5) was fitted to session 6's recorded sweeps (49,
one well of cells and one of beads in water) and not run at a stand: whether the frames
taken at the found plane are sharper than the centre's, how many sweeps of a well find a
peak, how often the Ti2-E's Z read is stale and whether 0.3 s covers it (each read again
that was fresh is an INFO line in the log), and the factor of 10 on another plate,
objective or exposure (each sweep's prominence is recomputed from the run document's
scores, and `focus_scores.py` prints it).
