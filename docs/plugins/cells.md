# `cells`

Finds the single cells, the doublets and the debris on the frames of a scan, and
says where each is **in stage µm**, so that the density, the route and the report
work with positions on the plate and not with pixels of a frame. A cell that two
overlapping fields both saw is counted once.

It reads the `scan` slot, runs the trained detector on every frame, and for each
well: drops the second label the model gives to one object (suppress), turns each
box into a stage position through the scan's camera matrix (project), and removes
the views that two fields have of one cell (merge). Nothing moves and nothing is
read from the stand: it works on the frames in the run folder. The design is
[`m3-plugins.md`](../design/m3-plugins.md) §9; this page is how to use it.

## Before the first run

**Install the detector's dependencies.** torch is the `detect` extra, so a PC that
only drives the stage does not carry it:

```text
pip install -e .[detect]
```

(in `zsh`, quote the brackets: `pip install -e ".[detect]"`). Without it `cells` is
still listed by `smc run --list`, and a run says `torch is not installed ...:
install the detect extra`. A torch that is installed and does not load (a DLL, on
Windows) is told apart: `torch is installed but did not load (...); reinstall the
detect extra`.

**Put the weights where it looks.** The trained model, `cell-classes-v2`, is the file
`cell_classes_model-cat-v2.pth` (166 MB), which is **not in git**. It is looked for in
`local/models/` of the smc folder (ignored by git), or in the folder `SMC_MODELS`
names. A run without it says where it looked:

```text
cells: no model at <path>; put cell_classes_model-cat-v2.pth there, set SMC_MODELS to its folder, or give model_path
```

An empty `SMC_MODELS` is no setting. In a worktree, the smc folder is the
worktree: set `SMC_MODELS` to the main folder's `local/models`. A file that is there
and is not the card's weights (another SHA-256) is refused before torch is imported,
with both values in the message: `... has the SHA-256 <found>, and the card
cell-classes-v2 names <wanted>: it is not the model the card describes`.

## Models: names and cards

A model is asked for **by name**, `--param model=<name>` (unset is `cell-classes-v2`),
and the name stands for a **card**: a TOML file in `src/smc/inference/cards/`, named
`<name>.toml`, shipped with smc. The card says what the name means, so that two people
who say `cell-classes-v2` mean one model, and so that a result says which one ran.

```toml
name = "cell-classes-v2"
weights = "cell_classes_model-cat-v2.pth"
weights_sha256 = "b1160edae7dd2e8e1897f959fd55b77481bbfa92d236aaa1202cd94101b2cb7e"
classes = ["single", "doublet", "debris"]
trained_um_per_px = "unknown"

[preprocessing]
percentiles = [0.5, 99.5]
model_um_per_px = "native"
```

Every key is required: a card that leaves one out is refused, and nothing is defaulted
silently. A key that is not in this list is refused too, with its name and the card's.

| Key | Meaning |
|---|---|
| `name` | Lower-case letters and digits joined by `-` or `.`, at most 64 characters, and **the file's name** without `.toml`. `blobs` is reserved for the blob detector. |
| `weights` | The weights' **file name**, never a path: it is looked for in `$SMC_MODELS` (or `local/models/` of the smc folder). |
| `weights_sha256` | 64 lower-case hexadecimal characters: the weights this card describes. |
| `classes` | The labels the model gives, in the order of its checkpoint after `__background__`, which the checkpoint is compared with. At least one, all different. |
| `trained_um_per_px` | The pixel size in µm (above 0, up to 10) of the frames the model was trained on, or the word `unknown` (TOML has no null). It is recorded and **changes nothing in a detection**: for `cell-classes-v2` it is `unknown`, because the checkpoint records none. |
| `[preprocessing] percentiles` | `[low, high]`, the percentiles of a frame's intensities that are black and white for the model: `0 <= low < 50 < high <= 100`, the bounds of `low_percentile` and `high_percentile`. |
| `[preprocessing] model_um_per_px` | The pixel size the frame is shown to the model at (above 0, up to 10), or the word `native` for the model's own resize. |

**The weights' SHA-256** is the number a card names and a run checks. On macOS and
Linux, `shasum -a 256 <file>`. In PowerShell, `(Get-FileHash -Algorithm SHA256 <file>).Hash.ToLower()`:
`Get-FileHash` prints it in capitals and a card has it in lower case.

**To add a model**, a pull request adds `src/smc/inference/cards/<name>.toml` with the
weights' file name and SHA-256 (the weights themselves are never in git: they go in
`SMC_MODELS`, where the stand's PC and the owner's can find them). The folder is the
**analysis track's** in `.github/CODEOWNERS`: the collaborator adds the cards of their
own models, and a pull request that touches only a card needs the light set and no
approval of the owner. Every card is read by a test, so a wrong one fails there. A
card whose weights are another architecture than torchvision's Faster R-CNN is not
possible yet: it waits for a card with an `architecture` key (inference design §9).

