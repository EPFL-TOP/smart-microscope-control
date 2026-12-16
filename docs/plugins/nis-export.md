# `nis-export`

Writes the **route as an XY position list** (a *multipoint* list) that NIS-Elements 6.20
loads, one position per stop, in the route's order. The file is what turns the plate scan
into an acquisition on the Ti2-E: the positions the cells were found at, ready to be imaged
with NIS-Elements' own tools.

It reads the `route` slot and moves nothing: no stand, no frame, so a dry run writes the
same file as any other. The design is [`m3-plugins.md`](../design/m3-plugins.md) §14; this
page is how to use it.

## Running it

```text
smc run nis-export -p <profile> --run-doc run.json
smc run nis-export -p <profile> --run-doc run.json --param out="D:/NIS/plate 1.xml"
smc run nis-export -p <profile> --run-doc run.json --param out="D:/NIS/plate 1.xml" --param overwrite=true
```

| Parameter | Default | Meaning |
|---|---|---|
| `out` | none | The file to write, **ending in `.xml`** (any case). Without it the file is `nis-export/<12 hex>.xml` in the run folder. |
| `overwrite` | `false` | Replace `out` when it exists. Without it an existing file is refused and left untouched. |

The result names the file, the number of positions and how Z is carried (`z_mode`, below):

- **Without `out`** the file is `nis-export/<12 hex>.xml`, relative to the run folder. **Every
  run writes a new file** and an old one is never rewritten, so they pile up: delete the ones
  you no longer need.
- **With `out`** the file is written exactly there, relative to the **current folder** when the
  path is relative, and the result records its **absolute path**, which may name your account
  (an `out` is yours to choose). The folder of `out` must exist: a mistyped one is refused,
  never created. A folder named `x.xml` is refused, with or without `overwrite`.
- The write is all or nothing: the old file or the whole new one. Only when the final rename
  fails (on Windows, a program holds the file, NIS-Elements may) the whole list is kept in a
  temporary file next to it, named `.<name>.<hex>.smc-tmp`, and the reason names it; rename it
  to end in `.xml` to use it, or close the program and run `nis-export` again.
- A stop (Ctrl-C) ends the stage before the write and leaves no file. Nothing is
  checkpointed, so a re-run starts over.

## What the file is

NIS-Elements 6.20 exported a list of ten positions on the Ti2-E on 2026-10-29, and the file
is built from it, byte for byte (a second export, of two positions, checks it below): **UTF-16 with a byte-order mark, no line break anywhere**, an
`<variant version="1.0">` holding a list with two flags (`bIncludeZ`, `bPFSEnabled`) and one
`PointNNNNN` per position with its name, X, Y, Z, autofocus offset and an empty user-data
field. Doubles carry fifteen decimals, as NIS writes them (a value under 10 µm can come back
up to 1e-15 µm away, far under what a stage resolves). Every point is written checked
(`bChecked` true) and with empty user data, as in the sample.

The sample is kept as `tests/data/nis/nis-elements-6.20-multipoints.xml`, marked `binary` and
excluded from the text hooks of `pre-commit`: do not open it in an editor that saves it.

