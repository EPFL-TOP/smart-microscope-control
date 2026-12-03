# `plate-walls`

Where the plate is on the stage, from **images of the walls of two or three wells
you centred by eye**. You drive to a well with the joystick and read the position;
the tool does the rest: around each position it images the well's four walls, fits
a circle to the edges (the well's centre and size), then fits the plate to the
centres. The result fills the run document's `plate` slot with `method="wall-images"`,
the slot that [`plate-registration`](plate-registration.md) and
[`plate-finding`](plate-finding.md) fill too, so `scan-plan` and everything after it
read it as before. The design is [`m3-plugins.md`](../design/m3-plugins.md) §17; this
page is how to use it.

|  | `plate-registration` | `plate-walls` |
|---|---|---|
| You give | wells centred under the objective, or wall touches you made | wells centred **roughly**, by eye |
| It moves the stage | no (a dry run is the same computation) | **yes**, XY only, around each recorded position |
| It images | nothing | each well's four walls, a few frames a side |
| Needs | nothing | the camera's calibration at the objective in place |

It moves no Z, turret or light (it reads Z once: [the Z it records](#the-z-it-records)).
**It switches the PFS off before anything moves, and
leaves it off.** A lock taken in one well follows its reference over the wall into the
next well, whose plane can lie more than 100 µm away at the 40×, with nothing holding the
microscope; so an autofocus that is on (or still searching) is switched off once, read
back off, and every wall and every well is walked with it off, Z where the PFS held it.
The tool never engages it again: lock it yourself on the sample, in the well you work in.
One that is already off is left alone and nothing is said. Whether the walls are still
found at the 40× with the PFS off across wells is **not verified** (see the end).

## At the stand

1. **Brightfield, with the light on**, the objective you will scan with (the 10× is the
   one measured on the Ti2-E). The inside of a well must be brighter than the plastic
   around it: that is how the wall is told from everything else.
2. **Calibrate the camera at that objective**, on a field with texture; a well's wall
   will do:

   ```text
   smc run camera-calibration -p <profile> --run-doc run.json
   ```

   The tool needs the camera's turn: the Ti2-E's 10× camera is turned 180°, so
   assuming an upright camera would send every search into the plastic. With no
   calibration, or one of another objective or frame, it refuses before it moves.
3. **Centre two or three wells by eye with the joystick**, far apart (A1 and the far
   corners; two wells fix the rotation, a third checks the fit). Centre each one
   roughly: it may be up to **half the well's radius** off, 3 900 µm on a 24-well
   plate and 1 600 µm on a 96-well one. On a stand whose soft limits cut the corners
   (the Ti2-E's Greiner 24-well has A6 and D1 outside its travel), far apart means the
   corners of the wells inside the travel (`B2`, `B5`, `C2`), as the plate page's rows
   give them. Read each position:

   ```text
   smc stage get -p <profile>
   ```

4. **Register the plate:**

   ```text
   smc run plate-walls -p <profile> --run-doc run.json --param plate=24-well --param 'refs=[{"well": "A1", "x_um": 1000, "y_um": -2000}, {"well": "D6", "x_um": 97500, "y_um": -59900}]'
   ```

   The Ti2-E's Greiner plate is `plate=greiner-662892-24-well` (the maker's 19.5 mm
   pitch), not `24-well` (19.0 mm). `greiner-24-well` (19.45 mm, session 3's
   measure) is the same plate: session 5's registration under it left 90.7 µm of
   the 100 µm bound, and 19.6 µm under the maker's. A refusal of the spacing by
   a few percent (`the measured well spacing is off the 24-well definition by
   +2.4%`) is the wrong plate definition, not a bad measurement: see
   [Plate names](README.md#plate-names).

   The commands are written for a POSIX shell. In `cmd.exe` and PowerShell 5.1,
   escape each inner double quote with a backslash, as the
   [`smc run`](README.md#running-a-plugin-smc-run) page says:

   ```bat
   smc run plate-walls -p <profile> --run-doc run.json --param plate=24-well --param "refs=[{\"well\": \"A1\", \"x_um\": 1000, \"y_um\": -2000}, {\"well\": \"D6\", \"x_um\": 97500, \"y_um\": -59900}]"
   ```

   That form was **not tried on a Windows shell**: check it at the stand. A value that
   arrives broken is refused before anything moves (`'refs' takes JSON`).

   It takes about a minute. The stage ends in the middle of the last well, which is
   what you see on Live. The plate page shows the same tool under *More* with its own
   form; the one-click path from the page is a later issue.

The stage is only ever moved around the positions you gave. If a stop (Ctrl-C), a halt
or a fault ends the run, the stage stays where it is and a WARNING says where, in
which well and on which wall, and where it started: nothing moves to put it back.

## Parameters

```text
smc run plate-walls --show-params
```

| Parameter | Default | Meaning |
|---|---|---|
| `plate` | `96-well` | A `useq` plate name; the name is exact. The wells must be round: `384-well` and `1536-well` have square wells and are registered with `plate-registration`. |
| `refs` | none | Two to six wells, each with the stage position where you centred it, JSON: `[{"well": "B3", "x_um": 10200, "y_um": -9700}]`. A well name is as you type it (`b3`, `B03`). |
| `search_um` | half the well's radius | How far, on each axis, the wall may lie from where your position puts it. It may not exceed the radius. |
| `max_residual_um` | 100 | The largest distance, in µm, between a well's measured centre and where the plate's fit puts it. Revisit it at the stand once a plate has been registered. |
| `max_rotation_deg` | 10 | The largest tilt of the plate from its declared orientation that the fit accepts (above 0, up to 45). |
| `orientation` | `not-turned` | Which way the plate lies in its holder: `not-turned` (A1 at the stage's -X +Y corner) or `turned-180` (A1 at the +X -Y corner). Name the wells of `refs` from the plate; see [plate-registration](plate-registration.md#which-way-the-plate-lies). |
| `settle_ms` | 0 | Wait this long after each move before the frame is taken. |
| `save_frames` | true | Save the frame centred on each wall, see below. |

## What it does

For each well, in the order given, and each of its four walls in the order `+X`, `+Y`,
`-X`, `-Y` (the **stage's** directions: no side is ever named on the image):

1. It looks for the wall at the well's nominal radius from your position, then a step
   nearer and a step further, two steps nearer and two further, and so on, up to
   `search_um`. The step is three quarters of the frame's smaller side. In each frame
   the wall is the first fall from bright to dark that a line meets going outwards from
   the inside of a well. It stops at the first frame whose wall lies within `search_um`
   of where the nominal radius puts it.
2. It moves once more, to put the wall at the frame's centre, and takes the frame whose
   points it keeps. Every side is framed the same way, so that the bias of the
   threshold (the level falls towards the wall: the meniscus) is the same on opposite
   walls and cancels in the centre.
3. After the four walls, it fits a circle to the points: the well's centre and
   diameter.

Then it fits the plate to the centres, as `plate-registration` does, and checks that
no well is further than `max_residual_um` from where the others put it. The stage
moves a last time, to the last well's fitted centre.

A frame is placed where the stage says it was, never where it was sent.

**A plate lifted and put back is registered again.** The registration is the plate's
pose when it was made: a plate taken out and put back turns and slides by tens of µm
without anyone noticing (Ti2-E session 5, #550). The scan re-measures two of these wells
before its first field and refuses a plate that moved ([`scan`](scan.md#the-plate-check));
[`plate-check`](plate-check.md) does the same before a drive, a route or an NIS export.

## What you get

The `plate` slot, as ever (A1's centre, the rotation, the residual, the scale error),
with:

- `method`: `wall-images`; `refs`: the fitted centres, in the order you gave the wells;
- `walls`: per well, where you put the stage (`recorded_xy_um`), the fitted
  `center_xy_um`, `diameter_um`, `size_error` (the diameter over the plate's, minus 1),
  `rms_um` (how far the points lie from the circle) and, per wall, where the frame was
  taken, its edge points and how many frames the side took; the pixel size and frame of
  the calibration, the search distance, and the seconds the run took.
- `assumed`: first, when the PFS was on, that it was switched off before anything moved
  (`the autofocus was switched off before anything moved, so that no lock crossed a
  well's wall: engage it again on the sample`; a WARNING says it too); that the stage
  reports no soft limits, when it does not; that **two wells** check their distance only,
  a third checks the fit; and the frames that could not be saved.
- `focus_z_um`: the Z it ran at, when it recorded one ([below](#the-z-it-records)).
  Absent from the written result when it did not, so a plate without it is written as
  before.

### The Z it records

Focus at the registration's objective **before** you record the wells: the walls are
imaged in that plane, and the tool reads Z once, after the PFS switch-off and before its
first move, into `focus_z_um` (µm, as the focus drive reads it). A later
[`scan`](scan.md#the-start-plane) at another objective compares its start Z with it
and refuses a start above it where the profile's `[focus_plane]` says that objective's
glass plane lies under this objective's focus (Ti2-E session 7: the 40× focused 47 µm
above the cells on the glass, #731). Nothing is moved to it, and no offset is applied.

No Z is recorded, and the run is not refused for it, when:

- **the tool switched an autofocus off.** Z is then where the PFS held it (a search's or
  a stored offset's plane), not a focus you made by eye. Focus with the PFS off before
  you register if you want the check;
- **the Z cannot be read**, or reads a value that is not a number: a WARNING says why
  (`plate-walls could not read Z for the registration's focus (…): a scan at another
  objective will not check its start plane against it`);
- the stand has **no focus drive**.

The tool cannot tell a focus you made from one the PFS left: **a second run after one that
switched the PFS off finds it already off**, and records the Z it holds, where the PFS
left it. Focus by eye again at the registration's objective before you run it again.

The other registrations (`plate-registration`, `plate-finding`) record none.

**Frames.** With `save_frames` (the default) the centred frame of each wall is a TIFF,
`plate-walls/<token>/<well>_<side>.tif` beside the run document (`B3_+X.tif`), with the
well, the side and the stage's readback as its metadata. Look at them when a well is
refused: a bubble, a scratch or a label shows. A frame that cannot be written is a line
in `assumed`, never a failure of the registration.

**A side that is not found keeps its frames too.** The run fails, and the folder holds
what the side saw (`save_frames` as above):

- no wall in the whole walk: the walk's first 7 frames, the nearest to the nominal wall,
  as `<well>_<side>_walk<k>.tif` (`B5_+X_walk1.tif` is the frame at the nominal wall,
  `k` counts in the order they were taken). Their metadata add `walk_offset_um`, the
  distance from the recorded centre each frame was sent to; `x_um` and `y_um` are where
  the stage read;
- a wall seen and lost in the frame centred on it: the walk's frame that saw it,
  `<well>_<side>_seen.tif`, and the centred frame that lost it, `<well>_<side>_lost.tif`.
  `walk_offset_um` of the second is the distance the walk found.

`objective-offsets` and `plate-check` keep them in their own folders, beside the walls
they found. A stop or a halt keeps nothing: the run did not end on a refusal.

## What each refusal means

A refusal is a result with a reason, and the run document records it `failed`. The
first group is checked **before anything moves**.

| It says | It means, and what to do |
|---|---|
| `a dry run cannot image the walls; run it without --dry-run` | The tool moves and images; there is nothing to simulate. |
| `plate-walls fits round wells, and the <plate> plate's are square: register it with plate-registration` | `384-well` and `1536-well`. |
| `give at least two wells in refs, …` / `give at most 6 wells in refs, got <n>` | Two to six wells. |
| `<well> is not a well of the <plate> plate` / `<well> is given twice in refs` | A typo, or the wrong `plate`. |
| `<well>'s recorded position (<x>, <y>) µm is beyond ±1e+06 µm: is it in µm?` | A unit slip: positions are µm. |
| `the camera calibration is not of this stand: it is of <a>, the camera is at <b>` (or `of a frame of <shape>, the camera gives <shape>`) | The calibration was made at another objective or frame. Run `camera-calibration` with this objective in place. |
| `the camera calibration's matrix cannot be inverted …` | A calibration edited by hand, or a camera that imaged nothing. Run it again. |
| `no objective is in place: the turret is at an empty position …` | Turn the nosepiece to an objective. |
| `a frame of <h> × <w> px is too small to find a wall in` | Frames under 128 px on a side hold too little wall. |
| `the field of <f> µm holds a whole well of <d> µm: use a higher magnification` | The wall is then not a line across a frame. |
| `search_um <s> is more than the well's radius <r> µm` | The search may not pass the well's centre. |
| `up to <n> frames: use a lower magnification or a smaller search_um` | More than 600 frames could be needed. |
| `<well>'s <side> wall would be looked for at (<x>, <y>) µm, outside the stage's soft limits` | A frame of the walk would leave the travel: put the well further inside, or give a smaller `search_um`. |
| `the autofocus could not be switched off before anything moved (<error>): nothing moved, and PFS may still be on: switch it off at the stand, then run plate-walls again` | The PFS was on, and switching it off or reading it back failed. Unknown counts as on: switch it off at the stand. |
| `the autofocus still reads on after it was switched off: nothing moved: …` | The PFS did not go off. Switch it off at the stand. |

The others come **after the stage has moved**, which stays where it is and says where in
a WARNING:

| It says | It means, and what to do |
|---|---|
| `no wall found on <well>'s <side> side in <k> frames, from <a> to <b> µm out of the recorded centre (<x>, <y>) µm; …; the frame at the nominal wall <what it showed>; <n> of its <k> frames are kept in plate-walls/<token>/ as <well>_<side>_walk*.tif: <hint>` | No frame showed a wall. `+X is the first side walked, so no wall of <well> was seen` says that, on +X, the walk found no wall of the well at all. The part after `the frame at the nominal wall` is what the walk's first frame read, in counts: `reads 100 to 207 counts (2nd to 98th percentile) and its dark part is 0.54 of its bright part, where the plastic is at most 0.5` is a frame too dim to tell the plastic from the inside (check the light and the exposure), and `is of one level` is a frame with one brightness (no light, or the well's inside only). Look at the kept frames. Check that the light is on (the inside of a well is brighter than the plastic in brightfield), that the stage was in that well when you recorded it, then record it again, or record another well if liquid lies at its wall. |
| `the wall of <well>'s <side> side was lost in the frame centred on it at (<x>, <y>) µm: the walk saw it <d> µm out of the recorded centre, and the centred frame <what it showed>; both are kept in plate-walls/<token>/ as <well>_<side>_seen.tif and <well>_<side>_lost.tif; a bubble or a speck at the wall may end a frame as the plastic does: another well may have none` | The wall was found, then not in the frame put on it: the sample moved, the exposure changed, or a bubble ended the walk's frame as the plastic does. Compare the two frames. Run it again, or record another well. |
| `<well>'s <side> wall: the move to (<x>, <y>) µm was refused: …` | The layer refused a move (the soft limits, or a move already under way). |
| `the frame has shape <s>, the calibration <c>: check the camera's binning and region` | The camera is not as it was when it was calibrated. |
| `the stage's readback is not a finite position` | The stage did not answer a position. |
| `<well>'s walls do not fit a circle: …` | The edge points do not lie on a circle: look at that well's frames. |
| `<well> measures <D> µm across and the <plate> plate's wells <D0> µm: is it the right plate type?` | More than 10 % off the plate's well size: another plate, or the wrong `plate`. |
| `<well>'s wall points lie <rms> µm from a circle on average, more than <bound> µm: a frame may show something else than the wall …` | A bubble, a scratch or a label took the place of a wall (the bound is 2 % of the radius). Look at the frames. |
| `the fit turns the plate by <r>°: it lies turned 180° from the declared orientation (<o>), or two reference wells are swapped; if A1 is at the other corner, declare orientation=<other>, else check the well names` | See the next paragraph. |
| `the fit turns the plate by <r>°, beyond ±<m>°: a reference well is misidentified …` | The tilt from the declared orientation is past `max_rotation_deg`: a well is misnamed. |
| `<well> is <n> µm from where the other wells put it (bound <b> µm): record it again, or check the plate type` | A well that the others do not put where it is, or a plate whose pitch is not the one named (a 96-well plate of pitch 9.03 mm fitted as 9.0 mm leaves two wells 196 µm off). |

**When the PFS was switched off first.** Every refusal of this second table, when the run
had switched the PFS off before anything moved, ends with `; the autofocus was switched
off before anything moved and was not engaged again: engage it again on the sample`. The
page shows the reason and a WARNING only goes to the log, so the sentence is what tells you
that the PFS is off after a run that gave no result. A run that found the PFS off says
nothing of it. A halt and a stop (STOP on the page, Ctrl-C) keep their own words and type,
which the command line's exit code and the page's *stopped by STOP* read, and so does for
now an error of the stage or of the camera (#524): for those, the WARNING of the
switch-off is the only trace.

**A rotation near 180°.** A plate put in its holder the other way round fits a
rotation near 180° from the wells named on it (the Ti2-E's plate did in session 3, see
issue 414), and so do two references swapped. Declared `not-turned`, the fit refuses it
with the first text above; if A1 is at the stage's +X -Y corner, run again with
`--param orientation=turned-180` and the same wells. `max_rotation_deg` is not to be
raised for it (it stops at 45°, and it bounds the tilt from the declared orientation).
After a registration, [`plate-orientation`](plate-orientation.md) renames the wells
without measuring again.

## Trying it without a microscope

On the demo stand with a synthetic plate, with the sample's own centres moved by a few
hundred µm (A1 and H12 of the centred 96-well plate are at (−49 500, 31 500) and
(49 500, −31 500) µm):

```text
smc run camera-calibration -p demo-sample --run-doc run.json
smc run plate-walls -p demo-sample --run-doc run.json --param plate=96-well --param 'refs=[{"well": "A1", "x_um": -49200, "y_um": 31300}, {"well": "H12", "x_um": 49250, "y_um": -31350}]'
```

(Written for a POSIX shell; in `cmd.exe` escape the inner double quotes of `refs` as in
step 4 of *At the stand*.)

It takes about 20 seconds on the demo stage (21 frames), puts A1 within a micrometre of
(−49 500, 31 500) and the rotation at 0°. The camera is the demo's, the walls are the
sample's: that proves the loop, not the stand.

## Not verified

At the Ti2-E: a registration of three wells (its residual and its time), and `goto-well`
to a fourth well (record that well where `goto-well` left the stage and run `plate-walls`
on it with one of the first three: its `center_xy_um − recorded_xy_um` is how far
`goto-well` landed from its centre, to be under 100 µm); the 4× objective; the light and
exposure the walls need; plates other than the 24-well; which way the plate's columns
run on the stage; whether the walls are still found at the 40× with the PFS off across wells
(a wall that is not found is a refusal that names the well).
`max_residual_um = 100` was set before any plate was registered from images.
