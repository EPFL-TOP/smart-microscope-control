# The time-lapse: the plugin, the marks and the recipe from the plate to a tracked time-lapse

Fixed by #861's plan (design session with the owner, 2026-12-11). ADR-0013 decided that smc owns the time-lapse
loop, that it is a plugin over the layer, and that a stateful `Tracker` sits behind a protocol in `smc.inference`.
The brief of #848 asked for the skeleton first: the whole chain thin, from a plate on the stage to a tracked
time-lapse, on the demo stand. The owner's words of 2026-12-10 (on #861): "scan wells at low magnification, find
the embryos, make candidate positions of them; the user edits the positions; then the tracking follows the
embryo's tail as it grows", in "one common UI tool" for both stands.

This document fixes the interfaces of the three issues that build the skeleton:

| § | Issue | What | Paths |
|---|---|---|---|
| 2 | #989 | the `timelapse` plugin: its plan, the pure schedule and correction, the stack call, the loop, LiLiTTool's layout, the `Tracker` protocol, the synthetic tracker, the drifting demo sample | `src/smc/plugins/timelapse/`, `src/smc/hardware/stack.py`, `src/smc/inference/tracker.py`, `src/smc/testing/` |
| 3 | #990 | the marks: a click on a well's mosaic marks an object, Drive armed goes to it (`goto-point`), every well's marks on the plate map | `src/smc/run/document.py`, `src/smc/plugins/goto_point.py`, `src/smc/ui/` |
| 4 | #861 | the recipe `plate-to-timelapse` and the choice of recipe on the tool | `src/smc/recipes/`, `src/smc/ui/` |
| 4.3 | #1067 | version 2: the recipe at a stand whose autofocus does not hold focus (the Zeiss's Definite Focus 2), the wells scanned at the operator's focus | `src/smc/recipes/plate_to_timelapse.py`, `src/smc/ui/tool_page.py`, `scripts/dev/` |
| 4.4 | #1068 | version 3: the objects proposed on each well's mosaic by `dark-objects` called by name (the plugin `well-objects`), corrected by a click, visited by Next and Previous, ticked on a sheet of thumbnails as the list to image | `src/smc/plugins/well_objects/`, `src/smc/run/document.py`, `src/smc/recipes/`, `src/smc/ui/`, `src/smc/testing/`, `profiles/` |
| 4.10 | #1073 | the time-lapse of `demo-zeiss`: two channels, a z-stack, the synthetic tracker, and the page that says which tracker runs | `profiles/`, `src/smc/plugins/timelapse/`, `src/smc/recipes/`, `scripts/dev/` |

#989 and #990 run in parallel: no module of `src/` in common; each appends one entry point to `pyproject.toml`
and one `ToolCase` to `tests/test_tool_contracts_demo.py`, and the second to merge takes the first's line in.
#861 is built after both. **Merging this document decides
it.** It amends m5 §30.7 on one line ("no second recipe"), see §4.

## 0. Scope and the owner's decisions (2026-12-11)

