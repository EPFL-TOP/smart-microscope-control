# `low-mag-survey`: the 40x fields worth scanning, from the 10x scan

A selector (#636). A whole well at 40x is about 1500 fields and a quarter of an hour; at 10x
it is 109 fields and under a minute. This selector reads the fast 10x scan's **dark
objects** and **frames** and returns, per well, the 40x fields that are worth scanning:
away from the rough band at the wall, away from bubbles and clumps, where the 10x scan
looked, and where there are cells. The most cells come first.

```sh
smc run route --offline --run-doc <10x run.json> --param selector=low-mag-survey \
    --param "objective=3-Plan Apo LmbdD0.25 40x" --param wall_margin_um=800 \
    --param fields_per_well=500
smc dataset draw <10x run.json>
```

Once #931 is merged, the cells stage writes the dark objects first, and `route` and the
selector then read the same objects:

```sh
smc run cells --offline --run-doc <10x run.json> --param detector=dark-objects
smc run route --offline --run-doc <10x run.json> --param selector=low-mag-survey ...
```

## Two halves: the detector and the selector

The cell model was trained on 40x frames. On the 10x scan of 2026-11-24 it found 2 to
10 single cells a well, where the 40x tilings of the same wells hold thousands. At 10x
a cell is a **dark round blob of about 9 um** (its width at half its depth) with a
bright phase halo, on a bright, vignetted, grainy background, and contrast finds it.
That is the first half, **the detector** (#930):
`smc.selection.dark_objects.detect_dark_objects`, one frame in, its dark objects out:

1. the frame divided by a wide blur of itself (sigma 34 um, the blur taken on the frame
   extended by an odd reflection, so that the vignetted edges are not read as dark);
2. smoothed (sigma 1.7 um), and thresholded at 5 times the frame's own robust noise and
   at least 6 % darker than the background;
3. each object measured (its diameter at half its own depth) and placed on the stage
   through the scan's matrix.

Its seven parameters are `DarkObjectParams` (the table below marks them). It returns the
cells record's own `Cell`, with no change to the record:

| `Cell` field | What it holds for a dark object |
| --- | --- |
| `x_um`, `y_um` | the object's centroid on the stage |
| `box_px` | the square whose side is the diameter at half depth, centred on the centroid: `(box_px[3] - box_px[1])` times the scan's pixel gives the diameter back |
| `score` | the depth, `-min_contrast`, in [0, 1] (the contrast is `image / background - 1` with a background of at least 1 count) |
| `label` | `dark-object`, the one class, of any size: the selector sorts the objects by size |
| `frame` | the frame's position in the scan's frames |

The round trip was measured through a cells file's JSON on 12 622 sightings of B2 of
2026-12-09 and 30 964 of 2026-11-24: the diameter back within 2.6e-13 um, the contrast
exact, no object changing band (8, 25, 30 um), the smallest score 0.06. The detector does
not merge the sightings of overlapping frames, nor skip a frame: both are the caller's.
The cells stage (`detector=dark-objects`, #931) merges them with its own
`merge_across_fields` at 5 um, and records the detector's identity (`detector_sha256`,
of its name, version and parameters) as its `model_sha256`.

The second half, **the selector**, reads the objects from the scan's cells record **when
the cells stage made it with `dark-objects`** (`cells_result.model`), as they are: the
record was merged already, and a second merge would be another rule than the one `route`
counts. A cell of a frame whose autofocus was `unlocked` is left out (FM-154), and so is
one outside the well. Without such a record (none, or one of the cell model, `blobs` or
`make_input`) the selector **finds the objects in the frames itself**, as before #930,
and merges two sightings from two frames within `merge_radius_um` (5 um) into one
object. That fallback says so: a WARNING with its reason, and the measure
`objects_from_cells_record` (0.0; 1.0 on the record) in every choice. It is removed once
#931 is in. A record made with other detection parameters than the selector's is still
read (the cells stage decided the objects, and `route` counts them), with a WARNING.

The selector reads the frames on **both** paths: a tile's texture needs the frame's
contrast and the mask of its objects, which a record does not hold, so the record path
saves no time (90 to 98 s a well of 109 frames). Its gain is that `route`'s counts and
the selector read the same objects. `route`'s `labels` do not matter to this selector;
`route` still requires a `cells` stage in the run document (the 10x scans have one).

## What it decides

Candidate fields of the **imaging objective** (402 x 404 um at the 40x) are laid on a
lattice from the well's centre, inside `route`'s `wall_margin_um`; with the default
`placement="greedy"`, on 16 copies of that lattice shifted by quarters of a field (they
overlap). Each candidate gets:

| Measure | What |
| --- | --- |
| `n_cells` | dark objects of 8 to 25 um whose centre is at least `count_margin_um` (13.5 um) inside every edge of the field (the score) |
| `density_per_mm2` | `n_cells` over the area inside that margin |
| `n_large` | dark objects of 30 um or more: clumps, bubbles, debris |
| `rough_fraction` | the share of the field's 72 um tiles whose texture is above `max_texture` |
| `coverage` | the share of the field that a read 10x frame covers |
| `wall_distance_um` | from the field's farthest corner to the wall (the plate's nominal circle) |
| `recentred_um` | the length of the slide of the field toward its cells (below, #932); 0 when the field stayed, and in every `Choice` whatever `recentre` is. The other measures are those of the final centre |
| `objects_from_cells_record` | 1.0 when the objects came from a `dark-objects` cells record, 0.0 when the selector found them in the frames (#930); in every `Choice` |

A field is banned when `n_large > max_large` (0), `rough_fraction > max_rough_fraction`
(0.1), `coverage < min_coverage` (0.9), `n_cells < min_cells` (1), or its density is above
`max_density_per_mm2` (no bound by default). `n_cells`, `min_cells` and the density read
the field **less `count_margin_um` on every side** (#913): a cell at the edge is cut by the
image, or lost when the stop lands a few um off, and should not count as much as one in
the middle. The margin is taken along the camera's columns and rows, each through its own
pixel. `n_large`, `rough_fraction`, `coverage` and `wall_distance_um` read the **whole
field**, as do placement and the no-overlap rule: a clump or a rough patch at the edge
still spoils the image. A margin of half the field's shorter side or more ends the
selector with an error naming `count_margin_um` (the field's size is the imaging camera's,
known only at run time). The rest are ranked by `n_cells`, then by
`wall_distance_um`. With `placement="greedy"` they are taken in that order when they
overlap none taken before (a field can sit anywhere, centred on a group of cells that the
lattice would cut in two); with `placement="lattice"` the touching lattice is kept as it
is. The first `fields_per_well` are returned; with `placement="greedy"` each is then slid
toward the cells it counts, without losing one (`recentre`, below). A frame whose autofocus
was `unlocked` is not read: the fields over it lose coverage. `route`'s default orderer
(`nearest`) then orders them for the stage.

**Texture** is the spread of the contrast's structure between two blurs (1.7 and
6.7 um: the scale of dried droplets) over the spread of the tile's own pixel noise. The
plain spread of the contrast also grows where a frame is dim, and called 44 to 83 % of
the clean glass 1.0 to 1.5 mm from the wall rough.

## Parameters: which defaults were measured, which were chosen

Every number the algorithm decides with is a parameter of `LowMagSurveyParams`
(`--param 'selector_params={...}'`), none is a constant of the code. Each one says in
its description and its JSON schema (`basis`) what its default rests on:

- **measured**: set on the session of 2026-11-24 against the 40x tilings (below);
- **chosen**: a reasonable value, **not optimised on data**. These are the first to
  question on another sample, another plate or another illumination.

A test fails when a parameter says neither.

The first seven are **the detector's** (`DarkObjectParams`, marked *detector*): the
selector still accepts them, with the same names and schema, for its fallback and, on
both paths, for the mask its tiles' texture leaves out.

| Parameter | Default | Basis | What, and why this default |
| --- | --- | --- | --- |
| `background_sigma_um` (*detector*) | 34.0 | **chosen** | the blur that estimates a frame's background (30 px at 10x): well above a cell (~10 um), well below the vignetting's slope (hundreds of um). |
| `smooth_sigma_um` (*detector*) | 1.7 | **chosen** | the blur against the shot noise (1.5 px at 10x): small next to a cell. |
| `k_noise` (*detector*) | 5.0 | **chosen** | how many noise levels (the frame's robust spread) dark an object's pixel is. |
| `min_contrast` (*detector*) | 0.06 | **chosen** | how much darker than its background an object's darkest point is; checked only through the per-field match with the 40x counts. |
| `extent_fraction` (*detector*) | 0.5 | **chosen** | an object's pixels are at least this fraction of min_contrast dark, so its extent reaches past its darkest core. |
| `diameter_depth_fraction` (*detector*) | 0.5 | **chosen** | the diameter is that of the pixels at least this fraction of the object's own darkest contrast (0.5: the width at half depth). |
| `min_area_um2` (*detector*) | 15.0 | **chosen** | the smallest object, in um2 (12 px at 10x): below is noise. |
| `merge_radius_um` | 5.0 | **chosen** | two sightings of one object by two overlapping frames are this close or closer; two touching cells are ~10 um apart, and the cells stage merges at 5. Read only when the objects are found in the frames; a dark-objects record was merged by the cells stage at its own merge_radius_um. |
| `cell_min_diameter_um` | 8.0 | **measured** | the smallest object counted as a cell; 6 um read 1.18 of the 40x count in C3, 8 um read 0.96 (and 0.89 in C4). |
| `cell_max_diameter_um` | 25.0 | **chosen** | the largest object counted as a cell (a doublet still counts). |
| `large_min_diameter_um` | 30.0 | **chosen** | an object this large or larger is a clump, a bubble or debris. |
| `tile_um` | 72.0 | **chosen** | the side of the squares whose texture is read (64 px at 10x; ~30 a 40x field). |
| `texture_low_um` | 1.7 | **chosen** | the finer blur of the texture's band-pass: the scale of dried droplets. |
| `texture_high_um` | 6.7 | **chosen** | the coarser blur of the texture's band-pass: the scale of dried droplets. |
| `texture_noise_sigma_px` | 1.0 | **chosen** | the blur whose residual is a tile's pixel noise, which the band-pass is divided by. |
| `halo_um` | 3.4 | **chosen** | how far an object's halo reaches past its dark pixels (3 px at 10x); left out of the texture. |
| `min_tile_kept_fraction` | 0.25 | **chosen** | a tile with less than this share of its pixels left after the objects has no texture (nan). |
| `max_texture` | 0.32 | **measured** | a tile rougher than this is rough: in each well >= 90 % of the tiles within 600 um of the wall and <= 2 % beyond 1.5 mm. None: no texture ban. |
| `max_rough_fraction` | 0.1 | **chosen** | a field whose share of rough tiles is above this is banned; banning on one rough tile (0) emptied 22 % of C4's clean fields, 0.1 bans 2 % of them. |
| `min_cells` | 1 | **chosen** | a field must hold at least this many cells: not an empty field. |
| `count_margin_um` | 13.5 | **chosen** | a cell counts toward a field (its n_cells, min_cells and density_per_mm2) only when its centre is at least this far inside every edge of the field, where the image cuts it or a stop a few um off loses it; 13.5 um is 1.5 times the median cell diameter measured on the 10x scan of 2026-11-24 (9 um), the factor not optimised on data. 0 counts the whole field. |
| `max_density_per_mm2` | None | **chosen** | a field denser than this is banned (overgrown). None: no bound, as no overgrown well was seen. |
| `max_large` | 0 | **chosen** | a field may hold at most this many large objects. |
| `min_coverage` | 0.9 | **chosen** | the share of a field that a frame that was read covers; tolerates a seam, not a missing frame. |
| `coverage_probes_per_side` | 8 | **chosen** | the coverage is read on this many by this many points of a field. |
| `coverage_reach_tiles` | 0.75 | **chosen** | a probe is covered by a tile whose centre is within this many tile sides (between the half side 0.5 and the half diagonal 0.71, and a little more). |
| `lattice_offset_x_um` | 0.0 | **chosen** | the lattice of fields is laid from the well's centre moved by this, in x. |
| `lattice_offset_y_um` | 0.0 | **chosen** | the lattice of fields is laid from the well's centre moved by this, in y. |
| `placement` | `greedy` | **measured** | how the fields are placed. 'lattice': the touching lattice, each cell in one field. 'greedy': candidates on a lattice finer by greedy_subdivisions, and the best field that overlaps none taken before, again and again. Greedy put 16 to 26 % more 40x cells in the first 100 to 200 fields of C3 and C4, 4 % more in C4's first 500, and needed a quarter to a third fewer fields for 90 % of the lattice's cells in B3, B4 and C3; it packs a dense well worse without a cap (C4: 486 fields where the lattice keeps 823). |
| `greedy_subdivisions` | 4 | **chosen** | greedy placement's candidates step by a field's extent divided by this (4: a quarter field, 16 shifted lattices). |
| `recentre` | left out (`None`): `bbox` on greedy, `none` on a lattice | **chosen** | left out, greedy fields are slid by `bbox` and a lattice is not moved. After greedy placement each kept field slides toward the cells it counts (the `n_cells` ones, inside `count_margin_um`) without losing one: `centroid` moves it to their centroid, clamped so every one stays held; `bbox` to the centre of their bounding box (the most room for drift); `none` leaves the fields where greedy put them. A slide is made only when the new centre is allowed, passes every ban, counts no fewer cells and overlaps no other kept field. `placement="lattice"` is never recentred: a lattice with `recentre` left out is not, and `centroid` or `bbox` given with it is refused. The numbers are in "Recentring the kept fields". |

Not parameters, because they decide nothing: the robust spread's factor 1.4826 (the
median absolute deviation of a normal sample to its standard deviation), the blur's
extension of four sigmas (where a Gaussian is spent), and a background floor of one count
(so that the black outside a well is never divided by zero).

## Measured on the session of 2026-11-24

The 10x scan of B4, B3, C3 and C4 (`2026-11-24-10x-4wells`, 109 frames a well, PFS
locked) and the whole-well 40x tilings of C4 and C3 (`2026-11-24-40x-C4`, `-C3`, 1544
frames each) with the cell model's detections at its defaults (single and doublet are
counted as cells). A laptop CPU: about 80 s a well for the survey.

### The wall band

Dark objects of 8 to 25 um per mm2, by distance to the wall:

| Well | 0-200 um | 200-400 | 400-600 | 600-800 | 800-1000 | 1000-1500 | 1500-3000 | beyond |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| B4 | 24.6 | 98.4 | 38.5 | 18.0 | 13.1 | 16.1 | 15.4 | 17.9 |
| B3 | 30.1 | 38.5 | 24.1 | 4.5 | 4.5 | 4.0 | 3.3 | 3.6 |
| C3 | 26.4 | 32.7 | 28.6 | 17.7 | 2.9 | 3.2 | 3.3 | 2.8 |
| C4 | 17.5 | 49.1 | 47.0 | 40.3 | 31.2 | 33.0 | 32.4 | 34.5 |

Within 600 um of the wall the counts are dried droplets, meniscus ridges and the
well's dark edge (seen on random samples of 10x crops beside the 40x crop of the same
spot); beyond 800 um they are flat. Hence `wall_margin_um=800`. The distance is to the
plate's nominal circle (radius 7830 um); `plate-walls` measured 7723 um on B2.

### The texture threshold

`max_texture` = 0.32 is the threshold at which, in each well, at least 90 % of the tiles
0-600 um from the wall are rough and at most 2 % of those beyond 1.5 mm are:

| Well | rough within 600 um of the wall | rough beyond 1.5 mm |
| --- | --- | --- |
| B4 | 94.8 % | 0.4 % |
| B3 | 91.1 % | 0.3 % |
| C3 | 90.0 % | 0.1 % |
| C4 | 94.1 % | 1.6 % |

A field holds about 30 tiles, so one rough tile is not enough to ban it: "any rough tile"
banned 22 % of C4's fields beyond 1.5 mm. A share above 0.1 bans 2 % of those, and 16 %
of the fields 0.8 to 1.5 mm from the wall.

### The 10x count against the 40x count

On every allowed 40x field of the lattice, the 10x count of objects of 8 to 25 um against
the cell model's count on the 40x tiling (single and doublet):

| Well | 10x total / 40x total | per-field correlation |
| --- | --- | --- |
| C4 | 0.89 | 0.92 |
| C3 | 0.96 | 0.84 |

With 6 to 25 um, C3 (sparse, with much debris) read 1.18 of the 40x count; with 8 to 25,
C4 reads 11 % low. The diameters beyond 1 mm from the wall: 10th percentile 7-8 um,
median 9 um, 90th percentile 11 um, in every well.

### What the plan keeps

The defaults, `wall_margin_um=800`, against the 40x tilings (single and doublet, each
cell counted once, at its 40x position minus the shift below). A field is allowed when
its whole footprint is beyond the margin: the allowed fields of the lattice hold 78 % of
C4's 6571 cells and 79 % of C3's 548 (the disc beyond 800 um holds 89 and 90 %; the
fields cannot reach its edge).

The 40x cells are counted in the whole of each kept field. Each row is given at the
default `count_margin_um=13.5` and, in brackets, at `count_margin_um=0` (the numbers
measured before #913):

| Well | placement | fields kept | of the 40x tiling's 1544 frames | 40x cells in the kept fields |
| --- | --- | --- | --- | --- |
| C4, no cap | lattice | 817 (823) | 53 % (53 %) | 4816 (4823): 94 % (94 %) of the allowed fields', 73 % (73 %) of the well's |
| C4, no cap | greedy, `recentre="none"` | 497 (486) | 32 % (31 %) | 3796 (3838): 74 % (75 %) of the allowed fields', 58 % (58 %) of the well's |
| C4, `fields_per_well=500` | lattice | 500 (500) | 32 % (32 %) | 3662 (3687): 71 % (72 %) of the allowed fields', 56 % (56 %) of the well's |
| C4, `fields_per_well=500` | greedy, `recentre="none"` | 497 (486) | 32 % (31 %) | 3796 (3838): 74 % (75 %) of the allowed fields', 58 % (58 %) of the well's |
| C3 | lattice | 279 (319) | 18 % (21 %) | 362 (392): 83 % (90 %) of the allowed fields', 66 % (72 %) of the well's |
| C3 | greedy, `recentre="none"` | 262 (263) | 17 % (17 %) | 409 (398): 94 % (91 %) of the allowed fields', 75 % (73 %) of the well's |

Some of the cells near the wall are the same droplets at 40x. C3, a sparse well, is
where the plan saves most: 83 % of the 40x frames for a loss of a tenth of the allowed
fields' cells. `route` stops at 500 fields a well, which a dense well like C4 exceeds on
the lattice.

Through `route` itself (the command above, `fields_per_well=500`) the stops were, with
`placement="lattice"` and `count_margin_um=0`, B4 500, B3 359, C3 313 and C4 500 (1672);
with the default `placement="greedy"` and `count_margin_um=0`, B4 479, B3 302, C3 263 and
C4 477 (1521); and with every default (`count_margin_um=13.5`), B4 485, B3 307, C3 266 and
C4 478 (1536). A stop's `counts` are `route`'s own, over the whole field; its
`measures.n_cells` is the selector's, inside the count margin, so the two differ by the
cells in the margin. `route` lays the 40x
field from the scan's camera scaled by the profile's pixel sizes, a few um off the 40x
scan's own camera that the evaluation used, so a few fields at the margin differ.

### Greedy placement against the lattice

Nothing asks for a lattice: `route` checks only that the fields do not overlap, are
allowed, and are at most `fields_per_well`. The two placements on the same survey and the
same bans, 40x cells in the first fields chosen:

| Well | `count_margin_um` | first 100 | first 200 | first 500 | all kept |
| --- | --- | --- | --- | --- | --- |
| C3, lattice / greedy | 13.5 | 172 / **234** | 277 / **344** | 362 / **409** | 362 (279 fields) / **409** (262) |
| C3, lattice / greedy | 0 | 179 / **226** | 275 / **335** | 392 / 398 | 392 (319 fields) / 398 (263) |
| C4, lattice / greedy | 13.5 | 1027 / **1197** | 1805 / **2136** | 3662 / **3796** | **4816** (817 fields) / 3796 (497) |
| C4, lattice / greedy | 0 | 1051 / **1218** | 1834 / **2197** | 3687 / **3838** | **4823** (823 fields) / 3838 (486) |

Fields for 90 % of the lattice's 10x count: B3 314 / 211, B4 602 / 479, C3 278 / 204; C4
greedy never reaches it. Greedy takes the best spot first, so its first fields hold more
cells (16 to 26 % more 40x cells in the first 100 to 200, 4 % more at `route`'s cap of
500); but it packs worse, leaving gaps narrower than a field between its fields, so with
no cap a dense well ends with fewer fields and fewer cells (C4: 486 against 823). Under
`route`'s cap it is ahead in every well, hence the default; `placement="lattice"` is for
a whole-well tiling or tiles to stitch. Greedy is the greedy order, not the best packing:
filling its gaps with lattice fields is a follow-up.

### The count margin

A cell at the very edge of a field is cut by the image, or lost when the stop lands a few
um off, yet without a margin it counts as much as one in the middle (#913). The margin is
measured here by the 40x cells of the kept fields that lie **at least 13.5 um inside**
their field (each cell once, the 40x position minus the shift below): the cells a 40x
image holds whole. The same survey, `fields_per_well=500`, the margins of 0, 9 (one median
cell diameter), 13.5 (the default), 20 and 40 um. "Own margin" counts inside the row's own
margin; at 0 it is the whole field.

With the default `placement="greedy"` and `recentre="none"` (the fields as placed, before
#932's slide):

| `count_margin_um` | fields kept B4 / B3 / C3 / C4 | C3 40x cells: whole / own margin / at 13.5 um | C3 first 100 at 13.5 um | C4 40x cells: whole / own margin / at 13.5 um | C4 first 100 at 13.5 um |
| --- | --- | --- | --- | --- | --- |
| 0 | 488 / 307 / 263 / 486 | 398 / 398 / 328 | 196 | 3838 / 3838 / 3315 | 1048 |
| 9 | 487 / 301 / 261 / 498 | 410 / 383 / 363 | 215 | 3840 / 3644 / 3471 | 1091 |
| **13.5** | 489 / 306 / 262 / 497 | 409 / 384 / **384** | **226** | 3796 / 3510 / 3510 | **1109** |
| 20 | 495 / 306 / 267 / 500 | 410 / 373 / **397** | 220 | 3789 / 3397 / **3530** | 1086 |
| 40 | 493 / 312 / 282 / 489 | 407 / 367 / 399 | 207 | 3581 / 2832 / 3309 | 1038 |

With `placement="lattice"` (C4 keeps its 500 at every margin):

| `count_margin_um` | C3 fields kept | C3 40x cells: whole / at 13.5 um | C4 40x cells: whole / at 13.5 um |
| --- | --- | --- | --- |
| 0 | 319 | 392 / 345 | 3687 / 3205 |
| 9 | 293 | 376 / 344 | 3654 / 3221 |
| 13.5 | 279 | 362 / 340 | 3662 / 3237 |
| 20 | 264 | 347 / 329 | 3653 / 3236 |
| 40 | 221 | 295 / 281 | 3595 / 3167 |

With greedy placement, a margin moves the fields onto their cells: at 13.5 um the kept
fields hold 17 % more 40x cells well inside them in C3 (384 against 328) and 6 % more in
C4 (3510 against 3315), 15 % and 6 % more in the first 100 fields, for about the same
number of fields and of cells in the whole field (C3 +3 %, C4 -1 %). 20 um is level with
13.5 (C3 and C4 a little more cells in all, fewer in the first 100), 40 um loses in C4.
The measure at 13.5 um favours a margin of 13.5 by construction, so the plateau from 13.5
to 20 is what the data say, not the exact optimum: **13.5 um stays the default**, a
chosen value on one session. On the lattice a margin cannot move a field, it only
re-ranks them and drops those whose cells are all at the edge (C3: 319 fields to 279):
the cells well inside barely change (C3 -1 %, C4 +1 %), so `placement="lattice"` gains
nothing from it, and `count_margin_um=0` keeps a lattice's every non-empty field.

### Recentring the kept fields

The window that holds the most cells has cells on its border, so a greedy field often
sits with its cluster against one edge and the rest of it empty: a stop that lands a few
um off then loses the cluster (#932). After placement each kept field is **slid toward
the cells it counts**, in rank order, one at a time (`recentre`; `bbox` by default on
greedy, `centroid` and `none` on request):

- the cells are the ones `n_cells` counts, inside `count_margin_um`; the target is their
  `centroid` or the centre of their bounding box (`bbox`, which maximises the smallest
  distance from a cell to an edge: the most room for drift), taken per pixel axis of the
  imaging camera (a turned, non-square camera has its own columns and rows);
- the shift is clamped per axis so that every counted cell stays inside the inner edge
  by half a pixel (a rounding guard: without it 43 cells were lost on B2); on an axis
  where the cells span the inner field there is no room and the field does not move on
  it;
- the slide is made only when the new centre is allowed, passes every ban measured again
  there, still counts every cell it counted (checked through the same test `route` uses,
  whatever the guard) and overlaps no other kept field where that one now is; otherwise
  the field stays;
- the measures of a slid field are those of its new centre (cells may join), the order
  of the fields is kept, `fields_per_well` is not applied again, and `recentred_um` is the
  length of the slide.

It never loses a cell a field counts and never moves a lattice: `placement="lattice"`
with `recentre` left out is not recentred, and with `centroid` or `bbox` given it is
refused with the parameters. The default is `bbox`: the first design chose `centroid` on
the table at margin 0, before the count margin; at the shipped margin of 13.5 um `bbox`
keeps more cells (1310 against 1299), fewer fields against one edge (4 % against 5 %)
and more room to the edge (35.7 against 14.0 um). `centroid` stays available, and it
sits closer to the operator's corrections.

**B2 of 2026-12-09** (190 fields, `fields_per_well=190`, the 10x scan's cached survey;
the six `smc run route --offline` runs on a copy of the run folder give these fields,
and at margin 0 with `recentre="none"` the 190 fields of the original route exactly).
Cells are the 10x objects of 8 to 25 um in the kept fields (each counted once, whole
field); "cluster against one edge" is a smallest cell-to-edge distance under 5 % of the
field's width with the cells' centroid more than 0.35 of the half-field off centre:

| `count_margin_um` | `recentre` | cells in the kept fields | centroid offset, median | smallest cell-to-edge distance, median | cluster against one edge | slid / stayed |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | none | 1353 | 0.26 | 8.1 um | 26 % | - |
| 0 | bbox | 1374 | 0.19 | 23.6 um | 11 % | 156 / 34 |
| 0 | centroid | 1383 | 0.05 | 6.1 um | 11 % | 161 / 29 |
| 13.5 | none | 1291 | 0.25 | 20.8 um | 13 % | - |
| 13.5 | bbox | 1310 | 0.18 | 35.7 um | 4 % | 157 / 33 |
| 13.5 | centroid | 1299 | 0.08 | 14.0 um | 5 % | 157 / 33 |

No slide lowered a field's `n_cells` and `check_choices` accepts every slid set. At
margin 0 `bbox` and `centroid` bring the kept fields' cells to 1374 and 1383; at 13.5 the
count margin already pulls the fields onto their cells (the median smallest distance is
20.8 um before any slide), and the step adds 19 or 8 cells and cuts the fields with a
cluster against one edge from 13 % to 4 or 5 %. The ones that remain hold a straggler on the far edge: none can
be centred without dropping it.

The operator's corrections at the 40x (60 of the 184 fields were moved, 6 deleted) are a sanity check, not a target. At margin 0 the median distance from an
operator's position to the nearest kept field is 100 um for the fields as placed, 98 um
under `bbox` and 82 um under `centroid`. 47 of the 60 moved fields lost at least one 10x
cell; a constant term of about (+21, -25) um explains part of the moves (R2 0.43 with the
centroid offset), which suggests that the (-5, +44) um 10x-to-40x shift was off; and many
of the 124 fields left alone are as off-centre as the moved ones. At 13.5 um the kept
fields are not the ones the operator corrected, so the distance is not taken there. The
drawings of the three variants over the 10x mosaic (`smc dataset draw`) are for the lead
to look at.

**The session of 2026-11-24** (the cached surveys, `fields_per_well=500`, greedy,
`count_margin_um=13.5`; the fields kept are the same under the three rules: B4 489, B3
306, C3 262, C4 497). Fields slid, of those kept: `bbox` B4 209, B3 148, C3 151, C4 208;
`centroid` 211, 151, 151, 211 (the rest stayed, a slide refused or no room). The 40x cells
(single and doublet, each once, at the 40x position minus the shift above) in the kept
fields, whole field and at least 13.5 um inside, all fields and the first 100:

| `recentre` | C3 whole / inside, all | C3 first 100 | C4 whole / inside, all | C4 first 100 |
| --- | --- | --- | --- | --- |
| none | 409 / 384 | 234 / 226 | 3796 / 3510 | 1197 / 1109 |
| bbox | 404 / **390** | 233 / 226 | 3790 / **3535** | 1197 / **1126** |
| centroid | 404 / 388 | 233 / 224 | 3795 / 3506 | **1204** / 1111 |

The gain in 40x cells well inside the fields is small on this session (`bbox`: C3 +1.6 %,
C4 +0.7 %, C4's first 100 +1.5 %), because the count margin had already moved the fields
onto their cells (#913), and the cells in the whole field fall by a few (C3 -5, C4 -6):
a slide presumably gives up cells in the margin band at the far edge, which the margin
does not count. Through `route` itself on a copy of the 10x run folder (the command above, every
default, so `recentre` left out is `bbox`) the stops are B4 485, B3 307, C3 266 and C4
478 (1536): the same as without the step, and a slide never changes how many fields a
well has, as the page's 1536 before #932.

### The record and the frames

The objects the selector reads from a `dark-objects` record (the detector on every frame,
merged by the cells stage's `merge_across_fields` at 5 um, as #931 will write it) against
the ones it finds in the frames itself (the fallback, `main` before #930). Both merges
join two sightings from two frames within 5 um, but not the same way: the fallback walks
the sightings by their distance to their frame's centre and removes **every** sighting of
another frame within 5 um; the cells stage walks them by their box centre's distance to
the nearest frame edge, then the score, and removes the **nearest** sighting of each
other frame. The objects are the same (none farther than 5 um from one of the other
side's, in any well); for 17 to 124 objects a well another frame's sighting is kept, 1
to 3 um away and with a diameter 0.5 to 1.3 um different (medians). That moves a field's
`n_cells` by one now and then, and greedy then places the next fields differently. The
difference is stated, not corrected: the record must stay the one `route`, `density` and
`report` read.

Measured with #930 on `main` after #932 (the recentring), through `select` end to end,
every default (2026-11-24: 500 fields a well; B2 of 2026-12-09: 190). A field of `main`
the record path places within 2 um of where `main` does is the same field, recentred on
cells the merge put 1 to 3 um elsewhere; "moved" counts the other ones, each paired with
the nearest field of the other side, and in brackets those that moved 20 um or more (the
rest moved 2 to 15 um). "First rank in another position" is the first rank whose field is
not at `main`'s position to 0.001 um, so a field recentred by less than 1 um counts:

| Well | objects `main` / record | cells 8-25 um `main` / record | greedy: fields, moved (>= 20 um), first rank in another position | lattice: same |
| --- | --- | --- | --- | --- |
| B2 (2026-12-09) | 11 786 / 11 788 | 5 194 / 5 196 | 190, 2 (1), 19 | 190, 0, 41 |
| B4 | 7 773 / 7 772 | 4 253 / 4 253 | 489, 2 (2), 1 | 500, 1 (1), 152 |
| B3 | 4 472 / 4 472 | 1 477 / 1 477 | 306, 2 (2), 34 | 322, 0, 46 |
| C3 | 4 062 / 4 062 | 1 458 / 1 459 | 262, 2 (2), 24 | 279, 0, identical |
| C4 | 9 694 / 9 694 | 6 613 / 6 610 | 497, 5 (4), 0 | 500, 1 (1), 81 |

The fallback gave `main`'s choices exactly (positions, order, scores and every measure but
`objects_from_cells_record`, which is 0) for both placements on both days: 1 554 greedy and
1 601 lattice fields on 2026-11-24, 190 and 190 on B2. Every count of the record path is
within 0.02 % of `main`'s (the bound was 1 %). A greedy field that moved 20 um or more is
41 to 191 um away and counts at most two cells more or fewer; the lattice's two are another
tile of the well, with one cell fewer (B4) or the same number (C4). The detector took 1.73 s a frame on B2 (one
core of the machine that holds the scans; the prototype took 0.60 s on a laptop).

## What it is not

- **It is in the 10x scan's stage frame.** The same object was at a different stage
  position in the 40x scans of that session: **40x = 10x + (+64.9, +167.3) um**, from
  301 matched objects in C4 and 89 in C3, agreeing within 0.3 um. That is the 40x scan
  minus the 10x scan: the 40x objective's offset, a plate moved between the two scans,
  or both (FM-207); the 40x scan skipped its plate check because the profile has no 40x
  offset. The evaluation above added it to find the fields in the 40x tilings; the
  selector does not, and a stop's position must be corrected by the stand before the
  40x visits it.
- **A stop's Z and autofocus offset** are the nearest 10x frame's (`route`): a 10x Z,
  not to be used at the 40x.
- **The counts are not a reference.** The 40x counts are the cell model's, not an
  annotation, and the model was not measured on these frames (#342).
- It was tuned on one session, one plate, one illumination; another sample or a
  brighter field may move the thresholds.
