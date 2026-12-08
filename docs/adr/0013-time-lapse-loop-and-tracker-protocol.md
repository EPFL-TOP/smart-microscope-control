# 0013 — The time-lapse loop and the tracker protocol: smc owns the loop, LiLiTTool is a library

- **Status**: **accepted** 2026-12-08 by the owner (merge of #897)
- **Date**: 2026-12-08
- **Issue**: #895
- **Amends**: [0002](0002-pymmcore-plus-as-the-hardware-core.md) (the
  sentence "we do not write our own acquisition engine; we produce `useq`
  objects and let `CMMCorePlus.run_mda` execute them", and `useq` as the
  language of acquisitions; it stays the language of plate geometry) and
  [0004](0004-plugin-architecture.md) (the bullet that has plugins describe
  an acquisition as an `MDASequence`)

## Context

- **The owner's decisions of 2026-12-08** (#848's brief): the Zeiss tool
  ends in a tracked time-lapse (6 to 12 embryos over 2 to 4 wells, a time
  point every 5 to 15 min for 12 to 24 h, 20 to 50 planes, 1 to 3
  fluorescence channels plus transmitted brightfield), and that time-lapse
  is a condition of delivery. **smc owns the time-lapse loop**, the same
  on every stand. **LiLiTTool** (`../lightsheet-live-tracking-tool`)
  **becomes a library** with one interface for smc
  (EPFL-TOP/lightsheet-live-tracking-tool#22). The brief left this record
  as its open decision: the engine of the loop (#556) and the `Tracker`
  protocol (#32). #861 (the skeleton) and #868 are planned after it.
- **smc has no time-lapse loop.** `scan` is one pass over wells and fields
  (`smc/plugins/scan/plugin.py`). It moves, focuses, snaps and writes, and it
  stops, checkpoints and resumes. It has run at the Ti2-E through nine
  sessions. `timing` computes whether N positions fit in an interval and
  runs nothing. The run document holds stages, not time points. No module
  of `src/` calls `run_mda`, `MDASequence` or `MDAEvent`. `useq` is used
  for plate geometry only.
- **ADR-0002 says the opposite of the brief.** "We do not write our own
  acquisition engine; we produce `useq` objects and let
  `CMMCorePlus.run_mda` execute them." `docs/architecture.md` and
  `docs/roadmap.md` (stage 3) call the engine "to be decided in an ADR".
- **The guards live in one place.** Every move and snap goes through the
  `Executor` (`smc/hardware/safety.py`). It holds a lock and the halt, and
  it refuses a busy or halted stand. It also applies the jog and soft limits,
  the segmented moves and the Z end read compared with its target (#838).
  The backends add the Z↔autofocus interlock (suspend, move, relock). Dry
  run logs the mutations and skips them. `run_mda` drives the MMCore
  directly and passes through none of these.
- **The prototype is the `zeiss` branch of LiLiTTool.** Its loop lives
  inside the MTB backend (`mtb_backend.py`, `_acquisition_loop` and
  `_visit`), on a thread. For each position it moves to baseline plus
  cumulative drift, settles and lets Definite Focus 2 stabilise. It then
  acquires each channel's stack and writes one ZYX TIFF per position, time
  point and channel. Only the first channel's stack is queued, without bound,
  to the tracker on another thread. The tracker's shift is clamped (50 µm in
  XY, 20 µm in Z), added to the drift, and applied **at the next visit**. Z is
  dropped when DF2 owns Z. An overrun is logged, and the next time point starts
  at once. Two earlier backends (Viventis LS1, ZEN) let the vendor software
  own the loop, with LiLiTTool reacting to frames.
- **Three regression invariants** came out of LiLiTTool's Micro-Manager
  backend (#32). The cycle advances unconditionally. The drift is updated
  under a lock. Baselines come from the configuration, never from the
  stage.
- **LiLiTTool's tracker**:
  - It is CoTracker3 behind
    `PositionTrackerMultiROI.compute_shift_um(frame) -> (Shift3D,
    TrackingState)`. It is built per position from the first frame and
    the ROIs (pixel boxes).
  - It keeps state between time points: a window of the last 10 max
    projections, the tracks, a reference position.
  - It measures the object against its reference in the frame, so it never
    needs the correction that was applied. The shift is converted from
    pixels to µm inside the tracker, from a pixel size and a Z step in its
    own configuration. Each backend then flips signs its own way; the
    convention is not written anywhere.
  - Served, it is an `imaging-server-kit` 0.0.12 client with no timeout. A
    server error is swallowed into a zero shift.
  - The package is not installable: no `pyproject.toml`, and torch and
    `imaging-server-kit` are imported at module top. CoTracker3 comes from
    `torch.hub`, which needs the network on first use.
- **ADR-0011** put every model behind a protocol in `smc.inference`, local
  or served, with a name, an identity and the rule that failures are
  findings and nothing switches silently. It left "the tracker's protocol
  (#32)" and "the acquisition engine (#556)" to later records: this one.
- **The owner asks more of the loop later** (#556, 2026-12-02): live
  analysis, a position dropped when its cells are dead, a DMD driven from a
  cell's curve (#743), and the replay of a recorded time-lapse to see what a
  rule would have decided (#757).

## Decision

### smc's own loop, over the layer

- **The time-lapse is a plugin of smc** (`timelapse`, ADR-0004's shape). Its
  loop goes through the `Microscope` facade, as `scan` does. Every move and
  every snap is an `Executor` action, so the jog and soft limits, the
  segmented moves, the Z end read, the Z↔autofocus interlock, halt and dry
  run apply with no new code. **We do not use `run_mda`.** This amends ADR-0002 on
  that point. pymmcore-plus stays the hardware bus.
- **A stack is one call of the layer.** Today the layer acquires it plane by
  plane. A later issue may sequence it in hardware (a piezo, #135, or the
  camera's sequence mode) inside `smc.hardware`, and the loop does not
  change.
- **Recipes start it** with a `Run` action, as `plate-to-nis` runs `scan`
  (ADR-0012). The plugin knows nothing of the page.

### What describes a time-lapse

- **A plan, as a frozen pydantic model of the plugin**, built from:
  - **the positions**, each with a name, a **baseline** (x, y, z in µm, from
    the run: a click, a found object, a route), the **owner of its Z** (the
    stage, or the stand's autofocus: PFS on the Ti2-E, DF2 at the Zeiss,
    #559), and its ROIs for the tracker;
  - **the channels**, by the names of the stand's channel presets (profile
    `[channels]`, m2 §8.5), never a device label;
  - **a Z plan and a time plan**, as `useq`'s own types (`ZRangeAround`,
    `TIntervalLoops` and the like), so the arithmetic is not re-derived;
  - **the tracking channel**, one of the channels, or none.
- `useq.MDASequence` and `MDAEvent` do not describe smc's acquisitions.
  This amends ADR-0004's bullet on that point. Plates, wells and positions
  stay `useq` objects.

### The pure half and the loop (ADR-0004)

- **The schedule is a pure function**: from the plan and a clock it gives
  the order of the visits and the start of each time point. An **overrun**
  (a time point longer than the interval) is reported, and the next time point
  starts at once. **No time point is skipped silently.** It is tested on
  synthetic time.
- **The correction is pure arithmetic** and lives in one place. The target of
  a visit is the baseline plus the position's drift. A tracker's
  measurement adds to the drift once it has been converted to stage axes
  and clamped. The clamp is per step, 50 µm in XY and 20 µm in Z by default,
  as LiLiTTool's, and is set in the plan. The Z part is recorded but never
  applied where the autofocus owns Z. A clamped step is recorded as clamped.
  The layer's jog limits apply on top: a tool cannot opt out of them.
- **LiLiTTool's three invariants are the loop's.** The cycle always advances.
  The drift is changed under a lock and only by the correction step.
  Baselines come from the plan and are never read back from the stage
  (the readback is recorded, not reused).

### The tracker protocol

- **`Tracker` is a protocol in `smc.inference`**, beside `Detector`, under
  ADR-0011's rules: a name, an identity, local or served, the same failure
  rules. A tracker is resolved by name, and the plugin never knows where it
  runs.
- **A tracker is stateful per position.** `tracker.start(position,
  stack, rois, voxel_um)` returns a `Track`. Each later stack of that
  position goes to `track.update(stack, t)`, which returns a step. The
  inputs and outputs are:
  - the `stack` is the tracking channel's ZYX array, as acquired;
  - `rois` are pixel boxes in that frame;
  - `voxel_um` is the calibrated pixel size and the Z step.
  - The step is the **displacement of the object from its reference, in the
    frame's own axes**: `dx_px` along columns, `dy_px` along rows, `dz_planes`.
    It also carries a state (tracking, waiting for the next time point,
    lost), the ROIs as they now stand, and the time the call took.
  - Editing the ROIs during a run starts a new `Track` for that position.
    The run records a new epoch, as LiLiTTool does.
- **smc converts the step to stage axes, never the tracker.** The conversion
  uses the kept camera calibration of the objective in use
  (`camera-calibration`, m3 §30: its rotation, its mirror, its pixel size)
  and the stack's Z step. That fixes the sign
  convention in the one place that has measured it, the same on every stand.
  A stand with no calibration for that objective tracks nothing and says so;
  nothing is assumed.
- **The tracker never blocks the loop.** It runs on a worker beside the
  loop. Each position keeps at most one stack waiting: a newer one replaces
  it, and the one replaced is named as missed. A step that comes back after
  the position's next visit has started is applied at the visit after,
  and the record says when it was applied.
- **Failures are findings** (ADR-0011):
  - Every call has a timeout. A served error, a timeout, or an answer with
    another identity is named for that position and time point, and that
    visit goes on uncorrected.
  - After a few failures in a row, tracking stops for that position and
    says so.
  - Nothing falls back from served to local.
  - The acquisition never stops for a tracker: the frames are the
    deliverable.
- **Identity**: the tracker's name, the library's version, the weights'
  SHA-256 (CoTracker3's checkpoint, a file, not a `torch.hub` download at
  run time), its parameters, and where it ran.
- **LiLiTTool's tracker is one implementation, behind an extra.** The
  adapter is a module of `smc.inference`. It imports LiLiTTool's library
  inside its constructor, behind an extra (`track`), as `TorchDetector`
  imports torch. LiLiTTool does not import smc: the protocol is structural,
  and its contract suite lives here. The served tracker is LiLiTTool's
  library behind `imaging-server-kit`. The same code runs in both places,
  as ADR-0011 asks of a served model.
- **A synthetic tracker** in `smc.testing` recovers a known drift of a
  drifting demo sample. The default suite needs neither torch nor a server.
  A fake tracker server has the same knobs as the fake model server (absent,
  slow, failing, another identity).

### Records and output

- **The run document holds the plan, the stage's summary and its checkpoint**
  (after each time point). Per time point and per position, the visit's
  records go beside the frames, never rewritten whole: the target, the
  readback, the focus, the step, the drift and the timings. A STOP ends the
  run with the light off, and the stage record says where it stopped. A resume
  starts at the next time point, with the drift of the checkpoint.
- **The frames go through a writer interface of the plugin.** Its first
  implementation is **LiLiTTool's layout**:
  - `<root>/<position>/t####_<channel>.tif`, one ZYX TIFF per position,
    time point and channel;
  - an `ome-tiff.companion.ome`;
  - `embryo_tracking/` with the ROIs and the steps.

  OME-Zarr (#31) is a second writer later, and becomes the default then.

### What this record does not cover

Other decisions taken between two time points: a position dropped, a
channel added, light driven from a curve (#556's comments, #743). The loop
leaves room for them, because a position's state changes in one place, but
each is its own issue. The page's screens for the time-lapse (#861, #869),
the plate at the Zeiss (#862, #863), and the embryo selector (#864) are not
covered either.

## Alternatives considered

- **pymmcore-plus's MDA engine behind `smc.hardware`** (ADR-0002 as
  written).
  - For: the ecosystem's writers and viewers, and hardware-sequenced
    acquisitions out of the box.
  - Against, first: `run_mda` drives the MMCore directly. Every guard of the
    `Executor` and the interlock would be re-written as engine hooks, or
    bypassed for the longest unattended run smc will do.
  - Against, second: the positions change between time points, which needs
    the queue-driven MDA that LiLiTTool's Micro-Manager backend used, and
    its three invariants come from that backend's bugs.
  - Against, third: an `MDAEvent` has no owner of Z per position and no
    correction.
  - Hardware sequencing stays possible inside the layer, as one call.
- **LiLiTTool keeps its loop, smc exports the positions** (#848's form C).
  Rejected by the owner on 2026-12-08: two MTB processes on one PC (one
  `MTBSession` per process), and nothing carried to the other stands.
- **`useq.MDASequence` as the plan.**
  - Its channels are Micro-Manager config groups and presets, which is
    stand knowledge in the plan.
  - It has no owner of Z per position, no baseline apart from a target,
    and no ROIs.
  - Its pieces (Z and time plans, positions) are reused instead.
- **A stateless tracker** (stack, ROIs and a state blob in, a step and the
  blob out).
  - It is purer on paper. But LiLiTTool's state is a window of frames and
    tracks: shipping it on every call doubles the traffic to a server.
  - It also adds a serialisation format for torch-side state.
  - A `Track` per position is the shape the library already has.
- **The tracker returns µm in stage axes**, as LiLiTTool's
  `compute_shift_um` does and #22's first wording says.
  - The tracker would need the stand's calibration, and the sign
    convention would stay per backend, as it is today, undocumented.
  - Pixels in the frame's axes keep the library free of any stand.
- **The tracker in the loop's thread.**
  - Simplest, but a served call of a few seconds, or a timeout, would delay
    every position after it.
  - LiLiTTool's prototype already ran it apart.
- **LiLiTTool registers itself under an `smc.trackers` entry point.** It
  would make the library depend on smc's API and move the contract out of
  this repository. The structural protocol and a thin adapter here do not.

## Consequences

- **What becomes easier**: the time-lapse runs on every stand that has the
  capabilities, with the guards of the layer, on the demo stand and on the
  replay stand first. The tracker is tested here on synthetic drift, and the
  same contract holds for LiLiTTool's tracker and for any later one. A
  recorded time-lapse in this layout is what #757's replay needs.
- **What becomes harder**: smc owns an acquisition engine. Overrun, resume,
  light and focus over 12 to 24 h are now its bugs, not the ecosystem's. The
  fast paths (hardware-sequenced stacks) are ours to add inside the layer.
- **What we must remember**:
  - The time per time point at the delivery target is not measured on any
    stand: 12 positions × 3 channels × 50 planes in 5 min. #869 says it
    before START, and the first stand run measures it.
  - The tracker's call is not measured either, served or local, cold or
    warm.
  - CoTracker3 must be pinned as a file, not fetched by `torch.hub`.
- **LiLiTTool#22 changes on two points**: the step is in pixels of the
  frame's axes, not in µm, and the call is `start` then `update` per
  position. Its other criteria stand (an installable package, extras for
  torch and the server, a timeout, no error swallowed).
- **When this record is accepted**:
  - 0002's and 0004's status lines read "amended in part by 0013".
  - `docs/architecture.md` and `docs/roadmap.md` (stage 3) name the engine
    as decided.
  - Then, each its own issue: #861 (the skeleton: the plugin, the plan,
    the pure schedule and correction, the writer in LiLiTTool's layout, the
    synthetic tracker), #556 (the loop made good: overrun, DF2 per position,
    resume), #32 (`Tracker` in `smc.inference`, LiLiTTool's adapter, the
    served tracker and its fake server, the contract suite).
