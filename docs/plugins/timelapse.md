# `timelapse`

Visits a list of positions at each time point, takes a Z-stack per channel at each, writes the
stacks in LiLiTTool's layout with OME companions, and follows each position with a tracker. It
is the skeleton of [the time-lapse](../design/timelapse.md) (§2): the whole loop, thin.

```text
smc run timelapse -p demo-sample --run-doc run.json \
  --param 'positions=[{"name": "B2_1", "x_um": -40500, "y_um": 22500, "z_um": 0}]' \
  --param 'channels=["DAPI", "FITC"]' --param time_points=3 --param z_planes=5 \
  --param z_step_um=2 --param tracker=synthetic
```

The command is written for a POSIX shell. In cmd.exe and PowerShell 5.1, write it on one line
and escape each inner double quote with a backslash (`--param "positions=[{\"name\": \"B2_1\",
\"x_um\": -40500, \"y_um\": 22500, \"z_um\": 0}]"`); not tried on a Windows shell yet.

| Parameter | Default | Meaning |
|---|---|---|
| `positions` | (required) | The places to visit, as JSON, 1 to 48: `name` (letters, digits, `_`, `-`; a folder name), `x_um`, `y_um`, and `z_um` the stack's centre. `rois` (pixel boxes `col0_px`, `row0_px`, `col1_px`, `row1_px`) is passed to the tracker; empty is the whole frame. |
| `channels` | `[]` | The `Channels` presets to take, in order, as JSON. `[]` takes the light as it stands, in files named `current`. |
| `time_points` | `3` | How many times each position is visited. |
| `interval_s` | `0` | From one time point's start to the next's, in seconds. |
| `z_planes` | `1` | The planes of each stack, centred on the position's Z. |
| `z_step_um` | `1` | Between two planes, in µm. |
| `tracker` | `""` | A tracker's name (`synthetic` on the demo stand); empty tracks nothing. |
| `tracking_channel` | `""` | The channel the tracker follows; empty: the first. |
| `clamp_xy_um` | `50` | The most one tracker step moves a position in X or in Y, in µm. |
| `clamp_z_um` | `20` | The same in Z. |

The tool is new: a microscope PC updated with `git pull` sees it only after `pip install -e .`
in the smc folder; until then `smc run` answers `no plugin named 'timelapse'`, and the tracker
`synthetic` is not found either.

## What it does

1. **Everything that can be refused is refused before anything moves**: two positions with one
   name (compared without case), a name that is no folder name, channels the stand does not
   have (a stand with no `Channel` group has none; `demo-zeiss` has `BF` and `GFP`, as the
   Zeiss's own), a tracker that does not load, and a Z the stand would refuse at **every**
   position (*When something fails*).
2. **An engaged autofocus is switched off and read back** before the first move, as
   `goto-point` does; the result's first `assumed` line says so. This version holds Z with the
   stage at every position.
3. **At each time point**, it waits for the time point's start (a STOP ends the wait), then for
   each position in order: one XY move to the position's target, then per channel the preset
   selected and the stack taken, plane by plane, and written whole. Z is left at the last plane:
   the next visit moves anyway. Each stack's middle plane goes to the page as it is taken.
4. **The tracker** keeps the first stack of the tracking channel as each position's reference
   and, at every later visit, measures how far the object moved. The stage follows it with the
   camera calibration's matrix: the next target is the position's own place plus the drift
   measured so far, never where the stage last read. Each step is clamped to `clamp_xy_um` and
   `clamp_z_um`; the drift is not.
5. **After each time point** the checkpoint is saved, then the companions are written again.
6. **On every path out** (done, stopped, failed) the shutter is closed and the light source
   switched off where it can be (the demo's LED cannot: one line of `assumed` says so), first,
   then the checkpoint of a STOP is saved and the companions are written once more: a disk that
   hangs does not keep the light on the sample. A dry run lit nothing and leaves the light as
   the operator set it.

A time point that starts late starts at once and is an overrun in the result; none is
skipped. With `interval_s=0` every time point after the first is late by the time the one
before took.

## The files

Under the run document's folder, `timelapse/<token>/`:

| File | What |
|---|---|
| `<position>/t0000_<channel>.tif` | One ZYX stack per position, time point and channel: an ImageJ hyperstack with the Z spacing, and the pixel size when it is known. |
| `<position>/ome-tiff.companion.ome` | The position's OME companion: its files as one TCZYX series (bare file names, for tifffile). |
| `ome-tiff.companion.ome` | Every position's images, with `<position>/` paths, for Bio-Formats (Fiji). |
| `visits.jsonl` | One line per visit, appended. |
| `<position>/embryo_tracking/steps.jsonl` | One line per tracker step: the step, its epoch and the correction. |

**A companion lists only complete time points**: those for which every channel's file of the
position was written. A visit a STOP cut short leaves no hole for a reader to fill with zeros.

**A reader of `visits.jsonl` skips a last line that does not parse**: a Ctrl-C or a power cut
in the middle of a write leaves half a line. The next line appended after it starts on a line
of its own, so only the half line is lost. Each line is a `Visit`: `t`, `position`, `target_um`, `readback_um`
(XY after the move, Z of the middle plane), `drift_um` (the drift the target carried), `files`,
`started_s` and `took_s` from the run's start, `late_s`, the tracker's `step` and `correction`,
and `problem`.

## When something fails

- **No position's Z can be sent** (the frame of Z is in doubt on the Zeiss before its first
  objective turn, or every stack leaves the soft limits; the lowest and the highest plane of each
  are asked, at the drift a resume starts from): the run ends `failed` before the autofocus is
  switched off and before anything moves, `no image was taken: <position>: <why>: nothing moved`. A
  dry run is refused the same. One position in reach is enough for the run to start: the others are
  then refused at their visits.
- **The first time point took no image** (of the run, or of a resume): the run ends `failed`, `no
  image was taken at time point <n>: <position>: <why>`, with the light off. No checkpoint is saved
  for that time point, so the next run takes it again. A later time point with no image does not
  end the run: what took the first images may come back.
- **A visit's move or snap refused** (the soft limits, a device's fault): the visit's line says
  so in `problem`, and the loop goes on with the next position. The result counts them in one
  `assumed` line (`<n> of <m> visits had a problem, the first at ...`) and in `visits`,
  `visits_failed` and `first_failure`: a night of refused moves does not read as a night of frames.