A **second file** was exported on 2026-12-11 (NIS-Elements 6.20, two positions taken in two
wells, with PFS on), kept beside it as
`tests/data/nis/nis-elements-6.20-multipoints-2wells-2positions.xml` and held to the same rule.
It has the same structure, with the two flags the other way round (below), and
[a test](#a-list-for-several-wells) compares smc's list for its two positions with it, field
by field.

## A list for several wells

The reference (two positions in two different wells, 2100 bytes, from NIS-Elements' XY list)
is **the same flat list** as a list for one well:

- **One list, in the route's order across the wells.** Nothing in the file marks a well or a
  group: there is no element for either, only `Point00000`, `Point00001`, ... in order. The
  well of a position is only in its name, and in smc's names it is the route's (`xy001_B2_r000`,
  `xy002_C2_r000`). A run with one well writes the first point of that list and nothing else.
- **The names of the reference are empty**, because nobody named its points; so it says
  nothing for or against `xy<NNN>_<route name>`, and smc's names are the first of the two
  fields allowed to differ.
- **The flags are a PFS list's**: `bPFSEnabled` true and `bIncludeZ` false, and each point's
  `dPFSOffset` is the offset of that point (17637 and 17626), not one value left on the stand
  as in the first sample. NIS wrote the Z of each position (4092.6 and 4091.2) in
  `dZPosition` all the same, under the false flag. smc's `pfs-offset` list is that pair (below)
  but writes `dZPosition` as 0, as it does under any false flag: that is the second field
  allowed to differ.
- **Nothing else may differ.** The test walks both files element by element and fails on any
  other difference, on a difference in the order or the number of elements, and when one of
  the two allowed fields stops differing; then it puts the reference's names and Z back in
  smc's text and compares the two byte for byte.

**Not covered**: this is NIS-Elements' XY list. If the well-plate loader of the Ti2-E writes
another structure for a plate, no file of it has been looked at here. Which two wells the
reference's points were in is not in the file either.

## Names of the positions

A position is written as **`xy<NNN>_<route name>`**, for example `xy076_B2_r000`:

- `NNN` is the position's **place in the list, counted from 1**, which is NIS-Elements' own XY
  index. It is zero-padded to at least three digits and to as many as the list needs
  (`max(3, len(str(n)))`, so `xy001` to `xy999`, then `xy0001` to `xy1000`, up to the 100 000
  positions the format allows), so that the names sort in the order of the list.
- The rest is the route stop's name (`<well>_r<k>`, see [`route`](route.md)), unchanged: the
  well and the stop stay readable, and lead back to the same stop in the report, the plate page
  and the run record, which keep the route's name.

Why: NIS-Elements splits an acquisition into one file per position and names each file after
the position's name, and the route's `k` starts again at 0 in **every well**. Written as it was,
two wells gave two points called `..._r004`, two files of one name, and a loader that builds a
cell ID from the position number alone took two different fields for one cell (HSClass002,
2026-12-02, #919). With the place in the list in the name, every name is unique across the run
and the files sort in acquisition order.

**One run with several wells gives one list**: `scan-plan --param "wells=B2,C2"` makes one scan,
one route and one export, so the indices run `xy001` to `xyNNN` across both wells and no name
repeats. **Do not merge two exports by hand**: the second list's indices start again at `xy001`
and collide with the first's. Export once, from the run that holds every well.

## Z: three modes

One flag covers the whole list, so the export carries Z in one way for **all** its positions,
decided by what the scan knew of every stop:

| `z_mode` | When | What the file holds |
|---|---|---|
| `pfs-offset` | every stop has a `z_um` **and** a `pfs_offset` | `bPFSEnabled` true, `bIncludeZ` false: the autofocus offset of each stop and **no Z** (`dZPosition` written as 0), the pair NIS-Elements wrote with PFS on (since #973; before it both flags were true, a pair no file showed) |
| `z` | every stop has a `z_um`, at least one has no `pfs_offset` | `bIncludeZ` true, `bPFSEnabled` false: Z without the autofocus; `dPFSOffset` written as 0 |
| `none` | at least one stop has no `z_um` | both false: no Z and no offset, both written as 0; NIS-Elements keeps the focus it has |

A stop has no `z_um` when every frame of its well was `unlocked` (the autofocus had lost the
sample, [`route`](route.md)); one such stop takes the Z of all the others out of the list, and
the result says how many stops lacked it. A field whose flag is false is written as 0 and is
not read back.

## What is assumed

`assumed` always starts with the line that matters most at the stand:

- *`x_um`, `y_um` and `z_um` are Micro-Manager's readings in µm and `pfs_offset` is
  PFSOffset's own unit, written unconverted: that NIS-Elements shares their origin and
  direction is not measured.* There is **no sign flip and no offset** here. If NIS-Elements
  counts X or Y in the other direction, or from another origin, the export sends it to the
  wrong place with no error anywhere, until someone compares one stop with the stage
  (`smc stage get`).
- Second, the shift between objectives (see *The plate's shift* below): either *every
  position is moved by the plate's shift (…) µm between …, measured by objective-shift on
  …*, or why the list is **not corrected** for it.
- In `pfs-offset` mode: *the list carries each position's autofocus offset and no Z
  (bPFSEnabled true, bIncludeZ false, dZPosition written as 0), as in the list NIS-Elements
  exported with PFS on (2026-12-11); that NIS-Elements drives each position to its offset is
  not verified.* A record written before #973 says instead that `bIncludeZ` and `bPFSEnabled`
  were both set, so the two are told apart by this line; running `nis-export` again on an old
  run document (it is offline) writes the new pair.
- In `pfs-offset` mode, when the route derived at least one stop's offset (its
  `offset_from_focus` is set, see below): *K of N positions have a dPFSOffset that route
  derived from the scan's lock offset and the distance of the cells' plane from it, with
  the profile's factor, and not read: NIS-Elements engages PFS at a plane that was never
  read locked.* The file does not change: a derived offset is written like any other. The
  line is the only place that says it is not a reading.
- In `z` mode: *N of M positions have no `pfs_offset`…*
- In `none` mode: *N of M positions have no `z_um`…*

## The plate's shift between objectives

The route's positions are where the cells were found, at the scan's objective (the map's 10×);
the list is imaged at the route's own (the 40×), and the two objectives do not centre the same
feature at the same stage position. When the run document holds an
[`objective-shift`](objective-shift.md) record measured between exactly those two objectives
with a shift, that shift is added to every X and Y of the list, the route's record is left as it
is, and the result records it as `offset_um`. In this order, nothing is added and the second line
of `assumed` says why:

1. the route names no objective, or it is the scan's own: nothing to correct;
2. no usable `scan` record, or it names no objective: where the positions were found is not known;
3. no usable `objective-shift` record: the shift was not measured on this plate;
4. it was measured between two other objectives;
5. it was **measured from the walls' edges alone**, that is, its `measured_from` is not
   `"texture"` (a record written before #1043, whose shift is the walls' fit): the two
   objectives do not see the wall at one place, and on the Ti2-E on 2026-12-15 that value
   moved a list by (-48.1, +51.2) µm where the droplets of the same frames put the shift at
   (+17, -38) µm. The line says to run `objective-shift` again;
6. it gave no shift (its wells disagreed, or no edge's texture told): its `problem` is quoted.

An unknown is never a shift of zero: the list is written uncorrected and says so. The profile's
`[objectives]` is not read here (`nis-export` runs with no stand). `offset_um` is left out of
the result when no shift was added, so an older smc reads it.

## What a derived offset is

A scan with the focus on the cells records each frame at the cells' plane, with PFS off, and the
offset of the lock it swept from. Handed on as it is, that offset would have PFS engage at the
plane it held, not the cells'. So [`route`](route.md) turns the lock's offset and the frame's
distance from it into the offset of the cells' plane, with the profile's factor for the scan's
objective, and says so in the stop's `offset_from_focus`; or it leaves the offset out, and the
list is `z` mode. `nis-export` reads none of that: it writes the stop's `pfs_offset` and counts
the stops that have `offset_from_focus`. In `z` and `none` mode the offsets are not written, so
there is no such line, and the route's own `assumed` says why a stop has none.

## When it refuses

The stage ends `failed` (its record has no result) with a reason that says what to do:

- **The route has no positions**, or its stops are not numbered `0, 1, 2…` in order (a record
  edited behind the runner's back). `run route again`.
- **A position the list cannot carry**: a name with a control character, a lone surrogate or
  U+FFFE/U+FFFF, a coordinate that is not a finite number, or more than 100 000 positions.
  `run route again`.
- **`out` does not end in `.xml`.** This is refused with the parameters, before anything runs:
  `out must end with .xml, not 'list.txt'`. `out=` (empty) is refused the same way.
- **`out` cannot be resolved** (a network share that dropped), **is a folder**, or **exists
  and `overwrite` is false.**
- **A file that cannot be written**, with its folder missing, the disk full or the file held
  by another program. The reason names the file and what is kept (above).

## Limits

- **Only `encode` is for use.** The reading side of the format (`decode`) exists for the tests
  and the round trip; nothing reads a NIS-Elements list back into smc.
- **Units and frames are not converted**, in either direction (see *What is assumed*).
- **One flag per list.** A list where only some positions have a Z cannot be written, which
  is why a single stop without one changes the mode of all (*Z: three modes*).

## Not verified here

Nothing in this page was opened in NIS-Elements. For the owner at the Ti2-E (#198):

- **NIS-Elements 6.20 loads an export of each mode.** The first sample shows `bIncludeZ` true
  and `bPFSEnabled` false (the `z` list) and the second `bIncludeZ` false and `bPFSEnabled`
  true (the `pfs-offset` list): both are NIS's own pairs, but no list smc wrote has been loaded.
  Both flags true, which `pfs-offset` mode wrote before #973, was in neither, and neither is
  the `none` list's pair (both false): no NIS-Elements file of it exists, so that mode is
  compared with no sample.
- **A list of two wells loads, and its points land on the objects**: smc's list for several
  wells is the structure of the reference, but only NIS-Elements can say that its positions
  are the fields the scan imaged (the geometry check, below).
- **A `pfs-offset` list** (`bPFSEnabled` true, `bIncludeZ` false) **makes NIS drive each
  position to its offset**, with the objective clear of the plate for the first stop. smc
  writes no Z there, so the Z of the stops is whatever NIS keeps; an operator who ticks Z in
  NIS-Elements afterwards sends Z to 0 µm, as with the Z of a `none` list.
- **NIS shows the names, and its X, Y and Z for a stop equal `smc stage`'s readings at that
  stop** (`smc stage get`), with the same origin and direction. This is the check that the
  first assumed line is true.
- **NIS-Elements 6.20 shows the names as `xy<NNN>_<route name>` and its split of an acquisition
  into files uses them as given**, in the list's order (#919).
- **With `bPFSEnabled` false and `dPFSOffset` 0** NIS neither complains nor moves the
  autofocus offset.
- **A derived `dPFSOffset`** (a scan with the focus on the cells, m3 §26.9): load the list with
  the objective clear of the plate for the first stop and look at one derived stop. NIS-Elements
  engages PFS at the offset, and the image should be the cells' plane, as the scan's frame was;
  and that it takes `dPFSOffset` the way Micro-Manager's `PFSOffset` is written.
