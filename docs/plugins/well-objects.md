# `well-objects`

Proposes the **objects of each scanned well**: the embryos (or larvae) that a person
sees on the well's picture, found as the dark parts of that picture and written as a list
of places on the stage. The recipe `plate-to-timelapse` (version 3) runs it after the map
scan and turns its objects into marks that the operator visits, corrects and ticks; the
design is [`timelapse.md`](../design/timelapse.md) §4.4 (D45, D46), and this page is how
to use the tool by itself.

It reads the `scan` slot, moves nothing and writes no file: no stand, a frame at a time
from the run folder. `smc run well-objects --offline --run-doc <doc>` runs it on a recorded
scan, with no Micro-Manager.

No embryo detector exists (#864 is the analysis track's and is not waited for), so this is
the existing `dark-objects` detection (`smc.selection.dark_objects`), called by its name, on
the well's **stitched picture**. Whatever the detection lacks is an issue for that track,
never an edit here (ADR-0010).

## Running it

```text
smc run well-objects -p <profile> --run-doc run.json
smc run well-objects --offline --run-doc copy/run.json --param max_per_well=12
```

| Parameter | Default | Meaning |
|---|---|---|
| `detector` | `dark-objects` | The detection, by its registered name. It is the only one today. |
| `detector_params` | `{"background_sigma_um": 500, "smooth_sigma_um": 20, "min_area_um2": 20000, "min_contrast": 0.15}` | The detector's own parameters, as JSON, validated against its model: an unknown or out-of-range key is refused with its name. **It replaces the whole table**: a key you leave out takes the detector's default, not this one. |
| `min_diameter_um` | 150 | The smallest object kept: its diameter at half depth, µm. |
| `max_diameter_um` | 1000 | The largest object kept. It must exceed the smallest. |
| `merge_um` | 700 | Of two objects closer than this, the deeper is kept: an eye and a yolk of one larva are one object. `0` keeps every sighting. |
| `wall_margin_um` | 300 | An object whose centre is this close to the wall, or past it, is left out. |
| `max_per_well` | 24 | The most objects kept in a well, the deepest first (1 to 48). |

A stand tunes the defaults for its own sample with a `[suggest.well-objects]` table of its
profile, as it does for any tool. A stop (Ctrl-C) ends the stage between two wells; nothing
is kept and a re-run starts over.

The tool is new: a microscope PC updated with `git pull` sees it only after `pip install -e .`
in the smc folder; until then `smc run` answers `no plugin named 'well-objects'`.

## What it does, well by well

1. **The picture.** The well's frames are laid on one canvas (the arithmetic of the page's
   mosaic: `smc.data.draw`'s `canvas_of` and `place_frame`, the longer side of the well at
   most 2000 pixels), each pixel the **mean of the frames over it**. The camera is the
   scan's, and the stage position of a frame is the one the scan read back. A frame that
   cannot be read leaves its pixels unimaged and its problem in `notes`.
2. **The gaps.** The pixels no frame covers (a map at `coverage < 1` leaves gaps) are set to
   the median of the imaged ones before the detection, and an object whose centre is on one
   is left out: a gap is not a dark object.
3. **The detection.** `contrast_and_objects` runs once on the whole picture, at the picture's
   scale, with `detector_params`. It is not run frame by frame: a larva is cut by the frames'
   edges, and a background wide enough for it took more than 5 s a frame at the 5x.
4. **The filters.** An object is kept when its diameter at half depth is in the band, its
   centre is inside the well less `wall_margin_um` (the wall's meniscus and the vignetted
   corner of a stitched picture are not embryos), and it is not within `merge_um` of a deeper
   object. At most `max_per_well` remain.

## What it leaves

The slot `well-objects` holds a `WellObjectsResult` (`smc.plugins.slots`):

| Field | Meaning |
|---|---|
| `objects` | One entry per object, well by well in the scan's order and **deepest first** in a well: `well`, `x_um`, `y_um` (the stage), `diameter_um` (at half depth) and `depth` (how much darker than its background, in (0, 1]). |
| `wells` | The scan's wells in its order, so that a well with no object is told from a well nobody looked at. |
| `detector` | The detector's name and its validated parameters, **every default resolved**: two records made under two releases of the detector's defaults can be told apart. |
| `objective` | The scan's objective, `null` when the scan did not say. |
| `notes` | What was not looked at, in words: `dry run: no frame to look at`; a frame that could not be read, with its file and the reason (the run folder is left out of the text); `<well>: no frame read: nothing proposed`. |
| `assumed` | What the result rests on that was not measured (below). |

## What it assumes

- **The parameters were measured on one well of hatched larvae** (Zeiss session 2, 6 of 6
  found at the 5x with no false object, `timelapse.md` §4.4.1), not on embryos in their
  chorion, debris or bubbles. The January visit counts the proposals against the eye on a plate
  with embryos. The operator ticks the ones to image: a proposal is never imaged by itself.
- **The wells' shapes and places** are the plate registration's and the plate's nominal sizes: the
  wall was not measured.
- **A proposal is the darkest part of an object**, an eye or a yolk, not its outline.

## On the demo

`demo-zeiss`'s plate holds three dark discs of 350 µm radius in each well (`[sample]
embryos_per_well`, `timelapse.md` §4.4 D50), so that the proposals can be seen working with no
microscope. On two whole wells at the 10x the plugin proposes each disc within 3 µm of its
centre (the tests allow 100 µm).