- **The tracker raises**: the visit's line says so, the frames are kept uncorrected; after 3
  failures in a row that position is no longer tracked (`tracked` is `off`, one `assumed` line).
- **No camera calibration of the objective in use** (or one measured on another frame size):
  nothing is tracked in the run, and an `assumed` line says why. Run `camera-calibration` with
  that objective first.
- **A stack or a line that cannot be written** (a full disk, a share that dropped, a viewer
  holding a file open on Windows): the run ends `failed`, with the checkpoint of the last
  complete time point; `--resume` goes on in the same folder.
- **A companion that cannot be written** (a viewer or an antivirus holding it open): a WARNING
  and one `assumed` line, and the run goes on; the next time point and the end write it again,
  and a resume rebuilds it from `visits.jsonl`.

## STOP and resume

A STOP ends the run `stopped`: the checkpoint names the time point and the position it stopped
at (`stopped_at`), the light is turned off. `smc run timelapse --resume` with the same
parameters (or *Try again* on the page) continues in the same folder at the time point the STOP
cut short, which it takes again whole, with the drift the checkpoint holds; its first time point
starts at once. Every position's track starts again from its first stack after the resume
(`epoch` one more on the steps' lines): a tracker's state is not kept across a resume. A halt
with no STOP asked ends the run `failed`, after the same light off and checkpoint.

At a stand whose XY restarts at each power-on (`[holder] xy_restarts_at_power_on`, the Zeiss),
the positions are true only until it is switched off. `--resume` in a new connection logs a
WARNING and goes on: do not resume there after a power-on. So does a run afresh with the very
`positions` of the record from before the connection. The page refuses both.

## The result

| Field | Meaning |
|---|---|
| `folder` | `timelapse/<token>`. |
| `positions`, `channels` | As planned (`["current"]` with no channel). |
| `time_points_planned`, `time_points_done` | `time_points`, and how many were completed. |
| `overruns` | `(t, late_s)` of each time point that started late. |
| `drift_um` | Each position's drift at the end, in µm. |
| `tracker`, `tracker_identity` | The tracker's name and identity; empty with none. |
| `tracked` | Each position's state at the end: `tracking`, `waiting`, `lost` or `off` (not followed: no calibration, a tracker that gave up, or a position whose track never started). |
| `pixel_size_um` | The calibration's when it was used, else the camera's when it reports one, else `null`. |
| `calibration_objective` | The objective of the calibration used, `null` when none was. |
| `visits`, `visits_failed` | How many visits this run made, and how many had a problem (0 in a record from before these fields). |
| `first_failure` | `(t, position, words)` of the first visit with a problem, the words without the error's class; `null` when none had one. |

A dry run walks the first time point's moves and channel selections, takes no stack and writes
no file; its last `assumed` line says `dry run: <n> visits of the first time point walked, no
frame taken`.

## What the skeleton does not do

No autofocus per position (Z is the stage's), no turn to another objective, no worker or
timeout for the tracker (it runs in the loop's thread: a slow tracker slows the loop), no ROIs
drawn by the operator, no budget of the time a time point takes before START, no order of the
visits other than the plan's. The synthetic tracker is a phase correlation for the demo stand,
not a model of an embryo; its Z step is always 0, so the sign of a tracker's Z step is not yet
checked at a stand.
