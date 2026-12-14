# `goto-point`

Drives the stage to a stage point, in µm, and the focus to its Z when one is given. It is what
the operator's tool sends when **Drive** is on and a mark is clicked on a well's mosaic
([the `marks` screen](../ui/tool.md#the-marks-screen)); from the console it does the same.

```text
smc run goto-point -p <profile> --run-doc run.json --param x_um=2500 --param y_um=-1250.5 --param z_um=33
```

| Parameter | Default | Meaning |
|---|---|---|
| `x_um` | (required) | The stage's X to go to, in µm. |
| `y_um` | (required) | The stage's Y to go to, in µm. |
| `z_um` | none | The focus drive's Z to go to, in µm, after the XY move. Left out, Z is not moved. |

The tool is new: a microscope PC updated with `git pull` sees it only after
`pip install -e .` in the smc folder (a plugin is registered when smc is installed); until
then `smc run` answers `no plugin named 'goto-point'`.

## What it does

It keeps [`goto-well`](plate-registration.md)'s rules for a move, without a plate: the point
is already in stage micrometres.

1. **An engaged autofocus is switched off and read back** before anything moves. A lock carried
   from one well into the next drives Z to the plane its offset names there, with nothing
   holding the objective. The result's first `assumed` line says so: `the autofocus was
   switched off before the move, so that no lock crossed a well's wall: engage it again at the
   point`. A switch-off that fails, or a PFS that still reads on after it, ends the run before
   anything moves: `... switch it off at the stand, then run goto-point again`.
2. **One absolute XY move.** It is not jog-guarded (crossing a plate is legitimate travel),
   and a target outside the profile's `xy_soft_limits_um` is refused by the layer and cannot
   be forced.
3. **With `z_um`, one absolute Z move**, inside `z_soft_limits_um`. A Z asked of a stand with
   no focus drive is refused before the XY move: `a Z was asked and this stand has no focus
   drive: leave z_um out to move XY only`.

A STOP pressed during the XY travel does not send the Z move.

## The result

| Field | Meaning |
|---|---|
| `target_um` | `(x, y, z)` as asked; `z` is `null` when no Z was asked. |
| `x_um`, `y_um` | The stage's readback after arrival, read once. |
| `z_um` | The focus drive's readback after arrival; `null` when Z was not moved. |
| `autofocus_switched_off` | `true` when an engaged autofocus was switched off before the move. |

In a dry run nothing moves, the readbacks are the target, and the last `assumed` line says
`dry run: the stage did not move; x_um and y_um are the target`.

The record fills the slot `goto-point`, which no tool reads: it is the trace of a move.
