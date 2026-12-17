# `camera-calibration`

How the camera is mounted, measured by the stage: the pixel size, the rotation
between the camera and the stage axes, and whether the image is mirrored. Every
later stage that turns a pixel into a stage position (the scan plan's grid, a
detected cell's position, the route) reads this and not an assumption.

It moves the stage a known distance in X and in Y, takes a frame after each
move, and measures how far the image moved by phase correlation. The stage is
the ruler, so the answer cannot disagree with the hardware. The design is
[`m3-plugins.md`](../design/m3-plugins.md) §4; this page is how to use it.

## When to run it

**Once per objective and camera setting** (binning, region of interest): the
calibration is of one objective and one frame shape, and the stages that read it
refuse another. Run it again after the camera has been turned or replaced.

**On a field with texture**: cells, the edge of a well, dirt on the plastic.
Correlation on a blank field returns a confident answer that means nothing, so
the plugin measures how well the frames agree *after* aligning them and refuses a
weak one (`the frames barely correlate: find a field with texture`). An
out-of-focus field fails the same way. A field that holds only a few specks of
sample (a plate with sparse cells, two beads in water) is read by a **second look**
before it is refused (below): it needs the specks, not a crowd of them, and a field
that shows nothing is still refused.

**With the light on and the light path on the camera**: a frame with no light on
it is the camera's black level and its fixed pattern, and that pattern correlates
well with itself, so the stage would be blamed for an image that never changed.
The plugin looks at the reference frame first, **before anything moves**, and
refuses one that is dark or flat (below).

It moves the XY stage by a quarter of the smaller side of the frame and back
(about 100 µm on the Ti2-E at 40×, from the datasheet's pixel size, which is
assumed). Check that the plate or the dish can move that far, and that the
objective has clearance, as for any stage move; the soft limits refuse a target
outside them.

## Running it

```text
smc run camera-calibration -p <profile> --run-doc run.json
smc run camera-calibration -p <profile> --run-doc run.json --param step_um=80
smc run camera-calibration -p <profile> --run-doc run.json --param from_run_doc=earlier.json
smc run camera-calibration -p <profile> --run-doc run.json --param from_kept=true
smc run camera-calibration -p <profile> --run-doc run.json --param search_well=B2 --param search_plate=96-well
```

| Parameter | Default | Meaning |
|---|---|---|
| `step_um` | a quarter of the smaller side of the frame, from the camera's pixel size; 50 µm when the camera reports none | The probe distance, at most 2000 µm (a larger default is capped to it). Far enough for a precise shift, and well inside half the frame (below). On a **periodic** target, a grid slide or a stage micrometer, give a step under half the period (below). **With `search_well` the bound is 500 µm** (an **assumed** half of the margin a search keeps from the wall): a step you type over it is refused before anything moves, and a derived one is cut to it with a line in `assumed` ([below](#letting-smc-find-the-field)). |
| `settle_ms` | 0 | A wait after each move, before the frame: for a stage that rings. |
| `from_run_doc` | none | Reuse the calibration in another run document, never the one `--run-doc` names. Nothing moves. |
| `from_kept` | `false` | Reuse the stand's kept calibration of the objective in place, once a check on the plate (two probes of its step and a return) says it still holds ([below](#the-stands-kept-calibration)). Not with `from_run_doc`. |
| `search_well` | none | Look for a field to calibrate on in this well (`B2`) instead of calibrating where the stage stands: the stage's position is taken as the well's centre, and fields are tried around it, nearest first, until one calibrates ([below](#letting-smc-find-the-field)). Needs `search_plate`; not with `from_run_doc` or `from_kept`. |
| `search_plate` | none | The `useq` plate name (`96-well`, `greiner-24-well`) that gives the well's size to the search. Needs `search_well`. |
| `search_max_fields` | 13 | The most fields the search tries, the start included, 1 to 13. Ignored without `search_well`. |
| `search_max_s` | 60 | Seconds after which the search tries no new field, above 0 and at most 600; the field in progress finishes, and the first is always tried. Ignored without `search_well`. |

The sequence is a reference frame, a move in +X, a frame, a move in +Y, a frame,
the return to the start, and a last frame that checks the return. Progress is
`1/3 +X probe`, `2/3 +Y probe`, `3/3 return`. The reference frame is checked
before anything moves: it must be one 2-D grey frame of the size the camera
reports, with no `nan` in it, and with light on it. A colour mode (`(height,
width, 3)`) or another region than the camera reports is refused there, with
`nothing was moved`, and so is a dark or flat frame (below).

The demo devices cannot be calibrated: the demo camera ignores the stage, so its
probes show no motion of the stage's making and the plugin says so (the tests use
the synthetic plate of `smc.testing.synthetic`, whose frames follow the stage):

```text
$ smc run camera-calibration -p demo --run-doc run.json
camera-calibration: 1/3 +X probe
✗ camera-calibration: the two moves gave parallel shifts: the frames probably hold too little texture (a sparse field, a dark or flat frame): try a field with more structure, then the light path, then the stage; the probe frames span 5138 and 5138 counts (1st to 99th percentile); step 128 µm; if this camera was calibrated at this objective before, reuse that calibration with from_run_doc=PATH_TO_ITS_RUN_DOCUMENT (nothing moves)
```

The demo's frames carry plenty of contrast (5138 counts), which tells a stand's
reader that this refusal is not about the light: the image simply did not follow
the stage. The demo camera's test pattern moves by itself, 32 px a frame (measured
2026-11-25), so the two probes read shifts that are the same and **not** the
camera's own pattern at zero shift: the second look (below) is not asked, and the
refusal has no sentence about it.

## What it leaves

A stage that ran and could not produce a usable result ends the record `failed`
with the reason, and **fills no slot**: a reader never finds a matrix it should
not trust. The reason says which of six things went wrong (seven texts: the first
is told two ways). The first ones are about the light and come before any
judgement of the shifts:

- `the camera's frame is dark or flat (the 1st to 99th percentile spans 11
  counts, under 50): is the light on and the light path on the camera? nothing
  was moved`: the reference frame has no light on it (the light path on the
  eyepiece, the lamp or its shutter off). It is judged first, so the stage did
  not move. The number is how many counts the middle 98 % of the frame spans; the
  Prime 95B's dark frame spans 11 and the dimmest lit frame measured at the stand
  177 (the floor, 50 at 16 bits, is in between; it is smaller for a camera in a
  shallower mode, 3.125 at 12 bits, which reads fewer counts for the same light).
  The 1st to 99th percentile and not the range, because one hot pixel makes a
  dark frame's range as wide as a lit one's. **A sparse field passes**: a few
  beads or cells on a dark background fill under 1 % of the frame, so the
  percentiles read it as dark, and a frame also carries light when at least 0.01 %
  of its pixels (20 of a 384 x 512 frame, 199 of 1412 x 1412) lie the floor or
  more from its median; a handful of hot pixels is far below that. The measure
  (`signal_spread`, `signal_floor_counts`, `carries_signal` and their two constants)
  lives in `smc.plugins.frame_signal`, which holds only numpy: the plate page asks the
  same question of each frame of Snap and Live (m5 §17.12 D22) and says `The frame is
  dark` with the same floor. `camera_calibration/algorithm.py` imports the names back,
  so the plugin and its tests are unchanged. `frame_signal.saturated` (at least 1 % of
  the pixels at the camera's full scale, an **assumed** fraction) is the page's; the
  calibration's own saturation refusal below is its own.
- `the camera's frame is saturated (...): lower the exposure or the light; nothing
  was moved`: the same refusal for a frame at full scale (65535 at 16 bits): the
  remedy is the opposite one.
- `the frame after the +X probe is dark or flat (...): did the light go off, or
  did the step of 96 µm leave the lit sample? the stage was sent back to its
  start`: the reference had light and a probe frame did not. The stage did move
  and the return was sent (it runs before the frames are judged; where it landed
  is not read), so the cause is the light, or a probe that left the lit sample
  (the black plastic between wells): give a smaller `step_um`. The first such probe
  is named.

The other three are what the shifts of frames with light say:

- `the frames barely correlate: find a field with texture`: nothing to lock onto.
  A field with light and no texture (a blank well) is this one, not a dark frame.
- `the two moves gave parallel shifts: the frames probably hold too little texture
  (a sparse field, a dark or flat frame): try a field with more structure, then
  the light path, then the stage`, then `the probe frames span <a> and <b> counts
  (1st to 99th percentile)`: the image did not follow the stage on one axis. The
  frames come first because they are the likelier cause: at the 40x in water, on a
  field of two 10 µm beads, the stage moved and the dust and shading fixed to the
  camera won the correlation, so both probes read a shift of zero (Ti2-E session
  5, F12, #545); the same field with more beads calibrated, and so does that field
  now, by the second look below. The next suspects are
  the light path and then the stage (a stage that ignored the command, the wrong
  camera; when the stage's own readback says it did not move, the refusal says so
  first, below). When a probe read zero, the second look ran and the reason says what it
  saw: `away from the camera's own pattern the best peaks are <a> and <b> times the
  next (1.5 asked)`, after the two figures and before the step. The two figures are the contrast of the two probe frames, as the
  dark-frame refusal above quotes it: a dark frame spans a few tens of counts, and a
  frame whose contrast is a still background can span as much as one with a lit
  sample, so the figure rules the light out and not the texture. It follows frames
  that carry light: a dark one is named above.
- `the shifts do not fit a rigid camera: did each axis move its full command?`:
  the frames agree, but the matrix they give is not a camera, because one axis
  executed a fraction of its command (about a quarter or less of it: a quarter
  when the camera is aligned with the stage, between a fifth and a third as it
  is turned) or none plus a
  little noise (a limit that clamped it, a stage that stopped short). Check the
  stage's travel on that axis, then run it again.

**The stage's own readback comes first when it says a move did not arrive** (#614).
`move_to_um` returns where the stage read it was once the move was done, and the plugin
keeps it for each probe move. A stage that accepts a command and goes nowhere gives two
shifts of zero, which the fit can only call a texture problem. When the fit refuses and
a probe's readback is within **1 µm** of the start (over both axes; 5 % of the step for a
step under 20 µm), the reason leads with that and the texture advice goes:

```text
the stage read its start after the +X probe (0.0 µm from it) and after the +Y probe (0.0 µm from it): the moves did not arrive, so the frames are not the cause; check the stage (its controller on, nothing else holding it); step 96 µm
```

With one probe it names that probe (`the stage read its start after the +Y probe (0.0 µm
from it): that move did not arrive, ...`): an axis that goes nowhere makes one column of the
shifts zero, so the shifts are parallel whatever the frames hold. The figure is the distance
the stage read from the start, to a tenth of a µm, so that a surprise at the stand is a
number to bring back. What goes with the texture advice: `PARALLEL_SHIFTS_NOTE` (it ranks
the frames first), the probe frames' spread, the second look's ratios, the wrap hint and
the reuse sentence (a reuse is no way out of a stage that did not obey). The fit's other
notes stay after the line (a weak response is a fact of the field), then `step <n> µm`. The
line says what was read, and its checks are suggestions, not a diagnosis.

Readbacks that left the start change **nothing**: the refusal is the texture one above,
byte for byte (the reason has no room to quote them: 572 of the card's 600 characters
at the longest). A fit that is trustworthy is never refused or relabelled for the
readbacks: a stage that moves and reads back its start (a stale readback) calibrates
from the images, which followed it. The tolerance is **assumed**: the demo stage lands
within 0.005 µm of a command and the fake exactly (measured 2026-11-25), and a stage that
goes nowhere reads its start with the same read; a real stage's idle readback was not
measured.

Each of the three texts above is followed by `step <n> µm`, and by `a step over 40 % of the field may
wrap: give a smaller step_um` when the step was the 50 µm fallback or more than
40 % of the smaller side. Phase correlation reports each axis's shift in
`[-N/2, N/2)`, so content moved by 200 rows of a 384-row frame reads -184: a step
beyond half the frame cannot be told from a wrong one, and the weak response
refuses it.

**A refusal for texture offers a way out that needs none.** `parallel shifts` and
`barely correlate` both end, after the step and the wrap hint, with `; if this
camera was calibrated at this objective before, reuse that calibration with
from_run_doc=PATH_TO_ITS_RUN_DOCUMENT (nothing moves)`. The tool reads no other
document, so it cannot name the file: `PATH_TO_ITS_RUN_DOCUMENT` stands for the run document of
an earlier calibration at this objective (the plate page keeps one per turret
position, below). A refusal for another reason (a dark frame, the rigid-camera
note, the stage's own readback) does not carry it: a reuse is no way out of a stage
that did not obey. The
whole reason stays within the 600 characters the plate page's card keeps of a
failure (572 at the longest: five-digit spreads, a 2000 µm step and the wrap hint).

### A sparse field: the second look

The camera's own pattern (a vignette, the sensor's column stripes, dust) does not
move with the stage. On a field that holds almost nothing of the sample it is the
highest peak of the phase correlation, at zero shift, and a stage that moved a
quarter field reads as one that did not. At the Ti2-E (session 6, F14, #625) the
10x in phase contrast on a plate with cells was refused on every field the owner
tried, the probe frames spanning 6674 and 6574 counts: the fields held a smooth
vignette, the stripes, dust and a few dark specks, and no cell (the contrast the
refusal quoted is the vignette's, not the sample's). The morning's plate of beads
had calibrated at once, and so would F12's field with more beads.

When the fit says `parallel shifts` **and** at least one probe read a shift within
2 px of zero, the plugin correlates the three frames it already holds **again**,
with the cells within 12 px of zero shift left out (the zero peak's skirt reaches 4
to 5 px), takes the strongest peak that remains for each probe, and says how many
times it stands above the highest peak more than 10 px from it. It believes the two
shifts when **both stand out 1.5 times the next** and **they are a camera's** (as
long as each other to 10 %, at a right angle to 10°, mirrored or not). The fit then
judges them as it judges any shifts (the rigid-camera check, the response, the
step), and the result is a calibration like any other, with one line of `assumed`
(below) that says it was read this way. Otherwise the refusal stands and says what
the second look saw. `measure_shift` is not changed: it is the answer for every
field that calibrates without a second look, and the return check's.

It moves nothing and takes no frame: it is arithmetic on the three frames in
memory (12 MB at 1412 x 1412 and 16 bits), after the return.

What it was measured on is **emulated**: the refused probes were never saved, so
each was rebuilt from the real 10x scan of that afternoon (the fixed pattern is the
median of 24 frames of the well; the sample's content is a frame minus it, moved by
the morning's matrix). On 148 fields of the four wells `measure_shift` read zero for
both probes on every one; the strongest peak away from zero was the true shift on
124 of them, and at 1.5 times the next the second look accepts 123, none at another
peak. On the morning's beads plate (74 fields) the figures are 67 and 60. A stage
that did not move gave at most 1.20 times the next peak (20 pairs), an empty field
1.19 (28 pairs). The numbers and the method are in
[`m3-plugins.md`](../design/m3-plugins.md) §4.4.1. **No calibration of a sparse
field was run at a stand yet**, so the two thresholds (1.5 and 12 px) are those of
the emulation and nothing more.

**The stage is returned to where it started** when the measurement ran to the
end, whether or not the fit is usable, so an empty field still gets the stage
back. After **a stop, a halt or a fault the stage is left where it is** and a
WARNING says where (`the stage is left at (x, y) µm, not returned to (x, y) µm`,
or `at an unknown position` when the position cannot be read either): a return
after the operator's stop would be another move nobody asked for. A stop before
the first move, or after the return has arrived, leaves the stage at its start,
and says nothing.

A dry run cannot measure (`a dry run cannot measure the camera; run it without
--dry-run`), but it may reuse.

A plain run keeps a calibration the second look read, as it is the operator's own field.
**A search passes over a field the second look had to read** and tries the next one
([below](#letting-smc-find-the-field)).

## The result

The slot `camera-calibration` holds a `CameraCalibration`
(`smc.plugins.slots`):

| Field | Meaning |
|---|---|
| `objective`, `image_shape_px` | What it was measured with: the turret's current objective (`null` without a turret) and the frame as `(height, width)`. |
| `matrix_um_per_px` | `M`: a pixel offset `(d_col, d_row)` from the frame centre to a stage offset `(dx, dy)` in µm. Rows grow downwards and stage Y upwards, so an upright camera without mirror is `ps · R(θ) · diag(1, -1)` ([`geometry`](../design/m3-plugins.md), §3.1). |
| `pixel_size_um` | `sqrt(abs(det M))`. |
| `rotation_deg` | The camera's rotation, in `(-180, 180]`. |
| `mirrored` | Whether the image is flipped (`det M > 0`). An upright camera is **not** mirrored. |
| `residual_um` | How far the frame's edge lies from where a rigid camera of that size and rotation would put it: near 0 for a good camera, large for a stretched or sheared image or a bad measurement. |
| `response` | The smaller of the two probes' agreement after alignment, 0 to 1. A good field is well above the refusal threshold of 0.05. When the second look read the probes (`assumed` says so), it is the smaller of the two second-look responses, which counts the camera's own pattern too: it is not evidence of the sample's texture. |
| `return_error_um` | How far the stage came back from where it started, measured on the last frame; `null` (unknown, not zero) when that frame did not correlate, when the second look read the probes (the check is blind there, below) or when the calibration was reused. |
| `step_um` | The probe distance used. |
| `reused_from` | The run document this was copied from, as typed but written with forward slashes (`as_posix()`), and never resolved; `null` for a measurement. |
| `well`, `fields_tried` | Only when a search chose the field ([below](#letting-smc-find-the-field)): the well it looked in, and each field it tried in order with the stage's readback there (`x_um`, `y_um`) and `why` it was passed over (`dark or flat`, `saturated`, `left the sample`, `no usable shift`, and for a measurement that went through and was read weakly `sparse field`, `scales differ`, `no return check`); the last is where it calibrated and has no `why`. **Left out of the dump when there was no search**, so a calibration without one is written exactly as before; a reuse keeps those of the measurement it copies, **and says so**: its `assumed` has `measured <date>: well <W> and fields_tried are of that measurement; this run searched no field` (a reuse searches no field and knows no well). |
| `assumed` | What it rests on that was not measured: see below. |

`assumed` can hold: `field search in B2 took the stage's start as the well's centre, not
read from a plate: field 4 calibrated, 3 passed over` (first, when a search chose the
field); `step of 50 µm: no pixel size was known` and `step capped at
2000 µm: ...` (probe distances, not results; in a search the cap is 500 µm, and its line is `step
capped at 500 µm for a search: a quarter of the field is further than a probe may go from a field
near the wall`, **in place of** the 2000 µm one); `sparse field: the camera's own
pattern won at zero shift, so both shifts are the strongest peaks away from it (4.7
and 4.9 times the next, 1.5 asked)` (the second look read the probes, after the step
lines and before the next one; at most 160 characters, the length the page's strip
keeps of the first line); `step of 50 µm fits poorly (18 px,
under a tenth of the 1412 px frame; residual 10.7 µm, 21 % of the step): run again
with step_um=970` (the next paragraph); `the return could not be checked:
the frame after it did not correlate (<r>)`, and `the return could not be checked: on
this field the camera's own pattern wins the correlation at zero shift` (after a second
look: the check cannot see a drift there); `the stage came back <n> µm off: its
repeatability limits the scan's stitching` (reported, not refused: above the
larger of 2 µm and four pixels); `camera calibration reused from <path>, measured
<time>` (the time of the **measurement**, whatever the chain of reuses between: see
[A reuse keeps the date of its measurement](#a-reuse-keeps-the-date-of-its-measurement)).

**A reuse labels what its measurement wrote** (#1048). On a reuse, `assumed` is the lines the
measurement wrote, each as `measured <date>: <line>` (`<date>` the UTC date of the measurement,
`at an unknown time` when the record cannot say), then this run's two lines, unlabelled and last:
`camera calibration reused from <path or kept:...>, measured <time>` and the check's `checked on the
plate: ...` (a dry run's `not checked on the plate: ...`). So `measured 2026-12-07: field search in
C3 took the stage's start as the well's centre, not read from a plate: field 4 calibrated, 3 passed
over` is a statement about the measurement of 2026-12-07, and a reuse made in B3 on 2026-12-15 is
not a stage standing in C3. A reuse of a reuse keeps the lines it was given, labelled once.

**A probe that fits poorly is named, not refused** (F6, Ti2-E session 3). At the
4x, with no pixel size in the profile, the 50 µm fallback is 18 px of a 1412 px
frame, and the fit gave 2.745 µm per pixel, 177.8° and a residual of 10.7 µm
(21 % of the step); with `step_um=900` the same stand gave 2.739 µm, 177.4° and
0.9 µm. The line is added when the step, at the **measured** pixel size, is under
a tenth of the frame's smaller side (141 px on the Prime 95B), or when the
residual is over 5 % of the step (the three good fits of that session: 0.1 to
0.5 %). The step to run again with is a quarter of the smaller side at the
measured pixel size, to two figures and at most 2000 µm, and is left out when it
is not larger than the step used (a residual that is large at a quarter of the
field is not cured by the same probe). A stand whose profile has the pixel sizes
(#401) never takes the fallback; the line also names a `step_um` you gave that is
a few pixels.

### A `done` calibration is not a proof

The plugin refuses a field with nothing to lock onto, a stage that did not move
at all, and a matrix that is not a camera because an axis did not execute its
command (about a quarter or less of it). It does **not** refuse a calibration that
is wrong in a way the correlation cannot see, and a `done` slot is read by the scan
plan as measured. Read the numbers before you trust them:

- **A stage that moves only part of the command on one axis, but more than about
  a quarter of it** (an axis at half its command, say) is not refused: the two
  axes then differ by a factor under 4 in pixel size (for a camera aligned with
  the stage; the limit moves between a fifth and a third as it is turned, measured
  on the fit). The fit is still not a
  camera, and `residual_um` is far above a good fit's (a fraction of a µm),
  though `response` is high: a large `residual_um` means the calibration is
  wrong.
- **A stage that moves a fraction of the command on both axes**, and a **periodic
  target** (a grid slide, a stage micrometer), give a clean rigid fit of the wrong
  size, with a residual of about 0: the correlation reports the shift modulo the
  period (a 96 µm step on a 80 µm grid reads as 16 µm). Compare `pixel_size_um`
  with what you expect (the objective's and the camera's nominal size) and with
  the pixel-size WARNING below; on a periodic target give a `step_um` under half
  the period.
- **A step of a few pixels** gives a result of poor precision, not an error: it
  is named in `assumed`, with the step to run again with (above).
- **A calibration the second look read rests on a few specks** (a line of
  `assumed` says `sparse field: ...`). Its `response` counts the camera's own
  pattern, so a response that looks fine says nothing about the sample; its
  pixel size, rotation and mirror are what to read, against what you expect (the
  Ti2-E's 10x measured 1.12432 µm per pixel and 178.33° on a plate of beads). And
  the return check would read the camera's own pattern as well: on such a field the
  frame after the return reads a shift of zero whether or not the stage came back
  (a return 70 µm off read 0.0 in the review of #625), so the result leaves
  `return_error_um` **unknown** (`null`) and says so in `assumed` (`the return could
  not be checked: on this field the camera's own pattern wins the correlation at zero
  shift`). Check where the stage is after the run. The result is as good as the specks are.

These checks are not made for you yet: whether a uniform scale error or a
periodic target should be refused, and against what, waits for the data of the
first calibration at the stand (#198, and #212).

## The pixel size is not written anywhere

When the pixel size the camera reports (the `pixel_size_um` entry of the
profile's `[camera]` section for this objective, scaled by the binning and the
magnifier factor) is finite and positive and differs from the measured one by
more than 2 %, a WARNING says so, **once and from the calibration the run keeps**: a field a search
passed over logs none, its INFO line is its record ([m3 §32.11](../design/m3-plugins.md) D12). For
example:

```text
the camera reports 0.5 µm per pixel for Nikon 40X Plan Fluor ELWD, measured 0.55: update the profile's pixel size
```

The profile's entry is for binning 1 and a magnifier factor of 1.0, and the layer
scales it by both, so the entry to change is the one for that objective,
**multiplied by measured ÷ reported**, not replaced by the measured number when
the camera is binned or the magnifier is not at 1.0. When the camera reports no
pixel size (no entry for the objective: a missing one is unknown, never guessed)
there is nothing to contradict, and the measured size is what to enter.

The plugin does not change the profile or the layer: the `Camera` capability has
no setter, and a stage that rewrote the stand's configuration as a side effect
would be hidden state. The scan plan takes the matrix from this slot when its
objective and frame shape match, which is the pixel size per objective the issue
asked for; the owner decides whether the profile's value follows the measurement.

## Reusing a calibration

```text
smc run camera-calibration -p <profile> --run-doc run.json --param from_run_doc=earlier.json
```

Nothing moves, and a dry run may do it. The other document's calibration is copied
when it ended `done`, was run on this profile (and was not a dry run read by a
real one), and is of **the objective in place and the frame shape of the camera**.
Otherwise the run fails and names both values, for example `the calibration in
earlier.json is of Nikon 10X S Fluor, the objective in place is Nikon 40X Plan
Fluor ELWD; put Nikon 10X S Fluor in place or run camera-calibration with Nikon
40X Plan Fluor ELWD`. The copy says where it came from in `reused_from` and in
`assumed`, has `return_error_um` null, and keeps the path as typed, written with
forward slashes and never resolved: an absolute path names a user's folder, and a
Windows path is stored as `C:/Users/...` (the run document of the same run records
the parameter in its own spelling). A path with a space is the first
`--param` value that can need quoting on Windows: put the whole item in quotes,
`--param "from_run_doc=C:\runs\Lab Book\earlier.json"`, as the
[quoting note](README.md#running-a-plugin-smc-run) says for JSON values. Not tried
on a Windows shell: check it at the stand.

**A reuse keeps the date of its measurement** (F15, #735). The runner stamps a reuse's
record with the time of the copy, and the camera drifts between days (+0.9° between two of the
Ti2-E's sessions, +0.13° between the next two): what tells you whether to trust a calibration
is when it was *measured*. Everything that reads another run document's calibration
(`calibration_dated`, and `calibration_from` for the two values the design fixed) dates a
reuse by the first `camera calibration reused from <path>, measured <time>` line of its
`assumed`, and says when it was reused apart: the record's own time. Each reuse writes the
measurement's time on its line, so a reuse of a reuse of a measurement made on 2026-11-24 says
`measured 2026-11-24T11:07:13+00:00` on both lines. A reuse made before #735 (plate 1 of Ti2-E
session 7) names the source record's own time on its line, which is right at the first step:
its first line is the one read, and it is read as it is. A reuse whose lines name no time
(a hand-edited record) is measured `at an unknown time`; the copy's time is never put in its
place. The Wells screen says `made on 2026-11-24 and reused on 2026-12-01`, the Plate screen's
lines `calibrated on 2026-11-24, reused on 2026-12-01`, the Stand screen's `Camera:` line
and pane say the measurement's time for a reuse in the run document itself, `scan-plan` and
`objective-offsets` write `calibration_measured` (the measurement's) and `calibration_reused` (the copy's, left out
of a measurement's record).

**The other document is not the one the run writes.** `--run-doc run.json --param
from_run_doc=run.json` is refused before anything is written, whichever way the one
file is spelt (relative or absolute, `./run.json`, a link):

```text
✗ parameters of camera-calibration: from_run_doc names the run document this run writes (run.json), where this run replaces the camera-calibration it would copy: name a copy of it or another run document (nothing was written). smc run camera-calibration --show-params lists the keys
```

The run marks the stage running in its own document before it reads its source,
which would be that same stage: with no refusal first, the document's calibration
ended `failed` and the morning's measurement was lost (Ti2-E session 6, F15, #626).
Copy the document (`copy run.json run-10x.json`) and name the copy, or name the
document of the calibration you mean. The check is the runner's (`check_run_doc`, [m3
§1.8](../design/m3-plugins.md)), so the plate page's expert view says the same line as
its outcome and writes nothing.

**A calibration is for the state of the stand it was measured in.** The objective
and the frame shape are compared; the Ti2-E's intermediate-magnification lever
(1.0× or 1.5×), a camera binned differently inside the same frame size, and any
other state the layer cannot read are not. The scan plan, which reads the slot,
places its tiles with the copied matrix. Reuse a calibration only for the same
objective with the lever and the camera setting as they were, and measure again
after changing either (the profile's pixel sizes are for a fixed value of both:
FM-103).

## Letting smc find the field

The calibration needs a field with cells, and ADR-0012 asks that the operator never
choose one: with `search_well` smc looks in the well for a field on which the
calibration passes its own test, and calibrates there ([m3 §32](../design/m3-plugins.md)).
At the Ti2-E (session 7, #737) the 10x on cells calibrated in 4.4 s, and the 40x on a
field of two cells was refused (peaks 1.6 and 1.2 times the next, 1.5 asked). In session 8
(#836) the 40x search **accepted** its first field, a sparse one the second look read
(`field 1 calibrated, 0 passed over`, a response of 0.445, the X and Y scales 1.06 % apart, the
return not checked) and kept it for the stand: a search now passes such a field over
(*What is passed over*, below).

```text
smc run goto-well -p <profile> --run-doc run.json --param plate=96-well --param well=B2
smc run camera-calibration -p <profile> --run-doc run.json --param search_well=B2 --param search_plate=96-well
```

**Where it looks.** Around **where the stage is, which it takes as the well's centre**: it
reads no plate (the registered plate is what `plate-walls` needs this result for), so put the
stage at the well's centre first, with `goto-well` or the Drive pad, and the result says it took
the start for the centre (the first line of `assumed`). A field on the plastic reads dark and is
passed over. **A search ends where it began, calibrated or not** ([m3 §32.11](../design/m3-plugins.md)):
the stage goes back to its start after the field that calibrated, as it does after a search that found
nothing, so a second search, or *Calibrate* pressed twice, starts where the first one did. A search that
left the stage on the field it calibrated on, as far as the reach from the centre, would take *that*
field for the centre the next time and walk its rings out of the well. The first search of a run begins
where you put the stage. The fields are fixed and the same every time:

1. the start itself, which costs no move;
2. an inner ring of six points at half the **reach**, then an outer ring of six at the reach, the
   outer ring turned by 30 degrees; thirteen fields at most. Each ring goes 0°, 180°, 60°, 240°,
   120°, 300° (stage axes, 0° is +X, counter-clockwise): two attempts in a row never sit side by
   side, so a patch with no cell does not cost two tries.

The **reach** is how far from the well's centre a frame's centre may lie and keep the whole frame
clear of the wall: half the smaller side of the well, minus half the frame's diagonal (a turned
camera puts a corner anywhere on that circle), minus a margin of **1000 µm** for the glued edge and
for the holder's estimate. With the Ti2-E's 1412 x 1412 frame and the profile's pixel sizes:

| Frame at | Reach in a 96-well (6.4 mm) | in a 24-well (15.6 mm) | in a 384-well (3.4 mm) |
|---|---|---|---|
| 4x | none (-535 µm) | 4065 µm | none (-2035 µm) |
| 10x | 1077 µm | 5677 µm | none (-423 µm) |
| 40x | 1924 µm | 6524 µm | 424 µm |

The reach keeps the **frame** clear of the wall, not the probes: a probe goes `step_um` from the
field, a quarter of the frame by default, into the 1000 µm margin that the glue and the holder's
estimate share. So **a search bounds its probe at 500 µm** (half the margin, **assumed**): a `step_um`
typed over it is refused (`a probe of 600 µm may cross the wall: a search keeps its probes within 500 µm;
give step_um of at most 500, or leave it out.`), and a derived step over it is cut to it with the line
above, which at the Ti2-E's 4x is 966.9 µm to 500 µm (the 10x's 396.8 µm and the 40x's 97.4 µm are as
they were). A plain run keeps its own bound. Where no frame keeps
clear the search tries the start alone and says so (`No other field keeps
clear of the wall at this objective`). **The margin, the rings and their order are assumed**: no
real well was read, and the first rounds at the Ti2-E record which field passed.

**The bounds.** `search_max_fields` cuts the list (the start counts), and `search_max_s` ends the
search when the elapsed time is at least that at the top of a field after the first. **The first
field is always tried and a field in progress finishes** (about 4 s at the 10x), so a search ends
within `search_max_s` plus one attempt. The measurement on each field is the one above, as it is.

**What is passed over.** Only the field's own refusals go on to the next field: a reference frame
that is dark or flat or saturated, a probe frame with no light, and a fit that does not hold when
the stage did move. Each is an INFO line in the log with the refusal's own words, never a warning.
Everything else ends the run: a camera's fault, a stage that did not arrive (after a move between
fields the readback must be within the larger of 10 µm and 2 % of the move from its target:
`it did not arrive, so the field is not the cause`), a stop, and the layer's own refusal (a soft limit, which cannot be
forced). A saturated or dark reference may be the light and not the field; the search cannot tell,
and goes on. **One exception, the first field**: a reference with no light at the start ends the
search before any move, with the light's words (below), because the start is where you put the stage,
the well's centre, and every other field of a disc around it would read the same. A dark field after
the first (it may be the plastic) and a saturated first field are passed over as above.

**A measurement that went through and was read weakly is passed over too**
([m3 §32.10](../design/m3-plugins.md), issue 841): the search exists to find a field the measurement
is sure of, and a calibration it labelled weak is not one. Three refusals, made by the search on what
the measurement returned, the first that applies being the one said:

1. `sparse field`: only the second look read it (the result's `assumed` says the camera's own pattern
   won at zero shift). A second-look read has no return check by construction, so this is its cause.
2. `scales differ`: the camera's X and Y scales are more than **1.0 %** apart, the lengths of the two
   columns of the matrix in per cent of their mean (good at any rotation and mirror). **The 1.0 % is
   assumed**: it lies between the two 40x results recorded at the Ti2-E, 0.931 % (a first-look read,
   kept) and 1.063 % (the sparse field of session 8), 0.13 % apart, and it is the second look's flag,
   not this bound, that carries session 8's case. The 10x's four results lie within 0.16 %.
3. `no return check`: the frame after the return did not correlate, so where the stage came back to
   is unknown.

There is **no floor on the response and no bound on the residual**: of the eight calibrations on file
the response of the second-look reads is 0.118 and 0.445 against 0.600 to 0.944, but on the demo a
second-look read has a response of 0.94, and the residual of the accepted 40x of 2026-11-17 (1.38 µm)
is higher than that of the refused one (1.05 µm). A bound on a number that does not separate the
stand's cases would be one chosen on the demo. **A plain run is as it was**: it keeps a second-look
read, labelled, as it is the operator's own field. The 40x kept at the Ti2-E in session 8 is such a
read, so the first search at the 40x replaces it. Each field passed over costs a whole attempt (4.1 s
at the 40x), so a well that is sparse everywhere ends on the default `search_max_s` of 60 s before the
last field, and line 2 of the failure says so.

**What it leaves.** On success the stage **goes back to where the search began** (one move of at most
the reach, 1077 µm at the 10x; its time was not measured at the Ti2-E): `well` and `fields_tried`
are in the result, the last field with no `why` (where the stage read it was on arriving there, not
where it ends), and the calibration is kept for the stand like any other that fits, fields included. A
stop asked before that return ends the run `stopped` with nothing kept, a stop wins, and the stage is
left on the field that calibrated with a WARNING that says where it is and where the search began; a
return that did not arrive is a WARNING too and keeps the calibration. A search whose first field
calibrates sends no move after its three. A caller that wants the stage on cells goes there. It never
touches Z, the autofocus or the light: with the autofocus off a field some millimetres away may be out
of focus and is then passed over as `no usable shift`.

**When the first field reads no light**, the search ends before any move, nothing is tried further,
nothing is kept and the record is `failed`, with two lines:

```text
the first field of B2 reads no light: check that the light is on and the light path is on the camera, then run again.
Nothing was moved and no other field was tried: a start with no light is the light or a stage that is not at the well's centre, and another field cures neither.
```

**When no field calibrates**, the stage goes back to where the search began (only when the search
ended normally: after a stop or a fault it is left where it is, and a WARNING says where it is and
where the search began), nothing is kept, the record is `failed`, and the text is two lines:

```text
no field of B2 calibrates (13 tried in 52 s): an expert redoes the calibration on the bench.
Every field the search keeps in the well was tried; from the start, in µm: +0,+0 no usable shift; +940,+0 no usable shift; ...
```

Line 1 is the one next action; line 2 says which bound ended it (`The time bound of 60 s was
reached`, `The bound of 5 fields was reached`) and lists the fields in the order tried, offsets from
the start, each with its word: `+0,+0 sparse field; +940,+0 no usable shift; ...`. A line 2 that
lists `scales differ` for every field of a 40x well is the number to bring back (the 1.0 % bound).

**Refused before anything moves**, each with its next action: a camera that reports no pixel size
(`measure on one field first (leave search_well out)`), a plate `useq` does not know, a well that is
not on it, a dry run, `search_well` without `search_plate` (or the reverse), and `search_well` beside
`from_run_doc` or `from_kept`: a reuse that silently ignored the search would be a trap. An explicit `step_um`
over 500 µm is refused before anything moves too, as above. The check of
`from_kept` ([below](#the-stands-kept-calibration)) does not search: on a field it cannot read it says
`move to a field with cells and run again`. **It is not given the loop** ([m3 §32.11](../design/m3-plugins.md)
D11): no stand has shown a check refused on a field of cells, the loop's judgement of a weak field
reads a **fresh** measurement and a reuse has no return check (every field of it would be passed over),
and what a check returns is a verdict on a kept calibration, not a calibration. When a stand session
shows a check refused on a sparse field, an issue with the numbers designs it.

## The stand's kept calibration

A run folder is per plate, and the operator's tool cannot ask which document holds
yesterday's calibration. So **every calibration that succeeds and fits is also kept on the
stand's PC** (ADR-0012, [m3 §30](../design/m3-plugins.md)), and `from_kept=true`
reuses it with the date of its measurement, once it is young enough and a short check
on the plate says the camera has not moved since. A dry run, a refusal, a measurement
that fits poorly and a reuse of either kind keep nothing.

**Where.** One JSON file per profile and objective, the latest measurement only:
`<store>/<profile>/camera-calibration@<objective>.json`, every character of the names
outside `A-Z a-z 0-9 . _ -` written `_`, then the name made one name on every system:
**lower case** (`40x` and `40X` are one file on Windows and on a Mac, so they are one
here, and the second measurement replaces the first), **no trailing dot** (Windows drops
it: `nikon.` is `nikon_`) and **no device name** (a profile `CON`, or `Aux.log`, is the
folder `_con`, `_aux.log`) (`nikon-ti2/camera-calibration@3-plan_apo_lmbdd0.25_40x.json`;
`no-objective` without a turret). Two turret labels of one stand that differ only in case
are therefore one objective to the store: the profile gives its positions distinct names.
The store is the folder the environment variable
**`SMC_STAND_DATA`** names, or `~/.smc/stand-data` when it is unset or blank: outside any
run folder and outside the checkout. The bench's service and an expert's console may run
under two Windows accounts, and two homes are two stores, so a stand's PC sets it for both
([the service](../ui/service.md), [the PC's setup](../hardware/microscope-pc-setup.md)), to
**a full path**: a relative value (`stand-data`, `.\store`) would be a different folder for
each process, and it is refused, not resolved (`~` is expanded first). On Windows a full path
starts with a drive letter and a separator (`C:\smc\stand-data`) or is `\\server\share\...`;
`\smc\stand-data` (no drive) and `C:store` (no separator) are the current drive's and the
drive's current folder, so they are refused too, and the quotes and `%VAR%` of a value typed
in `cmd` are part of it, not expanded. The
record names its profile, objective, the time of the measurement (UTC, to the second) and
the run document that measured it; the run document of a reuse names only the label
`kept:<profile>/<objective>`, never a path. A record is written whole or not at all; one
that cannot be read, is not UTF-8 or JSON, is of another profile or objective, or is
dated without a time zone is refused, never used. A record written with capitals by an
earlier version is found where the file system folds case (Windows, a Mac) and reads as
nothing kept where it does not (Linux): measure again, nothing is renamed.

**A measurement that fits poorly is kept nowhere.** The store holds one record, the latest,
and a quick probe of a short step would replace a good calibration with one its own
precision line says to measure again (`step of 20 µm fits poorly (20 px, under a tenth of
the 384 px frame): run again with step_um=96`); the next `from_kept` would then be refused
as too short to check. So a measurement with a precision line is **not offered to the
store**: the record kept before, if any, stays as it was, and the result's last `assumed`
line says `not kept for the stand: it fits poorly, so the calibration kept before, if any,
stands`. With nothing kept before, a `from_kept` is refused as `no camera calibration is
kept ...`, which is the next action the precision line points to. A shorter step that fits
is a good measurement and replaces a longer one.

**A keep that fails does not fail the measurement.** The calibration is still the run's
result, a WARNING names the store's file and the error, and its last `assumed` line says
`not kept for the stand (<the OS's words>): a from_kept will not find it` (for a relative
`SMC_STAND_DATA`, `not kept for the stand (SMC_STAND_DATA is a relative path): ...`). Set
`SMC_STAND_DATA` to a folder the account can write, as a full path, and measure again.

**The reuse**, in this order; each refusal ends with the one next action:

1. **Something is kept** for this profile at the objective in place, and it reads.
   `no camera calibration is kept for nikon-ti2 at 2-Plan Fluor 10x: an expert runs
   camera-calibration there, on a field with cells`, or `the kept calibration at ...
   cannot be read (<reason, at most 60 characters>): an expert redoes it` (the WARNING
   has the whole reason). A hand-edited record whose matrix cannot be inverted is one of
   those, before anything moves and in a dry run too: `... cannot be read (its matrix
   cannot be inverted, determinant 0): an expert redoes it`. A relative `SMC_STAND_DATA`
   is told as `the stand's store is the relative path "stand-data": set SMC_STAND_DATA to
   a full path and run again`.
2. **The frame shape** is the camera's: `... is of a 1412 x 1412 frame, the camera
   gives 706 x 706: an expert redoes it at this binning`.
3. **Its age** is within the profile's `[kept] camera_calibration_max_age_days` (14 by
   default): `... was measured 2026-11-20, 15.0 days ago, over the 14 days the profile
   allows: an expert redoes it`. A record dated more than a minute after the PC's clock
   is refused too.
4. **A dry run stops here**: nothing moves, and the result says `not checked on the
   plate: a dry run moves nothing`.
5. **The check**: the stage is waited for, a reference frame, a move of the kept
   `step_um` in +X, a frame, one in +Y, a frame, and the return (progress `1/3 +X check`,
   `2/3 +Y check`, `3/3 return`), with `settle_ms` after each move. It is the
   measurement's loop: a stop or a fault leaves the stage where it is with a WARNING, and
   the return runs before anything is judged. In each probe frame the peak of the
   correlation is looked for **in a window around where the kept calibration puts the
   content** (20 px, or 5 % of the probe when longer), so two cells over the camera's own
   pattern are enough: the plain correlation reads such a field as a stage that did not
   move. The two shifts give a matrix, which is compared with the kept one.
6. **The judgement**: a probe whose peak does not stand 1.5 times over the best one
   outside the window is either `the image moved 50 px from where the kept calibration of
   2026-12-04 puts it: the camera was turned or changed; an expert redoes it` (a clear
   peak lies outside the window) or `the check could not read this field (its peaks stand
   0.8 and 0.7 times the next, 1.5 asked): move to a field with cells and run again`.
   Then a turn over `camera_calibration_max_turn_deg` (0.5°) or a change of pixel size
   over `camera_calibration_max_scale_pct` (1.5 %) is `the camera turned +0.95° and its
   pixel size changed -0.01 % since the kept calibration of 2026-12-04 (0.5° and 1.5 %
   allowed): an expert redoes it`; a mirrored image and shifts that are no rigid
   camera's are refused as well. A kept step too short for the window to clear zero
   shift (under about 32 px), or over the 2000 µm of the largest probe (a hand-edited
   record), is refused before anything moves. When a probe's readback is the start
   (a stage that accepted the move and went nowhere), a refusal of the field says so
   first, with the measurement's words (`the stage read its start after the +X check
   ...: check the stage`). An account with no home folder and no `SMC_STAND_DATA` is
   told to set it.
7. **The result is the kept calibration**, not the check's matrix: it was measured on a
   field an expert chose, and the check says only that it holds. `reused_from` is the
   label, `return_error_um` is null, and `assumed` ends with `camera calibration reused
   from kept:<profile>/<objective>, measured <time>` (so that a later `from_run_doc` of
   this run keeps the measurement's date, as above) and `checked on the plate: turned
   +0.00°, pixel size +0.00 % since measured (0.5° and 1.5 % allowed)`.

What the check read on the demo stand (m3 §30.1, measured again on this code): a camera
left as it was reads +0.00° on a textured field and -0.18° with ±0.47 % on two cells over
the camera's own pattern; a camera turned by +0.9° reads +0.95° (textured) and +1.02 to
+1.08° (two cells); turned by -0.9° it reads -0.90° on texture but only **-0.54°** on two
cells, where the sparse field's own bias of -0.18° eats into the margin over 0.5°. The
three limits are **assumed** until a session measures the check at the Ti2-E
(`profiles/nikon-ti2.toml`'s `[kept]`, #773).

## The page's own documents, one per turret position

The plate page's offsets block (*Measure the offsets between objectives*, [the plate
page](../ui/plate-page.md#measure-the-offsets-between-objectives), #501) makes one calibration
document per objective, **each in a run document of its own** and never in `run.json`: a run
document holds one `camera-calibration`, the latest attempt, and the plate registered with the
10X was registered with the 10X's. Written into `run.json`, a calibration at the 40X replaces
it and the plate goes out of date (FM-216). The Stand screen's *Calibrate the camera* writes into
the same documents instead of `run.json` when the plate was registered from its walls under
**another** objective than the one in place, and into `run.json` otherwise (the first calibration
of a stand, a plate registered by eye, the plate's own objective: the run document's calibration is
the one `plate-walls` reads); the expert view's *Run camera-calibration* still writes `run.json`,
and its `from_run_doc` reuses a position's document into it (the way to register the plate afresh
at another objective). The page's button runs this
tool as `smc run camera-calibration --run-doc calibrations/position-<n>.json` would, with the
objective in place and the form's `step_um` and `settle_ms`, in a `calibrations` folder it makes
beside the run document. `<n>` is the objective's turret position, its label's index plus one,
and the file's name is that number and never the label (a label is free text, and the document
holds the objective). A new calibration at the same position replaces its document, and a
failed or stopped one leaves it with no usable calibration until one succeeds: the page says
so before the click. That includes a calibration the tool **refuses for a dark frame**: the page
waits while the light reads off (`LightSource.is_on()`, read again at the click; an unknown light
refuses nothing, and neither does a light that reads off while the core's auto-shutter is on, as
on the Ti2-E, whose lamp opens for the snap), but a frame that is dark with the light on is still
the tool's refusal and still replaces the document. A document names an objective and its file a position: the page checks the
record it wrote against the objective of the button (a turn at the handset during the run says
`it measured <other>, not <objective> as the button said ...`), and lists a document that is not
its position's with a line of its own and leaves it out of the empty field's default.
`objective-offsets` reads these documents with `calibration_from`, one per
objective, as it reads any typed path; a terminal makes the same documents with any name.

## What reads it

The scan plan, the cells stage and the route read the matrix as the sections above
say. **The plate page reads its rotation and mirror for the image's sides and the
arrows' direction** (#327): a wall is named on the image (`left`, `right`, `top`,
`bottom`) and the layer takes stage directions (`-X`, `+X`, `-Y`, `+Y`), so the page
maps one to the other with the latest usable calibration, whatever its objective,
since the turn belongs to the camera's port and mirrors and not to the objective. It
also says under the Drive pad what each arrow does to the image. Without a usable
calibration the page refuses to capture a wall and says to run this plugin; a camera
more than 5° from a quarter turn names no side. The table that reads a camera's
sides is in [`plate-registration.md`](plate-registration.md#wall-touches).

**Run it again after a change of camera port or light path**: a calibration is of the
path it was measured in, and the page does not know that the path changed.

## Not verified here

Nothing in this page was measured on a microscope. The pixel size at 40× on the
Ti2-E (0.275 µm per pixel is the datasheet's, assumed), the rotation and mirror of
its camera, and the stage's repeatability are for the first hardware session
(#198).

The two checks of #408 were built from frames and fits the Ti2-E gave in sessions
2 and 3 (the Prime 95B only), and run on the synthetic plate: the dark-or-flat
floor of 50 counts, the tenth of the frame and the 5 % of the step. **Not run at a
stand**: the refusal with the light path on the eyepiece, the line at the 4x with
no pixel size in the profile (it should suggest about 970 µm), and the floor on
the camera's other modes (binning, gain, a 12-bit mode: the floor follows the
bit depth the camera reports, and no 12-bit frame was measured). A dark frame
whose spread is above the floor, or a lit one under it, is a number to bring back.

The second look (#625) was built from probes **emulated** out of the stand's own 10x
scan, and built on a seeded synthetic sparse field. **Not run at a stand**: a
calibration at the 10x in phase contrast (Ph1) on the plate with cells, or on any
sparse field, which should read the morning's 1.12432 µm per pixel and 178.33°; and
one on a field the tool must still refuse (an empty well). The two thresholds, 1.5
times the next peak and 12 px around zero shift, are the emulation's. A ratio or a
shift that surprises is a number to bring back.

The field search (#774) was built on the demo stand and a synthetic plate whose cells are
placed by the test: a field with no cell and one whose only cell leaves the frame are passed
over, forty cells calibrate. **Not run at a stand**: the search at the 10x in a well with cells
and at the 40x in a well with sparse cells (which field passed, how many were passed over, the
time, the autofocus on and off between fields); whether the 1000 µm margin keeps the fields off
the glued edge and whether the rings (0.5 and 1.0 of the reach) and their order are right for the
lab's plates (the first rounds read them in `fields_tried`); and the failure's text, read at the
stand. The 10 µm and 2 % of a move that did not arrive are assumed as well.

The passing over of a field read weakly (#841, [m3 §32.10](../design/m3-plugins.md)) was built
from the eight calibrations on file (the run documents of the Ti2-E, 2026-11-10 to 2026-12-07), the
two recorded 40x results played in place of the measurement, and the demo stand. **Not run at a
stand**: the search at the 40x in a well with sparse cells (which field passed, how many were passed
over as `sparse field`, `scales differ` and `no return check`, the time); that the 1.0 % bound on the
X and Y scales lets a good 40x field pass (it lies 0.07 % above the 40x of 2026-11-17, 0.931 %, and
that is all the evidence there is); and the kept 40x calibration (a second-look read) replaced by a
first-look read and checked on a plate (the check of the kept 40x was never made, #836).

The stage's own line (#614) was built on a stage double that goes nowhere and on the demo
stage. **Not run at a stand**: a calibration with the stage disabled or held by the vendor
software, which should read the start after each probe (the distance read then is the
number to bring back, against the 1 µm tolerance, which is assumed), and a calibration on
a field the stage can move but the frames cannot show (it should keep the texture text).