- **D1. Three issues** (the owner): the plugin (#989), the marks (#990), the recipe and its choice (#861), so
  that two develop sessions run at once on disjoint modules and the third ties them.
- **D2. The recipe is chosen on the tool's first screen** (the owner). Both recipes are offered on every stand,
  preselected by the profile's `[recipe] default`; the choice is fixed in the run document by the first stamp;
  #868 later says what a stand lacks for the recipe chosen.
- **D3. A click marks, a click on a mark removes it; Drive armed goes to a mark** (the owner). Drive off: a click
  on an imaged part of the mosaic adds a mark, a click on a mark removes it. Drive armed: a click on a mark drives
  the stage to it, then Drive disarms, as on the bench (m5 §6). The marks of the well shown are listed under it.
- **D4. The skeleton's time-lapse runs at the map objective** (the owner): no turn, the baselines are the marks'
  positions, and the Z is the one of the map's field each mark lies in. The turn to the 10x with the offset
  between objectives comes after the Zeiss's profile and plate (#862, #863) and the walk at the Zeiss.

What every part leaves thin (ADR-0013, #861's *Every part may be thin*): no detector (marks by hand, #864 later),
no real tracker (#32), no overrun handling beyond its record, no autofocus per position (the stage owns Z;
DF2 is #556 and #559), no worker for the tracker (#32), no budget before START (#869).

## 1. What was measured (2026-12-11, `main` `5694dd5`, the worktree's `.venv`, Python 3.13)

- **The demo-sample stand** opened with `Microscope.open(Profile.load("profiles/demo-sample.toml"))`:
  - the camera is `StandSampleCamera`, frames 512 × 512 `uint16`, `pixel_size_um()` **1.0** at `Nikon 10X S
    Fluor` (not the profile's `[camera]` 0.65: the camera reports the demo core's pixel size);
  - `Channels.names()` is `('Cy5', 'DAPI', 'FITC', 'Rhodamine')`, current `DAPI`; `select("FITC")` makes it
    current; a channel changes no pixel of the sample (`synthetic.py`: the render reads no channel);
  - `LightSource` is the demo `LED`, a State device: `set_on(False)` raises `HardwareError: light_source 'LED'
    (a State device) has no on/off that smc knows; switch the light with its shutter (Shutter)`. A `Shutter` is
    present;
  - a snap costs 17 to 22 ms, a Z move 0.1 ms; a stack of 5 planes in 2 channels at 2 positions over 3 time
    points (60 snaps) costs about 1.3 s.
- **In a dry run** (`dry_run=True`): an XY move returns its target and the stage reads where it was; a Z move
  returns 5.0 and Z reads 0.0; `Channels.select("FITC")` returns `FITC` and the current stays `DAPI`; a snap
  returns a frame at the unmoved position.
- **The sign of a tracker's step.** On `demo-sample` with `[sample] camera_rotation_deg = 30` and `mirrored =
  true`, `camera-calibration` measured `rotation 29.99°, mirrored, 0.9993 µm`, `M = ((-0.8652, 0.4993), (-0.4993,
  -0.866))`. A frame `a`, then the stage moved by `-d` with `d = (12, -7)` µm (which shows the sample as if it had
  drifted by `+d`), a frame `b`: `phase_cross_correlation(a, b)` returned the shift that registers `b` onto `a`;
  its negative, the object's displacement in `b`, was `(d_col, d_row) = (-6.95, 12.0)` px, and `M @ (d_col,
  d_row) = (12.01, -6.92)` µm: **the stage correction is `+M @ (d_col, d_row)`** (m3 §3.1's convention, rotation
  and mirror included).
- **`useq-schema` 0.9.2**: `list(useq.ZRangeAround(range=4, step=1))` is `[-2.0, -1.0, 0.0, 1.0, 2.0]`;
  `range=0` gives `[-0.0]`; `list(useq.TIntervalLoops(interval=timedelta(seconds=60), loops=3))` is `[0.0, 60.0,
  120.0]`, and with `interval=0` `[0.0, 0.0, 0.0]`.
- **LiLiTTool's layout reads back** (the `zeiss` branch, `f476600`: `mtb_backend.py` `_save` and
  `_tiff_kwargs`, `ome_companion/companion.py`). Stacks written as `tifffile.imwrite(path, zyx, imagej=True,
  metadata={"axes": "ZYX", "spacing": 2.0, "unit": "um"}, resolution=(1/0.65, 1/0.65))` under
  `<root>/<position>/t{t:04d}_{channel}.tif`, two positions, 3 time points, 2 channels, 5 planes, then the
  branch's `write_companion(root, metadata=...)`: `tifffile.TiffFile(<position>/t0000_DAPI.tif, omexml=<that
  position's companion>, is_ome=True).series[0]` is `TCZYX (3, 2, 5, 32, 40)` with every file at its (T, C), on
  tifffile **2026.11.26** and **2025.5.10** (the newest a py3.10 job resolves). The **root** companion's paths are
  relative to the root, so tifffile, which resolves them from the member's folder, fills zeros and warns: it is
  for Bio-Formats, which reads from the root, and a test reads it as XML only.
- **The test mechanism of the clock**: `monkeypatch.setattr(RunContext, "wait_s", fake)` replaces the wait of a
  context the runner builds (`RunContext` is a plain class, `plugins/api.py:194`); run once on `stage-report`.
- **What exists to reuse**: `Channels.select`, `ZStage.move_to_um(..., keep_autofocus=False)`, `Camera.snap`,
  `Shutter.set_open(False)` and `LightSource.set_on(False)` (through `Executor.safe`: never refused, also while
  halted), `ctx.wait_s`, `ctx.raise_if_stopped`, `ctx.save_checkpoint`/`ctx.checkpoint`, `ctx.show_frame(...,
  file=)`, `write_atomically` (`smc/run/files.py`), `new_token` (`smc/run/files.py`), `stage_of_pixel`/`pixel_of_stage`
  (`plugins/geometry.py`), `WellMosaics.field_at` (`ui/well_mosaic.py:409`), `drive.move_xy` (CLI only). There is
  no stack call, no marks, no recipe registry: `PLATE_TO_NIS` is wired by name in `session.py`, `controller.py`
  and `tool_page.py`.
- **The session resumes a recipe's tool from its checkpoint** whenever `reachable_checkpoint` finds one
  (`StandSession._recipe_run`): a `timelapse` that saves a checkpoint is resumed by the next *Try again*, so it
  must accept a resume.
- **The tools' contract** (`tests/test_tool_contracts_demo.py:305`) fails for a registered plugin with no
  `ToolCase`, and runs each case on `demo-sample` and `demo-zeiss`. `demo-zeiss` has no `Channels` (until §4.10; no
  `ConfigGroup`, m4 §10).

## 2. The `timelapse` plugin (#989)

### 2.1 Module map

| Module | Holds | Imports |
|---|---|---|
| `smc/plugins/timelapse/__init__.py` | nothing (as `scan`'s) | |
| `smc/plugins/timelapse/plan.py` | the params' models, the plan, the schedule (pure) | `useq`, pydantic |
| `smc/plugins/timelapse/correction.py` | the conversion and the clamp (pure) | `smc.plugins.geometry`, `smc.inference.tracker` |
| `smc/plugins/timelapse/companion.py` | the OME-XML companion (pure: text from records) | stdlib `xml.etree` |
| `smc/plugins/timelapse/writer.py` | `FrameWriter`, `LiLiTToolLayout` | tifffile, `smc.run.files` |
| `smc/plugins/timelapse/plugin.py` | `TimelapsePlugin`, the loop | the above, capabilities |
| `smc/plugins/slots/timelapse.py` | `TimelapseResult`, `TimelapseCheckpoint`, `Visit` | `slots.base` |
| `smc/hardware/stack.py` | `acquire_stack` (ADR-0013: a stack is one call of the layer) | capabilities |
| `smc/inference/tracker.py` | `Tracker`, `Track`, `TrackStep`, `RoiPx`, the registry | stdlib, numpy |
| `smc/testing/trackers.py` | `SyntheticTracker` | scikit-image |
| `smc/testing/sample_stand.py`, `smc/hardware/profile.py` | the drifting sample (`[sample] drift_um_per_s`) | |

`pyproject.toml`: `timelapse = "smc.plugins.timelapse.plugin:TimelapsePlugin"` under `smc.plugins`, and a new
group `[project.entry-points."smc.trackers"]` with `synthetic = "smc.testing.trackers:SyntheticTracker"`.

### 2.2 The parameters and the plan — `plan.py`

```python
# a folder name on every OS (FM-24)
NAME_PATTERN: Final = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"
NO_CHANNEL: Final = "current"  # the files' channel name when the plan names no channel


class TimelapsePosition(BaseModel):  # frozen, extra="forbid", allow_inf_nan=False
    name: str = Field(pattern=NAME_PATTERN)
    x_um: float
    y_um: float
    z_um: float  # the baseline: the stack's centre, never read back from the stage
    z_owner: Literal["stage"] = "stage"  # "autofocus" is #556's
    # pixel boxes in the tracking channel's frame; () = the whole frame
    rois: tuple[RoiPx, ...] = ()


class TimelapseParams(PluginParams):
    # JSON
    positions: tuple[TimelapsePosition, ...] = Field(min_length=1, max_length=48)
    # Channels preset names, in order; JSON
    channels: tuple[str, ...] = Field(default=(), max_length=8)
    time_points: int = Field(default=3, ge=1, le=10_000)
    interval_s: float = Field(default=0.0, ge=0.0, le=86_400.0)
    z_planes: int = Field(default=1, ge=1, le=201)
    z_step_um: float = Field(default=1.0, gt=0.0, le=50.0)
    tracker: str = ""  # a name of `smc.trackers`; "" tracks nothing
    # one of `channels`; "" = the first (NO_CHANNEL when none)
    tracking_channel: str = ""
    clamp_xy_um: float = Field(default=50.0, gt=0.0, le=1000.0)
    clamp_z_um: float = Field(default=20.0, ge=0.0, le=500.0)


@dataclass(frozen=True, slots=True)
class TimelapsePlan:
    positions: tuple[TimelapsePosition, ...]
    channels: tuple[str, ...]  # never empty: (NO_CHANNEL,) when the params name none
    z_plan: useq.ZRangeAround  # range=(z_planes - 1) * z_step_um, step=z_step_um
    time_plan: useq.TIntervalLoops  # interval=interval_s, loops=time_points
    tracking_channel: str | None  # None when `tracker` is ""
    clamp_xy_um: float
    clamp_z_um: float


# raises ValueError with the field's words
def plan_of(params: TimelapseParams) -> TimelapsePlan: ...
# tuple(plan.z_plan), measured: ascending
def plane_offsets_um(plan: TimelapsePlan) -> tuple[float, ...]:
# tuple(plan.time_plan)[t], seconds from the run's origin
def start_of(plan: TimelapsePlan, t: int) -> float:
def wait_before(plan: TimelapsePlan, t: int, *, origin_s: float, now_s: float) -> tuple[float, float]: ...
```

- **D5. Validators** (each a `ValueError`, FM-128): position names unique; channel names unique, none equal to
  `NO_CHANNEL`; `tracking_channel` set only with `tracker` and one of `channels` (or `""`); an ROI with `col0_px
  < col1_px` and `row0_px < row1_px`.
- **D6. The schedule** is pure (ADR-0013). `wait_before(plan, t, origin_s=..., now_s=...)` returns `(wait_s,
  late_s)`: the nominal start is `origin_s + start_of(plan, t)`; `wait_s = max(0, nominal - now_s)`, `late_s =
  max(0, now_s - nominal)` for `t >= 1`, `0.0` for `t == 0`. A `late_s > 0` is an **overrun**: recorded in the
  result (`overruns`), and the time point starts at once; **no time point is skipped**. The visits go in the
  plan's order at every time point. #556 makes it good (the order, the budget).

### 2.3 The tracker protocol — `smc/inference/tracker.py`

```python
TrackState = Literal["tracking", "waiting", "lost"]


@dataclass(frozen=True, slots=True)
class RoiPx:
    col0_px: float
    row0_px: float
    col1_px: float
    row1_px: float


@dataclass(frozen=True, slots=True)
class TrackStep:
    """The object's displacement from its reference, in the frame's own axes (ADR-0013)."""

    dx_px: float  # along columns
    dy_px: float  # along rows
    dz_planes: float  # along the stack's planes, in the order acquired
    state: TrackState
    rois: tuple[RoiPx, ...]  # as they now stand
    took_s: float


@runtime_checkable
class Track(Protocol):
    def update(self, stack: npt.NDArray[Any], t: int) -> TrackStep: ...


@runtime_checkable
class Tracker(Protocol):
    name: str
    # what makes two runs comparable: name, version, weights' SHA-256, parameters
    identity: str

    def start(
        self,
        position: str,
        stack: npt.NDArray[Any],  # the tracking channel's ZYX array, as acquired
        rois: Sequence[RoiPx],
        voxel_um: tuple[float, float],  # (pixel size, Z step)
    ) -> Track: ...


TRACKER_GROUP: Final = "smc.trackers"


class TrackerError(ModelError): ...  # smc.inference.errors.ModelError


# the group's names, sorted; reads no module
def tracker_names() -> tuple[str, ...]: ...
# TrackerError: unknown, failed to import, not a Tracker
def load_tracker(name: str) -> Tracker: ...
```

- **D7. Resolved by name through an entry-point group**, as `smc.selection.registry` resolves selectors: one
  read of `importlib.metadata.entry_points(group=TRACKER_GROUP)`, a name given by two distributions with
  different targets refused, a target that fails to import or to build named in the `TrackerError` (its text
  only, FM-98), the class built with no argument. ADR-0013's rejected alternative was LiLiTTool registering
  itself in smc's group; smc's own `pyproject.toml` registers its adapters here, and #32 adds LiLiTTool's
  (`lilittool = "smc.inference.lilittool:..."`, behind the `track` extra) and the served dispatch.
  `smc.inference` imports nothing of `smc.testing` (`tests/test_kit_imports.py`): the synthetic tracker is
  reached through the entry point only.
- **D8. `start` measures nothing**: it keeps the reference. The first step is the first `update`'s, at the
  position's next time point.

### 2.4 The synthetic tracker — `smc/testing/trackers.py`

```python
class SyntheticTracker:
    name = "synthetic"
    identity = "synthetic:phase-correlation:v1"

    def start(self, position, stack, rois, voxel_um) -> SyntheticTrack: ...


class SyntheticTrack:
    def update(self, stack: npt.NDArray[Any], t: int) -> TrackStep: ...
```

- **D9.** The reference is the maximum projection over Z of the stack given to `start` (`float64`), cut to the
  first ROI's box when there is one. `update` takes the same projection and cut, `shift, _, _ =
  phase_cross_correlation(reference, projection, upsample_factor=10)`, and returns `dx_px = -shift[1]`, `dy_px =
  -shift[0]` (the object's displacement, the negative of the registering shift, measured §1), `dz_planes = 0.0`
  (a 2-D tracker: the demo sample is flat, `synthetic.py`), `state="tracking"`, the ROIs unchanged, `took_s` from
  `time.perf_counter`. A stack that is not 3-D, or not of the reference's shape, raises `ValueError` naming both
  shapes. It is a tool for the demo stand, named so; it is no model of an embryo.

### 2.5 The drifting demo sample

- **D10.** `SampleSection.drift_um_per_s: tuple[float, float] = (0.0, 0.0)`, each in `[-100, 100]` (a `ValueError`
  outside, FM-128). `StandSampleCamera(..., drift_um_per_s=(0.0, 0.0))` and a public attribute `clock:
  Callable[[], float]`, by default the seconds since the camera was built (`time.monotonic()` minus its value at
  `__init__`). At each snap the sample has drifted by `drift = v * clock()`: the render takes the stage at `(x -
  drift_x, y - drift_y)`, applied after the objective's shift, so **an object of the plate is imaged at its
  position plus the drift** (the sign the correction undoes). `(0, 0)` changes nothing of any frame. A test
  sets `camera.clock` to its own clock. `install_sample` passes the section's value; `demo-sample.toml` keeps
  `(0, 0)` and says the key in a comment.

### 2.6 The stack — `smc/hardware/stack.py`

```python
@dataclass(frozen=True, slots=True)
class Stack:
    # (Z, Y, X), the camera's dtype, in the order of `targets_um`
    planes: npt.NDArray[Any]
    z_um: tuple[float, ...]  # each plane's Z read back after its move
    targets_um: tuple[float, ...]


def acquire_stack(
    microscope: Microscope,
    targets_um: Sequence[float],
    *,
    before_plane: Callable[[], None] = _nothing,
) -> Stack: ...
```

- **D11.** One call of the layer (ADR-0013), plane by plane today: for each target, `before_plane()` (the loop
  passes `ctx.raise_if_stopped`), `ZStage.move_to_um(z, keep_autofocus=False)` (its readback kept), then
  `Camera.snap()`. **Z is not moved back** at the end (FM-88): the next visit moves anyway. A frame of another
  shape than the first raises `HardwareError`; an empty `targets_um` raises `ValueError`. It requires a `ZStage`
  (`microscope.require`, a `CapabilityMissingError` otherwise), as the plugin does. Errors are the layer's and
  pass through. A sequenced stack (a piezo, #135; the camera's sequence) later replaces the body, never the
  signature.

### 2.7 The correction — `correction.py`

```python
@dataclass(frozen=True, slots=True)
class Correction:
    step_um: tuple[float, float, float]  # the step in stage axes, before the clamp
    # after the clamp; Z 0.0 where the autofocus owns Z
    applied_um: tuple[float, float, float]
    clamped: bool


def stage_step_um(step: TrackStep, matrix: Matrix2, z_step_um: float) -> tuple[float, float, float]:
    # (m00*dx + m01*dy, m10*dx + m11*dy, dz_planes * z_step_um): +M @ (d_col, d_row), measured §1


def correct(
    drift_um: tuple[float, float, float],
    step: TrackStep,
    *,
    matrix: Matrix2,
    z_step_um: float,
    clamp_xy_um: float,
    clamp_z_um: float,
    z_owner: Literal["stage"],
# the new drift, and what was done
) -> tuple[tuple[float, float, float], Correction]: ...
```

- **D12.** Pure, one place (ADR-0013). Each axis is clamped to `[-clamp, clamp]` per step (LiLiTTool's rule: the
  drift itself is unbounded); `clamped` is true when any axis was. A step whose state is not `"tracking"` changes
  nothing (`applied_um = (0, 0, 0)`). The new drift is the old plus `applied_um`. The target of a visit is
  `baseline + drift`; the baseline is the position's, never a readback (LiLiTTool's invariant). The layer's jog
  and soft limits apply on top: an absolute move outside them is the layer's refusal, recorded as that visit's
  failure.
- **D13. The matrix is the calibration's.** `TimelapsePlugin.reads_optional = ("camera-calibration",)`. The
  calibration is used when its `objective` is the turret's current label (both `None` on a stand with no turret)
  and its `image_shape_px` is the camera's. Otherwise, with a tracker named, **nothing is tracked** in this run
  and the result's first `assumed` line says why (ADR-0013: nothing assumed); the frames are still taken. The
  files' pixel size is the calibration's when used, else the camera's when above 0, else none is written
  ("unknown beats guessed").

### 2.8 The writer — `writer.py`, `companion.py`

```python
class FrameWriter(Protocol):
    # run-relative POSIX
    def write(
        self, position: str, t: int, channel: str, stack: npt.NDArray[Any]
    ) -> str: ...
    def end_time_point(self, t: int) -> None: ...  # the companions written again
    def close(self) -> None: ...  # the companions once more, on every path


class LiLiTToolLayout:  # implements FrameWriter
    def __init__(
        self,
        run_dir: Path,
        folder: str,  # "timelapse/<token>"
        *,
        channels: Sequence[str],
        pixel_size_um: float | None,
        z_step_um: float,
        interval_s: float,
        baselines_um: Mapping[str, tuple[float, float, float]],
    ) -> None: ...
```

- **D14. The files** are `<run folder>/timelapse/<token>/<position>/t{t:04d}_{channel}.tif` (`t` from 0, four
  digits, LiLiTTool's), one ZYX stack per position, time point and channel. Each is encoded as
  `tifffile.imwrite(BytesIO, stack, imagej=True, metadata={"axes": "ZYX", "spacing": z_step_um, "unit": "um"},
  resolution=(1/ps, 1/ps))` (no `resolution` when the pixel size is unknown; `spacing` only with more than one
  plane) and written by `write_atomically` (FM-115). The token is `smc.run.files.new_token()`, as `scan`'s. A channel name that does
  not match `NAME_PATTERN` is refused by `plan_of` (it becomes part of a file name).
- **D15. The companions**: `ome-tiff.companion.ome` in each position's folder (bare file names) and one at the
  root (`<position>/` prefixes), written atomically after each time point and on `close()`. The XML is
  LiLiTTool's `build_ome`, ported with its tests' checks (§5): OME 2016-06 namespace, a `urn:uuid:` UUID,
  `Creator="smc <version>"`; one `Image` per position whose files share a shape (another shape splits it as
  LiLiTTool does); `StageLabel` (the baseline) before `Pixels`; `Pixels DimensionOrder="XYZCT"`, the `Type` from
  the dtype (`uint16` and the like, `float32` as `float`, 64-bit refused), `PhysicalSizeX/Y` with unit `µm` only
  when known, `PhysicalSizeZ` only with more than one plane, `TimeIncrement` (unit `s`) only with more than one
  time point; one `Channel` per channel in the plan's order; one `TiffData FirstT FirstC FirstZ=0 IFD=0
  PlaneCount=<planes>` per file with a `UUID FileName=<relative, forward slashes>` child; no `Plane` element.
  **Only complete time points are listed**: a position's companion lists the time points for which every
  channel's file of that position was written, so a stopped visit adds no hole that Bio-Formats would fill.
  The companion is built from the writer's own records, never by listing the folder.
- **D16. The visit records** go beside the frames, appended, never rewritten (ADR-0013):
  `timelapse/<token>/visits.jsonl`, one line per visit (`Visit.model_dump_json()`), opened in append mode with
  `encoding="utf-8"` and flushed after each line; and per position `<position>/embryo_tracking/steps.jsonl`,
  one line per `update` (the `TrackStep`, `t`, the `Correction`). LiLiTTool's `logs.json` and `tracking_RoIs.json`
  are not written: #32 decides what its tracker needs.

### 2.9 The records — `slots/timelapse.py`

```python
class Visit(SlotValue):
    t: int
    position: str
    target_um: tuple[float, float, float]
    # XY after the move, Z of the middle plane
    readback_um: tuple[float | None, float | None, float | None]
    drift_um: tuple[float, float, float]  # the drift the target carried
    files: tuple[str, ...]  # one per channel, run-relative POSIX
    started_s: float  # from the run's origin
    took_s: float
    late_s: float  # the time point's overrun, on its first visit; else 0
    step: TrackStepRecord | None  # the tracker's, None when not tracked at this visit
    correction: CorrectionRecord | None
    problem: str = ""  # a failed move, snap or tracker call, in one line


class TimelapseCheckpoint(SlotValue):
    token: str = Field(pattern=r"^[0-9a-f]{12}$")
    time_points_done: int
    drift_um: dict[str, tuple[float, float, float]]
    epochs: dict[str, int]  # how many times each position's track was started
    # (t, position) of a STOP; None at a time point's end
    stopped_at: tuple[int, str] | None = None


class TimelapseResult(PluginResult):
    folder: str  # "timelapse/<token>", run-relative POSIX
    positions: tuple[str, ...]
    channels: tuple[str, ...]
    time_points_planned: int
    time_points_done: int
    overruns: tuple[tuple[int, float], ...]  # (t, late_s)
    drift_um: dict[str, tuple[float, float, float]]  # at the end
    tracker: str  # "" none
    tracker_identity: str
    tracked: dict[str, TrackState | Literal["off"]]  # per position at the end
    pixel_size_um: float | None
    calibration_objective: str | None
```

`TrackStepRecord` and `CorrectionRecord` are the two dataclasses as pydantic models (finite floats).
`TimelapsePlugin`: `name = "timelapse"`, `provides = "timelapse"`, `requires = (XYStage, ZStage, Camera)`,
`reads = ()`, `reads_optional = ("camera-calibration",)`.

### 2.10 The loop — `plugin.py`

In order, in `run`:

1. `plan_of(params)`; channels named on a stand with no `Channels`, or a name `Channels.names()` lacks, refused
   before anything moves (`PluginRunError` naming the stand's names). The tracker resolved (`load_tracker`,
   its `TrackerError` a `PluginRunError` with its words). The calibration chosen (D13). A run none of whose positions the
   layer would let Z reach is refused here (§4.9 D85).
2. **The autofocus.** An `Autofocus` that reads locked is switched off and read back before the first move; a
   switch-off that fails or does not hold fails the run before anything moves (FM-19, FM-223, goto-well's rule).
   The record says so first. This version owns Z at every position (D4); #556 hands Z to the autofocus.
3. A fresh run takes a new token; a resume takes the checkpoint's token, time point and drift (2.11).
4. For each time point `t`: `wait_before` (through `ctx.wait_s`, never `time.sleep`, FM-83); then for each
   position: `ctx.raise_if_stopped()`; the XY move to the target's x, y (`XYStage.move_to_um`, its readback kept,
   FM-85); for each channel, `Channels.select(name)` (none with `NO_CHANNEL`), then `acquire_stack(microscope,
   [target_z + o for o in plane_offsets_um(plan)], before_plane=ctx.raise_if_stopped)`, then `writer.write`, then
   `ctx.show_frame(middle plane, xy_um=readback, label=f"{position} t{t:04d} {channel}", file=<the file>)`; the
   tracking channel's stack goes to the position's `Track` (started at the position's first stack of the run
   or after a resume; `update` after). The tracker is called **in the loop's thread** in this version (D17).
   `ctx.progress(visits done, visits planned, "time point t+1 of N, <position>")`. The visit line is appended.
5. At each time point's end: `writer.end_time_point(t)`, then `ctx.save_checkpoint(TimelapseCheckpoint(...,
   stopped_at=None))`.
6. **On every path out** (done, stop, failure), in a `finally`: `writer.close()`, then **the light off**: a
   `Shutter` closed and a `LightSource` switched off where it can be; a light source with no switch
   (`HardwareError`, measured §1) is a line of `assumed`, not a failure. Both are `Executor.safe` calls, which
   run while halted.

- **D17. The tracker in the loop's thread, with no timeout.** The synthetic tracker answers in milliseconds.
  The worker beside the loop, one stack waiting per position, the timeout and the step applied at the visit after
  (ADR-0013 *The tracker never blocks the loop*) are **#32's**, which brings the first tracker that can be slow.
- **D18. A tracker's failure is that visit's** (ADR-0013): an exception from `start` or `update` is caught
  (`Exception`, never `BaseException`), its text kept in `Visit.problem` (FM-98), the visit goes on
  uncorrected; after `TRACKER_GIVE_UP = 3` failures in a row for a position, its tracking stops (`tracked` is
  `"off"`) and the result says so in one `assumed` line. The acquisition never stops for a tracker.
- **D19. A visit's own failure** (a move or a snap refused, a `HardwareError` that is not a halt) is recorded on
  its line (`problem`), and the loop goes on with the next position: LiLiTTool's invariant, the cycle always
  advances. `MicroscopeHaltedError` and `MotionStoppedError` are not a visit's failure (2.11). A first time point with no
  image at all ends the run (§4.9 D86).
- **D20. A dry run** walks the first time point's visits (the moves, the channel selections, no stack, no file,
  no tracker), and the result's last `assumed` line says `dry run: <n> visits of the first time point walked, no
  frame taken`. `time_points_done` is 0.

### 2.11 STOP and resume

- **D21. A STOP** is `StopRequested`, or `MicroscopeHaltedError` / `MotionStoppedError` while `ctx.should_stop()`
  (the page sets its event before it halts the stand, m5 §5). The loop saves the checkpoint once more with
  `stopped_at = (t, position)` and the time points done, turns the light off (2.10 step 6), and raises
  `StopRequested`: the record is `stopped` and says where. A halt with no stop asked is a failure, raised as it
  came, after the same checkpoint and light off.
- **D22. A resume** (`ctx.checkpoint(TimelapseCheckpoint)`, the runner's own checks: same params, profile, not
  done, not a dry run) continues in the checkpoint's folder at time point `time_points_done`, with the
  checkpoint's drift. Its schedule's origin is the resume's start, so its first time point starts at once. Every
  position's track is started again from its first stack after the resume (`epochs` + 1, recorded on the
  steps' lines): a tracker's state is not kept across a resume. The files of a time point the STOP cut short are
  written again over theirs (atomically).

## 3. The marks (#990)

### 3.1 The record — `smc/run/document.py`

```python
class Mark(BaseModel):  # extra="forbid", frozen, allow_inf_nan=False
    name: str  # "<well>_<n>", n from 1, never reused in a document
    well: str
    x_um: float
    y_um: float
    z_um: float  # the Z read back with the map's field the mark lies in
    field: str  # that field's name


class RunDocument(BaseModel):
    ...
    # left out of the file when empty (as `mosaics`): SCHEMA_VERSION stays 1
    marks: tuple[Mark, ...] = ()


# a fresh read, then an atomic write
def write_marks(path: Path, marks: Sequence[Mark]) -> None: ...
```

- **D23. The name** is `<well>_<n>` with `n` one more than the largest `n` the document ever gave in that well
  (kept by `RunDocument.marks_given: dict[str, int] = {}`, left out when empty), so a name never designates
  two places in one run (it names the time-lapse's folders).
- **D24. A mark lies on an imaged field.** Its Z is the `z_um` of the map's `ScanFrame` of the field the point
  lies in (the field a click opens today, `WellMosaics.field_at`; for a mosaic read from the document after a
  restart, the same rule over `WellMosaicRecord.fields` and its matrix, a pure `field_of(record, x_um, y_um)` in
  `well_mosaic.py` that `field_at` calls). Off every field, or on a frame whose `z_um` is `None`, nothing is
  marked and the line says `No frame of the scan here: mark on an imaged part of the well`.

### 3.2 `goto-point` — `smc/plugins/goto_point.py`

```python
class GotoPointParams(PluginParams):
    x_um: float
    y_um: float
    z_um: float | None = None


class GotoPointResult(PluginResult):
    target_um: tuple[float, float, float | None]
    x_um: float  # readback after arrival, read once (FM-85)
    y_um: float
    z_um: float | None
```

- **D25.** goto-well's rules for a point (m3 §5): one absolute XY move, not jog-guarded, the soft limits the
  layer's; an engaged autofocus switched off and read back before the move (FM-223, m3 §5.6 D1), with goto-well's
  helper made public in `goto_well.py` as `switch_off_before_move(microscope, ctx, where: str)` (goto-well passes
  its well; its words and tests unchanged); then, with `z_um`, `ZStage.move_to_um(z_um, keep_autofocus=False)`.
  A Z the layer would refuse is refused before the switch-off and the XY move, and while the frame of Z is in
  doubt a Z the drive already reads is not sent (m4 §15.4 D11, #1096).
  Nothing caught: a refusal, a halt and a fault reach the runner (FM-64). A dry run says `dry run: the stage did
  not move; x_um and y_um are the target`. `requires = (XYStage,)`, `provides = "goto-point"`, `reads = ()`.

### 3.3 The page and the session

```python
# smc/ui/marks.py (pure: no Panel)
# a click this close to a mark, in screen pixels of the drawn picture, is on it
MARK_RADIUS_PX: Final = 12


def next_mark_name(well: str, given: Mapping[str, int]) -> str: ...
def mark_near(
    marks: Sequence[Mark], well: str, x_um: float, y_um: float, radius_um: float
) -> Mark | None: ...


# StandSession
# the line: added or why not
def place_mark(self, well: str, x_um: float, y_um: float) -> str: ...
def remove_mark(self, name: str) -> str: ...
# an activity, like goto
def goto_point(self, x_um: float, y_um: float, z_um: float | None) -> None: ...


# PlatePage
def marks(self) -> tuple[Mark, ...]: ...
# add or remove (D3)
def click_mark(
    self, well: str, x_um: float, y_um: float, *, radius_um: float
) -> str: ...
def goto_mark(self, name: str) -> None: ...
```

- **D26. One writer.** Marks are written by the session, under its document lock, with a fresh read (as the
  recipe's events). A mark is refused while an activity other than `live` runs (`<activity> is running: mark when
  it ends`): a plugin writes its stage records then (FM-169: the handler reads the state again on the server).
- **D27. The `marks` screen of the tool**, `ToolScreen` gains `"marks"`: `tool_state` gives it when the pending
  ask's key is `MARKS_ASK = "marks"`, a constant #990 adds to `smc.recipes.shape` (the recipe modules import no
  UI, `test_recipe_plate_to_nis.py`; `smc.ui.tool` imports it). Its one button is
  `LABEL_MARKED = "Marked: go on"`, blocked with `Mark at least one object on a well's mosaic` while the document
  holds no mark. Left half: the ask; the button; the whole plate with **every well's marks** (dots, D28) and the
  stage's cross; the Drive toggle `Drive (a click on a mark moves the stage there)`; the list of the shown well's
  marks (`B4_1  B4_2 ...`). Right half: the mosaic of the well chosen (the `Select` of §30.11's wells), each mark
  a circle with its name; *Live* and *End Live* under it, the live frame replacing the mosaic while Live goes.
  A tap on the mosaic, Drive off: `click_mark` (a mark within `MARK_RADIUS_PX` of the tap, converted with the
  picture's scale, is removed; else one is placed). Drive armed: a tap on a mark calls `goto_mark` and Drive is
  disarmed; a tap elsewhere moves nothing and says `Drive is on: click a mark to go to it`.
- **D28. Every well's marks on the plate map.** `PlateDrawing.marks: tuple[MapMark, ...] = ()` (`MapMark(name,
  x_um, y_um)`), drawn by `PlateMap` as a layer of dots over the wells (both pages: one model, m5 §30 D2). The
  map's flips apply as to every layer (m5 §26).

## 4. The recipe `plate-to-timelapse` and the choice of recipe (#861)

### 4.1 The recipe — `smc/recipes/plate_to_timelapse.py`

```python
PLATE_TO_TIMELAPSE = Recipe(
    name="plate-to-timelapse",
    version=1,
    title="From the plate to a tracked time-lapse",
    steps=(...),
    dry_run_ends_after="map",
)
```

| # | Key | Title | Actions | Closed when |
|---|---|---|---|---|
| 1 | `stand` | `The stand` | `Connect()` | connected, `[recipe] map_objective` named and on the turret (no scan objective needed) |
| 2 | `plate-on` | `The plate and the wells` | `Ask("plate-on", ASK_PLATE_ON)` | a plate chosen, a well clicked |
| 3 to 9 | `map-objective`, `focus-map`, `calibrate-map`, `register-objective`, `calibrate-register`, `register`, `map` | `PLATE_TO_NIS`'s | the same `Step` objects | theirs |
| 10 | `marks` | `The objects marked` | `Ask(MARKS_ASK, lambda f: ASK_MARKS)` | the document holds a mark |
| 11 | `timelapse` | `The time-lapse at {map}` | `Run("camera-calibration", from_kept=true, skip_when=<the run document holds {map}'s usable calibration>)`, `Run("timelapse", _timelapse_pairs)` | `f.unusable("timelapse")` is `None` |

- **D29. The shared steps are `PLATE_TO_NIS`'s own objects**, taken by key, and a test pins
  `PLATE_TO_NIS.version` at the value `main` holds when this recipe is built, with the message `plate-to-nis
  changed: check the steps plate-to-timelapse shares, and raise its version`. That value was 7 when this was
  written, is 8 since #947 (m5 §34) and 9 once #988 is merged (m5 §30.14); none of those changed a shared step. #926
  (m5 §30.13) changes `map`, a shared step (its `well-planes` run, before the map's scan-plan), and raises it to
  10: the build that comes second reads the shared steps
  as `main` holds them, and its test pins the version it read. Its own `stand` and `plate-on` exist because `PLATE_TO_NIS`'s require a scan objective
  and name the turn to it (FM-14): this recipe's first ask names only the turns it makes (to the map objective,
  and to the registration objective and back when it is another).
- **D30. The words.** `ASK_PLATE_ON = "Choose the plate, put it on the stage with A1 at the back left and click
  the wells to scan; the recipe then {turns}."`; `ASK_MARKS = "Click each object to follow on its well's
  mosaic; with Drive on, a click on a mark takes the stage to it. Then go on."`
- **D31. The time-lapse's pairs**: the recipe gives `positions` only, as JSON, one per mark in the document's
  order (`name`, `x_um`, `y_um`, `z_um`). The channels, the stack, the time points, the interval and the tracker
  are the stand's: the profile's `[suggest.timelapse]` (merged by `merge_pairs`, m5 §30.12). `demo-sample.toml`
  gets `params = ["channels=[\"DAPI\", \"FITC\"]", "time_points=3", "interval_s=0", "z_planes=5",
  "z_step_um=2", "tracker=synthetic"]` with its `why`. A stand with none runs the plugin's defaults (3 time
  points, one plane, the light as it stands, no tracker).
- **D32. The calibration for the steps.** The map objective's camera calibration is taken into the run
  document by the step's own `camera-calibration` (`from_kept=true`, checked on the plate), skipped when the run
  document already holds a usable one of the map objective (the plate registered at it, the demo's case); the
  `timelapse` reads it (D13).
- **D33. The done screen** says `The time-lapse is in timelapse/<token>` and links the root companion through
  `/run-files/` (the NIS file's rule, `files_html`). The `going` screen is m5 §30's: the recipe's line, the
  progress line, the frames as the stand takes them.

### 4.2 The choice of recipe

```python
# smc/recipes/__init__.py
RECIPES: tuple[Recipe, ...] = (PLATE_TO_NIS, PLATE_TO_TIMELAPSE)


def recipe_named(name: str) -> Recipe | None: ...


# smc/hardware/profile.py, [recipe]
# a recipe's name; checked where the recipes are known, never in the layer
default: str | None = None


# PlatePage
# the document's timeline's, else the page's choice, else the default
def recipe(self) -> Recipe: ...
# "" when chosen; the reason when refused
def choose_recipe(self, name: str) -> str: ...
```

- **D34.** The recipe of a run document is its timeline's (`RecipeTimeline.recipe`, `version`) once the first
  stamp is written; before, it is the page's choice, which starts as the profile's `[recipe] default` and else
  `PLATE_TO_NIS`. A `default` that names no recipe is said once in the page's problems and the first is
  offered. `choose_recipe` is refused once the document has a timeline (`This plate's run document follows
  <title>: start a new plate to choose another`) and while the recipe runs. A new plate (m5 §30 D10) keeps the
  page's choice, as it keeps the plate. A timeline whose recipe `recipe_named` does not know ends on the `ended`
  screen with no button and its name. *Amended by m5 §45 D1 (#1204): with no `default`, the page starts on the one
  recipe the stand can run, when there is exactly one.*
- **D34a. The seam is #990's.** #990 adds `PlatePage.recipe() -> Recipe`, which returns the page's `_recipe`
  (`PLATE_TO_NIS` until #861), makes `PlatePage.run_recipe()` run it, and turns `tool_page.py`'s three
  `PLATE_TO_NIS` (its import, `_state_of`, the first step's key) into `page.recipe()`, so that its tests run the
  `marks` screen with a toy recipe. #861 adds `choose_recipe`, the timeline's rule and the profile's default.
- **D35. On the tool**, the `plate` screen shows, while the document has no timeline, a `Select` *Recipe* of
  `RECIPES`' titles above the plate, and once it has one, a line `Recipe: <title>`. Nothing else of the screens
  changes; the `marks` screen is #990's.
- **D36. `/ui-check`**: #861 adds `tool-recipe` (the choice on the plate screen) and `tool-marks` (two wells'
  marks, on `demo-sample`; on `demo-zeiss` named with its reason while `PLATE_TO_NIS`'s walk stops there, #868).
  *Amended by §4.3 D44 (#1067)*: `tool-marks` is reached on `demo-zeiss` too, and `tool-mark-driven` follows it.

### 4.3 Version 2: at a stand whose autofocus does not hold focus (#1067)

Fixed by #1067's plan (design session, 2026-12-21). Version 1 shares `focus-map` and `map` with `PLATE_TO_NIS`:
the operator locks the autofocus, and the map's `Engage` locks it again for a scan with `autofocus=required`.
Definite Focus 2 holds focus one shot at a time (`Autofocus.can_engage()` is `False`, m4 §11.9) and refuses
`Engage`, so #868 declared `AUTOFOCUS_HOLDS` and the recipe is refused on `demo-zeiss` before its first step.
The January visit at the Zeiss is to confirm "two wells scanned whole, the embryos shown on each well's image,
one click to go from one to the next, no console" (#1054). Version 2 runs the same recipe there, on the same
tool, with two steps of its own that the stand's capability chooses. **Merging this section decides it.**

#### 4.3.1 What was measured

At the Zeiss (docs/hardware/zeiss-observer7.md, sessions 2 and 3):

- `scan` with `autofocus=off` over two wells at the 5x: 98 fields in 66.2 s, about 0.43 s a snap, **Z unchanged**;
  focused at the 10x and turned back to the 5x, the scan was sharp. By eye at the 5x the focus was 142 µm too low
  and the first scan out of focus.
- The turn 5x to 10x is parfocal, ±14.99 µm both ways, with and without a plate.
- DF2 at the 10x: residuals 0.25 to 0.38 µm, stabilize 0.34 to 0.43 s; **at the 5x it answers `True` and can leave
  2 to 4 µm** (#970).
- Z has two frames (#968): while it is *in doubt* (a process opened before the first turn after a power-on),
  every absolute Z move is refused, `goto-point`'s included (whole, before XY moves: m4 §15.4 D11); a jog and a scan's read of Z are not.

On `demo-zeiss`, 2026-12-21 (`main` `c548c12`, the worktree's `.venv`, Python 3.13), with a prototype of this
section in place of version 1's two shared steps:

- `plate-walls` and `camera-calibration` move no Z (read in their code: XY moves only). The register at the map
  objective therefore leaves Z where the operator focused.
- The walk: three presses from Connect to the marks question (the plate, the focus, then the registration and the
  map in one). With `coverage=1.0` (the tool's default, as on `zeiss-observer7`, which has no
  `[suggest.scan-plan]`), the third press scanned **164 fields a well, 328 in all, in 14.1 s**; at the profile's
  `coverage=0.09`, 4 fields a well in 2.4 s. Every frame `focus="none"`, `z_um` 0.0 (where Z stood).
- A mark placed by `place_mark` takes its field's Z, 0.0; after a 3 µm move of Z away, `PlatePage.goto_mark` put
  the stage at the mark's X and Y and Z back at 0.0 (`Go to a mark done`).
- A dry run: `focus-map` and `map` end `done` with `not needed: ...`, and the dry run ends after `map` with
  `RECIPE_DRY_RUN_END_TIMELAPSE`; no frame, no mosaic.
- A STOP at the start of the second well visited ended the step `stopped` (`Run the recipe stopped at The wells at
  Fluar 10x/0.50: Scan stopped`, checkpoint `wells_done` the first well); the press before *Resume* said `Scan: Press
  Resume (top right) first: the stand is halted.`; after it the press continued the scan from its checkpoint (the
  first well's end checked once) and reached the marks question; a further press with no mark ran no scan.
- A `scan` record written into the document before the first press is not the step's: the step ran its own (another
  `attempt`, the wells clicked).

#### 4.3.2 Decisions

- **D37. At a stand whose autofocus does not hold focus, the wells are scanned at the operator's focus, kept.**
  The operator focuses by eye in the first well clicked at the map objective, and the map's `scan` runs with
  `autofocus=off` at that Z: nothing moves Z between the focus and the scan (§4.3.1), and the scan
  reads Z at every field without moving it. The recipe calls no `learn_reference` and no `stabilize_now`.
  - Not chosen: *one DF2 shot per well* (learn at the operator's focus, stabilize at each well's first field). The
    scan has no one-shot hook (m3 §7.4 D4 leaves it to #559), DF2 at the 5x answers `True` and can leave 2 to
    4 µm (#970), and the one scan measured at the Zeiss was sharp without it. It is the first change if the
    January visit finds the second well out of focus.
  - Not chosen: *one DF2 shot per field*: 0.34 to 0.43 s a field, about 40 s more on the 98 fields measured, and
    #970 at the 5x.
  - **Assumed**, and a line of the January checklist each (D43): the second well's objects lie within the map
    objective's depth of field at the first well's focus; a focus by eye at the 5x on the tool's Live is sharp
    enough (session 3's was 142 µm off, at the stand's eyepieces).
- **D38. One recipe, two paths, chosen by the stand's capability.** Version 2's steps, in order:

  | # | Key | Title | Actions | Closed when | Skipped (whole, `Step.skip_when`) |
  |---|---|---|---|---|---|
  | 1, 2 | `stand`, `plate-on` | version 1's | | | |
  | 3 | `map-objective` | `PLATE_TO_NIS`'s | | | |
  | 4 | `focus-map` | `PLATE_TO_NIS`'s | the same objects | theirs | `SKIP_LOCK` at a held stand whose autofocus cannot engage |
  | 5 | `focus-eye` | `The focus at {map}` | `GoTo()`, `Ask("focus-eye", ASK_FOCUS_EYE, refuse_when=...)` (D39) | always | `SKIP_EYE` at a held stand whose autofocus can engage |
  | 6 to 9 | `calibrate-map`, `register-objective`, `calibrate-register`, `register` | `PLATE_TO_NIS`'s | | | |
  | 10 | `map-eye` | `The wells at {map}` | `Turn("map")`, `map`'s own `Run("scan-plan")`, `Run("scan", ("autofocus=off",), rerun_unless_closed=True, mosaic=True)` (D40) | D40 | `SKIP_EYE` |
  | 11 | `map` | `PLATE_TO_NIS`'s | the same objects | theirs | `SKIP_LOCK` |
  | 12, 13 | `marks`, `timelapse` | version 1's | | | |

  The capability is `RecipeFacts.autofocus_can_engage` (`Autofocus.can_engage()`, ADR-0003), never a class, a
  label or a vendor; a stand with no autofocus reads `False` and takes the eye's path. A stand that is not
  connected skips neither: the press opens the stand before any step (m5 §35 D5), and unknown is not lacking.
  `map-eye` comes before `map` so that `dry_run_ends_after="map"` holds on both paths: a step skipped whole ends
  `done`, which is what the dry run's end reads (measured). The words, ASCII (FM-20):
  `SKIP_LOCK = "this stand's autofocus does not hold focus: the wells are scanned at the operator's focus"`,
  `SKIP_EYE = "this stand's autofocus holds focus: the wells are mapped under its lock"`.
  **D29 amended**: `focus-map` and `map` are `dataclasses.replace(<PLATE_TO_NIS's step>, skip_when=...)`; their
  `actions` and `closed` are `PLATE_TO_NIS`'s very objects (a test pins them with `is`), and the five other shared
  steps are the objects themselves. `map-eye`'s `scan-plan` is the `Run` object of `PLATE_TO_NIS`'s `map`, found by
  its plugin's name, so that the map's fields are the same on both paths. `PLATE_TO_NIS` does not change.
  - Not chosen: *a recipe of its own for the Zeiss*: the owner's rule is the same tools on every stand, and the
    operator would choose between two titles that say the same thing.
  - Not chosen: *the one-shot path inside `PLATE_TO_NIS`'s steps*: it would change `plate-to-nis`, whose later
    steps read locked frames (m5 §30.12's wells left out), for a stand it is refused on anyway.
- **D39. `focus-eye`**: `GoTo()` to the first well clicked, then the question
  `ASK_FOCUS_EYE = AskTemplate("Focus on the cells in {well} at {map}", ("find the cells with Live and the Z buttons",),
  "smc scans the wells at this focus.")`. Its key is `focus-eye`, so the tool draws its focus screen with the hint
  and **without** *Lock the autofocus* (`shows_the_lock` is true for `focus-map` and the planes' questions only).
  `refuse_when` refuses an answer, on facts read at the click (FM-169), in a real run while the stand is not
  connected or the turret reads another objective than the map's:
  `FOCUS_NOT_AT_THE_MAP = "{why}: focus on the cells in {well} at {map}, then go on"`, `why` being `the stand is not
  connected` or `the turret reads {now}, not {map}`; a dry run refuses nothing. The step's check is `None` (the
  answer is the check, as `focus-map`'s).
- **D40. `map-eye`**: the turn back to the map objective first (in place, it turns nothing), so that a restart
  after anything left another objective in place scans at the map's; then `map`'s `scan-plan` and the scan with
  `autofocus=off`, in a real run and a dry run alike (on a one-shot autofocus the scan uses none in either mode;
  measured in both). Closed when `facts.unusable("scan")` is `None` and, in a real run, the `scan` record's
  result names the map objective; otherwise `MAP_EYE_AGAIN = "the wells were not scanned at {map}: press Try
  again to scan them again"` (the scan is `rerun_unless_closed`, m5 §28.10 D21). The page's kept focus map is not
  written (no locked frame, FM-154) and nothing on this path reads it: the marks read the document's last `scan`
  and its mosaics, and a mark's Z is the Z read back with its field, which `focus="none"` does not make unreliable
  (no autofocus moved it).
- **D41. The needs.** `PLATE_TO_TIMELAPSE.needs = (MAP_OBJECTIVE, HOLDER_CENTRE)`: `AUTOFOCUS_HOLDS` goes and no
  need replaces it, since the eye's path needs no autofocus. m5 §35 D2 is amended so. `demo-zeiss` runs the recipe;
  `zeiss-observer7` is refused before its first step for its holder only (`LACK_HOLDER_CENTRE`, #1038), with
  `--no-stand` and with the stand; `PLATE_TO_NIS` keeps its four needs and is refused on both. What else the
  recipe reads of the Zeiss's profile and it lacks is no lack: `[kept]` has defaults, no `[suggest.scan-plan]`
  scans whole wells, no `[suggest.timelapse]` runs the plugin's defaults (#1073's step).
- **D42. Version 2.** A timeline of version 1 is another recipe's (m5 §28.8 D15's rule), as for `PLATE_TO_NIS`. On a
  stand that holds focus, version 2 runs version 1's plugins, turns and asks in the same order, and stamps
  `focus-eye` and `map-eye` `done` with `not needed: SKIP_EYE`.
- **D43. The January checklist** (`docs/hardware/zeiss-observer7.md`, *Not verified, for the next visit*): a turn
  with nothing on the stage before smc starts (Z's frame, #968: otherwise the drive to a mark is refused); the
  focus by eye at the 5x on the tool's Live in the first well, then both wells' mosaics read sharp (D37's two
  assumptions; if not, the visit notes which, and one DF2 shot per well is the follow-up); the wells' scan timed
  (`scripts/dev/recipe_times.py` gives `map-eye` its scan line); a click on a mark lands the embryo in the field.
- **D44. The walk and the photographs.** `tests/test_recipe_timelapse_demo.py` walks `demo-zeiss` with the page's
  own calls from Connect to two whole wells (a preset `scan-plan = ["coverage=1.0"]`), a mark by a click on each
  well's mosaic (`click_mark`) and a drive to one (`goto_mark`), in place of the refusal test; `tests/test_cli_recipes.py`
  says `plate-to-timelapse` passes on `demo-zeiss`. `/ui-check` reaches `tool-marks` on `demo-zeiss` (its walk
  presses no lock and confirms no plane on a `ONE_SHOT_STANDS` stand) and adds `tool-mark-driven` after it on
  both sample stands: Drive on, a click on a mark, the line that says the stage went there. `demo-zeiss`'s states
  keep its profile's `coverage=0.09`: the PNGs are read for the page, not the image (m1 §8).

#### 4.3.3 Failure modes

FM-14 (the first ask's turns are the same on both paths: `map-eye` turns to the map objective only), FM-20 (ASCII
words), FM-154 (no focus map is kept from frames that were not locked; a mark's Z is a read-back Z), FM-166 (a
scan with no frame fails, so the step does not close on it), FM-169 (the focus answer refused on facts read at
the click), FM-236 and FM-300 (a stopped scan continued from its checkpoint, one the step made and its check
refused scanned again, one from before the step not taken), FM-297 (the guard that judges a restarted step
reads `map-eye`'s skip as the run does), FM-353 (nothing stamped by a refusal).

#### 4.3.4 What this does not do

No DF2 shot by the recipe (D37); no change of `PLATE_TO_NIS`, of the `scan` plugin or of the layer; no time-lapse
step made good at the Zeiss (#1073, and DF2 per position is #559); no embryo proposed (#1068); no plate position
for a stand whose XY restarts (#1038); no rows toward +Y in the demo (#1069).

### 4.4 Version 3: the objects proposed, corrected, visited and ticked (#1068)

Fixed by #1068's plan (design session, 2026-12-21). The January visit at the Zeiss is to confirm "on the complete
scan of the well, the position of the embryos; the user sees them and goes from one to the other to select which
ones to image" (#1054). No embryo detector exists (#864 is the analysis track's, at its own pace, and is not waited
for); the owner: "they are quite big, so we should see them very easily". Version 3 proposes the objects with the
existing `dark-objects` detection, called by its name, on each well's mosaic, and turns the marks screen into a
review: the stage goes from one object to the next, the operator ticks the ones to image. The owner's two notes of
2026-12-16 on #1068 (a review mode at the keyboard; a sheet of thumbnails) are placed in D52 and D53. **Merging this
section decides it.**

#### 4.4.1 What was measured

On Zeiss session 2's 8 x 8 brightfield grid of B4 at the 5x (`local/surveys/zeiss-observer7/session2/well1/`, the
frames of the replay #865; session 1 took no frame), 2026-12-21, `main` `b3aa71c`, the camera of
`replay-zeiss-2026-12-10.toml` (2.127 µm a pixel, -177.6°, mirrored, through `replay_stand.survey_matrix`):

- **The 64 frames stitched into one picture of the well at 10 µm a pixel** (1656 x 1656, each pixel the mean of the
  frames over it) show **6 hatched larvae** (2 dpf, about 3 mm long, heads of about 400 µm), counted by eye on that
  picture by the design session; the session's notes say "about 5" at the stand and "about 7, overlaps counted
  twice" on the contact sheet.
- **`contrast_and_objects` of `dark_objects.py` on that picture** with `background_sigma_um=500`,
  `smooth_sigma_um=20`, `min_area_um2=20000`, `min_contrast=0.15` (the other three at their defaults), the objects
  kept whose diameter at half depth lies in 150 to 1000 µm and whose centre lies inside the well (radius 7826 µm,
  #1040's fit), and of two objects closer than 700 µm the larger kept: **6 proposals, 6 of 6 larvae found, no
  proposal that is not a larva**, in 1.25 s on the laptop. Each proposal is the darkest part of a head (an eye or
  the yolk): the part of a 3 mm larva that a 10x field (about 1.3 mm) is to hold.
- Without the band and the well: two more objects, the darker vignetted corner of the stitched frames (5570 µm)
  and the black outside the well (1908 µm). Without the 700 µm merge: two larvae proposed twice (their eye and
  their yolk, 450 and 620 µm apart).
- The same on the picture made 8-bit as the page holds it (stretched to the 99.5th percentile): 6 of 6, one
  proposal on a yolk 690 µm from its eye's; the float picture is the plugin's (D46).
- **Per frame** (the `cells` stage's way, then merged on the stage): with a 500 µm background the detection took
  more than 5 s a frame on the laptop and was stopped after 12 minutes for 128 frame passes; and a larva is cut by
  the frames' edges. Not chosen (D45).
- `demo-zeiss` draws no object larger than `cell_radius_um <= 50` µm, all bright: nothing for a proposal (D50).

#### 4.4.2 Decisions

- **D45. The proposal is the plugin `well-objects`, run by the recipe after the map.** It rebuilds each scanned
  well's picture from the map's `scan` frames (the arithmetic of `smc.data.draw`: `canvas_of(well,
  PICTURE_MAX_PX)`, `place_frame`, the frames' mean where they overlap, the pixels no frame covers marked) and
  finds the dark objects on it with `smc.selection.dark_objects.contrast_and_objects`, the detection the `cells`
  stage's `dark-objects` runs per frame. ADR-0010 holds: the stand calls the detection by its name and gives it
  parameters; nothing under `src/smc/selection/` changes. A plugin, so that the name and the parameters are a
  stage record (`params` as typed, the result's `detector` with every default resolved), a re-run follows its
  `scan` like every reader (FM-300), and `smc run well-objects --offline --run-doc <doc>` runs it on a recorded
  scan.
  - Not chosen: *the `cells` stage with `detector=dark-objects`* (per frame): more than 5 s a frame at the 5x with a
    background wide enough for an embryo, and objects cut by the frames' edges (§4.4.1).
  - Not chosen: *the page's own mosaic, in the session*: the session's picture is 8-bit and exists only while a
    page holds it; a plugin reads the frames and leaves a record.
  - Not chosen: *a selector* (`route`'s contract, algorithms §5): a `Choice` is an imaging field with its checks
    (`fields_per_well`, no overlap), not an object; no selector finds objects of this size today, and making one is
    the analysis track's (#864, which states it will come through that contract: its wiring issue then gives
    `well-objects` a second `detector` name, or replaces the step).
- **D46. The plugin.**

  ```python
  # smc/plugins/well_objects/find.py (pure: no hardware, no file)
  # the page's MOSAIC_MAX_PX, pinned by a test
  PICTURE_MAX_PX: Final = 2000


  @dataclass(frozen=True)
  class WellPictureF:
      pixels: npt.NDArray[np.float32]  # the frames' mean; 0 where none
      imaged: npt.NDArray[np.bool_]  # a frame covers the pixel
      canvas: Canvas  # smc.data.draw's


  def well_picture(
      frames: Sequence[tuple[npt.NDArray[Any], float, float]],
      *,
      well: WellGeometry,
      matrix_um_per_px: Matrix2,
      max_px: int = PICTURE_MAX_PX,
  ) -> WellPictureF: ...
  def find_objects(
      picture: WellPictureF, *, well: WellGeometry, params: WellObjectsParams
  ) -> tuple[WellObject, ...]: ...


  # smc/plugins/slots/well_objects.py
  class WellObject(SlotValue):
      well: str
      x_um: float
      y_um: float
      diameter_um: float  # at half depth (dark_objects' rule)
      depth: float  # how much darker than its background, (0, 1]


  class WellObjectsResult(PluginResult):
      # route's model: name "dark-objects", the validated DarkObjectParams
      detector: AlgorithmUse
      objective: str  # the scan's
      wells: tuple[str, ...]  # the scan's wells, in its order
      # well by well in that order; in a well, deepest first
      objects: tuple[WellObject, ...]
      # a frame not read, a well with no frame, a dry run: in words
      notes: tuple[str, ...] = ()


  # smc/plugins/well_objects/plugin.py; §4.4.1's values
  EMBRYO_DETECTION: Final = {
      "background_sigma_um": 500.0,
      "smooth_sigma_um": 20.0,
      "min_area_um2": 20000.0,
      "min_contrast": 0.15,
  }


  class WellObjectsParams(PluginParams):
      detector: Literal["dark-objects"] = "dark-objects"
      # validated against DarkObjectParams
      detector_params: dict[str, JsonValue] = EMBRYO_DETECTION
      min_diameter_um: float = 150.0  # gt 0
      max_diameter_um: float = 1000.0  # gt min_diameter_um
      merge_um: float = 700.0  # ge 0: of two objects closer, the deeper kept
      # ge 0: a centre this close to the wall, or past it, is left out
      wall_margin_um: float = 300.0
      max_per_well: int = 24  # [1, 48]: the deepest kept
  ```

  `requires = ()`, `provides = "well-objects"`, `reads = ("scan",)`; it reads the frames through
  `smc.data.load_scan(ctx.run_doc)` and the scan-plan's plate for each well's geometry (`well_geometry`). Before the detection the
  pixels no frame covers are set to the median of the imaged ones, and an object whose centre is on such a pixel is
  left out: an unimaged gap is not a dark object (a map at `coverage < 1` leaves gaps). A frame that cannot be
  read leaves its pixels unimaged and its problem in `notes`; a well with no frame read is in `wells`
  with no object. A dry run reads no frame: the result has no object and its note says `dry run: no frame to look
  at`. No `ctx.wait_s`, nothing moves; STOP is checked between wells (FM-310).
- **D47. The record carries the marks' proposal; the session writes the marks.** D26's one writer stays: a new
  `Run` field `proposes_marks: bool = False` (`smc.recipes.shape`) makes the session, when that run ends `done` in a
  real run, write the record's objects as marks, under its document lock with a fresh read, as its own write (no
  busy refusal: the activity is this run's). `RunDocument.marks_proposed_from: str | None = None` (left out when
  `None`) names the `well-objects` attempt so written. The rule, pure, `smc.ui.marks.adopt_proposals(marks, given,
  objects, *, frames, fields, merge_um) -> tuple[tuple[Mark, ...], dict[str, int]]`: the marks with `proposed` and
  not `ticked` are dropped (an older proposal nobody chose); each object, in the record's order, becomes a mark
  `proposed=True`, `ticked=False`, named by `next_mark_name`, with its field's Z (D24), unless a mark kept lies
  within `merge_um` of it in its well or it lies on no field with a Z. A mark placed or ticked by the operator is
  never dropped by a proposal.
- **D48. The marks gain two fields.** `Mark.ticked: bool = True` and `Mark.proposed: bool = False`. A mark placed
  by a click is ticked (version 2's behaviour); a proposed one waits for the operator's tick. A document written by
  version 2 reads with both defaults, so its marks stay the time-lapse's positions; an older smc refuses a document
  with the new fields (`extra="forbid"`, FM-107, intended). `MAX_MARKS` (48, the time-lapse's cap) counts the
  **ticked** marks: the 49th tick, and a click that would place a 49th ticked mark, are refused with
  `TOO_MANY_MARKS`.
- **D49. Version 3's steps.** Version 2's thirteen, and `proposals` between `map` and `marks` (*`ASK_MARKS`' first line amended
  by §4.6 D71*):

  | # | Key | Title | Actions | Closed when |
  |---|---|---|---|---|
  | 12 | `proposals` | `The objects found at {map}` | `Run("well-objects", rerun_unless_closed=True, proposes_marks=True)` | `facts.unusable("well-objects")` is `None` and, in a real run, `marks_proposed_from` is that record's attempt; else `PROPOSALS_AGAIN = "the objects found were not written as marks: press Try again"` |
  | 13 | `marks` | `The objects to image` | `Ask(MARKS_ASK, ...)`, version 3's words | a ticked mark: else `NO_TICK` |
  | 14 | `timelapse` | version 1's | `positions` from the **ticked** marks, in D51's order | |

  No pairs from the recipe: the plugin's defaults are §4.4.1's, and a stand tunes them in `[suggest.well-objects]`
  (`own_pairs_only` stays `False`). `dry_run_ends_after="map"` holds: a dry run ends before `proposals`. Words,
  ASCII (FM-20): `ASK_MARKS = AskTemplate("Choose the objects to image", ("the objects found are circled on each
  well's mosaic and shown below it", "Next and Previous take the stage to each in turn; tick the ones to image", "a
  click on the mosaic adds an object, a click on a circle removes it"))`; `NO_TICK = "tick at least one object to
  image"` (it replaces `NO_MARK` in `marks`, the time-lapse's refusal and the tool's blocked button);
  `LABEL_MARKED = "Chosen: go on"`; `MARKS_HINT = "Tick the objects to image: a click on the mosaic adds one, a
  click on a circle removes it."`. The version is 3; a version 2 timeline is another recipe's (D42's rule).
- **D50. `demo-zeiss`'s plate holds embryos.** `SampleSection` gains `embryos_per_well: int = 0` ([0, 10]),
  `embryo_radius_um: float = 350.0` ((0, 1000]) and `embryo_intensity: float = -2500.0` (dark on the well's 3000).
  `sample_stand.scatter_embryos(section, *, mirrored) -> tuple[Blob, ...]`: per well, row by row, centres uniform
  over the disc of 0.6 times the well's radius, at least `3 * embryo_radius_um` apart (up to 100 draws per
  embryo, then fewer), from `default_rng(section.seed + 1)` so that the cells' stream and positions do not change;
  `sample_of` adds them to the cells. `profiles/demo-zeiss.toml` sets `embryos_per_well = 3` with its `why`; no
  other profile changes. A blob of radius 350 µm has a width at half depth of about 410 µm, inside D46's band.
  m1 §8's `SampleSection` lists the three fields.
- **D51. The order the page shows is the time-lapse's.** `smc.run.document.ordered_marks(marks: Sequence[Mark])
  -> tuple[Mark, ...]`: by well in the plate's order (the row's letters, then the column's number: `A2` before
  `A10` before `B1`), in a well by the mark's number. The sheet (D53) and Next and Previous follow it, and
  `_timelapse_pairs` gives the ticked ones in it: one function that the recipe and the page both import, so that
  the two orders cannot part. Version 2 gave the marks in the order they were placed.
- **D52. Visited by Next and Previous.** (*Amended by §4.6: the keys, one row with Drive, one status line.*)
  On the marks screen, beside Drive: buttons `Previous` and `Next`, and a
  line `MARK_AT = "{name}: {i} of {n}, {state}"` (`state` is `to image` or `not to image`). Next goes to the
  mark after the current one in D51's order (the first when none is current), Previous to the one before; at an
  end, nothing moves and the line says `LAST_MARK = "{name} is the last one"` or `FIRST_MARK = "{name} is the first
  one"`. A visit is `PlatePage.goto_mark(name)` (D25: XY, then the mark's Z), the well shown becomes the mark's,
  and the mark becomes the current one (`PlatePage.current_mark() -> str | None`, the page's, not the document's).
  A visit refused (Live, an activity) says why in the line, as Drive's does, and the current mark does not change.
  (*Completed by §4.7 D79: a visit that started and ended without moving XY gives the current mark back.*)
  The keyboard of the owner's note is a follow-up after #1074, which builds `smc.ui.keys.KeyListener` (m5 §36
  D9): `N` and `P` as Next and Previous, `Space` is not used (a focused button takes it); one owner per step.
- **D53. The sheet of thumbnails.** (*Its place and its scroll amended by §4.6 D64: the left column.*)
  Under the well's mosaic, a `pn.FlexBox` of one card per mark, in D51's order:
  the crop of the well's picture centred on the mark (`smc.ui.marks.thumbnail(grey, canvas, flips, x_um, y_um,
  *, side_um=THUMB_SIDE_UM, out_px=THUMB_PX) -> NDArray[uint8]`, `THUMB_SIDE_UM = 1600` (a 10x field at the Zeiss
  is about 1300 µm), `THUMB_PX = 120`, black past the picture's edge, drawn with the map's flips), the checkbox
  `"{name}: image it"` bound to `ticked`, and the button `Go to {name}` (a visit, D52). The current card has the
  CSS class `smc-current` (a 3 px border in `MARK_SPOT_COLOUR`). The sheet is rebuilt when the marks' names, ticks
  or the current mark change, and a card's PNG is kept by `(name, picture identity)`. On the mosaic, a ticked mark
  is drawn in `MARK_SPOT_COLOUR`, an unticked one in `MARK_UNTICKED_COLOUR = "#ffb000"`, the current one's name in
  brackets. Over the sheet: `TICKED_LINE = "{k} of {n} ticked: the time-lapse images them in this order"`. A tick
  is `PlatePage.tick_mark(name, ticked) -> str` and `StandSession.tick_mark(name, ticked) -> str` (D26's writer and
  refusals; lines `"{name} will be imaged"`, `"{name} will not be imaged"`). The hover that lights a thumbnail's
  mark (the owner's note) is not built: the current mark, lit on both, answers it on a click.
- **D54. `/ui-check`.** A preset `profiles/presets/zeiss-embryos.toml` (`stand = "demo-zeiss"`, `plate =
  "24-well"`, `wells = "B2,B3"`, `[params] scan-plan = ["coverage=1.0"]`) is chosen by the tool walk on
  `demo-zeiss`, so that both wells are scanned whole (14 s measured for 328 fields, §4.3.1) and their embryos are on
  the mosaics; the walk test of §4.3 D44 loads the same preset in place of writing its own. On `demo-zeiss`,
  `tool-marks` is photographed with the proposals as found, then the act ticks the first card of each well;
  `tool-mark-visited` (new, after `tool-marks`, before `tool-mark-driven`) presses Next once: readings the `MARK_AT`
  line, `TICKED_LINE` and the stage's XY; regions the mosaic, the sheet and the Next row. On `demo-sample` (no
  embryo) the same states show the hand marks, the sheet of those, and a visit.

#### 4.4.3 Failure modes

FM-20 (ASCII words), FM-24 (frame paths run-relative, read through `smc.data`), FM-98 (a frame's read error kept as
text in the notes), FM-107 (an older smc refuses the new fields), FM-115 (the marks written atomically), FM-145 (no
file read in a tick: the thumbnails come from the picture in memory), FM-151 and FM-169 (a tick, a visit and a
removal read the marks again on the server; a removed mark's card does nothing), FM-161 (the sheet's buttons and
checkboxes proved through a served session, `/ui-check`, not only by direct calls), FM-166 (a scan with no frame
read proposes nothing and says so), FM-236 and FM-300 (a `well-objects` record of an older `scan` is not read; the
step runs again), FM-310 (STOP between wells), FM-353 (a refusal stamps nothing).

#### 4.4.4 What this does not do

No change under `src/smc/selection/`, of `PLATE_TO_NIS`, of the `scan` or `cells` plugins or of the layer; no
embryo detector of its own (#864); no orientation of a larva or a box as the tracker's ROI (#32, #864's
bounding box); no keys (D52, after #1074); no hover between the sheet and the mosaic (D53); no proposal in a dry
run; nothing at the Zeiss (the January checklist adds one line: on a plate with embryos, the proposals counted
against the eye's, D43's list).

### 4.5 Version 4: at a stand whose XY restarts, the operator shows smc one well (#1153)

Fixed by `/plan 1153` (2026-12-23). **Merging this section is the owner's choice of the form** (D55).

#### 4.5.1 What is known

- XY at the Zeiss is counted from where the stage stands at power-on (session 3, #1036 F8, #1038), so
  `[holder] plate_centre_xy_um` cannot be written, and the recipe is refused before its first step. XY survives
  a restart of the MTB service. smc has no read that tells a power-on: #1038's `GetMeasurementOrigin` and
  reference run wait for the stand.
- Measured on `demo-zeiss-rough` (2026-12-23, `e178974`, `plate-walls` with no `refs`, a 24-well plate, the
  holder's centre computed from the stage's position in a named well):

  | the stage stands | named | result |
  |---|---|---|
  | 0; (1, 0); (2, 2); (3, 0); (3, 3) mm from B2's centre | B2 | registered to 0.02 µm from A1, D6 and A5 |
  | (3.8, 0) and (4.5, 0) mm from it | B2 | refused, no well measured |
  | at B2 | B3, B1 or C3 | refused, one well measured of the two needed |
  | at B2 | **A2** | **`done`, one row wrong**, from A1 and C6 |
  | at B2 | **C2** | **`done`, one row wrong**, from D1 and B6 |

  So a well centred by eye to 3 mm is enough, and **a well misnamed by a row registers with no refusal**: a
  whole pitch leaves no residual, and the wells that fall off the plate are passed over (`spare_wells`).
- With the centre so found 1.7 mm off, the shipped rough stand's three presses reach the marks (measured). At
  the plate's question, `PlatePage.jog_xy` brings the stage from the origin to B2 in four jogs (measured). The
  tool at `/` has Z buttons and no XY ones; the bench has them.

#### 4.5.2 Decisions

- **D55. The operator brings one well under the objective and says so; smc finds the walls from there.** One
  question per plate, about a minute, no file, no console, and nothing to know of power-ons.
  - Not chosen: *an origin given to the stage* (a reference run, or a position after each power-on): not known to
    exist at this stand (#1038), and a homing run moves the stage over its whole travel. If #1038 finds one, the
    profile's key goes and the holder's centre is written: D55's step is then skipped, with nothing to undo.
  - Not chosen: *a holder position measured once per power-on and kept*: the next plate would ask nothing, but
    smc cannot tell that the stand was switched off since, so a kept value is the silent error of #1038 again. It
    saves one question a plate, and can be added once #1038 gives a read of the power-on.
- **D56. `[holder] xy_restarts_at_power_on: bool = False`** says it. `zeiss-observer7.toml` and
  `demo-zeiss-rough.toml` set it `true`. `HolderSection.fixed_centre_um` is `plate_centre_xy_um`, or `None` when
  the key is true; **nothing outside `smc/hardware/profile.py` reads `plate_centre_xy_um`** (a test reads the
  source). A profile that has both loads, and `smc doctor` says `[holder] plate_centre_xy_um is not used: this
  stand's XY restarts at each power-on`: the rough stand keeps its (0, 0), written before the power-on, as the
  trap it is.
- **D57. The place found lives on the facade, and dies with the connection.** `Microscope.place_plate_um(x_um,
  y_um)` keeps the grid's centre in memory; `Microscope.plate_centre_um` is that, else
  `profile.holder.fixed_centre_um`; `Microscope.opened_utc` is when it was built. `goto-well`, `plate-walls`,
  the page's estimate, the recipe's facts and `drive.recipe_stand_side` read `plate_centre_um` (the profile's
  `fixed_centre_um` while no stand is held). Nothing is written to a file, so no place found is ever read by
  another process, another day or another connection. A power-on breaks the connection (assumed: MTB's devices
  go), so the rule is wider than needed (a restart of smc asks again) and never narrower.
- **D58. The step `find-plate`**, the fourth: after `map-objective`, before `focus-map`. Title `The plate
  under the objective`. Actions: `Ask("find-plate", ASK_FIND_PLATE, refuse_when=...)`, then the new action
  `PlacePlate()` (`action_name`: `place-plate`). Skipped whole where the profile does not say the key, with
  `SKIP_FIND = "this stand's XY keeps its origin: the profile says where its holder puts a plate"`. Closed when `facts.holder_centre_um` is not `None`.
  - `ASK_FIND_PLATE = AskTemplate("Bring {well} under the objective", ("move the stage with the arrows, or with
    the stand's joystick, until the light goes through {well}", "with Live, bring the middle of {well} into the
    picture, to about 2 mm"), "This stand forgets where the plate is when it is switched off: smc finds the plate
    from {well}.")`; `{well}` is the first well clicked. `refuse_when`: in a real run, the stand is not connected
    or the turret is not at the map objective, in `focus-eye`'s form of words.
  - `PlacePlate` reads XY once on the worker, right after the answer, and computes the centre as the position
    minus the well's centre in `holder_estimate(plate, (0, 0), orientation, mirrored=...)`; then
    `place_plate_um`. It moves nothing, dry run included. Outcome: `place-plate: {well} is at ({x}, {y}) um`. A
    read that fails ends the step `failed` with the layer's words, and *Try again* reads again.
- **D59. A registration that did not see the whole plate is refused** (the table's two silent rows). On a stand
  whose XY restarts, `register` closes only when the wells measured (`PlateResult.refs`) include one of the first
  row, one of the last, one of the first column and one of the last: a plate shifted by a pitch has no such set.
  Otherwise: `smc found no well of {row D}: is the well you brought under the objective {well}? If not, press
  Start a new plate and show it again; if it is, look for a bubble or liquid at the walls there, then press Try
  again`. `register` is then `dataclasses.replace` of `PLATE_TO_NIS`'s, with this check, `rerun_unless_closed`
  (so that *Try again* measures) and `failed_words` that add `the well you brought under the objective must be
  {well}` to the plugin's; on every other stand the check and the words are today's. Accepted: a bubble at a
  corner whose spare is on another edge is refused too.
  **Amended by D73** (#1202): the refusal also withdraws the place and the `plate` record. **Amended by m5 §45 D6**
  (#1204): `failed_words` open with the question (`is the well you brought under the objective {well}? If not, press
  Start a new plate and show it again; if it is: ...`), and the plugin's words follow.
- **D60. What was measured before this connection is not used as current**, on a stand with D56's key, in a real
  run on a held stand:
  - **the recipe**: a press on a timeline whose `find-plate` ended `done` before `Microscope.opened_utc` is
    refused before anything is stamped or moved: `PLACE_LOST = "the stand was connected again since the plate was
    found: it may have been switched off, and the plate's place is not known any more. Press Start a new plate"`.
    A recipe that is over is not concerned;
  - **the page**: `StandSession._prepare` refuses, in the same terms, a tool that reads a slot in XY (every slot
    but `camera-calibration`, `objective-offsets`, `objective-shift` and `timings`) from a record finished before
    `opened_utc`, and `goto-point` when the document's `plate` record is;
  - **the console**: each command is a connection of its own, so a refusal would forbid `smc run` twice in a row.
    The runner logs a WARNING that names the record, its time and the stand's rule, and goes on.
  **Kept as written for January, its words and its reach amended by D74 and D75** (#1202).
- **D61. The need.** `PLATE_PLACE = Need("plate-place", False, LACK_HOLDER_CENTRE)` replaces `HOLDER_CENTRE` in
  this recipe: met by a centre, or by D56's key. `StandSide` gains `xy_restarts: bool = False`. `PLATE_TO_NIS`
  keeps `HOLDER_CENTRE` and has no `find-plate`; on such a stand its lack reads `no position of the plate holder:
  this stand's XY restarts at each power-on, and this recipe does not ask where the plate is`.
- **D62. The tool.** At `find-plate` the focus screen shows four XY arrows and a step (100, 1000, 5000 µm; 1000
  at first; none above `[safety] max_jog_um`), usable during *Live*, beside the Z buttons. They are named *Left*,
  *Right*, *Back* and *Front*, **where the view goes on the plate as the operator faces it**, from `[holder] right`
  and `back` (at the Zeiss *Right* is +X and *Back* is -Y); a stand that does not say its sides shows `X -`, `X +`,
  `Y -`, `Y +`. Each is `PlatePage.jog_xy`, with the layer's jog limit. *Start a new plate* is offered, beside the
  one button, on the `ended` screen of a stand with D56's key, and in place of it when the place is lost (D60).
  **Amended by D76** (#1202): a second click when a stopped tool could be continued.
- **D63. Version 4**, fifteen steps. On a stand that keeps its origin the turns, asks, plugins and their order are
  version 3's, and `find-plate` is stamped `done`, `not needed`.

#### 4.5.3 Failure modes

FM-14 (no turn is added), FM-19 (an XY that cannot be read places nothing), FM-20 (ASCII words), FM-169 (the
answer, the arrows and *Start a new plate* judged again on the server), FM-236 (a registration from before the
step is not the step's), FM-353 (a refusal stamps nothing), FM-357 (the rows' side comes from the profile), FM-361
(a position of one frame used in another); and, new, *a registration a whole pitch off that fits with no
residual* (D59).

#### 4.5.4 What this does not do

No detection of a power-on, no origin given to the stage and no read of `GetMeasurementOrigin` in XY (#1038, at the
stand); no `find-plate` in `PLATE_TO_NIS`; no XY soft limits at the Zeiss: `plate-walls` still walks to the far
corners with no travel checked, and its record says so. A stage moved by hand at power-on, or a plate moved on the
stage after the registration, is not seen.

#### 4.5.5 After a reconnection or a new plate, amended (#1202)

Fixed by `/plan 1202` (2026-12-27). **Merging this section is the owner's answer to D59, D60 and D62**, as the Point
of 2026-12-27 proposed them; the option not taken is under each.

Measured on `demo-zeiss-rough` at `ca6a601b`, D73 with a throwaway prototype of it:

- After D59's refusal (B2 shown, A2 named), with the place and the record withdrawn, the bench's *Go to* B2 is
  refused with `GOTO_UNPLACED_RESTARTS`, and *Try again* measures the walls again from the place given back, a new
  attempt with no new question. The other eight walks of that module pass unchanged.
- The question named B2, the selection was changed to C3 before *go on*: smc recorded `C3 is at` B2's place, one
  row and one column wrong.
- With marks from before a reconnection and a `plate` record made after it, *Go to a mark* is **not** refused by
  D60: only the doubt on Z stopped it, and a stand whose Z is absolute would drive.
- After a reconnection, `PLACE_LOST`, *Start a new plate* and the walk to the marks: 32 s, six marks.

- **D73 (D59 amended). What smc judged wrong is withdrawn, the place and the record.** When `register`'s check
  refuses on a missed edge, `Microscope.withdraw_plate_place()` puts the place aside (`plate_centre_um` is then
  `None` on such a stand) and the `plate` record judged is written `failed`, with `result=None` and the refusal as its
  `error`. So neither the bench, nor `goto-well`, nor a console reads either. The place first, then the record: a
  document that cannot be written leaves no wrong place in use.
  - *Try again* is the operator saying that the well was the right one: at `register`, before the facts are read,
    `Microscope.restore_plate_place()` gives the place back, for that measure. A second refusal withdraws it again.
    `place_plate_um` forgets what was put aside, and so does the end of the connection.
    **Amended by D89** (#1222): every end of that measure but `done` withdraws it again.
  - The step says it by a new last field, `Step.misplaced: Callable[[RecipeFacts], bool] | None = None`; only this
    recipe's `register` sets it. A registration that *failed* (too few wells) withdraws nothing: smc judged no place.
  - Not chosen: *keep both* (the bench drives one row off, with nothing on the screen that says so); *ask for the well
    again at Try again* (a bubble at an edge would cost the whole question again).
- **D74 (D60 kept). Tools that move nothing stay refused after a reconnection, for January**, and the words say what
  unblocks each case. The January visit reads what this costs: a tool refused there after a reconnection with no
  power-on is noted on #1038. Not chosen: *let them run* (their results feed a drive: a `route` made from an old scan
  is a list of old places with a new date). The words, all from "the stand was connected again since", never advise
  what does not unblock:
  - the slot is `plate`: register the plate again, or start a new plate on the operator's tool;
  - another slot: register the plate again and then run again each tool after it, up to the one that made the slot;
    or start a new plate;
  - a tool's own record: it cannot be continued; start a new plate, or register the plate again and choose its places
    again.
- **D75 (D60 completed). Two old places that passed are judged too.**
  - `goto-point` is judged on the `scan` record as on the `plate` record: a mark was placed on the scan's mosaic, so
    a plate registered again does not make it current.
  - A tool started afresh with the very places of its own record from before the connection is refused on the page
    and warned of on the console. It names the parameters that hold places in the class attribute `places_in`
    (`timelapse`: `("positions",)`), read with `getattr` as `reuses_from` is. Places typed from a note, equal to no
    record, carry no date: smc cannot judge them, and does not claim to.
  - A reference that is the profile's `[sample]`'s own is known, not measured, and has no age.
- **D76 (D62 amended). *Start a new plate* asks a second click only when a stopped or failed tool of this document
  could still be continued** (`reachable_checkpoint`) and the place is not lost: the first click says which tool
  stops there and starts nothing, a second within `CONFIRM_S` starts the plate. On the `ended` screen only: `done`
  has nothing to continue. Not chosen: *one click always* (a time-lapse of a night left by a click beside *Try
  again*); *two always* (the lost place's only way out would ask twice for nothing).
- **D77 (D58 completed). The well placed is the one the question named**, read from the latest `asked` event of
  `find-plate`, not the first well selected at the press. D59's words name that well too. With no such event, or a
  headline that is not the template's, the first well stands.
- **D78. A place is said to be where it came from.** `Microscope.plate_was_shown` is `True` while a place found on this
  connection is held. Every line that says "the holder's estimate" of such a place says "the well shown" instead. On
  a stand with D56's key the bench draws no cross, and names no well under the stage, on a map that nothing placed or
  whose registration is from before the connection, and the map's title says why. Other stands are unchanged.
- **Completed by #1222** (`/plan 1222`, 2026-12-31). **Merging D89 is the owner's answer to that issue's item 1**; D90 to
  D92 close holes in D73 and D75 and change no choice of the owner's. Measured on `demo-zeiss-rough` at `b5dd1e51`, B2
  under the objective and A2 named, the refusal, *Try again*, a STOP during the walls and *Resume*: on `main` the bench's
  *Go to* B2 drove to Y 6447 µm (B2 is at -13653 µm), saying `estimated from the well shown, not registered`; with a
  throwaway prototype of D89 it is refused with `GOTO_UNPLACED_RESTARTS`, nothing moves, and the next *Try again* measures.
- **D89 (D73 amended). A place given back at *Try again* is put aside again unless `register` ends `done`.** *Try again*
  says that the well was right for one measure. A STOP, a failure (too few wells included), a refusal, a fault or a run
  document that cannot be read leaves that measure without a verdict, and the last verdict was "wrong": the place is
  withdrawn before the activity ends, and the next *Try again* gives it back again, with no question. A place that was
  never judged wrong is kept through a STOP, as before. Not chosen: *leave it in use* (what D73's letter gives: the bench
  drives one row off after a STOP).
- **D90 (D75 completed). Which marks are from before.** The session reads the document's marks when it takes a stand: at
  Connect, and when it is built on an open one (`PlatePage(microscope, run_doc)`, a notebook). A page rebuilt on a stand
  that stayed open so refuses the marks made just before it: nothing dates them. A new run document holds no mark, so
  `new_run` empties the set, and a document that could not be read at Connect no longer refuses the marks of the plates
  after it.
- **D91 (D75 completed). A tool given the place of a mark from before is refused on the page**, in `MARK_PLACED_BEFORE`'s
  words: each place of the parameters `places_in` names is compared, X and Y, with the marks of the document. No date is
  added to `Mark`: an older smc would refuse the document (FM-107), and the page does not need it. The console does not
  judge it: every command is a connection of its own, so there every mark would be from before.
- **D92 (D73 completed). A registration judged wrong whose record cannot be written is not used by the page.** The session
  keeps the `failed` record in memory, answers every read of the document with it, and writes it before the next tool
  runs; while it still cannot, the tool is refused with the document's words. So the bench's *Go to* is refused, not
  advised against. Another process reads the file, and sees the old record until then.

### 4.6 The objects chosen on the large mosaic, with the editor's keys (#1144)

Fixed by #1144's plan (design session, 2026-12-24), from F10 and F15 of the newcomer's walk (#1072) and the owner's idea of
2026-12-16 (a review mode at the keyboard). It amends §4.4 D49, D52, D53 and D54 above, [m5](m5-web-ui.md) §36 D9 and, for
one line of `ASK_MARKS`, m5 §30.15 D101. **Merging this section decides it.** Read first the key map and what `D` does not do (D66).
It changes no recipe step, no plugin, no file of a run folder, nothing under the layer and nothing under `src/smc/selection/`.

#### 4.6.1 What was measured (2026-12-24, planning #1144)

On `main` `9e383ac6`, Panel 1.12.0, macOS, Chromium headless: `/ui-check` on `demo-zeiss` and `demo-sample`, then throwaway
prototypes, reverted. Figures are px from the window's top at 1280 wide.

- **Today** the well's mosaic is 390 px high at 800 and 360 px at 620 (`SHEET_ROOM_PX` 260 comes off the picture for the sheet
  under it), the sheet runs under the window on `demo-zeiss`, and the well select reads `B3, B2`.
- **Panel's `max_height` with `scroll=True` does not bound a column**: it resolves to `min(300px, 100%)`, and a column of 48 cards
  was 2150 px high. A `max-height` and `overflow-y: auto` in `styles` bounds it to 300.
- **With the sheet in the left column** (Drive, Previous and Next on one row, a keys line, one status line) the picture is 650 px
  at 800 and 470 px at 620; the first card is at y 386 to 585, inside both windows.
- **A window resized from 800 to 620 keeps the picture's ranges** and cuts the well at the bottom; a page loaded at 620 draws it
  whole. Today's behaviour for every picture of the tool; the stand's window is 620 from its start.
- **The keys and the focus.** After a mouse click on a card's checkbox a key was not sent: the listener takes every `INPUT` for a
  field that takes text. With the rule of D68, `n` is sent from a focused checkbox and a focused select (the select's value does
  not change), an arrow is not sent from a select, and nothing is sent from a number field.

#### 4.6.2 Decisions

- **D64. The sheet stands in the left column** (*amended by §4.8 D80: it brings the current card into view*), under the marks screen's controls and over the two maps; nothing but *Live* and
  *End Live* is under the mosaic. The mosaic's box is the fit rule's alone (`calc(100vh - FRAME_BELOW_PX)`), and
  `ImageView.make_room_for_sheet` and `sheet_room_px` are removed: they had no other user. The sheet's box (the ticked line and
  the cards) scrolls on its own: `styles` `max-height: max(250px, calc(100vh - 380px))` and `overflow-y: auto`, never Panel's
  `max_height` with `scroll`. The maps stay last (m5 §30 D24), under the window when the sheet is long.
- **D65. The controls on one row**: *Drive*, `Previous (P)`, `Next (N)`, the editor's two labels (`field_editor.PREVIOUS_LABEL`,
  `NEXT_LABEL`; the marks screen's own two constants go). Under it `MARK_KEYS_LINE = "Keys: N next, P previous, K keep, D drop,
  Esc leave the review"`, then the status line (D69). `MARKS_HINT` is removed: the request card says the same two clicks.
- **D66. One key map for the marks screen** (*amended by §4.8 D81: `K`/`D` with none current, a press during a drive*) (`MARK_KEYS`, `smc.ui.marks`), read as m5 §36 D9 reads the editor's (letters without
  their case, no modifier, no repeat, no `Space`, no `Enter`):

  | Key | Action |
  |---|---|
  | `N`, `PageDown` | the next object: the stage goes there, as *Next* |
  | `P`, `PageUp` | the previous object |
  | `K` | keep: the current object is ticked |
  | `D`, `Delete` | drop: the current object is unticked |
  | `Escape` | leave the review: no object is current, *Drive* goes off, nothing moves |

  `K` and `D` move nothing and do not go on to the next object. **`D` never removes a mark**: a click on its circle does, as
  today. A second `K` or `D` changes nothing. With no current object, `K` and `D` change nothing and the line says `press N to go
  to the first object`. #1131 asked for `K` as a toggle; `K` and `D` replace it, so that a key pressed twice cannot undo itself.
  **A key while a visit runs** (`goto-point`) is dropped, not queued, and the line says `Still going to {name}` (m5 §36 D9's
  `BUSY`); the two buttons say the same. `Escape` is not dropped. While Live goes, `N` and `P` are refused as *Next* is, in the
  words `... press End Live, then go to it again` (they said "click the mark again").
- **D67. The choice screen's wells** (`WELL_KEYS`, `smc.ui.well_choice`): with the editor closed, `N` / `PageDown` and `P` /
  `PageUp` show the next and the previous well of the well select, in its order; at an end nothing changes, as the editor's
  `N` at its last field. Nothing moves. `CHOICE_KEYS_LINE = "Keys: N next well, P previous well"` stands in the choice's column
  when the select has two wells or more. The done screen has no key.
- **D68. What keeps a key.** A field that takes text (an `INPUT` that is not a checkbox, a `TEXTAREA`, an editable element) keeps
  every key. A focused `SELECT` keeps the keys whose name is longer than one character (the arrows, `Escape`, `PageUp`,
  `PageDown`, `Delete`), which are its own; a letter goes to smc. A focused checkbox or button keeps none. One listener a view
  (m5 §36 D9); the server acts by the screen it reads then (FM-169): the editor, the choice, the marks, else nothing.
- **D69. One status line** (*amended by §4.8 D81: the standing line's cases, and when an action's words go*) under the controls, `mark_note`; `mark_at_line` and `marks_line` are removed (the list of a well's
  marks is the circles and the cards). It says, first of these that there is:
  1. the last action's words (`Going to B2_1`, `Still going to ...`, `B2_1 is the last one`, `B2_1 will not be imaged`, a click's
     line, a refusal);
  2. with a current object, `MARK_AT` (`B2_1: 1 of 6, to image`);
  3. with marks and none current, `press N to go to the first object`;
  4. with no mark, `NO_MARK_TO_VISIT`.
  A drive that ends `done` clears the words, so that the line says where the stage is: **no `assumed: ...` in the tool** (the
  run's record and the log keep it, and the strip says the autofocus is off). A drive that ends otherwise says `{name} was not
  reached: {why}`, `{why}` the run's own words without their title.
- **D70. The well select of the marks screen lists the wells in plate order** (*amended by §4.8 D82: the well shown*), the sheet's and `N`'s (D51), by
  `smc.run.document.well_sort_key`, made public. The choice screen's select keeps the route's order.
- **D71. `ASK_MARKS`' first line** reads `the objects found, if any, are circled on each well's mosaic, each with a card`: the
  cards are not under the mosaic any more, and on a well where nothing was found the old line said circles that are not there.
  The words change, the recipe's version does not.
- **D72. `/ui-check`** gains four states on the third server, 43 to 47: `tool-lapse-focus` (the time-lapse recipe's focus
  question as it opens: on `demo-zeiss` the focus by eye) and `tool-lapse-going` (its scan going, read from the page's progress
  line), both before `tool-marks`; `tool-marks-620` (the window at 1280 x 620 and **the page loaded again**, so that the picture
  is drawn for that height, then back to 800 and loaded again) after it; `tool-mark-keys` after `tool-mark-visited` (with a
  card's checkbox focused: `N`, `K`, `D`, each waited for on the status line). `tool-mark-driven` presses `Escape` first.

#### 4.6.3 Interface

```python
# smc/ui/marks.py (additive, pure; MARK_AT, MARK_TO_IMAGE, MARK_NOT_TO_IMAGE and NO_MARK_TO_VISIT move here)
MARK_KEYS: Final[Mapping[str, str]]  # key -> next, previous, keep, drop, leave


def mark_standing_line(marks: Sequence[Mark], current: str | None) -> str: ...
# "" when the drive ended done; else "<name> was not reached: <why>"
def drive_end_words(name: str, outcome: str | None, *, title: str) -> str: ...


# smc/ui/well_choice.py
WELL_KEYS: Final[Mapping[str, str]]  # key -> next, previous


# smc/ui/controller.py: PlatePage
def clear_current_mark(self) -> None: ...


# smc/run/document.py
def well_sort_key(well: str) -> tuple[int, str, int, str]: ...  # was _well_sort_key
```

`ToolView`'s one `KeyListener` gets the union of `EDIT_KEYS`, `MARK_KEYS` and `WELL_KEYS`.

#### 4.6.4 What this does not do

- No hover between a card and its circle (D53 stands), no arrow on the marks screen, no wrap at an end, no `L` on the
  marks screen (#1144 names no key for Live), and no change of the choice select's order.
- No reframing of a picture when the window is resized: today's behaviour, and the stand's window is fixed.
- #1131 is covered whole by D65, D66 and D72; nothing is left of it.

**Not verified (for the owner, at the rehearsal of #1071)**: the keys on the stand's browser on Windows, and the sheet's scroll
with the number of embryos of a real plate.

### 4.7 A visit that did not get there (#1172)

Fixed by #1172's plan (design session, 2026-12-27), from the review of #1170. It completes §4.4 D52 and D53, which spoke only of a
visit that did not start. **Merging this section is the owner's choice** of what a failed visit leaves current. It changes no
recipe step, no plugin, no file of a run folder and nothing under the layer.

Measured 2026-12-27 on `demo-zeiss-rough` without the XY restart, `main` `50d1687e`: a visit to `B2_1` (goes in XY), a Z jog of
20 µm, a visit to `B2_2`, refused with the stage unmoved: `current_mark()` answers `B2_2`, and the next *Next* goes on from there,
so that `B2_2` is passed over, never seen.

- **D79. A visit that moved nothing gives the current mark back.** A visit (*Next*, *Previous*, a card's *Go to*, *Drive*'s
  tap) that ends other than `done`, with the stage's XY reading where it read before the drive (within 1 µm, assumed), leaves
  current the mark that was current before the click, none when none was. A visit that ends other than `done` after XY moved
  keeps the new mark, as today: the stage is over it, or between it and the last one.

  | How the drive ended | XY | Current mark |
  |---|---|---|
  | refused before it started (Live, an activity, a mark removed) | not moved | unchanged (D52) |
  | refused by a guard (a Z soft limit, the frame of Z in doubt, an XY limit) or an autofocus that stays on | not moved | the one before |
  | stopped by STOP before the XY move was sent | not moved | the one before |
  | Z refused or failed after the XY move, a STOP during or after the travel | moved | the new one |
  | `done`, also with nothing to move (a dry run) | any | the new one |
  | XY cannot be read, before or after | unknown | the new one, as today |

  XY alone is read, never Z: XY is what says which mark the stage is over, and a Z held by an engaged autofocus moves by itself.

**What the operator sees.** The line says `B2_2 was not reached: ...` (D69, unchanged) and the lit card is the current mark's
again. The well shown stays the refused mark's. `K` and `D` act on the current mark, and their line names it. After a refused
*Next*, *Next* goes to the same mark again: **a mark the guards refuse each time is not passed by *Next*.** The way past it is
the *Go to* of the card after it, or *Drive* and a click on that circle. `Escape` pressed while the drive goes leaves no mark
current, however it ends.

**Not chosen.** Give the mark back on any failure: after a Z refused over `B2_2` the stage stands there while the page says
`B2_1`. Keep the new mark on any failure: the reported fault. Ask the plugin whether it sent the move: a failed run has no
result, and an XY limit is refused inside the move call, so that "called" is not "sent".

**Not verified**: at a stand; the 1 µm against a real stage's jitter at rest.

### 4.8 The keyboard review's leftovers (#1185)

Fixed by #1185's plan (design session, 2026-12-28), from the reviews of #1184 (#1144). It amends §4.6 D64, D66, D69 and D70.
It changes no recipe step, no plugin, no file of a run folder, nothing under the layer and nothing under `src/smc/selection/`.

Measured 2026-12-28 on the real `ToolView`, `main` `0a9f30bc`. With objects and none current, the line read `press N to go to
the first object` while Live went, the stand was halted or closed, or `Escape` had just been pressed during a drive: each such
press of `N` is refused or dropped. A card's *Go to* during a drive said `goto-point is running` on the warning line, which
stayed after the drive ended. The current object's card left the sheet's box after the first rows.

- **D80. The sheet brings the current card into view** after a visit, at each press of `N`/`P` or *Previous*/*Next* (also at an
  end of the list and while a drive goes, when the operator may have scrolled away) and when the current object changes, never
  on a tick: the operator's own scroll stays. One hidden component a view (`smc.ui.sheet_scroll.SheetScroll`) is told the
  current card's class (`smc-mark-<name>`, on the current card alone) and a count of presses. It looks for the card every
  50 ms until it is built and still, then scrolls the sheet's box alone, within the part of the box the window shows (the
  whole box when the card does not fit in it), **never with `scrollIntoView`**, which would move the window under the mosaic.
- **D81. The standing line says what comes before `N`** (amends D69's third and fourth lines and D66's `K`/`D` with none
  current). With a current object it is `MARK_AT`, whatever the stand does. With objects and none current, the first of these
  that applies:

  | The stand | The line |
  |---|---|
  | a drive goes | `Still going to B2_1` |
  | halted | `press Resume, then N to go to the first object` |
  | closed | `press Connect the stand, then N to go to the first object` |
  | Live goes | `press End Live, then N to go to the first object` |
  | another activity goes | `<activity> is running: press N when it ends` |
  | else | `press N to go to the first object` |

  With no object: during Live, `no object to go to yet: press End Live, then click the mosaic to add one` (the mosaic is not
  shown then); during another activity, `no object to go to yet: <activity> is running`; else `NO_MARK_TO_VISIT` (a halted or
  closed stand can still be marked). `K` and `D` with none current change nothing and say the standing line. **An action's
  words hold only while what they were said about holds**: they go when the current object or the halt differs from when they
  were said (another tab's visit, a *Resume*), and *Going to*, *Still going to* and a `mark when it ends` refusal also when
  nothing runs, or another activity than then runs. **A press during a drive** (a key, *Previous*, *Next*, a card's *Go to*, a
  tap with *Drive* armed) is dropped and said on the status line, never on the warning line; *Drive* stays armed. A tap off
  every mark with *Drive* armed says `Drive is on: ...` only when a drive would start, else the standing line.
- **D82. A tab with no well chosen shows the current object's well** (amends D70), else the plate's first: a reload, or a second
  tab in the middle of a review. The operator's own choice in the tab holds.

**Not chosen.** Scroll on every tick: it takes the operator's scroll away. Scroll from the server: Panel gives no position of a
card. New words for `Escape` during a drive: the standing line already says `Still going to`.

**Not done**: no hover or arrows between a card and its circle, no reframing of a picture on a resize (§4.6.4); the other
refusals on the warning line are unchanged, each names a press that works.

**Not verified (for the owner, at the rehearsal of #1071)**: the scroll and the keys in the stand's browser on Windows, and
the sheet with a real plate's number of embryos.

### 4.9 A time-lapse that cannot take an image says so, before it starts and at its end (#1233)

Fixed by #1233's plan (design session, 2026-12-29). It completes [m4](m4-zeiss.md) §15 (the frame of Z in doubt) for the
time-lapse and its recipe, and amends D19, D31, D33 and §2.10. **Merging this section is the owner's choice of where the page
says it** (D83, D84). It adds no step and no question to the recipe, whose version stays 4, and changes nothing in the layer:
m4 D1 stands, no absolute Z is sent in doubt.

Measured 2026-12-29 on `demo-zeiss-rough`, `main` `b4ec2d03`, with the page's own calls:

- In doubt, two objects ticked: the time-lapse ends `done` in 0.1 s, `time_points_done` 3, no `.tif`, `6 of 6 visits had a
  problem` (two objects at the three default time points). With `z-frame-in-doubt` off, the same walk writes 6 `.tif`.
- At the marks, `Microscope.z_frame()` reads in doubt and `check_z_target_um` refuses every Z, the one the drive reads included.
  A dry run reads and refuses the same. `demo-sample` declares no frame (`None`); `demo-zeiss` is absolute.
- From Connect to the marks: 30 s on the fake. At the Zeiss the way out is a turn with nothing on the stage and a new smc, and a
  new connection loses the plate's place (D60): **whatever is done in doubt before the marks is done again.**

- **D83. The plate's question says it first, and does not refuse.** While the frame is in doubt, the card of the plate screen,
  drawn when the stand is connected and before the plate goes on, has the headline `Before the plate goes on, turn the
  objective once`, two steps before the question's own (`with nothing on the stage, turn to another objective and back on the
  stand's touch screen`; `close smc and start it again: Disconnect then Connect is not enough`) and the why `the stand was
  switched on and smc cannot set its height yet. The wells can be scanned and the objects chosen without this, but no
  time-lapse can start.` It is drawn from the stand as read now, never from the stored question, so that it is gone after the
  new start. A dry run, which ends before the time-lapse, does not show it.
  - The words are the recipe's: a last field, `Recipe.z_first: AskTemplate | None = None`. The first question stays the one
    that names every turn (FM-14).
  - The session reads the frame at the connection, and again with the stand's reads only while it is in doubt: once absolute
    it stays so for the life of the process.
- **D84. *Chosen: go on* is refused in doubt**, by the marks question's `refuse_when`: nothing is stamped, the marks stay, and
  the line says `the time-lapse cannot start: smc cannot set the stand's height until the objective is turned once after the
  stand is switched on. Take the plate off, turn to another objective and back on the stand's touch screen, close smc and
  start it again, then start a new plate`. A new plate on every stand: the plate was taken off, so its registration is no more
  its place. `RecipeFacts.z_in_doubt` is read live at the press. The `timelapse` step refuses the same before its calibration,
  for a document whose marks were answered before.
- **D85. The plugin refuses before anything moves when no position can be reached** (§2.10, after step 1 and before the
  autofocus): the lowest and the highest plane of each position, its drift included, are asked of `check_z_target_um`. All
  positions refused: `PluginRunError`, `no image was taken: <position>: <the layer's words>: nothing moved`. One position
  that passes, and the run goes on: a refused one stays its visits' problem (D19), so that one mark too high costs no night.
- **D86. A first time point with no image ends the run `failed`** (D19 amended). When no visit of the first time point of an
  attempt wrote a stack, the run ends there with `no image was taken at time point <n>: <position>: <why>`, the light off, and
  that time point is not counted done in the checkpoint: *Try again* takes it. The operator is still at the stand then. A later
  time point with no image does not end a night: what failed may come back. So a time-lapse that ended `done` in a real run
  holds at least one image. A dry run takes none and is not judged. It is the one exception to ADR-0013's *the cycle always
  advances*, which protects a night already under way: here none has begun.
- **D87. The end's headline.** The recipe's `failed_words` turns both refusals into `No image was taken: ` and the reason, and
  in doubt the reason is D84's words. The ended screen's title is then `No image was taken`, in place of the step's, read
  by the recipe from its own words in the timeline (as D77 reads its own question).
- **D88. No class, command or profile key in what the done screen says of the visits that failed.** The result gains `visits`,
  `visits_failed` and `first_failure` (time point, position, the message without its class); the done screen says
  `<n> of <m> visits had a problem, the first at time point <t + 1>, <position>: <message, in the page's words>`, in place of
  the `assumed` line, which stays in the record with the class and the file's name for an expert. The page's words for a jog
  that stays allowed lose the profile's key.

**Not chosen.** *Refuse at Connect*: nothing would be done twice, but at the January visit a frame that never reads
absolute (`GetMeasurementOrigin` through smc's own seam is not yet verified at the stand, m4 §15.3) would also stop the scan, the
objects and the click, which need no absolute Z; and `demo-zeiss-rough`, in doubt at every open, could not be walked. *Say it at
the focus question*: the plate is on the stage by then. *Say it only at the marks*: the registration and the scan are lost.
*Reach the marks by jogs in doubt*: m4 D1 is the owner's.

**Failure modes**: FM-14, FM-19 (a frame that cannot be read is in doubt), FM-98, FM-155, FM-169, FM-236, FM-350 (completed:
a count in a green end is not enough when nothing succeeded), FM-353, FM-361.

**Not verified (for the owner, at the Zeiss)**: the card after a power-on with no turn, its absence after the turn and a new
smc, and the cost of the frame's read there. When the frame is in doubt because its read fails, the card's advice may not help:
`smc z get` names the cause.

### 4.10 The time-lapse of the Zeiss-like demo: channels, a stack and a tracker (#1073)

Fixed by #1073's plan (design session, 2027-01-01). The recipe's last step already runs on `demo-zeiss`, on the plugin's
defaults: one plane, the light as it stands, no tracker. Here it takes what the Zeiss is to take one day: brightfield and
a Colibri channel, a z-stack in each, and a tracker named on the page. It amends [m4](m4-zeiss.md) §13.4 and
[m1](m1-hardware-layer.md) §8, which kept `demo-zeiss` without channels. **Merging this section decides it.** The recipe's steps and its
version (4) do not change, and neither does the layer.

#### 4.10.1 What was measured

2027-01-01, `main` `759d3a3`, macOS, Python 3.13, on a prototype of this section (not committed):

- `FakeMTB`'s labels: reflector `none (1)`, `38 HE eGFP`, `43 HE DsRed`, `none (4)`, `49 DAPI`, `none (6)`; side port `VIS 100%`,
  `Sideport 100% Left`, `Sideport 100% Right`. With D93's presets the stand still opens on the Colibri at `475nm`, which matches
  **no** preset: `Channels.current()` is `None` until the first `select`.
- The walk of two ticked embryos in two wells, three time points, five planes, `BF` and `GFP`: 4.9 s for the time-lapse, about 0.8 s a
  visit, 12 stacks in LiLiTTool's layout, no visit with a problem.
- With the sample drifting by (12, -7) µm between two time points, the synthetic tracker measured (11.0, 6.3) px on both embryos, and
  the next target carried (12.1, -6.9) µm. With no drift it measured 0. So it follows an embryo's dark disc in the `BF` frames.
- A STOP in the third time point: `stopped`, two time points done, `stopped_at` its first position, both shutters read closed. The
  press after *Resume* took the third one again at the checkpoint's drift, in the same folder.
- **The channel stays as the time-lapse left it** (`GFP` at its end): nothing selects another afterwards.
- The page during the time-lapse draws the well's mosaic with its marks, not the frames being taken.
- The whole suite with the prototype: 10 of about 18 300 tests fail, each because it pins a `demo-zeiss` without channels, or the done
  screen's lines.

#### 4.10.2 Decisions

- **D93. `demo-zeiss.cfg` gains a `Channel` group of two presets, `BF` and `GFP`**, the names, the keys and the order of
  `zeiss-observer7.cfg` (m4 §13.4), with `FakeMTB`'s labels: `BF` is `Core,Shutter,TLShutter`, `Colibri,LED,None`,
  `Reflector,Label,none (1)`, `Sideport,Label,Sideport 100% Left`; `GFP` is `Core,Shutter,Colibri`, `Colibri,LED,475nm`,
  `Colibri,Intensity,10`, `Reflector,Label,38 HE eGFP` and the same side port. The startup lines do not change. `demo-zeiss-rough` reads the
  same `.cfg` and has them too. The synthetic plate reads no channel: both show the same picture, which is a demo's, not an optic's.
  - Not chosen: *a stand of its own for the time-lapse*. The recipe's walk, `/ui-check` and the rehearsal use `demo-zeiss`.
- **D94. `demo-zeiss.toml` suggests the time-lapse**, and `demo-zeiss-rough.toml` the same (its test keeps the two files equal):
  `channels=["BF", "GFP"]`, `time_points=3`, `interval_s=0`, `z_planes=5`, `z_step_um=2`, `tracker=synthetic`. `BF` is first, so it is the
  channel tracked (#32: the tracking channel is the transmitted one). `zeiss-observer7.toml` suggests nothing: the channels, the
  stack and the dose of a real time-lapse are the owner's to choose, and an LED takes 10.22 s to open there (#969), once for each
  plane.
- **D95. The page says which tracker runs, while it runs and at the end.**
  - The plugin's progress says it after the position: `time point 2 of 3, B2_1, followed by the tracker synthetic`; `..., no tracker` when none is
    named; `..., not followed` when one is named and this position's tracking is `off`. A dry run adds nothing: it starts no tracker.
  - The done screen has one line after the folder's: `The objects were followed by the tracker synthetic`; `No tracker followed the objects` when
    none was named; `The tracker synthetic followed no object` when every position ended `off`; and `The objects were followed by the tracker synthetic,
    except B3_2` when some did. The reason stays the `assumed` line's.
  - LiLiTTool's tracker (#32) then needs no change of the page: it is another name.
- **D96. `/ui-check` photographs the time-lapse while it runs**: `tool-lapse-imaging`, before `tool-lapse-end`. It presses *Chosen: go on* and waits for
  the progress line of a time point. Where the time-lapse ended first it says so and is no failure, as `tool-lapse-going` does. It is not reached
  where Z is in doubt, since no time-lapse starts there (D84).
- **D97. Two parts, two other issues.** The budget before START stays #869's. The frames during the run, each object's last one, are #1276's:
  the page has to choose what it draws in place of the mosaic, and for how many objects.

#### 4.10.3 Failure modes

FM-14 (the recipe's turns do not change), FM-20 (ASCII words), FM-98, FM-162 (the photograph waits for words, never for a fixed time), FM-188 (a
channel the stand reads otherwise is the visit's problem), FM-236 (a resume from the checkpoint), FM-350 (the done screen says what the run
did).

#### 4.10.4 What this does not do

No LiLiTTool tracker, worker or timeout (#32); no budget (#869); no live frames (#1276); no channel put back after the time-lapse (#1033); no suggestion for
the real Zeiss; no change of what the image of a demo channel looks like.

## 5. Tests (by issue)

- **#989** `tests/unit/test_timelapse_plan.py` (validators, `plane_offsets_um`, `wait_before` with an overrun,
  none skipped), `tests/unit/test_timelapse_correction.py` (the sign on the matrix of §1, the clamp per axis,
  `clamped`, a step not `tracking` applies nothing), `tests/unit/test_timelapse_companion.py` (the ported checks
  of LiLiTTool's `tests/test_ome_companion.py`: the name, element order, `StageLabel` before `Pixels`, a real UUID,
  relative forward-slash names, no `Plane`, no Z spacing for one plane, read back as TCZYX with every file at its
  index, an incomplete time point left out), `tests/unit/test_tracker_registry.py`,
  `tests/unit/test_synthetic_tracker.py`, `tests/unit/test_stack.py` (on `fake_microscope`),
  `tests/test_timelapse_demo.py` (the files on `demo-sample`; the drift recovered with a fake clock; STOP and
  resume; the light off; a dry run), `tests/test_sample_drift_demo.py`, the `ToolCase` in
  `tests/test_tool_contracts_demo.py`.
- **#990** `tests/unit/test_run_document.py` (marks, the names), `tests/unit/test_ui_marks.py`,
  `tests/test_goto_point_demo.py`, `tests/unit/test_tool_state.py` (`marks`), `tests/unit/test_tool_page.py`
  (the screen, a tap that marks, removes, drives), `tests/unit/test_plate_map.py` (the marks' layer), the
  `ToolCase` of `goto-point`.
- **#861** `tests/unit/test_recipe_plate_to_timelapse.py`, `tests/unit/test_recipe_choice.py`,
  `tests/test_recipe_timelapse_demo.py` (the walk from Connect to the files, a STOP in the time-lapse and *Try
  again*), `tests/test_tool_demo.py` (the choice, the marks screen in the walk).
- **#1067** `tests/unit/test_recipe_plate_to_timelapse.py` (version 2: the shared steps, the two skips, the eye
  question, its refusal, the scan's pairs, the `map-eye` check), `tests/test_recipe_timelapse_demo.py` (`demo-zeiss`
  from Connect to two whole wells, a mark each and a drive to one; a STOP in the wells' scan; a scan from before
  the step not taken; a dry run), `tests/test_cli_recipes.py` (`recipes check` on `demo-zeiss` and
  `zeiss-observer7`), `tests/test_dev_recipe_times.py` (`map-eye`'s scan line), `tests/test_dev_ui_snap.py`
  (`tool-marks` without a lock, `tool-mark-driven`).
- **#1068** `tests/unit/test_run_document.py` (`ticked`, `proposed`, `marks_proposed_from`, `ordered_marks`),
  `tests/unit/test_sample_stand.py`, `tests/unit/test_profile.py` and `tests/test_well_objects_demo.py` (the embryos
  `demo-zeiss` draws and the proposals landing on them), `tests/unit/test_well_objects.py` (the pure half and the plugin),
  `tests/unit/test_ui_marks.py` (adoption, `neighbour`, `thumbnail`), `tests/unit/test_recipe_plate_to_timelapse.py`
  (version 3: the `proposals` step, the ticked pairs, `NO_TICK`), `tests/unit/test_tool_page.py` (the sheet, a
  tick, Next and Previous, a visit refused), `tests/unit/test_image_view.py` (the sheet's room),
  `tests/test_recipe_timelapse_demo.py` (the walk on `demo-zeiss` with the `zeiss-embryos` preset: proposals,
  visits, ticks, a click that adds one, a time-lapse of the ticked), `tests/test_dev_ui_snap.py`
  (`tool-marks` as proposed, `tool-mark-visited`, `tool-mark-driven` on a proposal).
- **#1233** `tests/test_timelapse_demo.py` (D85, D86, D88's fields), `tests/unit/test_recipe_plate_to_timelapse.py`,
  `tests/unit/test_tool_page.py`, `tests/test_recipe_rough_zeiss_demo.py` (the walk in doubt to the refusal at the marks, and
  with the frame absolute to the images), `tests/test_dev_ui_snap.py` (`tool-lapse-plate`, `tool-lapse-end`).
- **#1073** `tests/test_recipe_timelapse_demo.py` (two channels, a stack and a drift on `demo-zeiss`; a STOP and the press that
  continues), `tests/unit/test_profile.py`, `tests/test_timelapse_demo.py` and `tests/unit/test_recipe_plate_to_timelapse.py` (D95's words),
  `tests/contracts/` (the channels of `demo-zeiss`), `tests/test_dev_ui_snap.py` (`tool-lapse-imaging`).

## 6. Failure modes

FM-12 and FM-223 (an engaged autofocus switched off before the moves), FM-19 (a switch-off read back), FM-24
(paths: names held to `NAME_PATTERN`, run-relative POSIX), FM-64 (the layer's refusals reach the runner),
FM-83 (`ctx.wait_s`, never `time.sleep`), FM-85 (a readback read once), FM-88 (Z not moved back after the stack),
FM-98 (an exception's text kept, never the exception), FM-115 (atomic writes), FM-128 (validators raise
`ValueError`), FM-14 (the first ask names every turn), FM-145 (no file read in a tick), FM-151 and FM-169 (one
page model; handlers read the state again), FM-197 (the schedule's tests on a fake clock, not on Windows'
coarse one), FM-236 (a resume from the checkpoint the session reaches), FM-242 (each test value differs from its
tolerance), FM-310 (nothing deferred outlives STOP).

## 7. What this does not do

- No turn to the scan objective, no offset between objectives (D4); no autofocus per position (#556, #559); no
  worker or timeout for the tracker (#32); no detector of embryos of its own (#864; §4.4 proposes the objects
  with `dark-objects` called by name); no budget before START (#869); no
  editing of a mark's position (remove and place again); no ROIs drawn by the operator (the synthetic tracker uses
  the whole frame; LiLiTTool's ROIs are #32's); no needs of a stand declared by a recipe (#868).
- No change of `PLATE_TO_NIS` or of its steps.
