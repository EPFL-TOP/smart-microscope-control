# `scan-plan`

Which wells to image, and which fields of each, as numbers: a grid of fields in
every chosen well, sized from what the camera really sees, in the order a scan
will visit them. It **moves nothing**: it reads the camera's frame and pixel size
and the turret, so it runs in a dry run like at any other time. The scan, which
takes the frames, reads this plan and not the wells again. The design is
[`m3-plugins.md`](../design/m3-plugins.md) §7; this page is how to use it.

It needs the plate to have been registered: the `plate` slot of the run document
(filled by plate registration, #19, or plate finding, #20) says where the wells
are and how the plate is turned.

## Running it

```text
smc run scan-plan -p <profile> --run-doc run.json --param wells=A1:B6
smc run scan-plan -p <profile> --run-doc run.json --param wells=all --param coverage=0.33
smc run scan-plan -p <profile> --run-doc run.json --param wells="A1, C*, *12" --param rows=5 --param columns=5
smc run scan-plan -p <profile> --run-doc run.json --param wells=B2 --param objective="Nikon 40X Plan Fluor ELWD"
smc run scan-plan -p <profile> --run-doc run.json --param wells=B2 --param objective="Nikon 40X Plan Fluor ELWD" --param calibration=cal-40x.json
```

| Parameter | Default | Meaning |
|---|---|---|
| `wells` | (required) | The wells to image: see [Choosing wells](#choosing-wells). Put the whole `--param` item in quotes when the list has a comma or a space (`--param "wells=A1, C*"`): PowerShell 5.1 may read an unquoted comma as its array operator and split the argument in two. Not tried on a Windows shell: check it at the stand. |
| `serpentine` | true | Visit alternate plate rows in reverse: a raster drives back across the plate at the end of every row, a serpentine does not (for rows next to each other: see [Choosing wells](#choosing-wells)). |
| `objective` | the one in place | The objective to plan for, by its label on the turret. **The turret is never turned**: this is whose pixel size the plan uses, and whose frame the plate is moved into: see [The plate in the objective's frame](#the-plate-in-the-objectives-frame). |
| `overlap` | 0.1 | Fraction of a field shared with its neighbour, from 0 to under 0.9. A cell on a boundary then appears whole in one of two fields. |
| `coverage` | 1.0 | Fraction of the well's width the grid spans: 1 is edge to edge, 0.33 the middle third (up to 1.5, which runs past the well). Ignored when `rows` and `columns` are given. |
| `rows`, `columns` | derived | Fields along Y and along X, 1 to 100 each. Give both or neither. |
| `clip_to_well` | true | Keep only the fields whose frame meets the well: see [Clipping](#clipping-to-the-well). |
| `pixel_size_um` | none | Plan with this pixel size (rotation 0, no mirror) instead of a calibration's or the profile's. Not with `calibration`. |
| `fields_from` | none | A run document holding a `route`: plan the fields it chose instead of a grid (a path relative to the working directory, as `from_run_doc`). Copy the document after the survey scan and give the copy. Not with `rows`, `columns`, `coverage`, `overlap` or `clip_to_well`. See [The fields a selection chose, at another objective](#the-fields-a-selection-chose-at-another-objective). |
| `calibration` | none | A run document holding a `camera-calibration` made with the plan's objective in place, for a plate registered with another objective (a path relative to the working directory, as `from_run_doc` of `camera-calibration`): its matrix is used, rotation and mirror included. A calibration of another objective or frame in it is **refused**, never set aside. Not with `pixel_size_um`. See [A calibration from another run document](#a-calibration-from-another-run-document). Under *Advanced* on the plate page, **which gives it itself** at an objective other than the one the plate was registered with, from the position's document the Stand screen's *Calibrate the camera* made (`calibrations/position-<n>.json`: [the plate page](../ui/plate-page.md), m5 §18.6 D24); a typed value wins. |

The demo has no plate, so the run document needs a `plate` stage first (here one
written for the occasion: a 96-well plate with A1 at `(1000, -500)`, registered with the
10×). The result of a run on the demo, with the 10× in place and the camera's own 1.0 µm
per pixel, looks like this (abridged):

```text
$ smc run scan-plan -p demo --run-doc run.json --param wells=A1:B2 --param rows=2 --param columns=3
✓ scan-plan done in 0.0 s — run.json, stage scan-plan
{
  "assumed": [
    "no camera calibration for Nikon 10X S Fluor: rotation 0 and no mirror assumed"
  ],
  "plate_plan": { ... },
  "wells": ["A1", "A2", "B2", "B1"],
  "objective": "Nikon 10X S Fluor",
  "pixel_size_um": 1.0,
  "matrix_source": "profile",
  "image_shape_px": [512, 512],
  "fov_um": [512.0, 512.0],
  "overlap": 0.1,
  "rows": 2,
  "columns": 3,
  "fields": [
    { "well": "A1", "index": 0, "name": "A1_0000", "x_um": 539.2, "y_um": -269.6 },
    ...
  ],
  "estimate_s": null,
  "estimate_without_autofocus_s": null,
  "plate_objective": "Nikon 10X S Fluor",
  "objective_shift_um": [0.0, 0.0]
}
```

## The plate in the objective's frame

A plate registered with the 4x or the 10x is scanned with the 40x, and two objectives
do not centre the same feature at the same stage position. The `plate` records the
objective it was registered with (`objective`, see
[`plate-registration`](plate-registration.md#the-objective-the-plate-was-registered-with)),
and the plan moves it into the frame of the objective it is **for** (`objective`, in
place or asked for) before a field is laid, by the offset between the two in the
profile's `[objectives]` ([`profiles/README.md`](../../profiles/README.md#objectives-offsets-between-objectives)).
So `plate_plan`, every field and the `scan` that visits them are the planned
objective's, and A1, every well centre and every field move by the same shift. Only XY
moves: no Z offset is applied. It is the planned objective that counts when it is not the
one in place: `scan` refuses to run a plan with another objective in place.

The result keeps `plate_objective` and `objective_shift_um`:

| `plate_objective`, `objective_shift_um` | Case |
|---|---|
| the planned objective, `[0.0, 0.0]` | The plate was registered with the planned objective: nothing is moved, and no line is added. |
| another objective, `[-37.5, 12.25]` | The offset between them is measured: every field and every well is the registration's plus the shift. |
| `null` | The plate does not record its objective, the objective in use is unknown (a stand with no turret), or the offset is not measured (no reference, or no entry for one of the two): the fields are the registration's own, **not corrected**. The first line of `assumed`, before the camera's, says which, and a WARNING is logged. Unknown is never taken as zero. |

The profiles hold no offset until session 3 has measured them (m2 §13.6), so until then
a plan for another objective than the one the plate was registered with says that it is
not corrected.

## Choosing wells

Items are separated by commas or spaces and read in this order:

| Item | Means |
|---|---|
| `A1` | One well. `a01` is `A1`. |
| `A1:D6`, `B2-B5` | The rectangle between two corners, in any order. The dash is the port's spelling and reads the same: `B2-D2` is a run down a column, not along a row. |
| `C*` | Every well of row C. |
| `*3` | Every well of column 3 (`*03` too). |
| `all` | Every well (`ALL` too). |

Names are the plate's own, taken from `useq`: `AA3` is a well of a 1536-well plate,
and `A*` is the row `A`, not every name that starts with the letter. A well name
with a space in it (`A 1`) is two items, because a space separates items: write
`A1`.

**What cannot be read is an error, not a skip.** An item that is not in the table, or a
well that is not on the plate, fails the stage with one message that lists every such
item, and nothing is planned:

```text
$ smc run scan-plan -p demo --run-doc run.json --param "wells=A1, Q99"
✗ scan-plan: wells not understood on a 96-well plate: 'Q99'; give wells as A1, B2-B5, A1:D6, C*, *3 or all
```

(`nikon-control` skipped what it could not read and left the caller to compare the
count it asked for with the count it got; nobody did, and a wrong well set is only
found hours into an overnight run.) A text that selects nothing fails with `no wells
selected`. Duplicates are removed, keeping the first.

**The order you type is not the order of the scan.** The wells are put in plate order
(by rows), and with `serpentine` every other **plate row** is reversed: `B2, B1, A2, A1`
is visited as `A1, A2, B2, B1`. The result's `wells` and the `useq` plan's
`selected_wells` are in that order, and so is everything downstream (the scan, the
route). The reversal goes by the row's place on the plate (B, D, ...), not by its place
in the visit, so rows that are not next to each other all run left to right: `A*, C*`
visits `A1`..`A12` and then `C1`..`C12`, and the stage drives back across the plate
between them (298.6 mm of travel against 216.0 mm if `C` ran in reverse). Select
neighbouring rows, or one row at a time, to keep the serpentine's saving.

## Where the pixel size and the matrix come from

Every field position, and later every cell turned into a stage position, rests on the
camera matrix (rotation, mirror and pixel size). The plan takes it from the first of
these that exists, and **says which in `matrix_source` and what it assumed in
`assumed`**:

1. **`pixel_size_um` given**: `"parameter"`, an upright camera with no mirror. `assumed`:
   `pixel size given as a parameter; rotation 0 and no mirror assumed`.
2. **`calibration` given**: `"camera-calibration"`, the matrix of the `camera-calibration`
   in that run document, rotation and mirror included, and the result's `calibration_from`
   and `calibration_measured` say which document and when it was measured (for a document
   that is a reuse, the measurement's date, and `calibration_reused` the copy's). The document's own
   `camera-calibration` is **not read**, not even one of the same objective: the parameter
   was asked for. A document that cannot be used, or whose calibration is of another
   objective or frame, is refused, not set aside: see
   [A calibration from another run document](#a-calibration-from-another-run-document).
3. **A `camera-calibration` of the same objective and frame shape in the run document**:
   `"camera-calibration"`, measured, rotation and mirror included. One of another objective
   or frame is not used, and `assumed` says why:
   `camera calibration not used: it is of <its objective>, the plan is for <this one>; give calibration, a run document whose camera-calibration was made with <this one> in place`,
   or `camera calibration not used: it is of a frame of (512, 300), the camera gives (300, 512)`
   (shapes are `(height, width)`; `an unknown objective` stands for a stand without a turret,
   which has no objective to give a calibration for, so its line has no hint).
4. **The stand's configured pixel size**: `"profile"`, an upright camera with no mirror.
   For the objective in place (or a stand without a turret) it is the **camera's own**
   size, which includes the binning and the magnifier. For **another objective** it is
   the turret's, which is the profile's entry **for binning 1**, and `assumed` says so:
   `pixel size of <objective> from the profile, for binning 1: the camera's binning is not applied`.
   Either way: `no camera calibration for <objective>: rotation 0 and no mirror assumed`
   (`<objective>` reads `this stand` without a turret).
5. **None**: the plan is refused.

```text
$ smc run scan-plan -p demo --run-doc run.json --param wells=A1 --param objective=Objective-2 --param rows=2 --param columns=2
✗ scan-plan: no pixel size for Objective-2: run camera-calibration with it in place, or add it to the profile's [camera] pixel_size_um
```

A pixel size of 0 means "not measured" and is never defaulted; a size that is not
finite and positive (`nan`, a negative number, infinity, which is above 0) is refused
the same way (FM-104). `objective` must be a label of the turret
(`objective 'Nikon 60X' is not on the turret: ...`), and on a stand with no turret it
cannot be checked, so it must be left unset. A turret at an **empty position** has no
objective in place, so a plan for "the one in place" is refused (`no objective is in
place: the turret is at an empty position; ...`) and one for a named objective is not.

A calibration is used only when its matrix can be inverted, because the cells and the
route turn a stage position into a pixel through that inverse: a singular one (a run
document edited by hand, another tool filling the slot) is refused with
`the camera matrix cannot be inverted (determinant ...); run camera-calibration, or
give a pixel size`. Nothing else checks that a calibration agrees with itself: its
`rotation_deg` and `pixel_size_um` are copied as they are, and the field of view comes
from its matrix.

**What is not read.** Nothing in the camera interface reads the binning, and the Ti2-E's
intermediate-magnification lever (1.0× or 1.5×) is not read either; the profile's sizes
are for a fixed value of both (FM-103). A plan for an objective that is not in place does
not know the binning of the camera, and a **calibration measured with the lever or the
binning at another value is used as if it matched** when objective and frame shape
agree. Calibrate with the stand as it will be scanned.

### A turned camera leaves gaps

The grid is **axis-aligned in the stage frame** and its step is the extent of the
camera's footprint, so a camera turned by a few degrees leaves gaps between fields at
the corners. With a calibration, the plan checks the rotation folded to the nearest
multiple of 90° (a camera at 90° or 180° fills its box) and, when gaps open, says so
in `assumed` and what to do:

```text
the camera is turned 3.5° from the stage axes: at overlap 0.1 the grid leaves gaps between fields; use overlap=0.13
the camera is turned 30.0° from the stage axes: no overlap below 0.9 closes the gaps between fields; straighten the camera
```

Gaps are reported when `sin φ > overlap / 2`, which is from 2.9° at 10 % overlap, while
the design measured the first real gap on a square frame at 3.8°
([`m3-plugins.md`](../design/m3-plugins.md) §7.3). A matrix from the profile or a
parameter assumes no rotation and never says this.

**The rule is that of a roughly square frame.** It takes only the rotation, and on a wide
frame gaps open sooner than it says. Measured on a 512 × 2048 frame (a wide region of
interest) at 10 % overlap: 4.8 % of the area the grid spans is imaged by no field at
2.5°, where the check says nothing, and at 3.0° it suggests an overlap of 0.11 and 6.2 %
is still uncovered at that overlap. A 300 × 512 frame, the shape of the demo camera used
in the tests, is at 0 % at both 2.5° and 3.5°. With a wide region of interest, straighten
the camera as far as you can, and do not take the absence of a line for a proof that the
grid is closed. (The check should take the frame's shape: a follow-up, since its
signature is the design's.)

## A calibration from another run document

A plate registered with the 4× and scanned with the 40× needs the **40×'s** camera
matrix, and a run document holds one record per plugin, so one `camera-calibration`.
Running the 40×'s into `run.json` replaces the 4×'s that the registration was made
with: `plate-walls` is then stale, and `plate` with it (`plate-walls read its inputs
from an earlier run`). Without it the plan sets the 4×'s aside and plans with the
profile's size, **rotation 0 and no mirror assumed**. That is wrong for a camera that is
turned: the route takes a cell's stage position from the plan's matrix, and with the
Ti2-E's camera turned about 177° (session 3, #405) a cell at `(dx, dy)` pixels from a
field's centre is routed to about `(-dx, -dy)`, up to about 270 µm off at the 40×.

So the 40×'s calibration lives in a **run document of its own**, and `scan-plan` is told
where with `calibration`. The same rule loads it as `objective-offsets` loads its targets'
calibrations ([`objective-offsets`](objective-offsets.md)), and `run.json` keeps the
registration's.

**Registered at one objective, scanned at another:**

```text
smc objective set "<the 40× label>" --confirm
smc run camera-calibration -p <profile> --run-doc cal-40x.json
smc run scan-plan -p <profile> --run-doc run.json --param wells=A1:B6 --param objective="<the 40× label>" --param calibration=cal-40x.json
```

`run.json` still holds the 4×'s `camera-calibration` and the registration: the plate stays
usable. The plan's `matrix_um_per_px` and `pixel_size_um` are the 40×'s, its
`matrix_source` is `camera-calibration`, `calibration_from` is `cal-40x.json` (as typed,
with forward slashes, never made absolute) and `calibration_measured` when it was
measured, to the second. Nothing in `assumed` says the camera is straight. The plan logs
`camera calibration of <objective> from <document>, measured <when>` at INFO. When the
document is a reuse of another one (`camera-calibration`'s `from_run_doc`), `<when>` is still
the measurement's, the line ends `, reused <when>` and the plan's `calibration_reused` is the
time of the copy (#735: the plan used to name the day of the copy as the day it was measured);
for a measured calibration the key is left out of the written plan.

What it refuses, with the document's path and never a fallback to the profile's size,
because you named that document:

| Document | Refusal |
|---|---|
| holds no usable `camera-calibration` (not there, not `done`, another profile, a dry run read by a real plan) | `in <where>: ...` the runner's own reason, or `<where>: ...` when it cannot be read |
| its calibration is of another objective | `the calibration in <where> is of <was>, the plan is for <now>: give calibration a run document whose camera-calibration was made with <now> in place` |
| its calibration is of another frame (binning or region of interest) | `the calibration in <where> is of a frame of (512, 300), the camera gives (300, 512) (binning or the region changed): run camera-calibration into it again with this camera setting` |
| `pixel_size_um` is given as well | `give pixel_size_um or calibration, not both` |

**What it does not do.** The plan does not become stale when `camera-calibration` is run
again into the document it read: the plan records when the calibration was measured, and
that is all. `scan` refuses a camera whose size has moved more than 10 % from the plan's;
for a plan that read another document its advice names it: `run camera-calibration into
cal-40x.json, then scan-plan, again with the stand as it is now`, because sending you to
`run.json` is what makes the plate stale. Only the plan reads a calibration from another
document: `plate-walls` still reads the one in its own run document, the 4×'s that the
registration was made with, and `route` takes its matrix from the plan, so a route follows
the 40×'s.

## The fields a selection chose, at another objective

A whole well at the 40× is about 1500 fields and a quarter of an hour. A fast 10× scan says
where it is worth going: `route`, run on it with the 40× as its imaging objective, chooses
the 40× fields (with the selector you name), and `fields_from` plans **those fields only**
instead of a grid. `scan` then visits them as it visits any plan (m3 §28).

```text
smc run scan-plan -p <profile> --run-doc run.json --param wells=B2:C6 --param objective="<the 10× label>"
smc run scan -p <profile> --run-doc run.json
smc run cells -p <profile> --run-doc run.json
smc run route -p <profile> --run-doc run.json --param objective="<the 40× label>" --param selector=... --param fields_per_well=...
copy run.json run-10x.json
smc objective set "<the 40× label>" --confirm
smc run scan-plan -p <profile> --run-doc run.json --param objective="<the 40× label>" --param wells=all --param fields_from=run-10x.json --param calibration=cal-40x.json
smc run scan -p <profile> --run-doc run.json --param cell_focus=map --param focus_map=run-10x.json --param autofocus=off
```

**Copy the run document right after the survey** (`copy` on Windows, `cp` elsewhere), and
name the copy. A run document holds one record per plugin: the 40× `scan-plan` run into
`run.json` replaces the 10× plan that the route there rests on, so the route turns stale
there, and the copy keeps it. The same copy is the focus map of `scan`'s `cell_focus=map`
([`scan`](scan.md)); `calibration=` is the 40×'s own document, as in
[A calibration from another run document](#a-calibration-from-another-run-document).

What the plan is:

- **The wells are the plan's, the order within a well the selection's.** The planned wells
  are those `wells` names that hold at least one of the route's stops, in this plan's own
  order (`serpentine` as for a grid); a well's fields are its stops in the route's order. A
  well is visited in one piece even when the route's orderer went back and forth between
  wells. A named well with no stop is **left out** of the plan and listed in
  `selection.wells_without_fields`; a stop of a well not named is left out and counted in
  `selection.fields_left_out`.
- **XY only, moved by the offset between the two objectives.** Each field is its stop plus
  the profile's offset from the objective of the selection's scan to the plan's (m2 §13),
  by the rules of [The plate in the objective's frame](#the-plate-in-the-objectives-frame).
  The stops' Z and PFS offset are never read: they are the 10×'s, not a focus at the 40×;
  the Z at each field is `scan`'s. **Until the profile holds the 40×'s offset** (#548), the
  offset is not measured: the fields are where the 10× saw the objects, **uncorrected**,
  and `assumed` says so. At the Ti2-E on 2026-11-24 the difference between the two
  objectives was about 180 µm, so an object could sit near a frame's edge or outside it.
- **No grid.** `rows`, `columns` are 1 and `overlap` 0; `plate_plan` holds the wells with
  one position at each well's centre, and `fields` is the truth, as for every plan. Each
  field is named `<well>_<index:04d>` and keeps the name of its stop in `stop`. `rows`,
  `columns`, `coverage`, `overlap` and `clip_to_well` given with `fields_from` are refused
  (`fields_from plans the fields a selection chose: <names> are not read with it; leave
  them unset`).

What it refuses, before anything is written, so that `scan` never starts on a field it
should not visit:

| Case | Refusal |
|---|---|
| the document cannot be read, or holds no usable `route` (not there, not `done`, stale, another profile, a dry run read by a real plan) | `<where>: ...` or `in <where>: ...`, the runner's own reason |
| its `route` or its `scan-plan` is not one this smc reads | `the route in <where> is not one this smc reads; run route again there` (or `the scan plan in ...`) |
| the selection's plan rests on another registration of the plate | `the selection in <where> was chosen on another registration of the plate (<theirs> against this run's <ours>)` |
| the route chose fields of another objective | `the selection in <where> chose fields of <a>, the plan is for <b>: run route there with objective=<b>, or plan for <a>` |
| a field, moved, lies outside its well | `field <stop> of the selection lies at (<x>, <y>) µm in the plan's frame, outside well <well>: check the offsets of the profile's [objectives], or run route again` |
| a field lies outside the stage's soft limits | `field <stop> of the selection lies at (<x>, <y>) µm, outside the stage's soft limits x [...], y [...] µm` |
| more than 10000 fields in one well | `the selection holds <n> fields in <well>, more than 10000 a well` |
| no field in the wells named | `the selection in <where> holds no field in the wells named (<wells>); it chose fields in <its wells>` |
| `fields_from` names the run document this run writes | `fields_from names the run document this run writes (<path>), where this run replaces the scan-plan that its route was made from: name a copy of it or another run document (nothing was written)` |

What it assumes, in this order after the plate's frame line: `the fields are the <n> that
selector '<s>' chose in <where> (measured <when>), each well's in the selection's order`;
the line of an offset that was not applied; the wells named that hold no field; the
fields left out in wells not named; a selection whose field size differs from the plan's
by more than 1 % (`neighbouring fields may overlap or leave a gap`); and `the stage
reports no soft limits: the selection's fields were not checked against its travel` on a
stand that has none. A camera turned from the stage axes says nothing of a grid's gaps
here: there is no grid. The plan logs `<n> fields in <k> wells chosen by <selector>, from
<where> measured <when>; shift <shift or 'not applied'>` at INFO. `scan` adds that the
rest of each well was not scanned ([`scan`](scan.md)); `cells`, `density` and a later
`route` read the frames that were taken, and a later selector reads `selection`.

## The grid

`rows` and `columns` default to the number of fields that span `coverage` of the well,
from the field of view in stage axes (width for columns, height for rows) and the well
size from `useq`: per axis `ceil((well × coverage − field) / (field × (1 − overlap))) + 1`,
and one field for a well that a single field already covers. On a 96-well plate (a 6400 µm
well) at 40× with a 332.8 µm field, that is 20 × 20 at 0 % overlap and 7 × 7 for
`coverage=0.33`. The camera's frame is rarely square, so rows and columns differ.

A default that is **derived from the pixel size is derived from the very value that may
be wrong**, so a derived grid over 100 per axis is refused with the pixel size it came
from, instead of a plan of a million fields:

```text
$ smc run scan-plan -p demo --run-doc run.json --param wells=A1 --param pixel_size_um=0.001
✗ scan-plan: the grid would be 13889 × 13889 fields per well at 0.001 µm per pixel: check the pixel size, or give rows and columns
```

The 100 bounds **a well**, not the plan: the grid is built for every well before it is
clipped, at about 1.4 KB a field. Measured on a 96-well plate, `wells=all` with
`rows=100` and `columns=100` is 960 000 fields built in 8.6 s and 1.4 GB of memory (106 752
kept after clipping), and a 384-well plate would need about four times that. Nothing yet
bounds the total (a follow-up); give the wells and the grid you mean.

### Clipping to the well

A field that misses the well images only plastic. With `clip_to_well` (the default) a
field is kept when its **frame** meets the well, not when its centre is inside: for a
round well, when the distance from the well's centre to the frame is below the radius;
for a square well, when the frame and the well's rectangle (turned by the plate's
rotation) are not separated. The shape of the well is `WellGeometry`'s, the one place
that knows it. On a 96-well plate at 40× with the Ti2-E's assumed camera (1412 × 1412
pixels of 0.275 µm) and 10 % overlap, a 19 × 19 grid keeps 305 of its 361 fields.

`index` counts from 0 in each well over the fields that were kept, and `name` stays
`useq`'s (`A1_0003`), so a gap in the names is a clipped field. A well that no field
touches is refused (`no field of the grid touches well A2: ...`) rather than left out of
the scan without a word.

## The estimate

`estimate_s` is the time of the scan in seconds, **only when a `timings` stage is in the
run document**: each stage move between two fields (the first field costs none), **one
lock of the autofocus in each well** when the stand has an autofocus and the timings know
its cost, and each snap, as measured. A lock is charged per well and not per field because
the scan switches the autofocus off at each well's wall and its first field locks it again:
a continuous autofocus costs nothing at the fields that follow. (Until #549 the estimate
charged the lock at every field: three scans at the Ti2-E ran 2.7 to 3.3 times faster than
the page said.) The result carries a second figure, `estimate_without_autofocus_s`, the
same without any lock: the time of a `scan` with `autofocus=off`. It is equal to
`estimate_s` when nothing was charged to leave out (a stand with no autofocus, or timings
with no lock time) and never above it. The plan names no mode itself: the plate page's
`Time` line takes the figure that its `autofocus` field names.

**An autofocus that holds focus one shot at a time** (Definite Focus 2 on the Zeiss
Observer 7: `Autofocus.can_engage()` is `False`) never locks, so no lock is charged, whatever
the `timings` stage says (one written before `timing` knew it may hold a refocus): the two
figures are equal, and the estimate's own line is the second one below, which says nothing of
a lock.

What the timings assumed (a refocus that was not timed, soft limits the stage did not
report) is named in `assumed`, one line each starting with `timings:`, and then the
estimate's own lines, starting with `estimate:`. With a lock counted there are two:
`estimate: the autofocus holds its lock between fields and locks again once in each well
(2 locks); one that refocuses at each field would take longer` (the layer cannot tell an
autofocus that refocuses at each field from one that holds its lock, so the plan assumes
the second and says so), and `estimate: the timed moves, locks and snaps; it leaves out
each frame's write, a lock lost in a well, a channel change, the cells, the report and the
export`. With none counted there is one, `estimate: the timed moves and snaps; it leaves
out each frame's write, a channel change, the cells, the report and the export`. What the
figure leaves out was about a fifth of the real time at the Ti2-E (the figures came to 0.77
to 0.82 of three real scans, to be measured again at the stand): it is not modelled, and
not guessed. Without timings both figures are `null`: unknown, not guessed, and no
`estimate:` line. A dry run is the same plan, and gives the same estimate. A plan written
before #549 has no second figure and an `estimate_s` that charged a refocus at every
field; it loads as it is, and running `scan-plan` again replaces it.

## The result

The slot `scan-plan` holds a `ScanPlanResult` (`smc.plugins.slots`): `plate_plan` (a
`useq.WellPlatePlan` of the registered plate with the wells in visiting order and the
`GridRowsColumns`), `wells`, `objective`, `pixel_size_um`, `matrix_um_per_px`,
`matrix_source`, `image_shape_px` (`(height, width)`), `fov_um` (`(width, height)` in
stage axes), `overlap`, `rows`, `columns`, `fields` (`well`, `index`, `name`, `x_um`,
`y_um`, in visiting order), `estimate_s`, `estimate_without_autofocus_s` (`null` in a
document written before #549), `plate_objective`, `objective_shift_um`,
`calibration_from`, `calibration_measured` (the document a `calibration` was read
from, as typed, and when it was measured; `null` for any other source of the matrix and
in a document written before they existed) and `calibration_reused` (when that document
was made by a reuse, the time of the copy; left out for a measured calibration) and
`assumed`. A plan from a selection also
holds `selection` (`run_doc` as typed, `route_attempt`, `measured`, `selector`,
`source_objective`, `shift_um`, `wells_without_fields`, `fields_left_out`) and each field
its `stop`; a grid plan holds neither key, so an older smc still reads it. A failed run
fills no slot.

## Not verified here

Nothing in this page was measured on a microscope. The Ti2-E's pixel size at 40× (0.275 µm
per pixel is the datasheet's, assumed) and its camera's rotation, and what a plan costs
there, are for the first hardware session (#198). The offsets between objectives, that
they are a translation, and a plate registered at 4× and scanned at 40× are for session 3
(m2 §13.6, #340).

A plan with `calibration` was run on the demo-sample stand only. At the Ti2-E (session 4):
a 4× `plate-walls` registration in `run.json`, a 40× plan with `calibration=` the 40×'s own
document, a scan, cells, and a route whose positions land on cells at the 40× (session 3's
three calibrations agree on 177.44°, so the matrix differs from the 4×'s by its size only).

A plan with `fields_from` was run on the demo-sample stand only (the camera turned and
mirrored, the plate turned, a declared 10× → 40× offset). At the Ti2-E, after #548 has put
the 40×'s offset in the profile: a 10× scan of two wells with PFS locked, `cells`, `route`
at the 40×, the copy, then `scan-plan fields_from=` and `scan cell_focus=map` at the 40×:
the objects the 10× chose are inside the 40× frames, and the time a field.