**The identity of a model** is the SHA-256 of its weights and a digest of its
pre-processing **as the run applied it** (the card's, with `model_um_per_px`,
`low_percentile` and `high_percentile` in place when they are set), joined by `+`:
`<weights sha256>+<pre-processing sha256>`. A change of either is another model, so
the result records it (`model_identity`) and a resume refuses another one, naming the
half that changed ([below](#stop-and-resume)). The digest also follows a version
number in the code, for what the code does that the rule does not say (the float32
scaling, the plane repeated to three channels).

## Running the model on a server

The model can run on **another machine** (a GPU PC of the lab) while the acquisition
PC keeps the frames, the run folder and the stand. Set one variable on the acquisition
PC and `cells` asks the server instead of loading the weights:

```text
SMC_MODEL_SERVER=http://<host>:<port>
```

(`http://` or `https://`, a host and an explicit port, no user, no path; anything else
is refused with `SMC_MODEL_SERVER is not an address like http://host:8000`, **without
repeating what you typed**. A blank value is no setting.) Nothing else changes in the
command: the model is still asked for by name, and the name stands for the same card.
The design is [`inference.md`](../design/inference.md) §8 and ADR-0011.

**On the GPU machine**, install the `serve` extra and start the server:

```text
pip install -e ".[serve]"
smc serve-models --host <the machine's address> --port 8000
```

`serve` is torch and torchvision (as `detect`) and `imaging-server-kit`, pinned to the
exact version the wire was read from. The acquisition PC installs **nothing** for a
served model: its client is the standard library, numpy and tifffile. The server loads
every card whose weights are in `$SMC_MODELS` (or `local/models/`) with **its own**
card's pre-processing (`--model <name>`, repeated, serves only those, and a card it
cannot serve is then an error and not a skipped line; `--device` is `auto`, `cpu`,
`cuda` or `mps`), then prints what it skipped and each model it serves with its
**identity**, and listens:

```text
serving cell-classes-v2  on cuda  identity b1160edae7dd2e8e1897f959fd55b77481bbfa92d236aaa1202cd94101b2cb7e+2df8feb4070d6d7b527502090c9f1be7003a1b50b7ee09390b81b8413a6cfff1
```

A port that is held is refused before any model is loaded (`port 8000 is in use;
choose another with --port`, exit 2), and so is a host that is not an address of the
machine. The default host is `127.0.0.1`: serving the lab's network is a choice of the
deployment, and a host that is not a loopback address says `listening on <host>: anyone
who reaches this port can run the models; it has no login`. There is no token and no
TLS: the server is for the lab's network only. Ctrl-C ends it. It serves **native
pre-processing only**: a card whose `model_um_per_px` is a number is skipped (an error
when named), because a sized rule would need a model per input size.

**What leaves the acquisition PC, and what never does.** One call sends the model's
name, the frame's pixels as an uncompressed TIFF (5.3 MB for 1412 x 1412 `uint16`) and
the frame's pixel size. Never a path, a run document, a host name, an account or the
score threshold, which stays on the acquisition PC: the server returns every detection
and `cells` keeps the ones at or above `score_threshold`, so a served run and a local
one on the same weights give the same cells. Nothing the run records holds the server's
address, done or failed: the result says `served`, and a failed stage's diagnosis names
no host and no port.

**What a server set refuses**, before any call, each with the words that say what to
remove: `model_path` (`model_path names a file on this PC, and the model runs on the
server`), a `device` other than `auto` (`device=cuda is for a model that runs on this
PC; the server chooses its own`), and a `low_percentile`, `high_percentile` or
`model_um_per_px` that changes the card's pre-processing (`the server runs the card's
pre-processing`). There is **no fallback**: a variable that is set means the server, and
a value that is not an address is refused, never read as "run it here".

**The check.** At the start of the stage `cells` asks the server what it serves and
compares the identity it lists for the model with the one worked out from the card. What
it found is the stage's first progress line and a log line (a WARNING when it is not
well), and it **does not refuse the stage**:

```text
model server: cell-classes-v2 is served on cuda, identity b1160edae7dd+2df8feb4070d
model server: the model server does not answer (connection refused); is smc serve-models running there, and is SMC_MODEL_SERVER its address?
model server: the server does not serve cell-classes-v2 (it serves: a, b)
model server: cell-classes-v2 is served with another identity than the card's: the weights differ
```

The identity comes back with every answer, and `cells` refuses an answer for another
model or with another identity (`the server answered with another model identity: the
pre-processing differs; ...`), naming the half that differs: a server started on another
checkout, or on other weights, is told at the first frame, never believed.

**A call that fails ends the stage `failed`**, with the diagnosis, at the first frame
that asked: the server is not there, did not answer in time, answered an error (`HTTP
500 from the model server; the server said: <its first line>`) or something that is not
its wire. It is never a frame with no cell, nothing is retried, and the model is never
loaded here instead. `--resume` goes on from the wells done, **on either place**: if the
server is gone, unset `SMC_MODEL_SERVER` and resume here, and the result says so (`2 of 4
frames were detected by an earlier attempt that ran on served; the others ran on
local:cpu`).

**Timeouts.** Every call has one: 3 s to connect, 10 s for the check, 60 s for a detect
call (a CPU takes 0.5 to 0.8 s a frame, and a cold first call loads kernels).
`SMC_MODEL_TIMEOUT_S` sets the last, in seconds above 0 and at most a day (blank is
unset; anything else is refused). A proxy in the environment is never used. The 60 s is
an assumption: the cost of a call on the lab's network is measured by the deployment note
(#686), which sets it for good. Each timeout bounds **one wait on the socket**, not the
whole call, and the connect's does not cover looking the name up: **write the address with
an IP** (`http://192.0.2.10:8000`), not a short host name (a Windows PC may take seconds to
fail to resolve it) and not `localhost` for a server on the same PC (it resolves to `::1`
first, the server listens on `127.0.0.1`, and a refused connection on Windows takes about
2 s, paid at every call). Do not put quotes in the variable (`set SMC_MODEL_SERVER=http://...`
in cmd.exe, `$env:SMC_MODEL_SERVER = "http://..."` in PowerShell, which keeps no quotes in
the value): cmd.exe keeps them, and the address is then refused. While a call waits,
Ctrl-C and STOP wait for it, up to the timeout (a hung server holds the stage for 60 s).

