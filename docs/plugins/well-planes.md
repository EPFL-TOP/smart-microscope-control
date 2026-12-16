# `well-planes`

Takes each well's plane of cells at the map objective as an **autofocus offset**, so that the
map's scan can engage each well at its own plane (`scan`'s `well_offsets`). One lock holds one
offset: PFS keeps the plate's bottom at one distance, and the cells of two wells of one plate lay
up to 13.6 µm apart under it at the Ti2-E, against a depth of field of about 6 µm at the 10x.
The design is [`m5-web-ui.md`](../design/m5-web-ui.md) §30.13; this page is how to use it.

The recipe `plate-to-nis` runs it in its `map` step (version 10), with the wells clicked. It runs
from the bench too, with `wells` typed.

## At the stand

1. Register the plate (`plate-walls`, or `plate-registration`), with the map objective in place.
2. Go to the first well, focus on its cells and **lock the autofocus** there: that lock is the
   reference.
3. Run it with the wells, the first being the one locked:

   ```text
   smc run well-planes -p nikon-ti2 --run-doc run.json --param 'wells=["B2", "B3", "C5"]'
   ```

   The command is written for a POSIX shell, which keeps the double quotes of the JSON
   inside the single quotes. In `cmd.exe` a single quote is not a quote: write the value
   as [`smc run`](README.md#running-a-plugin-smc-run) gives it, double quotes outside and
   a backslash before each inner one, `--param "wells=[\"B2\",\"B3\",\"C5\"]"` (not tried
   on a Windows shell, as on [`plate-registration`](plate-registration.md)). A value that
   arrives broken is refused before anything moves.

4. It ends **asking** in the second well (below). Look at the cells with Live, lock the
   autofocus and turn the focus knob if they are not sharp, then run it again with `--resume`.
   Each run answers one well and asks in the next; the last one ends `done`.

| Parameter | Default | Meaning |
|---|---|---|
| `wells` | (required) | The wells, as a JSON list, at least one and each once: the first is the reference, the others are swept in that order. |
| `range_um` | 30 | The sweep's half-range around the plane the reference's offset holds in a well, in µm (at most 50 and the Z jog limit). |
| `step_um` | 2 | The distance between two planes, in µm. |
| `score` | `brenner` | As [`focus-on-cells`](focus-on-cells.md). |

**The range and the step are assumed, not measured at the 10x** (D62): 2 µm is about a third of
the 10x's depth of field, ±30 µm is twice the span measured under one offset plus a margin. The
result's `assumed` says so. A stand changes them with `[suggest.well-planes]` once a visit has
measured them.

## What it does

1. **Checks, before anything moves** (a dry run too). The stand's autofocus must lock (a
   Definite Focus, which holds focus one shot at a time, is refused); every well must be on the
   registered plate; on a fresh run the autofocus must be on and locked (a read that fails is not
   locked: `lock the autofocus on the cells in B2 first`) and the stage inside the first well, in
   the frame of the objective in place; the sweep must fit the Z jog limit and the soft limits.
2. **The reference**: the first well's offset and Z, read under the operator's lock.
3. **Each next well**, one per run: the autofocus switched off and read back (no lock crosses a
   wall), one XY move to the well's centre, the offset set to the reference's (the autofocus off:
   no Z moves), and a lock there. The sweep is `focus-on-cells`' own, around the Z that lock
   holds, the autofocus off. A plane whose Z, read again once, is still off its target (the
   Ti2-E's late 8 µm reads) is **left out** with a WARNING (`the plane at 14.00 µm of the sweep
   in B3 is left out: ...`) and counted in the sweep's `left_out_um`; the sweep goes on. The
   sweep's own frame of its best plane is kept as `well-planes/<well>.tif` (its `z_um` that
   plane's readback): no move is made for the picture. Then Z goes back to the centre before the
   lock; a miss there is a WARNING (`Z did not read the centre after the sweep in B3 ...`) and the
   well goes on, since the lock drives Z itself.
4. **A peak**: locked again at the reference's offset, then up to three **corrections**: a
   locked `focus_by_um` towards the peak, Z read again under the lock. A factor of the 10x was
   measured between 5.9 and 10.8 units/µm, so one move may fall short: hence a loop. Each
   correction is split into moves within the offset's jog limit (`[safety]
   max_autofocus_offset_jog` over the factor), so no move needs `force`. Within 1 µm of the
   peak, it asks `confirm`; still outside after three, `off-target`. With no `[autofocus]
   offset_per_um` for the objective in place, or no offset jog limit, no correction is made: a
   peak the lock already holds is confirmed, any other is asked by hand (`off-target`).
5. **No peak** (`flat`, `at-edge`, `two-peaks`), or no lock: locked again at the reference's
   offset, so that Live shows the well at the first well's plane, and it asks for a focus by
   hand.
6. **Asks**: the checkpoint keeps the planes taken and the question, and the run ends `failed`
   with `waiting for the operator in B3: ...`.

**The answer** (`--resume`): in the asked well, locked, nothing is sent; with the autofocus off and
Z within 1 µm of where the run left it, it is locked at the offset in place; with Z moved and the
autofocus off, it refuses (`Z was moved in B3 with the autofocus off, and a lock would leave that
plane: ...`): a lock would drive Z to the offset's plane, not to where the operator focused. Not
in the well (the recipe's *Try again* goes through the first well), it moves back and locks. The
offset and Z read under the lock are the well's plane: `sweep` when a confirmation left the offset
the corrections made (to 0.5 units), else `operator`.

A STOP, or a failure, between two wells keeps the planes taken: `--resume` goes on with the next
well, and no well is measured twice.

**A sweep that ends** keeps its curve in the checkpoint (`failed_sweep`: the readbacks and scores
of the planes that landed, the targets left out, the peak when one was found, and what ended
it), and the failure says so (`...; the curve read is kept in the checkpoint (29 planes, peak at
16.98 µm)`). It ends on a camera or drive error, a frame not written, a STOP or a halt, and in
two cases of its own:

- `only 8 of 31 planes of the sweep landed on their target, fewer than 9`: the peak needs nine
  planes to read its noise;
- `2 planes next to the peak at 16.98 µm did not land (12.00, 14.00 µm): the peak is not
  bracketed`: one plane left out where the peak is made moves it by at most half a step, and the
  operator confirms it; two moved it 2 µm on a measured curve.

`--resume` then measures the well again, and keeps no `failed_sweep`: the failed attempt's record
is where its curve is read.

## The result

`planes`, in the order of `wells`: each well's `source` (`reference`, `sweep`, `operator`), its
`z_um` and `pfs_offset` read under the lock, the sweep's difference `dz_um` from the reference's
plane and its curve, and why it was asked. An offset is never kept beyond the run document: after
a reconnect, the scan refuses an offset the stand has not seen locked since it was opened.

## On the demo

`demo-sample` images one flat plane as shipped. Its `[sample] well_plane_um` places a well's
cells at their own Z and `lock_follows_offset` makes its autofocus hold Z at the offset over
`[autofocus] offset_per_um` (see [`profiles/README.md`](../../profiles/README.md)); the tests
write a variant with both.
