# `plate-walls`

Where the plate is on the stage, from **images of the walls of two or three wells**,
which you centred by eye, or which smc chooses for you from where the stand's holder
puts the plate ([below](#letting-smc-choose-the-wells)). With wells you centred, you
drive to a well with the joystick and read the position; the tool does the rest: around
each position it images the well's four walls, fits a circle to the edges (the well's
centre and size), then fits the plate to the centres. The result fills the run
document's `plate` slot with `method="wall-images"`, the slot that
[`plate-registration`](plate-registration.md) and [`plate-finding`](plate-finding.md)
fill too, so `scan-plan` and everything after it read it as before. The design is
[`m3-plugins.md`](../design/m3-plugins.md) §17 and §33; this page is how to use it.

|  | `plate-registration` | `plate-walls`, `refs` given | `plate-walls`, wells chosen by smc |
|---|---|---|---|
| You give | wells centred under the objective, or wall touches you made | wells centred **roughly**, by eye | nothing but the plate and which way it lies; the profile's `[holder]` says where |
| It moves the stage | no (a dry run is the same computation) | **yes**, XY only, around each recorded position | **yes**, XY only, around each chosen well's estimated centre |
| It images | nothing | each well's four walls, a few frames a side | the same |
| Needs | nothing | the camera's calibration at the objective in place | the same, and `[holder] plate_centre_xy_um` in the profile |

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
3. **Either let smc choose the wells** (the profile has `[holder] plate_centre_xy_um`:
   go to [Letting smc choose the wells](#letting-smc-choose-the-wells), which gives no
   `refs`), **or centre two or three wells by eye with the joystick**, far apart (A1 and the far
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
| `refs` | none | Two to six wells, each with the stage position where you centred it, JSON: `[{"well": "B3", "x_um": 10200, "y_um": -9700}]`. A well name is as you type it (`b3`, `B03`). **Leave it out and smc chooses the wells** from the holder's estimate: [below](#letting-smc-choose-the-wells). |
| `search_um` | half the well's radius | How far, on each axis, the wall may lie from where your position puts it. It may not exceed the radius. |
| `max_residual_um` | 100 | The largest distance, in µm, between a well's measured centre and where the plate's fit puts it. Revisit it at the stand once a plate has been registered. |
| `max_rotation_deg` | 10 | The largest tilt of the plate from its declared orientation that the fit accepts (above 0, up to 45). |
| `orientation` | `not-turned` | Which way the plate lies in its holder: `not-turned` (A1 at the stage's -X side, columns toward +X: at -X +Y, or at -X -Y on a stand whose `[holder] back` and `right` say its axes are mirrored) or `turned-180` (that plate turned 180°). Name the wells of `refs` from the plate; see [plate-registration](plate-registration.md#which-way-the-plate-lies). |
| `settle_ms` | 0 | Wait this long after each move before the frame is taken. |
| `save_frames` | true | Save the frame centred on each wall, see below. |
| `wells_to_measure` | 3 | When smc chooses the wells: how many it measures, 2 to 6. Two fix the rotation, a third checks the fit. **Ignored when `refs` are given.** |
| `spare_wells` | 2 | When smc chooses the wells: how many more it may try, each in place of a well that lost its wall, 0 to 3. **Ignored when `refs` are given.** |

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

A line of a frame counts only when it **starts inside a well**: its first samples lie at
least 0.2 of the way from the plastic's level to the inside's, not above the frame's
midpoint. Beside a wall's bright rim the inside of a well can be a dim plateau, and the
midpoint falls on it: every line then read as starting on the plastic, and a sharp,
well placed wall was lost (Ti2-E session 8: the +X walls of four wells, #837). A shadow
of the meniscus joined to the wall, at 0.16 of the way, is still inside the well; the
plastic, at 0.00 to 0.01, is not. The frame's two classes are split at the same 0.2 when
its dark part is judged (the plastic is far darker than any inside; a plateau is not a
plastic). The runs that find the plastic stay at the midpoint.

Then it fits the plate to the centres, as `plate-registration` does, and checks that
no well is further than `max_residual_um` from where the others put it. The stage
moves a last time, to the last well's fitted centre.

A frame is placed where the stage says it was, never where it was sent.

**A plate lifted and put back is registered again.** The registration is the plate's
pose when it was made: a plate taken out and put back turns and slides by tens of µm
without anyone noticing (Ti2-E session 5, #550). The scan re-measures two of these wells
before its first field and refuses a plate that moved ([`scan`](scan.md#the-plate-check));
[`plate-check`](plate-check.md) does the same before a drive, a route or an NIS export.

## Letting smc choose the wells

Leave `refs` out and nobody centres anything: smc starts from where the stand's holder
says the wells are (`[holder] plate_centre_xy_um` in the profile, the same estimate the
plate page draws and `goto-well` drives to), picks the wells, measures them as above and
registers the plate. The design is [`m3-plugins.md`](../design/m3-plugins.md) §33.

```text
smc run plate-walls -p nikon-ti2 --run-doc run.json --param plate=greiner-662892-24-well --param orientation=turned-180
```

Put the plate on the stage, say which way it lies (`orientation`, as above), **focus on
the cells at the objective you register with** (smc does not focus, and Z stays where
you left it, see [the Z it records](#the-z-it-records)), and run
`camera-calibration` at that objective first. A profile with no `[holder]` is refused
before anything moves (`no wells given, and the profile has no [holder]
plate_centre_xy_um to start from: give refs, or an expert adds the holder to the
profile`). On a stand whose XY restarts at each power-on (`[holder] xy_restarts_at_power_on`, the
Zeiss) the centre written is not used: smc starts from the place the time-lapse recipe found on
this connection, and a console command, whose connection holds none, is refused without `refs`.

**What it does, in this order.**

1. It lists the **candidates**: the wells whose whole wall walk the stage can make. A
   frame of a well's walk lies at most `radius + search_um` from the well's estimated
   centre (the nominal wall, then up to `search_um` nearer or further), so a well is a
   candidate when its estimated centre, that far out on each of the four sides, lies
   inside the stage's soft limits (the edge counts, as for the layer's own check). A
   stage that names no soft limits keeps every well, and the result says that no travel
   was checked. On the Ti2-E (the holder at (400, −325) µm, soft limits ±49 000 and
   ±29 000 µm) with the default search: **B2 to B5 and C2 to C5** of the Greiner 24-well
   (8 of 24: A, D and the columns 1 and 6 reach past the limits), **rows B to G and
   columns 2 to 11** of a 96-well (60 of 96), `B2` and `B3` of a 12-well, and none of a
   6-well (give `refs` there). Fewer than two candidates is refused before anything
   moves, with the plate's number of candidates and what to do.
2. It takes the wells **farthest first**: the first is the candidate farthest from the
   candidates' centre, then each next one is the candidate whose nearest measured well is
   farthest. A long baseline pins the rotation down, and the third well checks the fit.
   Ties go to the plate's own order (row by row), and nothing is random: two runs choose
   the same wells. On the Ti2-E's Greiner 24-well, in either orientation, the order is
   **B2, C5, B4, C3, B3**; on its 96-well **B2, G11, B8, G5, C5**. **The rule is assumed**:
   no plate of the lab's was registered with it yet.
3. Each well **starts at its estimated centre**: the holder's, which lay 111 to 189 µm
   from the registered centres in Ti2-E session 7, and 285 µm apart between two seatings
   of one plate (sessions 2 and 3). The wall search (`search_um`, half the radius by
   default: 1 600 µm on a 96-well, 3 900 µm on a 24-well) absorbs that. Nothing
   corrects a start from what the first wells measured.
4. It measures `wells_to_measure` wells (3 by default) one at a time. A well that **loses
   its wall** (no wall found on a side, a wall lost in the frame centred on it, walls
   that make no circle, a well of another size, points off a circle) is **passed over**
   and the next one the rule gives is tried instead, up to `spare_wells` more (2 by
   default): at most 5 wells are tried, and never more than there are candidates. A
   well passed over is an INFO line in the log; its frames are kept as for any side that
   is not found. **Only that is passed over**: a move the layer refused, a frame of
   another shape, a halt, a stop and every refusal of the plate's fit end the run as they
   do with `refs`.
5. Two or more wells measured **register the plate** (two check their distance only: a
   line says so). Fewer than two is a failure, below.

**What the result says.** `refs` and `walls.wells` are in the order the wells were
measured. `walls.chosen` is `true`, and `walls.passed_over` lists the wells passed over.
`assumed` starts, after the autofocus's line when there is one, with `wells chosen by smc
from the holder's estimate, not centred by eye: B2, C5, B4` (`from the well shown, ...` where the
time-lapse recipe found the plate from a well on this connection); then `the plate is taken to
lie not-turned, and nothing checked it: a plate lying the other way round registers as
well, each well named for its opposite` (the next paragraph); then `passed over: B3 (no
wall on the +X side); C2 (wall lost on the -Y side)` when a well was passed over (four
named, then `; and <k> more`); the no-soft-limits line; and, when fewer wells were
measured than `wells_to_measure`, `2 of the 3 wells asked were measured: the bound of 5
wells tried was reached` (or `no other well keeps its walls inside the stage's soft
limits` when the stage's soft limits cut the candidates of a plate that had the wells, or
`the plate has no other well to try` when the plate has fewer wells than the tries, **whether
the stage names soft limits or not**: a 6-well has six wells for seven tries, and limits that
cut none did not end it; [m3 §33.12](../design/m3-plugins.md) D15). The plate page's
card adds `passed over: B3, C2` between the wells and the plate.

**The orientation is not checked.** The wells of every round-well plate of the registry
form a grid that a half turn about its centre maps onto itself, and the holder's estimate
is centred on that centre. A plate declared `not-turned` that lies `turned-180` (or the
other way round) therefore starts every chosen well on the walls of its opposite, fits
with a residual near zero and a rotation near zero, and **registers, with every well
named for its opposite**: A1 of the registration is the plate's H12. With `refs` you
named each well from the plate itself and the fit refuses a half turn; in this mode
nobody looked, and nothing in the walls can tell the two apart. The `assumed` line above
says it, in the strip, for every registration that smc chose the wells for: check which
corner A1 is at before you trust the names, or declare the other orientation and run
again. A check (a marked well, or your answer on the page) is not built.

**Which way the rows run is the stand's.** The holder's estimate and the fit both lay the
plate as the profile's `[holder] back` and `right` say (on the Zeiss, rows toward +Y with
A1 at the back left, [plate-registration](plate-registration.md#which-way-the-plate-lies)),
and the result keeps it (`"mirrored": true` on a mirrored stand). On a stand that sets
neither key the plate is fitted with rows toward -Y, and when the measured wells lie on
one line of the plate (two wells always do) the result says so: `rows taken to run toward
-Y from A1 on a plate that is not turned (the references lie on one line of the plate):
...`. Wells smc chose say it whatever they are, right after the orientation line (`... (the
holder's estimate): ...`): they are walked where the estimate lays them, and a grid lands
on itself under the mirror, so the walls of a mirrored plate are found there too and fit
with no residual, every row named for its mirror. A residual refusal on such a stand ends
with the other reading: `; or this stand's rows run toward +Y, which its profile's
[holder] back and right would say`.

**How far the holder's estimate was off.** For a chosen well, `recorded_xy_um` is the
estimated centre the stage started from, **not a measurement**: `center_xy_um −
recorded_xy_um` is how far the holder's estimate lay from the well, which is what to
read at the stand to tell whether the estimates suffice. A start error grows with how
far the well is from the holder's centre and with how much the plate lies turned
(0.0175 µm per µm per degree: 870 µm at 50 mm for 1°, against a 96-well's search of
1 600 µm): a plate that lies turned loses its far wells to a pass-over, and the nearer
ones carry the registration.

**When no registration comes out.** Fewer than two wells measured ends the run with two
lines and one thing to do:

```text
no registration: 1 of 2 wells measured, 3 passed over: check that the light is on and the plate lies in its holder, then run again.
Started where the holder puts each well and searched within 3915 µm of that; passed over: B2 (no wall on the +X side); C5 (wall lost on the -Y side); B4 (no wall on the +X side). If it fails again, an expert registers the plate on the bench.
```

The stage stays where the last well left it (a WARNING says where) and nothing moves to
put it back. A plate that is not where the holder says (taken out and put back, or lying
turned) is the usual cause, then the light, then a bubble or liquid at the walls: look
at the kept frames. An expert's way out is `refs` centred by eye, or the bench's
registration.

**The next thing to do follows the reason.** A well's size is the plate's property, not
one well's: when **no** well was measured and **every** well passed over was passed over
because it measured another size than the plate's (`measures 4800 µm across`), the wrong
`plate` is the cause and the first line says so instead of the light:

```text
no registration: 0 of 2 wells measured, 5 passed over for a size off the 96-well plate's 6400 µm: check the plate type, then run again.
Started where the holder puts each well and searched within 1600 µm of that; passed over: A1 (measures 4800 µm across); A12 (measures 4800 µm across); H1 (measures 4800 µm across); H12 (measures 4800 µm across); and 1 more. If it fails again, an expert registers the plate on the bench.
```

One well passed over for another reason keeps the first line above (the light, the
holder): a mix of reasons is not the plate type alone. So does a well that **was** measured
(`1 of 2 wells measured, 2 passed over`): it has the plate's size, a size off is what is
passed over, so one measured says the type is right ([m3 §33.12](../design/m3-plugins.md)
D16). The second line is the same in both. The run does not stop at the second wrong size: the bound of wells tried ends it.

**A plate page's recipe** (*Run the recipe*) registers this way in a real run: the wells
clicked on the map are the wells **scanned**, not the registration's. A dry run keeps
`plate-registration` with the clicked wells at the holder's estimates.

**Not verified at the stand yet** (for the owner, from the plate on the stage with no
centring): that the holder's estimate starts every chosen well within its search (the
first and the last wells' `center_xy_um − recorded_xy_um`); that the far wells' walls
(B2 and C5 on the 24-well) are found with Z left where you focused at the first well
(a plate's flatness); that farthest first and three wells suit the lab's plates; the
time of three wells with the travel between them (Ti2-E session 7: about 8.6 s a well,
and the ratio of `walls.elapsed_s` to `walls.frames`, which counts the wells passed over
too); the card's and the strip's lines read at the stand, among them the orientation
line with a plate declared the wrong way round; and that `plate_centre_xy_um` is still
right after a plate is taken out and put back.

## What you get

The `plate` slot, as ever (A1's centre, the rotation, the residual, the scale error),
with:

- `method`: `wall-images`; `refs`: the fitted centres, in the order you gave the wells (in
  the order smc measured them, when it chose);
- `walls`: per well, where you put the stage (`recorded_xy_um`), the fitted
  `center_xy_um`, `diameter_um`, `size_error` (the diameter over the plate's, minus 1),
  `rms_um` (how far the points lie from the circle) and, per wall, where the frame was
  taken, the Z read right after it (`z_um`, [below](#the-z-of-each-wall-frame)), its edge
  points and how many frames the side took; the pixel size and frame of
  the calibration, the search distance, and the seconds the run took; and, when smc chose
  the wells, `chosen: true` and `passed_over` (the wells that lost their wall, each with
  where the stage was sent and why). Both keys are left out of the written result when
  `refs` were given, so such a result is written as before. **`walls.frames` counts every
  frame of the walk, the wells passed over included**, as the seconds do: the ratio of the
  two is the time of a frame. The sides' own `frames` are the measured wells' alone, so
  with a well passed over they add up to less;
- `assumed`: first, when the PFS was on, that it was switched off before anything moved
  (`the autofocus was switched off before anything moved, so that no lock crossed a
  well's wall: engage it again on the sample`; a WARNING says it too); when smc chose
  the wells, which wells and that the plate's orientation was taken and not checked, then
  the wells passed over; that the stage reports no soft limits, when it does not; that
  **two wells** check their distance only, a third checks the fit; and the frames that
  could not be saved.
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

### The Z of each wall frame

Each wall's record, `walls.wells[].walls[].z_um`, holds the focus drive's readback right
after that frame was taken, as `x_um` and `y_um` hold the stage's: it says in which plane
a wall looked as it did, which the logs alone cannot (Ti2-E session 8 rebuilt it from
them). The tools that image walls record it alike: `plate-walls`, `plate-check` and the
scan's plate check, and `objective-offsets` (under each target, where Z changes with the
turn). Nothing moves Z for it, and no Z is read before the first frame.

It is **left out of the written result** when it was not read, so a result without it is
written as before: the stand has no focus drive, or the read failed or was not a number
(a WARNING names the frame: `plate-walls could not read Z for the frame at A1's +X wall
(…): its z_um is not recorded`; the wall is found without it and the run goes on). A halt
or a stop in that read ends the run as it always did. A plate whose walls carry `z_um` is
refused by an older smc, which does not know the key.

**Frames.** With `save_frames` (the default) the centred frame of each wall is a TIFF,
`plate-walls/<token>/<well>_<side>.tif` beside the run document (`B3_+X.tif`), with the
well, the side and the stage's readback, Z included, as its metadata (`z_um` is `null`
when it was not read). Look at them when a well is
refused: a bubble, a scratch or a label shows. A frame that cannot be written is a line
in `assumed`, never a failure of the registration.

**A side that is not found keeps its frames too.** The run fails, and the folder holds
what the side saw (`save_frames` as above):

- no wall in the whole walk: the walk's first 7 frames, the nearest to the nominal wall,
  as `<well>_<side>_walk<k>.tif` (`B5_+X_walk1.tif` is the frame at the nominal wall,
  `k` counts in the order they were taken). Their metadata add `walk_offset_um`, the
  distance from the recorded centre each frame was sent to; `x_um`, `y_um` and `z_um`
  are where the stage and the focus drive read;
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
| `no wells given, and the profile has no [holder] plate_centre_xy_um to start from: give refs, or an expert adds the holder to the profile` | With no `refs`, smc starts from the holder's estimate, and the profile has none. |
| `no wells given, and this stand's XY restarts at each power-on, so no place of the plate is known until one is shown on this connection: give refs, or let the time-lapse recipe find the plate from a well` | The same at a stand whose XY restarts (`[holder] xy_restarts_at_power_on`): a centre in the profile would not be used, so do not write one. |
| `only <k> of the <plate> plate's wells keep their walls inside the stage's soft limits, and two are needed: give refs, or a smaller search_um` | With no `refs`: fewer than two wells whose whole walk the stage can make (the Ti2-E's 6-well has none). Give `refs`, or a smaller `search_um`. |
| `<well> is not a well of the <plate> plate` / `<well> is given twice in refs` | A typo, or the wrong `plate`. |
| `<well>'s recorded position (<x>, <y>) µm is beyond ±1e+06 µm: is it in µm?` | A unit slip: positions are µm. |
| `<A> and <B> were recorded <d> µm apart and the <plate> plate's wells are <n> µm apart; a well centred by eye lies within <r> µm of its centre, so they may differ by <b> µm at most: are the positions in µm, and is each recorded in the well it is named for?` | Two of the `refs` do not lie the plate's distance apart, beyond what a well centred by eye allows (two radii, and 2 % of the distance for the plate's own pitch). A position typed ten times too large, or in mm, or a well recorded in its neighbour, or the wrong `plate`, all end here, before anything moves, whether the stage names soft limits or not. It compares distances, so the plate's turn and which corner A1 is at do not matter. It does not see every well shifted by the same offset. |
| `the camera calibration is not of this stand: it is of <a>, the camera is at <b>` (or `of a frame of <shape>, the camera gives <shape>`) | The calibration was made at another objective or frame. Run `camera-calibration` with this objective in place. |
| `the camera calibration's matrix cannot be inverted …` | A calibration edited by hand, or a camera that imaged nothing. Run it again. |
| `no objective is in place: the turret is at an empty position …` | Turn the nosepiece to an objective. |
| `a frame of <h> × <w> px is too small to find a wall in` | Frames under 128 px on a side hold too little wall. |
| `the field of <f> µm holds a whole well of <d> µm: use a higher magnification` | The wall is then not a line across a frame. |
| `search_um <s> is more than the well's radius <r> µm` | The search may not pass the well's centre. |
| `up to <n> frames: use a lower magnification or a smaller search_um` | More than 600 frames could be needed. When smc chooses the wells it counts `wells_to_measure + spare_wells` wells, and the text goes on `, or lower wells_to_measure (<w>) or spare_wells (<s>)`: a 24-well at the 40× needs 640 frames for 5 wells, over the bound. |
| `<well>'s <side> wall would be looked for at (<x>, <y>) µm (the <far or near> end of its search of <s> µm, <d> µm out of the recorded centre), outside the stage's soft limits` | The search for that wall would leave the travel at one of its two ends: the far end is the nominal wall's distance plus `search_um`, the near end its distance minus `search_um`. The frame centred on a wall found near the end lies there, and the layer would refuse that move in the middle of the run: put the well further inside, or give a smaller `search_um`. |
| `a frame's path would reach <n> characters while it is written, and Windows takes <m> at most unless long paths are enabled (not assumed): move the run document to a shorter folder, or give save_frames=false, then run plate-walls again` | On Windows, with `save_frames`: the longest file the run can write (a walk's seventh frame, through its temporary name) is too long for the path limit. It is checked before anything moves, so that no run ends with frames that could not be written. The path measured is the one the frames are written to, links and drive mappings not followed. A run folder that cannot be read says `the run folder cannot be read (<error>): check the disk or the network share, then run plate-walls again`; one whose `plate-walls` folder is a link that leads outside the run folder says `plate-walls/<token> cannot be used inside the run folder (a link that leads outside it is the usual cause): move the run document to a folder with no such link, or give save_frames=false, then run plate-walls again`. |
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
| `the camera's frame for <well>'s <side> wall has <n> of <size> pixels that are not finite numbers (a <dtype> frame): give the camera a mode that returns numbers` | A floating-point frame with a `nan` or an infinite pixel. It is the camera's, not the well's, so the run ends even when smc chooses the wells and would pass a well over. Nothing is written for it. An integer frame holds no such pixel. |
| `the stage's readback is not a finite position` | The stage did not answer a position. |
| `<well>'s walls do not fit a circle: …` | The edge points do not lie on a circle: look at that well's frames. |
| `<well> measures <D> µm across and the <plate> plate's wells <D0> µm: is it the right plate type?` | More than 10 % off the plate's well size: another plate, or the wrong `plate`. |
| `<well>'s wall points lie <rms> µm from a circle on average, more than <bound> µm: a frame may show something else than the wall …` | A bubble, a scratch or a label took the place of a wall (the bound is 2 % of the radius). Look at the frames. |
| `the fit turns the plate by <r>°: it lies turned 180° from the declared orientation (<o>), or two reference wells are swapped; if A1 is at the other corner, declare orientation=<other>, else check the well names` | See the next paragraph. |
| `the fit turns the plate by <r>°, beyond ±<m>°: a reference well is misidentified …` | The tilt from the declared orientation is past `max_rotation_deg`: a well is misnamed. |
| `<well> is <n> µm from where the other wells put it (bound <b> µm): record it again, or check the plate type` | A well that the others do not put where it is, or a plate whose pitch is not the one named (a 96-well plate of pitch 9.03 mm fitted as 9.0 mm leaves two wells 196 µm off). When smc chose the wells it ends `smc chooses the same wells each run: give refs centred by eye, or check the plate type` in place of `record it again, or check the plate type`: nobody recorded anything, and a run again walks the same wells. |
| `no registration: <m> of 2 wells measured, <n> passed over: check that the light is on and the plate lies in its holder, then run again.` and a second line | With no `refs`: fewer than two wells kept their wall, so nothing was fitted; see [Letting smc choose the wells](#letting-smc-choose-the-wells). The wells chosen and passed over lose their wall one by one without ending the run: this is the end. |
| `no registration: <m> of 2 wells measured, <n> passed over for a size off the <plate> plate's <d> µm: check the plate type, then run again.` and a second line | The same, when no well was measured and **every** well passed over was passed over for its size (`measures <D> µm across`): the `plate` is not the plate on the stage. |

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

The demo-sample stand's profile puts its holder at the origin, where its plate lies, so
smc can choose the wells and nothing is centred:

```text
smc run camera-calibration -p demo-sample --run-doc run.json
smc run plate-walls -p demo-sample --run-doc run.json --param plate=96-well
```

It measures **A1, H12 and A9** (the demo stage reports no soft limits, so every well is a
candidate and the result says that no travel was checked), in about 30 seconds and 24
frames, and registers the plate at A1 (−49 500, 31 500) µm, rotation 0°, a residual well
under a micrometre. `walls.chosen` is `true`, the first `assumed` line says which wells
smc chose and the second that the plate's orientation was taken, not checked.

## Not verified

At the Ti2-E: a registration of three wells (its residual and its time), and `goto-well`
to a fourth well (record that well where `goto-well` left the stage and run `plate-walls`
on it with one of the first three: its `center_xy_um − recorded_xy_um` is how far
`goto-well` landed from its centre, to be under 100 µm); the 4× objective; the light and
exposure the walls need; plates other than the 24-well; which way the plate's columns
run on the stage; whether the walls are still found at the 40× with the PFS off across wells
(a wall that is not found is a refusal that names the well).
`max_residual_um = 100` was set before any plate was registered from images.

The wells **chosen by smc** have not been tried at a stand: see the end of
[Letting smc choose the wells](#letting-smc-choose-the-wells).