**What the result records.** `model_runs_on` is `served` (and `model_identity` the
card's), `device` is the server's, as it said it (`unknown` for a run that never got an
answer), and `assumed` says how long the calls took, network included ([below](#what-it-leaves)).

## Running it

```text
smc run cells -p <profile> --run-doc run.json
smc run cells -p <profile> --run-doc run.json --param device=cpu
smc run cells -p <profile> --run-doc run.json --param merge_radius_um=3
smc run cells -p <profile> --run-doc run.json --param model_um_per_px=0.49
smc run cells -p <profile> --run-doc run.json --resume
```

| Parameter | Default | Meaning |
|---|---|---|
| `detector` | `model` | `model` is the trained network. `blobs` counts bright round spots and is for the synthetic plate of the `demo-sample` profile only ([below](#the-blob-detector-for-the-synthetic-plate-only)). `dark-objects` finds the dark round objects of a 10x frame by contrast, for `low-mag-survey` ([below](#the-dark-objects-detector-for-the-10x-map)); its objects are not classified cells. |
| `detector_params` | `{}` | The `dark-objects` detector's own parameters, as JSON (`--param 'detector_params={"k_noise": 4.0}'`), validated against the detector's seven (`background_sigma_um`, `smooth_sigma_um`, `k_noise`, `min_contrast`, `extent_fraction`, `diameter_depth_fraction`, `min_area_um2`: [`low-mag-survey`](../algorithms/low-mag-survey.md)); an unknown key or a value out of its bounds is refused with the key named. Refused with `detector=model` and `detector=blobs`. |
| `model` | unset: `cell-classes-v2` | The model, by the name of its card ([above](#models-names-and-cards)): its weights, classes and pre-processing. An unknown name is refused when the stage runs, with the names there are. Refused with `detector=blobs` and `detector=dark-objects`. |
| `model_path` | unset: the card's file in `$SMC_MODELS`, or in `local/models/` of the smc folder | The weights, in place of the card's file. Its SHA-256 must still be the card's. Refused with `detector=blobs` and `detector=dark-objects`. |
| `device` | `auto` | `auto` is `cuda` when the PC has one and `cpu` otherwise: never `mps` unless asked. `cuda` or `mps` asked for and not there is refused (`device cuda is not available on this PC; use device=auto or cpu`), not replaced by the CPU. With `detector=blobs` or `detector=dark-objects` only `auto` and `cpu` are accepted. With `SMC_MODEL_SERVER` set the model runs on the server, which chooses its own device: only `auto` is accepted ([above](#running-the-model-on-a-server)). |
| `score_threshold` | 0.5 | Detections below it are dropped (0.05 to 1). The blob detector scores every detection 1.0, so it has no effect there; with `detector=dark-objects` any value but 0.5 is refused (that detector keeps the objects at least `min_contrast` deep: set that in `detector_params`). |
| `max_overlap` | 0.7 | Two boxes of one frame sharing more than this fraction of the smaller one are one object; the more confident label stays. With `detector=dark-objects` any value but 0.7 is refused: the objects of one frame are separate regions, so none overlaps another. |
| `merge_radius_um` | 5 | Cells of two fields within this distance are one cell. 0 merges nothing. |
| `model_um_per_px` | unset: the card's | The pixel size the model sees, in µm (above 0, up to 10): each frame is resized by the scan's pixel size over this one. Unset is the card's, which for `cell-classes-v2` keeps the model's own resize to 800 px. A size the model is not given (a short side under 256 px or a long side over 4096 px) is refused before the weights are read, with the size it would have been. Refused with `detector=blobs` and `detector=dark-objects`. |
| `low_percentile`, `high_percentile` | unset: the card's (0.5, 99.5) | The percentiles of a frame's intensities that are black and white for the model (`low` under 50, `high` over 50). Each one that is set replaces **its own part** of the card's pre-processing. Refused with `detector=blobs` unless they are 0.5 and 99.5, and with `detector=dark-objects` whatever they are. |
| `checked_um_per_px` | unset | The frames' pixel size at which this model and these parameters were measured on annotated frames ([below](#checking-the-model-on-a-stands-frames)). It changes **nothing** in the detection: it is what `assumed` compares the scan's pixel size with. Refused with `detector=blobs` and `detector=dark-objects`. |

It needs a scan with frames: a dry-run scan, or one whose every field failed, has
none and is refused (`the scan has no frame ...; run scan again`). `--dry-run`
changes nothing else here: the stage only reads frames and writes its own files,
so it runs as a real run does.

Progress is one report per frame, `<well> <frame name>`, out of the scan's frames.
A stop is looked at before each frame: Ctrl-C ends the stage `stopped`, with the
checkpoint of the wells done (none, if the first well was not finished).

## The blob detector, for the synthetic plate only

```text
smc run cells -p demo-sample --run-doc run.json --param detector=blobs
```

The trained model does not see the cells of the `demo-sample` stand (on frames of 7
single and 7 paired synthetic spots it found at most 2 `single`), so the workflow
could not be followed past the scan on that stand. `blobs` is a second detector that
finds what that sample draws: **bright round spots**, as `single` (round) or `doublet`
(two side by side). It needs neither torch nor the weights, and it runs on the CPU.

**Why its counts are not cells.** It knows nothing of cells. It finds the pixels that
stand out of the frame's background (its 75th percentile plus 8 times the noise of
neighbouring pixels), keeps the connected spots between 9 pixels and 5 % of the frame
whose shape is not a strip, and calls a spot a `doublet` when it is longer than wide
(its minor axis is under 0.75 of its major one). Run on a real sample it would count
bright debris, a well's rim and bubbles the same way, so the result says so in
`assumed`: `cells were found by the blob detector (detector=blobs), which counts
bright round spots for the synthetic plate of the demo-sample profile; on a real
sample its counts are not cells`. It never replaces the model on a stand.

**Its limits on the synthetic plate.** It is tuned for the sample at the camera's
default exposure, 10 ms. The sample's texture grows with the exposure and its noise
does not, and the detector measures only the noise: from 50 ms up it counts speckle
in empty wells (tens to hundreds per frame, measured), and nothing on the page or in
`scan` sets an exposure, so only a deliberate `set_exposure_ms` or `smc snap
--exposure-ms` gets there. And it can count a wedge of well: a frame whose corner
just enters a well (by up to about 50 µm at 0.5 µm per pixel; a scan of the whole well,
`coverage` 1, keeps such frames) shows that wedge, which is under 5 % of the frame, as a
`doublet` boxed at the corner. Scans of the middle of a well, as the `coverage=0.4` of
the commands above, do not have such frames.

In the result, `model` is `blobs`, `model_sha256` is the SHA-256 of a string that
names the detector's version and rules (so a resume after a change of those rules
is refused, like a change of weights), `model_identity` is that and the digest of
no pre-processing, `model_runs_on` is `local:cpu`, `classes` are `single` and
`doublet` (no `debris`) and `device` is `cpu`. The page's Cells tool shows `detector` as a key
parameter, next to `score_threshold`. Measured on the synthetic plate, it finds exactly
the 5 single and 3 paired spots of a frame at 0.1625, 0.25, 0.5, 1 and 2 µm per
pixel, and nothing on a frame that crosses a well wall.

## The dark-objects detector, for the 10x map

```text
smc run cells --run-doc run.json --param detector=dark-objects
smc run cells --run-doc run.json --param detector=dark-objects --param 'detector_params={"k_noise": 4.0}'
smc run route --run-doc run.json --param selector=low-mag-survey --param 'labels=["dark-object"]' --param objective=<the 40x label>
```

`detector_params` is a JSON object and `labels` a JSON list; the single quotes above are
a POSIX shell's. In `cmd.exe` and PowerShell 5.1 the quotes need the escaping of the
[`smc run`](README.md#running-a-plugin-smc-run) page, or the run is refused with
`'detector_params' takes JSON`.

The trained model was made for 40x frames and misses almost every cell of a 10x
frame, where a cell is a dark round blob of 12 to 15 µm on a bright background that the
illumination vignettes. `dark-objects` finds those blobs **by contrast**: the frame
divided by a wide blur of itself, then a threshold on the frame's own noise
(`smc.selection.dark_objects`, the analysis track's, with its seven parameters and the
measures behind their defaults in
[`low-mag-survey`](../algorithms/low-mag-survey.md)). The stage writes each object as
a cell of the one class `dark-object`, so that `low-mag-survey` reads the objects from
the record instead of finding them again, and `route` counts them as it counts any
class. It needs neither torch nor the weights and runs on the CPU, one frame after the
other (about half a second for a frame of 1412 x 1412 pixels on one core of a laptop;
the stand's PC is not measured, and the time is in `seconds_per_frame`).

**What these objects are not.** They are not classified cells. They are the dark round
things of any size, and the counts include debris, bubbles and the droplets of a well's
wall, which the result says in `assumed`. `route` counts every object of the record
with `labels=["dark-object"]`, those outside the wells' shape and in the wall band
included, while `low-mag-survey`'s own count of cells (its `n_cells` measure) keeps the
objects of 8 to 25 µm: the two numbers differ (on well B4 of the 10x scan of
2026-11-24, 4 253 of 7 772 objects are of that size), and `route` says so in its own
`assumed`. `density` divides the same objects by the imaged area and says what they are.

**Frames the autofocus did not lock on are not read** (FM-154). `low-mag-survey` drops
the record's objects of an `unlocked` frame, and a sighting of one that won the merge
over a locked neighbour's would lose the object in their overlap, so this detector
never reads such a frame. `frames` in the result stays the scan's, and `assumed` says
`1 of 4 frames were not read: ...`; the area of such a frame is still in the area
`density` divides by, so the density of a well with one is a lower bound (said there).

**The place of an object** comes from the scan's readback position of its frame and
the scan's camera matrix, never from the plan, and the object's `frame` is the frame's
position in the scan's frames; the merge across fields is the stage's own, at
`merge_radius_um`, as for every detector (the object whose centre is farthest from its
own frame's edge is the one kept).

**Not while the scan goes.** The detector needs each frame's place, which the worker
beside the scan ([below](#detection-while-the-scan-goes)) does not give a model:
*Count the cells as the scan goes* with `detector=dark-objects` ends its worker
`failed` with `dark-objects is found by the stage on the frames of the scan, not beside
the scan: cells runs it after the scan`, and the stage detects every frame itself after
the scan.

**In the result**, `model` is `dark-objects`, `model_sha256` is the SHA-256 of the
detector's name, version and parameters (the order of the keys in `detector_params`
does not matter), `model_runs_on` is `local:cpu`, `classes` is `["dark-object"]`, and
`score_threshold` is the detector's `min_contrast`: the objects less deep than that are
not recorded. A stop and a `--resume` work as for the other detectors, a well being the
unit of work; a resume with other `detector_params` is refused by the runner naming
them, and one after the detector's own rules changed with `the detector's rules changed
since the run being resumed; run cells without --resume`. A record made with this
detector is read by `route` (`labels` among its classes, so `["dark-object"]`: the
Results page fills it when `low-mag-survey` is chosen), by `density` and by `report`.

## Checking the model on a stand's frames

The model was trained by `nikon-control` on frames whose camera and pixel size
nobody recorded: the checkpoint holds none. Before a stand's counts are used, the
model is **measured on that stand's own frames**, against a reference the owner
annotated. `scripts/dev/cells_check.py` does the two ends of it; the owner's eye
is in the middle. It takes the model by the name of its card, `--model <name>` on
`export` and on `measure` (unset is `cell-classes-v2`), and loads it as `cells`
does, so that a card measured here is the card that is run; the manifest and the
`--json` numbers record the model's name, its SHA-256 and its identity. Run it with an interpreter that has smc and torch: the stand's
PC with the `detect` extra, or on a Mac `../nikon-control/.venv/bin/python` with
`PYTHONPATH=src`. It prints ASCII, reads and writes UTF-8, and moves nothing.

**1. Export a few frames of a finished scan.**

```text
python scripts/dev/cells_check.py export local/scans/<date>/run.json local/cells-check/<date> --count 15
```

It takes the frames of `--wells` (all by default), keeps `--count` of them evenly
spaced (20 by default; all, when there are fewer), and writes a folder that
`nikon-control`'s review page opens: `images/` (the frames, copied unchanged),
`annotations/val.json` (COCO, every image `reviewed: false`) and `manifest.json` (the
run document's file name, never its path; the scan's objective, pixel size and frame
shape; for each image its frame file, well and stage position; the draft's detector
and the model's name, the weights' SHA-256 and the identity). A folder that exists and is not empty is
refused: the owner's annotations are never overwritten. If a frame cannot be copied
(another program holds it, after five tries), what the export made is removed and the
message names the frame, so the same command can be run again. The draft is the model's
boxes from a score of 0.3 (`--prefill model`, the default; `--prefill blobs` and
`--prefill none` are the others), each marked `auto`: a proposal to confirm.

**2. Correct them in the review page.**

```text
nikon-control-dashboard --data-dir local/cells-check --show
```

(the folder that holds the dataset, not the dataset itself), then open `/review`,
delete the wrong boxes, add the missing ones, set the classes, and **mark each frame
you checked as reviewed**, then save. A frame left unreviewed is not measured: its
boxes are still the draft. About 15 frames are planned for the first scan.

**3. Measure.**

```text
python scripts/dev/cells_check.py measure local/cells-check/<date> --model-um-per-px native,0.35,0.49 --percentiles 0.5:99.5,1:99 --json numbers.json
```

For the blob detector (one configuration) and for each pixel size and each pair of
percentiles for the model, it runs the detector on every reviewed frame as `cells`
does (the detector, then the suppression of two boxes of one frame at
`--max-overlap`, 0.7) and matches each detection to one reference box, one to one,
greedily from the best IoU, at an IoU of at least `--match-iou` (0.5, as the review
page does). `native` is the model's own resize; a pixel size is shown to the model as
`model_um_per_px` would show it, from the pixel size of `manifest.json`. A
configuration that cannot run (no weights, a size the model is not given) says why
in its own block and the others still run; the exit code is then 1.

**Reading the table.** One block per configuration, headed by what it is (for the
model, its name and the first 12 digits of the weights' SHA-256, so that two
numbers are never from two files). The numbers below are an illustration, not a
measurement:

```text
class    reference  detected  matched  precision  recall
single           1         3        1      0.333   1.000
doublet          2         1        1      1.000   0.500
debris           1         0        0          -   0.000
any box          4         4        3      0.750   0.750
```

- `reference` is the boxes the owner left of that class, `detected` the boxes the
  detector gave, `matched` those that are one object **and** of the same class.
  `precision = matched / detected`: of what it says, how much is right. `recall =
  matched / reference`: of what is there, how much it finds.
- `-` is a ratio with nothing under it. A class the detector never gives (`debris`,
  for `blobs`) has no precision; a class nobody annotated has no recall. It is
  neither 0 nor a missing number.
- A single found as a doublet is **one match with the wrong label**: it counts as a
  missed single and as a false doublet. The `confusion` list under the table names
  each `reference -> detected` pair that occurs (`none` is no box on that side), so
  that "which class is taken for which" is read and not guessed.
- `any box` ignores the labels: how well cells are found, apart from how well they
  are named.
- The time per frame is given cold (the first frame) and warm (the mean of the others)
  apart, because they differ: 0.49 s then 0.32 s for a 1412² frame on an Apple M5
  Pro's CPU (measured 2026-10-27). A time on a Mac is not the stand's PC's.

**What the reference is worth.** The draft leans the reference towards the model: a
box the owner did not touch counts as agreed, and the owner looks for wrong boxes
more than for cells the draft missed. The model's precision and recall are therefore
an upper bound. `--prefill blobs` or `--prefill none` gives a reference that is not
the model's, at the price of more drawing; look for the missing cells, not only for
the wrong boxes. A reference of 15 frames says little about a class with a few
boxes: read `reference` before the ratios.

**What the model is shown.** The model resizes every frame so that its short side
is 800 px: a 1412 px frame at 0.2756 µm per pixel (a Prime 95B at 40×) is seen at
about 0.49 µm per pixel, whatever the frames it was trained on were. `model_um_per_px`
sets that pixel size, and the size follows from it: `round(short side × scale)` and
`ceil(long side × scale)`, `scale` being the frame's pixel size over `model_um_per_px`
(`(794, 795)` for 1412² at 0.2756 shown at 0.49), so that the short side sets the
scale and the long one cannot bind by a pixel. A larger input costs time (warm, per
1412² frame on an Apple M5 Pro's CPU: 0.23 s at 600 px, 0.43 s at 800, 0.58 s at 1100,
0.96 s at 1412) and from about 1100 px a synthetic frame reached the limit of 100
boxes. The boxes come back in the frame's own pixels whatever the input size. There is
no crop and no tiling: a crop does not change the pixel size the model sees.

**Why the bit depth is not a parameter.** The model sees a frame scaled between two
percentiles, so a gain changes nothing: a 12-bit frame and the same frame times 16
differ by at most 6e-8 once scaled, and an offset of 100 counts changes nothing
(measured 2026-11-09). The same frame cut to 8 bits differs by 0.0027, which is
quantisation; no smc frame is 8-bit. `low_percentile` and `high_percentile` are the
one intensity setting, as trained.

**Setting `checked_um_per_px`.** Once the numbers are chosen, the profile's
`[suggest.cells]` gives `model_um_per_px`, the percentiles and `checked_um_per_px`
(the pixel size of the frames they were measured on), and a scan at another pixel
size says in `assumed` that the measurement does not cover it. No numbers are given
here: they come from the first scan at 40× (#342).

## Stop and resume

The unit of work is a well. After each well the cells found so far are written to
`cells/<token>.partial.json`, and then the checkpoint names the well. `--resume`
keeps the token, keeps the cells of the wells done and detects only the others.
Three refusals and one repair:

- **Another model**: the model's identity is in the checkpoint, and a resume
  with another one is refused, naming the half that changed: `the weights changed
  since the run being resumed; run cells without --resume` for a file that hashes
  differently, `the pre-processing changed since the run being resumed; run cells
  without --resume` when the weights are the same and the rule is not (a card whose
  percentiles were edited, or a version of the code that changed what the model is
  shown): cells of two models are not one result. With `detector=blobs` the same
  check hashes the detector's identity string, so a resume after a release that
  changed its rules is refused too. With `detector=dark-objects` the identity is a
  digest of the detector's name, version and parameters: a change of the parameters
  is refused earlier, by the parameters' check (it names `detector_params`), and a
  change of its version is `the detector's rules changed since the run being
  resumed; run cells without --resume`.
- **A run started before the models had names** (#684): its checkpoint holds the
  weights' SHA-256 and no identity, and its parameters were not these, so a
  resume across this change is refused: run `cells` again without `--resume`.
- **Another place is not refused** (#685): the checkpoint records where the wells
  done were detected (`served`, `local:cuda`), and a resume on the other place goes
  on and says so in `assumed`, because a server that died and an operator who goes
  local is the case a resume is for. The identity is what makes it safe: the same
  weights under the same rule are the same model wherever they run. When the places
  of several attempts differ the checkpoint lists them all (`served+local:cpu`), so
  that a later attempt does not take a well detected elsewhere for one detected here.
  A call that fails ends the stage `failed` with the wells done kept
  ([above](#running-the-model-on-a-server)).
- **Other parameters or another profile**: the runner refuses it, as for every
  stage. Another `detector` is a parameter that differs.
- **A scan produced again**: the runner refuses a resume over inputs that changed.
- **A partial file that is missing or does not validate** is a WARNING, and every
  well is detected again under the same token, after the checkpoint has been
  reset to "no well done": a checkpoint that still named wells the new partial
  file does not hold would make a later resume skip them. Slower, never wrong.
  What a valid partial file cannot show is a well with no cell in it, so a copy
  of the run folder made while a run was going, with an older partial file than
  its checkpoint, is taken at its word: resume in the folder the run was in.

At the end `cells/<token>.json` is written, then the partial file is removed. A
partial file that cannot be removed (Windows, a file another program holds) is a
WARNING that names it; the stage is `done` and the result is whole.

## Detection while the scan goes

On a stand the model takes 0.5 to 0.8 s a frame, and a well at the 40× is 15 to 25
minutes of `cells` after the scan. `LiveCells` (`smc.plugins.cells.live`) moves that
work beside the scan: it is a callable for the `on_frame` of `run_plugin` (the frame
channel of the plate page, m3 §25), it takes each frame the scan has written, and a
worker thread detects it while the scan goes to the next field. The scan does not
change, and a scan run without it is the scan of today. Design: `docs/design/inference.md`
§10.

```python
from smc.plugins.cells.live import LiveCells

# plan is the scan-plan's result, params the CellsParams that cells will run with.
live = LiveCells(run_dir, plan, params).start()
try:
    run_plugin(ScanPlugin(), stand, scan_params, run_doc, on_frame=live.put)
finally:
    # On every path: it waits for the backlog and closes the store. Then run cells with
    # the same params.
    snapshot = live.finish(timeout_s=600)
```

- **The scan never waits.** `put` takes a lock for a few appends and returns: no model, no
  digest, no file on the scan's thread. Frames wait in a backlog held in memory, bounded at
  256 MiB (`LIVE_MAX_BACKLOG_BYTES`, assumed: 64 Prime 95B frames); a frame that would pass the
  bound is not held and is named missed (`full`). When the detector is slower than the scan
  the backlog is finished after it: `finish()` stops taking frames and waits for it, up to a
  timeout or a stop its caller gives (give one: with neither it waits for as long as a
  call lasts). Run it in a `finally` around the scan: it is what closes the store, and on
  Windows a file left open keeps the run folder from being deleted or moved.
- **What it finds is a memo in the run folder**, `cells/live/<token>.jsonl`, one line a frame:
  the frame's name, the **digest of its pixels**, the model's identity and score threshold,
  the detections as the detector gave them, and the time the call took. smc never removes
  a store. The key is the pixels and not the name: a scan resumed in the middle of a well
  scans the well again whole and writes new pixels under the same file names, and a memo
  keyed by the name would hand the old frame's cells to the new one.
- **`cells` uses it and detects the rest.** It reads every frame from its TIFF as before,
  digests it, and uses a line whose digest, model identity and threshold are its own. Any
  other frame (a miss, a line of another model, a frame rewritten since) is detected by the
  stage. The suppression, the merge across fields and the file are the same, so `density`,
  `route` and a selector read the result unchanged. The stage still resolves the model, so
  a model that cannot be resolved still fails it. A store with a line cut by a crash, a line
  of another schema or a file that cannot be read is a WARNING that names the file
  (`cells/live/<token>.jsonl could not be read whole: its frames are detected again`): the
  worst a damaged store costs is time. A stage with nothing in any store digests no frame.
- **What the result says.** `assumed` gains `2 of 4 frames were detected during the scan, as
  they were written (local:cpu: 0.20 s a frame on average, the first 0.30 s); this stage
  detected the other 2` (`none` when every frame had a line, and only the time of the
  first when one did): the time per frame of the detector, measured, the first told apart
  because it carries the model's start-up work. `seconds_per_frame` is the mean over the
  stage's own calls and the lines it used; `model_runs_on` lists where the used lines were
  detected, then the stage's own place if it called the detector, and `device` is the
  stage's when it called it and the last line's otherwise. The checkpoint's place names
  only places that detected a frame.
- **Failures are findings and never end the scan.** A frame whose call fails is named
  missed with its kind (`unreachable`, `timeout`, `error`, `identity`, `malformed` for a
  served model; `error` for a local one; `failed` for any other exception; `label` for a
  class the detector does not declare) and the next frame is tried. After three failures
  in a row (`LIVE_MAX_FAILED_IN_ROW`, chosen) the worker stops calling, so that a server
  that does not answer is not paid a timeout on every frame, and names every later frame
  `stopped`. A model that cannot be resolved names every frame `no-model`; a store that
  cannot be written, `store`. Frames not detected when `finish()` returns are
  `unfinished`, and nothing is written for them afterwards, even if a call in flight comes
  back. The misses are in `finish()`'s snapshot, its one log line (a WARNING when any) and
  the store; `cells` detects those frames after the scan. A line holds no server address.
- **What the page can read** while it goes: `snapshot()` (the state, the counts, the
  misses, the model's place and device) and `cells_since(index)` (the cells found since,
  in stage µm, suppressed within their frame and **not merged across fields**: a cell two
  fields saw is there twice until `cells` merges it).

**On the plate page** the Scan screen counts as the scan goes, with this worker, the finish
and `cells` after it as one activity; the counts and the cells on the map are its own
([Cells as the scan goes](../ui/plate-page.md#cells-as-the-scan-goes), #716).

**Not here:** the model server's set-up (#686). No command of `smc` scans with the listener:
`smc run scan` detects nothing while it goes. Not measured on a stand: whether the worker
keeps up with a Prime 95B frame every 2 to 3 s, and a store appended on Windows while
`cells` reads it. On the demo stand a scan of 50 fields took 1.64, 1.63 and 1.62 s alone and
1.57, 1.57 and 1.56 s with the worker (the blob detector, 5 ms a frame).

## The classes beside the field editor

The field editor at the 40x of the operator's tool
([the cells on the 40x frame](../ui/tool.md#the-cells-on-the-40x-frame)) gives each field's frame to
the same model, on one thread of its own (`smc.plugins.cells.propose.FrameProposer`; design
`docs/design/m5-web-ui.md` §41). It resolves the model with `resolve_model`, as the stage does, with
the default parameters of `cells` (the default model, its default threshold and overlap), so the
server, `SMC_MODELS` and the refusals are those above. Only the **latest** frame is looked at: a
newer one takes the place of one waiting and a late answer is dropped, so the editor never waits for
the model. A call that fails is said of that frame and the next is tried; a model that cannot be
resolved, or three failures in a row, ends it until the editor is opened again. It keeps nothing on
disk.

What the user says of a frame is written to the run document, in `cells_checks` (one `CellsCheck` a
judged frame: the field and the well, the proposal it belongs to, the model's name, identity, device
and place, the thresholds, the boxes it proposed, every change in the order made with its time, and
the acceptance), with the frame's pixels in `cells/checked/<token>.tif` relative to the run folder
and their digest. They are the labels a model can be trained on later; no export is made here
(#1076). `CellsCheck.labels()` gives the cells as they read now.

## What it leaves

The slot `cells` holds a `CellsResult` (`smc.plugins.slots`):

| Field | Meaning |
|---|---|
| `file` | `cells/<token>.json`, relative to the run folder, with forward slashes. |
| `model`, `model_sha256` | The model's **name**, the one of its card (`cell-classes-v2`; never a path: run documents are attached to issues), `blobs` or `dark-objects`, and the weights' SHA-256 (of the blob detector's identity string for `blobs`, of the name, version and parameters of the detector for `dark-objects`). The parameter `model_path` is recorded as you typed it, in the stage's `params`, like every parameter: when the path names your account, give the folder through `SMC_MODELS`, which is recorded nowhere. |
| `model_identity`, `model_runs_on` | The model as it was run: the weights' SHA-256 and the digest of the pre-processing, joined by `+`, so that the same weights under another rule are told apart; and where it ran, `local:<device>` (`local:cpu`), or `served` for a model that ran on the model server ([above](#running-the-model-on-a-server); the address is never recorded). Both are `null` in a result recorded before #684, which still loads. |
| `classes`, `device` | The detector's labels (`single`, `doublet`, `debris`; the one `dark-object` for `dark-objects`) and the device it ran on, never `auto`: for a served model the server's, as it said it (`unknown` when it never answered). |
| `score_threshold`, `merge_radius_um` | The parameters; for `detector=dark-objects`, `score_threshold` is the detector's `min_contrast`, the depth below which an object is not recorded. |
| `frames` | The number of frames of the scan. |
| `counts` | Well to label to count, every well of the scan and every label, **zeros included**. A well whose every field failed is absent, as in the scan. |
| `merged` | How many views were removed as the second sight of a cell, over every well, a resumed run's included. |
| `seconds_per_frame` | The mean time of `detect` in this attempt, over the stage's own calls and the lines it used from the scan's worker ([above](#detection-while-the-scan-goes)); `null` when it detected no frame and used none. |
| `assumed` | What the counts rest on without a measurement, one line each, in this order. With `detector=model`, first a line when the model was not measured at this scan's pixel size: `the model's detections were not measured on frames of this stand: checked_um_per_px is not set (docs/plugins/cells.md)` when it is unset, or `the frames are at 0.2756 µm per pixel and the model was checked at 0.49 µm per pixel: its counts at this pixel size are not measured` when the scan's pixel size is more than 5 % from it (relative to the checked one, on either side); within 5 % there is no such line. With `detector=blobs`, instead, the line that says its counts are of bright round spots and not cells. With `detector=dark-objects`, instead, the line that says what its objects are (`objects were found by the dark-objects detector (detector=dark-objects): the dark round things of a 10x frame, of any size, ...; they are not classified cells, and the counts include debris, bubbles and the droplets of a well's wall`), then, when frames were not read, `1 of 4 frames were not read: the autofocus was not locked on them (FM-154), so the objects only they imaged are not in this record`. Then `cells within 5 µm seen by two fields are counted once: a chosen radius, not measured`, absent when `merge_radius_um` is 0. For a served run with a frame timed in this attempt: `the model ran on the server: the first frame took 2.31 s and the next 11 frames 0.12 s on average, network included (the first can carry the server's start-up work); the server's device was cuda` (only the first part for one frame). For a resume that found some frames detected on another place than the rest: `2 of 4 frames were detected by an earlier attempt that ran on served; the others ran on local:cpu`. Neither line is there for a run that stayed on this PC. When some frames came from the store of the scan's worker: `2 of 4 frames were detected during the scan, as they were written (local:cpu: 0.20 s a frame on average, the first 0.30 s); this stage detected the other 2` ([above](#detection-while-the-scan-goes)). |

The cells are in the file, not in the run document: a 96-well plate at 40× is
about 300 frames per well and thousands of cells per well. `load_cells` reads the
file back and refuses one that no longer matches the counts. A cell is
`well`, `x_um`, `y_um` (the centre of its box, in stage µm through the scan's
camera matrix), `label`, `score`, `frame` (its position in the scan's frames) and
`box_px`, `(row0, col0, row1, col1)` in that frame's pixels, for the report's
overlays.

## How a cell is counted once

Two overlapping fields can both show a cell. Cells of the **same well** and of
**different** frames, at most `merge_radius_um` apart, are views of one object.
The cells are taken from the least cut view (the box centre farthest from its
frame's edge, then the higher score, then the lower frame). Each one that is still
there is kept and removes **at most one view from each other frame**: the nearest.
Two cells of one frame never remove each other.

It is not "everything within the radius is one cell". That chains: one box of the
second field between two cells of the first would leave one cell for two, and two
neighbours seen by both fields with a 0.8 µm calibration error between them would
lose one of the pair. A neighbour that only one field found stays.

## The model's limit of boxes per frame

torchvision's Faster R-CNN keeps the best 100 boxes of a frame and says nothing
about the rest (`box_detections_per_img`, 100 by default; `nikon-control` used it
so too). A frame with more cells than that is **undercounted**,
silently as far as the result goes: a WARNING (`the model returned 100 boxes for a
frame, its limit per frame: a denser frame is undercounted`) names it, once per
such frame. The warning cannot tell a frame of exactly 100 cells from a larger one.
The limit is not in the result and was not raised: that changes what the model
returns, and is for the owner to decide.

## What a bad frame looks like

Each is a `failed` record whose reason names the frame's file and ends with `run
scan again`: the file is missing, cannot be read (a corrupt TIFF), is not 2-D, is
not of the scan's frame shape, or is a float frame with a value that is not
finite. The shape is checked because the scan's matrix is only right on it. A
label that the detector does not declare is refused too: the counts would not add
up.

## Not verified here

Nothing in this page was run on a microscope, and CI has neither torch nor the
weights: the tests of the plugin use a stub detector, and the tests of the model
are skipped without them.

- The model on **Prime 95B frames**: the frames it was trained on are not recorded
  (the checkpoint holds no size, pixel size or camera, and `nikon-control`'s one ND2 is
  a 1412² Prime 95B frame at 0.2756 µm per pixel), and it resizes everything to 800
  px, so a 1412² frame is seen at about 0.49 µm per pixel. It is measured on the first
  real scan with `scripts/dev/cells_check.py` ([above](#checking-the-model-on-a-stands-frames),
  #342); until `checked_um_per_px` is set, `assumed` says it was not.
- **`cells_check.py` itself**, on a stand's PC, and that `/review` opens the folder
  `export` writes: the format was read from `nikon-control`'s source and written the
  way its own save writes it, and the script was run on the demo stand's frames, not on
  a stand's.
- Its **speed on the microscope PC's CPU**: 0.34 s per frame on an Apple M5 Pro,
  which would make a well of 305 frames about two minutes.
- **`merge_radius_um = 5`** against real cells: it is half the size of a yeast
  cell, well above the calibration's error, well below two cells side by side, and
  chosen, not measured. Look at the merged pairs on the first scan.
- **`cuda`**: no GPU was available to the tests, and a card that cannot run the
  model (`no kernel image`) is only simulated: the message says to use
  `device=cpu`.
- **The model server** ([above](#running-the-model-on-a-server)) on a GPU, on
  Windows (Ctrl-C included) and on Python 3.10 and 3.14: its test ran with
  `imaging-server-kit==0.0.12` on Python 3.13 on a Mac, against stub models, and is
  in no CI job. A real `cells` through a real server with the real weights, and the
  cost of a call on the lab's network (a 5.3 MB frame, uncompressed), are the owner's
  to measure at the first visit (#686).
- **torch next to the stand's DLLs.** `smc run` opens the stand around the stage,
  although this stage needs none, so torch may be imported in a process that already
  holds the Micro-Manager and vendor DLLs, and Windows resolves a module that is
  already loaded by its base name (FM-95). Not tried: if `python -c "import torch"`
  works in a new console and `smc run cells` says `torch is installed but did not
  load`, that is the likely cause: file it (#198).
- The box convention: the detector's box is taken as given and its midpoint is the
  centre; whether the training put a pixel's centre at its index or half a pixel
  further is not recorded (at most 0.14 µm at 40×).
