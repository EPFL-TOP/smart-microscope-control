"""``scan`` on the demo devices: what is refused before anything moves, what ends a scan, what is resumed (m3 §8, #213).

The plan is a real ``scan-plan`` run on a seeded 96-well plate: wells A1, A2
and B2, 2 x 2 fields each without clipping, so 12 fields, 4 per well, with
the 10x in place and the camera's own 1.0 µm per pixel. The camera is a
``SampleCamera`` with a frame that is not square (FM-73). The XY stage is the
demo's behind a wrapper that counts the moves, can add an offset to every
move (so the readback differs from the target) and can fail a given move;
the turret and the autofocus are fakes put in with ``Microscope.override``
when a test is about them. Every refusal before the scan asserts that
nothing moved and nothing was written.
"""

from __future__ import annotations

import contextlib
import errno
import gc
import itertools
import logging
import math
import re
import shutil
import statistics
import threading
import time
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
import tifffile

import smc.plugins.scan.map_focus as map_focus
import smc.plugins.scan.plugin as scan_plugin
from recording_autofocus import RecordingAutofocus
from smc.hardware import Microscope
from smc.hardware.capabilities import (
    XY,
    Autofocus,
    Camera,
    FocusReference,
    FocusStabilized,
    FocusStep,
    Limits,
    ObjectiveOffset,
    ObjectiveTurret,
    XYStage,
    ZStage,
)
from smc.hardware.errors import (
    AutofocusExcursionError,
    AutofocusUnsupportedError,
    CoreError,
    DeviceTimeoutError,
    HardwareError,
    MicroscopeHaltedError,
    MotionStoppedError,
    SafetyRefusedError,
)
from smc.plugins import PluginRunError, Progress, load, run_plugin
from smc.plugins.api import RunContext, ShownFrame
from smc.plugins.cell_focus.focus_map import FocusMap, MapPoint, nearest_first
from smc.plugins.cell_focus.loop import REREAD_WAIT_S
from smc.plugins.errors import ParamsError, ResumeError
from smc.plugins.geometry import pixel_matrix
from smc.plugins.scan.plugin import ScanCheckpoint, ScanParams, ScanPlugin
from smc.plugins.scan_plan.plugin import ScanPlanParams, ScanPlanPlugin
from smc.plugins.slots import (
    CameraCalibration,
    PlannedField,
    PlateResult,
    RoutePosition,
    RouteResult,
    ScanFrame,
    ScanPlanResult,
    ScanResult,
    load_frame,
)
from smc.run import ReadRecord, RunDocument, StageRecord, StageStatus, write_stage
from smc.run.files import AtomicWriteError
from smc.testing.synthetic import PlateSample, SampleCamera

pytestmark = [
    pytest.mark.demo,
    # The demo's XY travels at 100 000 mm/s, not its 10: no test sleeps on it (#1206).
    pytest.mark.usefixtures("fast_demo_xy"),
]

SHAPE = (96, 128)  # (height, width): not square, on purpose (FM-73)
PIXEL_UM = 1.0
IN_PLACE = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
PLAN = {"wells": "A1,A2,B2", "rows": 2, "columns": 2, "clip_to_well": False}
#: The plate check's line (m3 §27.5), first after the stand's: the plate here is
#: a seed, whose walls nobody measured, so no scan here checks it, and says so.
_SEED = (
    "the plate was not checked: it was registered by seed, which measures no "
    "well's walls (plate-walls does)"
)
#: The same, in a dry run: the check takes frames, so a dry run makes none.
_DRY = "dry run: the plate was not checked against its registration"
#: The four parts of a field's own time (m3 §31.2 D1), as a stored frame names them.
_TIMING_KEYS = {"move_s", "focus_s", "snap_s", "write_s"}
MUTATING = {
    "engage",
    "disengage",
    "set_offset_native",
    "offset_by_native",
    "focus_by_um",
    "learn_reference",
    "stabilize_now",
}


# ------------------------------------------------------------------- the stand


class _Stage:
    """The demo's XY stage, counting moves; ``offset_um`` is added to every target.

    The dicts are keyed by the move's number, counted from 1 after it is
    incremented: ``fail`` raises before the inner move, ``landing_error_um``
    is added to that move's target only (a stage that lands short), and
    ``report`` is what that move returns, whatever the inner stage did.
    """

    def __init__(self, inner: XYStage) -> None:
        self.inner = inner
        self.offset_um = (0.0, 0.0)
        self.moves = 0
        self.readbacks: list[XY] = []
        self.fail: dict[int, BaseException] = {}
        self.landing_error_um: dict[int, tuple[float, float]] = {}
        self.report: dict[int, XY] = {}
        self.after_move: Callable[[int], None] | None = None

    def position_um(self) -> XY:
        return self.inner.position_um()

    def move_to_um(self, x_um: float, y_um: float) -> XY:
        self.moves += 1
        if self.moves in self.fail:
            raise self.fail[self.moves]
        short_x_um, short_y_um = self.landing_error_um.get(self.moves, (0.0, 0.0))
        readback = self.inner.move_to_um(
            x_um + self.offset_um[0] + short_x_um,
            y_um + self.offset_um[1] + short_y_um,
        )
        if self.moves in self.report:
            readback = self.report[self.moves]
        self.readbacks.append(readback)
        if self.after_move is not None:
            self.after_move(self.moves)
        return readback

    def move_by_um(self, dx_um: float, dy_um: float, *, force: bool = False) -> XY:
        raise AssertionError("the scan makes no relative move")

    def wait(self, timeout_s: float | None = None) -> None:
        self.inner.wait(timeout_s)

    def is_busy(self) -> bool:
        return self.inner.is_busy()

    def stop(self) -> None:
        self.inner.stop()

    def limits_um(self) -> tuple[Limits, Limits] | None:
        return self.inner.limits_um()


class _Camera(SampleCamera):
    """A sample camera that counts snaps and can report another size, shape or frame."""

    def __init__(self, microscope: Microscope, pixel_size_um: float = PIXEL_UM) -> None:
        super().__init__(
            microscope, PlateSample(), pixel_size_um=pixel_size_um, shape=SHAPE
        )
        self.snaps = 0
        self.reported_um: float | None = None
        self.reported_shape: tuple[int, int] | None = None
        self.transposed_snap: int | None = None
        self.fail: dict[int, BaseException] = {}
        #: Snaps (counted from 1) that return a frame of one level: no focus in it.
        self.flat_snaps: set[int] = set()
        #: Called at every snap, its answers kept in ``seen``.
        self.watch: Callable[[], object] | None = None
        self.seen: list[object] = []

    def snap(self) -> npt.NDArray[np.uint16]:
        self.snaps += 1
        if self.watch is not None:
            self.seen.append(self.watch())
        if self.snaps in self.fail:
            raise self.fail[self.snaps]
        if self.snaps == self.transposed_snap:
            return np.zeros((SHAPE[1], SHAPE[0]), dtype=np.uint16)
        if self.snaps in self.flat_snaps:
            return np.full(SHAPE, 1000, dtype=np.uint16)
        return super().snap()

    def image_shape(self) -> tuple[int, int]:
        return self.reported_shape if self.reported_shape is not None else SHAPE

    def pixel_size_um(self) -> float:
        return (
            self.reported_um
            if self.reported_um is not None
            else super().pixel_size_um()
        )


class _Turret:
    """A turret whose objective a test changes by hand; ``select`` is recorded, never wanted."""

    def __init__(
        self,
        current: str = IN_PLACE,
        offsets: dict[str, tuple[float, float]] | None = None,
    ) -> None:
        self.now = current
        self.selects: list[str] = []
        #: The profile's offsets from the reference ``IN_PLACE``; an objective that
        #: is not here is "not measured", as on the rig before #430.
        self.offsets = offsets or {}

    def labels(self) -> list[str]:
        return [FORTY, IN_PLACE]

    def current(self) -> str:
        return self.now

    def select(self, label: str, *, confirm: bool = False) -> str:
        self.selects.append(label)
        self.now = label
        return label

    def pixel_size_um(self, label: str | None = None) -> float:
        return PIXEL_UM

    def offset(self, label: str) -> ObjectiveOffset:
        if label in self.offsets:
            return ObjectiveOffset(label, IN_PLACE, self.offsets[label], None, "")
        return ObjectiveOffset(label, None, None, None, "")


class _Autofocus:
    """An autofocus that records every call; ``engage`` takes its results from a list.

    With ``plane_um`` and ``z``, an engage that locks drives Z to that plane, as
    PFS drives it to the plane its offset names (the plate's bottom, while the
    sample camera is sharp at 0: the cells' plane, m3 §21.9).

    With ``can_engage=False`` it is one that holds focus one shot at a time (DF2):
    ``engaged`` stands for its periodic mode, and ``engage`` is refused.
    """

    def __init__(
        self,
        *,
        engaged: bool,
        locked: bool,
        plane_um: float | None = None,
        z: ZStage | None = None,
        can_engage: bool = True,
    ) -> None:
        self.engaged = engaged
        self.locked = locked
        self._can_engage = can_engage
        self.offset = 4242.0
        self.calls: list[str] = []
        #: What successive ``engage`` calls return (and leave); empty: they lock.
        #: An exception is raised, after the fake switched itself off.
        self.engage_results: list[bool | BaseException] = []
        self.plane_um = plane_um
        self.z = z

    def lose_lock(self) -> None:
        self.locked = False

    def can_engage(self) -> bool:
        return self._can_engage

    def is_engaged(self) -> bool:
        self.calls.append("is_engaged")
        return self.engaged

    def is_locked(self) -> bool:
        self.calls.append("is_locked")
        return self.engaged and self.locked

    def is_in_range(self) -> bool | None:
        self.calls.append("is_in_range")
        return None

    def engage(
        self, timeout_s: float | None = None, *, first_lock: bool = True
    ) -> bool:
        self.calls.append("engage")
        if not self._can_engage:
            raise AutofocusUnsupportedError("engage() on the stub: one shot at a time")
        result = self.engage_results.pop(0) if self.engage_results else True
        # A failed engage leaves it off (the protocol's promise), one that
        # raises as well.
        if isinstance(result, BaseException):
            self.engaged = self.locked = False
            raise result
        if result and self.plane_um is not None and self.z is not None:
            self.z.move_to_um(self.plane_um, keep_autofocus=False)
        self.engaged = self.locked = result
        return result

    def disengage(self) -> None:
        self.calls.append("disengage")
        self.engaged = self.locked = False

    def offset_native(self) -> float:
        self.calls.append("offset_native")
        return self.offset

    def set_offset_native(self, value: float) -> float:
        self.calls.append("set_offset_native")
        return value

    def offset_by_native(self, delta: float, *, force: bool = False) -> float:
        self.calls.append("offset_by_native")
        return self.offset + delta

    def offset_unit(self) -> str:
        self.calls.append("offset_unit")
        return ""

    def offset_limits_native(self) -> tuple[float, float] | None:
        self.calls.append("offset_limits_native")
        return None

    def focus_by_um(self, dz_um: float, *, force: bool = False) -> FocusStep:
        self.calls.append("focus_by_um")
        raise AssertionError("the scan never focuses")

    def learn_reference(self) -> FocusReference:
        """PFS's answer (m4 §11.5): it holds focus continuously."""
        self.calls.append("learn_reference")
        raise AutofocusUnsupportedError("learn_reference() on the fake: engage()")

    def stabilize_now(self, reference: FocusReference | None = None) -> FocusStabilized:
        """PFS's answer (m4 §11.5): it holds focus continuously."""
        self.calls.append("stabilize_now")
        raise AutofocusUnsupportedError("stabilize_now() on the fake: engage()")


@dataclass
class _Rig:
    microscope: Microscope
    stage: _Stage
    camera: _Camera
    run_doc: Path

    @property
    def run_dir(self) -> Path:
        return self.run_doc.parent


def _seed(path: Path, plugin: str, provides: str, result: Any) -> None:
    """A stage record as an earlier run of ``plugin`` would have left it, ``done``."""
    then = datetime(2026, 10, 28, 9, 30, tzinfo=timezone.utc)
    write_stage(
        path,
        StageRecord(
            plugin=plugin,
            provides=provides,
            attempt="a1",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={},
            result=result.model_dump(mode="json"),
        ),
    )


def _plan(rig: _Rig, **params: object) -> ScanPlanResult:
    """Run ``scan-plan`` on the rig as it is; it moves nothing."""
    record = run_plugin(
        ScanPlanPlugin(),
        rig.microscope,
        ScanPlanParams(**{**PLAN, **params}),  # type: ignore[arg-type]
        rig.run_doc,
    )
    assert record.status is StageStatus.done
    assert record.result is not None
    return ScanPlanResult.model_validate(record.result)


def _build(
    microscope: Microscope,
    tmp_path: Path,
    *,
    calibrated_um: float | None = None,
    plate_objective: str | None = IN_PLACE,
) -> _Rig:
    """The rig with a seeded plate registered with ``plate_objective``.

    ``IN_PLACE`` is the objective the demo has in place, so the plan's shift is
    ``(0.0, 0.0)`` and the scan's ``assumed`` says nothing of the offsets from a
    well's centre (m3 §8, #430); ``None`` is a plate that records no objective,
    whose plan has no shift.
    """
    run_doc = tmp_path / "run.json"
    _seed(
        run_doc,
        "plate-registration",
        "plate",
        PlateResult(
            plate="96-well",
            a1_center_xy_um=(0.0, 0.0),  # PlateSample puts A1 at the origin
            rotation_deg=0.0,
            method="seed",
            residual_um=None,
            scale_error=None,
            n_refs=0,
            objective=plate_objective,
        ),
    )
    if calibrated_um is not None:
        _seed(
            run_doc,
            "camera-calibration",
            "camera-calibration",
            CameraCalibration(
                objective=IN_PLACE,
                image_shape_px=SHAPE,
                matrix_um_per_px=pixel_matrix(calibrated_um),
                pixel_size_um=calibrated_um,
                rotation_deg=0.0,
                mirrored=False,
                residual_um=0.01,
                response=0.97,
                return_error_um=0.4,
                step_um=24.0,
            ),
        )
    camera = _Camera(microscope)
    microscope.override(Camera, camera)
    stage = _Stage(microscope.require(XYStage))
    microscope.override(XYStage, stage)
    return _Rig(microscope, stage, camera, run_doc)


@pytest.fixture
def rig(demo_microscope: Microscope, tmp_path: Path) -> _Rig:
    """The demo stand with a plan of 12 fields in the run document."""
    built = _build(demo_microscope, tmp_path)
    plan = _plan(built)
    assert len(plan.fields) == 12
    assert plan.matrix_source == "profile"
    assert plan.objective == IN_PLACE
    return built


def _scan(
    rig: _Rig,
    *,
    resume: bool = False,
    on_progress: Callable[[Progress], None] | None = None,
    stop: threading.Event | None = None,
    on_frame: Callable[[ShownFrame], None] | None = None,
    **params: object,
) -> StageRecord:
    return run_plugin(
        ScanPlugin(),
        rig.microscope,
        ScanParams(**params),  # type: ignore[arg-type]
        rig.run_doc,
        resume=resume,
        on_progress=on_progress,
        stop=stop,
        on_frame=on_frame,
    )


def _at(done: int, action: Callable[[], object]) -> Callable[[Progress], None]:
    """A progress callback that runs ``action`` once, when ``done`` fields are done."""

    def callback(progress: Progress) -> None:
        if progress.done == done:
            action()

    return callback


def _result(record: StageRecord) -> ScanResult:
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    return ScanResult.model_validate(record.result)


def _stored(rig: _Rig) -> StageRecord:
    return RunDocument.load(rig.run_doc).stages["scan"]


def _checkpoint(rig: _Rig) -> ScanCheckpoint:
    stored = _stored(rig)
    assert stored.checkpoint is not None
    return ScanCheckpoint.model_validate(stored.checkpoint)


def _refused(rig: _Rig, **params: object) -> str:
    """Run the scan, expect a refusal before anything moved, and return its reason."""
    with pytest.raises(PluginRunError) as raised:
        _scan(rig, **params)
    assert rig.stage.moves == 0
    assert rig.camera.snaps == 0
    assert not (rig.run_dir / "scan").exists()
    stored = _stored(rig)
    assert stored.status is StageStatus.failed
    assert stored.checkpoint is None
    return raised.value.reason


def _tiffs(rig: _Rig) -> list[Path]:
    return sorted((rig.run_dir / "scan").rglob("*.tif"))


# --------------------------------------------------------------- registration


def test_the_entry_point_loads_scan() -> None:
    entry = load("scan")

    assert entry.plugin.provides == "scan"
    assert entry.plugin.requires == (XYStage, Camera)
    assert entry.plugin.reads == ("scan-plan",)
    # The plate, for the check before the first field (m3 §27.5).
    assert entry.plugin.reads_optional == ("plate",)
    assert entry.target == "smc.plugins.scan.plugin:ScanPlugin"


# ---------------------------------------------------------------- the scan


def test_a_scan_writes_one_tiff_per_field_and_records_the_readback(rig: _Rig) -> None:
    plan = _plan(rig)
    rig.stage.offset_um = (3.0, -2.0)
    rig.camera.set_exposure_ms(37.5)
    z_stage = rig.microscope.require(ZStage)
    z0 = z_stage.position_um()

    result = _result(_scan(rig))

    assert result.folder.startswith("scan/")
    assert result.exposure_ms == 37.5
    assert [f.name for f in result.frames] == [f.name for f in plan.fields]
    assert result.failed == ()
    assert result.objective == IN_PLACE
    assert result.pixel_size_um == PIXEL_UM
    assert result.matrix_um_per_px == plan.matrix_um_per_px
    assert result.image_shape_px == SHAPE
    assert result.assumed == (_SEED,)
    for frame, planned, readback in zip(
        result.frames, plan.fields, rig.stage.readbacks, strict=True
    ):
        assert frame.file == f"{result.folder}/{planned.well}/{planned.name}.tif"
        assert "\\" not in frame.file
        assert (frame.well, frame.index) == (planned.well, planned.index)
        # The readback, not the target: 3 µm right and 2 µm down of it.
        assert frame.x_um == readback.x_um
        assert frame.y_um == readback.y_um
        assert frame.x_um == pytest.approx(planned.x_um + 3.0, abs=0.05)
        assert frame.y_um == pytest.approx(planned.y_um - 2.0, abs=0.05)
        assert frame.z_um == pytest.approx(z0)
        assert frame.focus == "off"  # the demo's autofocus is off: not used
        assert frame.pfs_offset is None
        pixels = load_frame(rig.run_dir, frame)
        assert pixels.shape == SHAPE
        assert pixels.dtype == np.uint16
        with tifffile.TiffFile(rig.run_dir / frame.file) as tiff:
            stored = tiff.shaped_metadata
        assert stored is not None
        written = dict(stored[0])
        written.pop("shape")
        # The file holds the record without its timing: the write's own time
        # cannot be in the file it measures (m3 §31.2 D3). The stored frame has it.
        assert "timing" not in written
        assert frame.timing is not None
        assert written == frame.model_dump(mode="json", exclude={"timing"})
    # The run document's record of the same frames has it (m3 §31.2 D3).
    on_file = _stored(rig).result
    assert on_file is not None
    assert [sorted(set(f) - {"timing"}) for f in on_file["frames"]] == [
        sorted(set(f.model_dump(mode="json")) - {"timing"}) for f in result.frames
    ]
    assert all(set(f["timing"]) == _TIMING_KEYS for f in on_file["frames"])
    assert [f.t_s for f in result.frames] == sorted(f.t_s for f in result.frames)
    assert result.frames[-1].t_s > result.frames[0].t_s
    assert len(_tiffs(rig)) == 12
    assert z_stage.position_um() == pytest.approx(z0)  # never moved


def test_progress_counts_every_field_of_the_attempt(rig: _Rig) -> None:
    seen: list[Progress] = []

    _result(_scan(rig, on_progress=seen.append))

    assert [(p.done, p.total) for p in seen] == [(n, 12) for n in range(1, 13)]
    assert seen[0].message == "A1_0000"


# ------------------------------------------------- the frames shown (m3 §25.4)


def test_every_written_frame_is_shown_once_with_its_readback_and_name(
    rig: _Rig,
) -> None:
    rig.stage.offset_um = (3.0, -2.0)  # the readback, not the target, is shown
    seen: list[ShownFrame] = []
    snapped: list[npt.NDArray[Any]] = []
    snap = rig.camera.snap

    def recorded() -> npt.NDArray[np.uint16]:
        pixels = snap()
        snapped.append(pixels)
        return pixels

    rig.camera.snap = recorded  # type: ignore[method-assign]

    result = _result(_scan(rig, on_frame=seen.append))

    assert len(seen) == len(result.frames) == len(snapped) == 12
    for shown, frame, pixels in zip(seen, result.frames, snapped, strict=True):
        # The snap's own array: no copy on the scan's thread (m3 §25.2 D2).
        assert shown.image is pixels
        assert shown.plugin == "scan"
        assert shown.label == frame.name
        assert shown.xy_um == (frame.x_um, frame.y_um)
        # The file the frame was written to, so a click can open it (§30.11 D38).
        assert shown.file == frame.file != ""
        np.testing.assert_array_equal(shown.image, load_frame(rig.run_dir, frame))


def test_a_dry_run_shows_no_frame(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    rig = _build(demo_microscope_dry, tmp_path)
    _plan(rig)
    seen: list[ShownFrame] = []

    record = _scan(rig, on_frame=seen.append)

    assert record.dry_run is True
    assert _result(record).frames == ()
    assert rig.stage.moves == 12  # the fields were walked
    assert seen == []


def test_a_failed_field_shows_no_frame(rig: _Rig) -> None:
    # The snap of the second field fails: showing the frame still held from the
    # first field under the second's name would be a frame of the wrong place.
    plan = _plan(rig)
    rig.camera.fail = {2: HardwareError("the camera timed out")}
    seen: list[ShownFrame] = []

    result = _result(_scan(rig, on_frame=seen.append))

    assert [f.name for f in result.failed] == [plan.fields[1].name]
    assert [s.label for s in seen] == [f.name for f in result.frames]
    assert len(seen) == 11


# ------------------------------------------------- refused before anything moves


def test_the_wrong_objective_is_refused_before_anything_moves(rig: _Rig) -> None:
    turret = _Turret(current=FORTY)
    rig.microscope.override(ObjectiveTurret, turret)

    reason = _refused(rig)

    assert reason == (
        f"the objective in place is {FORTY!r}; the scan was planned for {IN_PLACE!r}. "
        f"Turn the turret to {IN_PLACE!r} (smc never turns it during a scan), or "
        f"run scan-plan again with objective={FORTY}"
    )
    assert turret.selects == []


def test_a_changed_frame_shape_is_refused_before_anything_moves(rig: _Rig) -> None:
    rig.camera.reported_shape = (SHAPE[1], SHAPE[0])

    reason = _refused(rig)

    assert reason == (
        "the camera gives frames of (128, 96) pixels; the plan was made for "
        "(96, 128): set the binning and region of interest back, or run "
        "scan-plan again with the stand as it is now"
    )


def test_a_profile_plan_for_another_size_is_refused_before_anything_moves(
    rig: _Rig,
) -> None:
    rig.camera.reported_um = 1 / 1.5

    reason = _refused(rig)

    assert reason == (
        "the camera reports 0.666667 µm per pixel; the plan was made for 1 µm "
        "(profile), more than 1% away (a binning, the magnifier lever): run "
        "scan-plan again with the stand as it is now"
    )


def test_a_calibrated_plan_is_compared_within_ten_percent(
    demo_microscope: Microscope, tmp_path: Path
) -> None:
    rig = _build(demo_microscope, tmp_path, calibrated_um=1.03)
    plan = _plan(rig)
    assert plan.matrix_source == "camera-calibration"
    assert plan.pixel_size_um == 1.03

    # The camera's 1.0 is 3 % from the calibration's 1.03: a measurement, not a
    # change. Each well compares with the camera's 1.0 at the start, not the plan's.
    assert len(_result(_scan(rig)).frames) == 12

    rig.stage.moves = 0
    rig.camera.snaps = 0
    rig.camera.reported_um = 1.5
    with pytest.raises(PluginRunError) as raised:
        _scan(rig)
    assert raised.value.reason == (
        "the camera reports 1.5 µm per pixel; the plan was made for 1.03 µm "
        "(camera-calibration), more than 10% away (a binning, the magnifier "
        "lever): run camera-calibration, then scan-plan, again with the stand "
        "as it is now"
    )
    assert rig.stage.moves == 0
    assert rig.camera.snaps == 0


def test_a_plan_from_a_calibration_document_names_it_when_the_size_changed(
    demo_microscope: Microscope, tmp_path: Path
) -> None:
    """The advice that sent the operator to run.json is the one that makes the plate stale (m3 §23.5)."""
    rig = _build(demo_microscope, tmp_path, calibrated_um=1.03)
    assert _plan(rig).calibration_from is None
    _edit_plan_result(
        rig,
        lambda result: result.update(
            calibration_from="cal40x/run.json",
            calibration_measured="2026-11-10T19:50:30+00:00",
        ),
    )

    rig.stage.moves = 0
    rig.camera.snaps = 0
    rig.camera.reported_um = 1.5
    with pytest.raises(PluginRunError) as raised:
        _scan(rig)

    assert raised.value.reason == (
        "the camera reports 1.5 µm per pixel; the plan was made for 1.03 µm "
        "(camera-calibration), more than 10% away (a binning, the magnifier "
        "lever): run camera-calibration into cal40x/run.json, then scan-plan, "
        "again with the stand as it is now"
    )
    assert rig.stage.moves == 0
    assert rig.camera.snaps == 0


def test_a_parameter_pixel_size_is_not_compared_and_says_so(rig: _Rig) -> None:
    plan = _plan(rig, pixel_size_um=2.0)
    assert plan.matrix_source == "parameter"

    result = _result(_scan(rig))

    assert len(result.frames) == 12
    assert result.pixel_size_um == 2.0
    assert result.assumed == (
        "the plan's pixel size was given as a parameter: not compared with the "
        "camera's",
        _SEED,
    )


@pytest.mark.parametrize("bad", [0.0, math.inf, math.nan])
def test_a_camera_without_a_pixel_size_is_not_compared_and_says_so(
    bad: float, rig: _Rig
) -> None:
    """FM-104: 0 is "not measured" and infinity is above 0; neither is compared, both are said."""
    rig.camera.reported_um = bad

    result = _result(_scan(rig))

    assert len(result.frames) == 12
    assert result.assumed == (
        "the camera reports no pixel size: the plan's size and a change during "
        "the scan were not checked",
        _SEED,
    )


@pytest.mark.parametrize(
    ("engaged", "state"), [(False, "off"), (True, "on but not locked")]
)
def test_required_autofocus_that_is_not_locked_is_refused_before_anything_moves(
    engaged: bool, state: str, rig: _Rig
) -> None:
    af = _Autofocus(engaged=engaged, locked=False)
    rig.microscope.override(Autofocus, af)

    reason = _refused(rig, autofocus="required")

    assert reason == (
        f"autofocus=required, and the autofocus is {state}: engage PFS on the "
        "stand and let it lock on the sample before the scan"
    )
    assert not MUTATING & set(af.calls)


def test_required_autofocus_on_a_stand_without_one_is_refused(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_get = rig.microscope.get
    monkeypatch.setattr(
        rig.microscope,
        "get",
        lambda wanted: None if wanted is Autofocus else real_get(wanted),
    )

    reason = _refused(rig, autofocus="required")

    assert reason.startswith("autofocus=required, and the autofocus is missing: ")


def test_an_engaged_autofocus_that_is_not_locked_is_refused_before_anything_moves(
    rig: _Rig,
) -> None:
    af = _Autofocus(engaged=True, locked=False)
    rig.microscope.override(Autofocus, af)

    reason = _refused(rig)  # if-engaged

    assert reason == (
        "the autofocus is on but not locked: lock it on the sample, or switch it "
        "off and run with autofocus=off"
    )
    assert not MUTATING & set(af.calls)


def test_too_little_disk_is_refused_before_moving(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    need = math.ceil(1.1 * 12 * 96 * 128 * 2)  # 12 frames of 96 x 128 at 16 bits
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: SimpleNamespace(free=need))

    reason = _refused(rig)

    assert reason == (
        f"the run folder's disk has {need / 1e6:,.1f} MB free and the 12 frames "
        f"need {need / 1e6:,.1f} MB: free some space, or put the run document on "
        "another disk"
    )

    monkeypatch.setattr(
        shutil, "disk_usage", lambda _path: SimpleNamespace(free=need + 1)
    )
    assert len(_result(_scan(rig)).frames) == 12


def test_the_disk_counts_only_the_fields_left_on_a_resume(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    stop = threading.Event()
    _scan(rig, stop=stop, on_progress=_at(4, stop.set))
    assert _checkpoint(rig).wells_done == ("A1",)

    need = math.ceil(1.1 * 8 * 96 * 128 * 2)  # A2 and B2 are left
    monkeypatch.setattr(
        shutil, "disk_usage", lambda _path: SimpleNamespace(free=need + 1)
    )
    assert len(_result(_scan(rig, resume=True)).frames) == 12


def test_a_disk_that_cannot_be_read_is_refused_before_moving(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    def dropped(_path: object) -> object:
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(shutil, "disk_usage", dropped)

    assert _refused(rig) == (
        "the run folder cannot be read (Input/output error): check the disk or the "
        "network share, then run scan --resume"
    )


def _edit_plan_result(rig: _Rig, edit: Callable[[dict[str, Any]], None]) -> None:
    """Rewrite the stored plan as a copied or hand-edited run document would; its fields are copies."""
    record = RunDocument.load(rig.run_doc).stages["scan-plan"]
    assert record.result is not None
    result = {**record.result, "fields": [dict(f) for f in record.result["fields"]]}
    edit(result)
    write_stage(rig.run_doc, record.model_copy(update={"result": result}))


def _edit_plan(rig: _Rig, edit: Callable[[list[dict[str, Any]]], None]) -> None:
    """Rewrite the stored plan's fields."""
    _edit_plan_result(rig, lambda result: edit(result["fields"]))


def _rename_second(fields: list[dict[str, Any]]) -> None:
    fields[1]["name"] = "../x"


def _duplicate_first(fields: list[dict[str, Any]]) -> None:
    fields[1]["name"] = fields[0]["name"]


def _foreign_well(fields: list[dict[str, Any]]) -> None:
    fields[1]["well"] = "Z9"
    fields[1]["name"] = "Z9_0000"


def _device_name(fields: list[dict[str, Any]]) -> None:
    fields[1]["name"] = "nul"


def _case_only(fields: list[dict[str, Any]]) -> None:
    fields[1]["name"] = fields[0]["name"].lower()


@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        (
            _rename_second,
            "field '../x' of well 'A1': '../x' cannot be a frame's field name in a "
            "file path: only letters, digits, '_' and '-' are",
        ),
        (
            _duplicate_first,
            "two fields of well A1 are named A1_0000, so they would write one "
            "file: run scan-plan again with the stand as it is now",
        ),
        (
            _foreign_well,
            "field 'Z9_0000' is of well 'Z9', which the scan plan does not list: "
            "run scan-plan again with the stand as it is now",
        ),
        (
            _device_name,
            "field 'nul' of well 'A1': 'nul' is a Windows device name and cannot be "
            "a frame's field name in a file path",
        ),
        (
            _case_only,
            "fields 'A1_0000' of well 'A1' and 'a1_0000' of well 'A1' would write "
            "one file, as the file system does not tell upper from lower case: run "
            "scan-plan again with the stand as it is now",
        ),
    ],
    ids=["dot-dot", "duplicate", "foreign-well", "device-name", "case-only"],
)
def test_a_plan_whose_paths_cannot_be_written_is_refused_before_anything_moves(
    edit: Callable[[list[dict[str, Any]]], None], reason: str, rig: _Rig
) -> None:
    """FM-24: the plan is a run document's, and may have been copied or edited."""
    _edit_plan(rig, edit)

    assert _refused(rig) == reason


def test_two_fields_of_wells_that_differ_only_in_case_would_write_one_file(
    rig: _Rig,
) -> None:
    """The well is folded too: ``a1`` and ``A1`` are one folder on NTFS and the default APFS."""

    def edit(result: dict[str, Any]) -> None:
        result["wells"] = [*result["wells"], "a1"]
        result["fields"][1]["well"] = "a1"
        result["fields"][1]["name"] = result["fields"][0]["name"]

    _edit_plan_result(rig, edit)

    assert _refused(rig) == (
        "fields 'A1_0000' of well 'A1' and 'A1_0000' of well 'a1' would write one "
        "file, as the file system does not tell upper from lower case: run "
        "scan-plan again with the stand as it is now"
    )


def test_the_paths_are_resolved_once_before_the_scan(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FM-116: a ``resolve`` at every frame is a share that can drop at every frame (24 calls before)."""
    real = scan_plugin.resolve_in_run
    calls: list[str] = []

    def counted(run_dir: Path, relative: str) -> Path:
        calls.append(relative)
        return real(run_dir, relative)

    monkeypatch.setattr(scan_plugin, "resolve_in_run", counted)

    assert len(_result(_scan(rig)).frames) == 12

    assert len(calls) == 12
    assert len(set(calls)) == 12


def test_a_share_that_drops_while_the_paths_are_checked_is_unreadable_not_a_plan_error(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FM-116: a ``ValueError`` whose cause is an ``OSError`` is the folder, not the plan's text."""

    def dropped(run_dir: Path, relative: str) -> Path:
        cause = OSError(64, "The specified network name is no longer available")
        raise ValueError(f"{relative!r} cannot be resolved") from cause

    monkeypatch.setattr(scan_plugin, "resolve_in_run", dropped)

    with pytest.raises(PluginRunError) as raised:
        _scan(rig)

    assert raised.value.reason == (
        "the run folder cannot be read (The specified network name is no longer "
        "available): check the disk or the network share, then run scan --resume"
    )
    assert raised.value.__context__ is None  # raised outside the handler (FM-98)
    assert rig.stage.moves == 0
    assert not (rig.run_dir / "scan").exists()


# The longest path the scan writes is the temporary file beside a frame, 18
# characters longer than its name. Every frame of the 12 has the same length.
_TEMPORARY_BESIDE_A_FRAME = len("/scan/" + "t" * 12 + "/A1/A1_0000.tif") + 18


def _longest_path_chars(rig: _Rig) -> int:
    return len(str(rig.run_dir.resolve())) + _TEMPORARY_BESIDE_A_FRAME


def test_a_path_that_windows_would_refuse_is_refused_before_anything_moves(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Item 4: a path of 260 characters or more fails at the first write on a PC without long paths."""
    n = _longest_path_chars(rig)
    monkeypatch.setattr(scan_plugin, "ON_WINDOWS", True)
    monkeypatch.setattr(scan_plugin, "MAX_PATH", n)

    assert _refused(rig) == (
        f"a frame's path would reach {n} characters while it is written, and "
        f"Windows takes {n - 1} at most unless long paths are enabled (not "
        "assumed): move the run document to a shorter folder, then run scan again"
    )


def test_a_path_one_short_of_the_limit_is_written(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scan_plugin, "ON_WINDOWS", True)
    monkeypatch.setattr(scan_plugin, "MAX_PATH", _longest_path_chars(rig) + 1)

    assert len(_result(_scan(rig)).frames) == 12


def test_a_long_path_is_not_refused_off_windows(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scan_plugin, "ON_WINDOWS", False)
    monkeypatch.setattr(scan_plugin, "MAX_PATH", 1)

    assert len(_result(_scan(rig)).frames) == 12


def _longer_last_name(fields: list[dict[str, Any]]) -> None:
    fields[-1]["name"] = "B2_0003_a_longer_name"


def test_the_longest_path_of_all_the_fields_is_the_one_checked(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not the first field's: a well of a bigger plate, or a longer name, comes later."""
    _edit_plan(rig, _longer_last_name)
    longest = len(str(rig.run_dir.resolve())) + len(
        "/scan/" + "t" * 12 + "/B2/B2_0003_a_longer_name.tif"
    )
    n = longest + 18
    monkeypatch.setattr(scan_plugin, "ON_WINDOWS", True)
    monkeypatch.setattr(scan_plugin, "MAX_PATH", n)

    # The first eleven fields are shorter than the limit: only the last is refused.
    assert _refused(rig) == (
        f"a frame's path would reach {n} characters while it is written, and "
        f"Windows takes {n - 1} at most unless long paths are enabled (not "
        "assumed): move the run document to a shorter folder, then run scan again"
    )

    monkeypatch.setattr(scan_plugin, "MAX_PATH", n + 1)
    assert len(_result(_scan(rig)).frames) == 12


# ------------------------------------------------------------- at every well


def test_a_turret_turned_mid_well_stops_the_scan_at_the_end_of_that_well(
    rig: _Rig,
) -> None:
    """Turned after A2's second field: A2 is not marked done, A1 is kept (FM-103)."""
    turret = _Turret()
    rig.microscope.override(ObjectiveTurret, turret)

    def turn() -> None:
        turret.now = FORTY

    with pytest.raises(PluginRunError) as raised:
        _scan(rig, on_progress=_at(6, turn))

    assert raised.value.reason == (
        f"the objective in place is now {FORTY!r} at the end of well A2; the scan "
        f"was planned for {IN_PLACE!r}: turn the turret back to {IN_PLACE!r}, then "
        "run scan --resume"
    )
    assert _stored(rig).status is StageStatus.failed
    checkpoint = _checkpoint(rig)
    # A2's last two frames were taken under the 40x: A2 is not marked done.
    assert checkpoint.wells_done == ("A1",)
    assert len(checkpoint.frames) == 4
    assert rig.stage.moves == 8
    assert turret.selects == []


def test_a_turret_turned_after_a_wells_last_field_does_not_keep_that_well(
    rig: _Rig,
) -> None:
    """Turned after A1's last frame: refused before A2's first move, A1 not kept.

    The check at the end of A1 runs after A1's last progress report, so it sees
    the turn; A1's frames were all taken before it, but the check cannot tell
    when the turret turned, and redoing a well is cheaper than a wrong one.
    """
    turret = _Turret()
    rig.microscope.override(ObjectiveTurret, turret)

    def turn() -> None:
        turret.now = FORTY

    with pytest.raises(PluginRunError, match="at the end of well A1;"):
        _scan(rig, on_progress=_at(4, turn))

    assert rig.stage.moves == 4
    assert _stored(rig).checkpoint is None  # no well was marked done


@pytest.mark.parametrize(
    ("now_um", "text"),
    [(1 / 1.5, "0.666667"), (1.05, "1.05"), (math.nan, "nan")],
    ids=["lever", "five-percent", "nan"],
)
def test_a_changed_pixel_size_stops_the_scan(
    now_um: float, text: str, rig: _Rig
) -> None:
    """FM-103 (the lever), and a 5 % drift that a calibration's 10 % would let through; FM-104."""

    def lever() -> None:
        rig.camera.reported_um = now_um

    with pytest.raises(PluginRunError) as raised:
        _scan(rig, on_progress=_at(6, lever))

    assert raised.value.reason == (
        f"the camera reports {text} µm per pixel at the end of well A2, 1 at the "
        "start of the scan (the magnifier lever, a binning): set it back, then "
        "run scan --resume"
    )
    assert rig.stage.moves == 8
    assert _checkpoint(rig).wells_done == ("A1",)


def test_a_pixel_size_within_one_percent_does_not_stop_the_scan(rig: _Rig) -> None:
    def drift() -> None:
        rig.camera.reported_um = 1.005

    assert len(_result(_scan(rig, on_progress=_at(6, drift))).frames) == 12


def test_a_frame_shape_changed_mid_scan_stops_at_the_end_of_its_well(
    rig: _Rig,
) -> None:
    def binning() -> None:
        rig.camera.reported_shape = (48, 64)

    with pytest.raises(
        PluginRunError, match=r"\(48, 64\) pixels at the end of well A2"
    ):
        _scan(rig, on_progress=_at(6, binning))
    assert rig.stage.moves == 8
    assert _checkpoint(rig).wells_done == ("A1",)


def test_a_frame_of_another_shape_ends_the_scan(rig: _Rig) -> None:
    plan = _plan(rig)
    rig.camera.transposed_snap = 3

    with pytest.raises(PluginRunError) as raised:
        _scan(rig)

    assert raised.value.reason == (
        "the frame of A1_0002 has shape (128, 96); the plan's frames are (96, 128): "
        "check the camera's binning and region of interest, then run scan --resume"
    )
    third = plan.fields[2]
    assert not any(path.stem == third.name for path in _tiffs(rig))
    assert len(_tiffs(rig)) == 2


# -------------------------------------------------------------- failed fields


def test_one_failed_field_is_recorded_and_skipped(rig: _Rig) -> None:
    plan = _plan(rig)
    rig.stage.fail = {2: HardwareError("the stage did not answer\nsecond line")}

    result = _result(_scan(rig))

    second = plan.fields[1]
    assert len(result.failed) == 1
    failed = result.failed[0]
    assert (failed.well, failed.index, failed.name) == (
        second.well,
        second.index,
        second.name,
    )
    assert (failed.x_um, failed.y_um) == (second.x_um, second.y_um)  # the target
    assert failed.error == "HardwareError: the stage did not answer"
    assert len(result.frames) == 11
    assert second.name not in {f.name for f in result.frames}
    assert len(_tiffs(rig)) == 11


def test_a_refused_move_is_a_failed_field(rig: _Rig) -> None:
    rig.stage.fail = {2: SafetyRefusedError("the target is outside the soft limits")}

    result = _result(_scan(rig))

    assert len(result.failed) == 1
    assert result.failed[0].error.startswith("SafetyRefusedError: ")
    assert len(result.frames) == 11


def test_three_failed_fields_in_a_row_fail_the_scan_with_the_checkpoint_kept(
    rig: _Rig,
) -> None:
    rig.stage.fail = {n: HardwareError(f"no answer {n}") for n in (5, 6, 7)}

    with pytest.raises(PluginRunError) as raised:
        _scan(rig)

    assert raised.value.reason == (
        "3 fields failed in a row, the last A2_0002: HardwareError: no answer 7; "
        "the checkpoint keeps 1 wells: check the stage, then run scan --resume"
    )
    assert raised.value.__context__ is None  # raised outside the handler
    stored = _stored(rig)
    assert stored.status is StageStatus.failed
    checkpoint = _checkpoint(rig)
    assert checkpoint.wells_done == ("A1",)
    assert len(checkpoint.frames) == 4
    assert checkpoint.failed == ()


def test_failures_not_in_a_row_do_not_fail_the_scan(rig: _Rig) -> None:
    rig.stage.fail = {n: HardwareError("no answer") for n in (2, 4)}

    result = _result(_scan(rig, max_failed_in_row=2))

    assert [f.name for f in result.failed] == ["A1_0001", "A1_0003"]
    assert len(result.frames) == 10


def test_failures_in_a_row_are_counted_across_a_well(rig: _Rig) -> None:
    """A1's last field and A2's first two: three in a row, though in two wells."""
    rig.stage.fail = {n: HardwareError(f"no answer {n}") for n in (4, 5, 6)}

    with pytest.raises(
        PluginRunError, match="3 fields failed in a row, the last A2_0001: "
    ):
        _scan(rig)

    checkpoint = _checkpoint(rig)
    assert checkpoint.wells_done == ("A1",)
    # A1 was marked done with its failed field, which the checkpoint keeps.
    assert [f.name for f in checkpoint.failed] == ["A1_0003"]
    assert len(checkpoint.frames) == 3


def test_a_scan_where_every_field_failed_is_failed_with_its_checkpoint_kept(
    rig: _Rig,
) -> None:
    """A stage that refuses 12 moves is not a scan of 12 failed fields that is ``done``: ``cells`` would refuse it hours later."""
    timeout = DeviceTimeoutError("the stage did not answer in 60 s")
    rig.stage.fail = {n: timeout for n in range(1, 13)}
    reason = (
        "every field failed (12), the first A1_0000: DeviceTimeoutError: the stage "
        "did not answer in 60 s: check the stage and the camera, then run scan "
        "again without --resume (a resume skips the wells already walked)"
    )

    with pytest.raises(PluginRunError) as raised:
        _scan(rig, max_failed_in_row=100)

    assert raised.value.reason == reason
    assert _stored(rig).status is StageStatus.failed
    checkpoint = _checkpoint(rig)
    assert checkpoint.wells_done == ("A1", "A2", "B2")
    assert len(checkpoint.failed) == 12
    assert checkpoint.frames == ()
    assert rig.camera.snaps == 0
    assert _tiffs(rig) == []

    # The checkpoint keeps every well, so a resume meets the same refusal, with no move.
    with pytest.raises(PluginRunError) as again:
        _scan(rig, resume=True, max_failed_in_row=100)
    assert again.value.reason == reason
    assert rig.stage.moves == 12

    # The way out is the one the message says: without --resume, on a stage that answers.
    rig.stage.fail = {}
    assert len(_result(_scan(rig)).frames) == 12


def test_one_frame_among_failed_fields_keeps_the_scan_done(rig: _Rig) -> None:
    rig.stage.fail = {n: HardwareError("no answer") for n in range(1, 12)}

    result = _result(_scan(rig, max_failed_in_row=100))

    assert len(result.frames) == 1
    assert len(result.failed) == 11


def test_a_resume_whose_remaining_fields_all_failed_keeps_the_frames_and_is_done(
    rig: _Rig,
) -> None:
    """The checkpoint's four frames are a scan: the failed wells are listed, not the end of it.

    Stopped here and not by the ``stopped`` fixture: a resume refuses parameters
    that differ, and this one runs with ``max_failed_in_row=100``.
    """
    stop = threading.Event()
    _scan(rig, stop=stop, on_progress=_at(5, stop.set), max_failed_in_row=100)
    assert _checkpoint(rig).wells_done == ("A1",)
    rig.stage.moves = 0
    rig.stage.fail = {n: HardwareError("no answer") for n in range(1, 9)}

    result = _result(_scan(rig, resume=True, max_failed_in_row=100))

    assert len(result.frames) == 4
    assert len(result.failed) == 8
    assert rig.stage.moves == 8


def test_a_dry_run_where_every_move_failed_is_failed_too(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    """In a dry run the walked moves are the fields: none walked is a scan of nothing."""
    rig = _build(demo_microscope_dry, tmp_path)
    _plan(rig)
    rig.stage.fail = {n: HardwareError("no answer") for n in range(1, 13)}

    with pytest.raises(PluginRunError) as raised:
        _scan(rig, max_failed_in_row=100)

    assert raised.value.reason == (
        "every field failed (12), the first A1_0000: HardwareError: no answer: "
        "check the stage and the camera, then run scan again without --resume (a "
        "resume skips the wells already walked)"
    )
    assert _stored(rig).status is StageStatus.failed


def test_a_dry_run_with_one_failed_move_among_the_walked_ones_is_done(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    """The walked moves are a dry run's frames: eleven of them make a scan."""
    rig = _build(demo_microscope_dry, tmp_path)
    _plan(rig)
    rig.stage.fail = {3: HardwareError("no answer")}

    result = _result(_scan(rig, max_failed_in_row=100))

    assert [f.name for f in result.failed] == ["A1_0002"]
    assert rig.stage.moves == 12
    assert result.assumed == (_DRY, "dry run: 12 fields walked, no frame taken")


def test_a_snap_that_times_out_is_a_failed_field(rig: _Rig) -> None:
    plan = _plan(rig)
    rig.camera.fail = {3: DeviceTimeoutError("the camera did not answer in 5 s")}

    result = _result(_scan(rig))

    assert [f.name for f in result.failed] == [plan.fields[2].name]
    assert result.failed[0].error == (
        "DeviceTimeoutError: the camera did not answer in 5 s"
    )
    assert len(result.frames) == 11
    assert rig.stage.moves == 12


def test_a_halt_is_not_a_failed_field(rig: _Rig) -> None:
    """FM-64: the emergency stop ends the scan; it is not a field to skip."""
    try:
        with pytest.raises(MicroscopeHaltedError):
            _scan(rig, on_progress=_at(5, rig.microscope.stop))
    finally:
        rig.microscope.resume()

    assert _stored(rig).status is StageStatus.failed
    checkpoint = _checkpoint(rig)
    assert checkpoint.failed == ()
    assert checkpoint.wells_done == ("A1",)
    assert rig.stage.moves == 6
    assert len(_tiffs(rig)) == 5


def test_a_stopped_motion_is_not_a_failed_field(rig: _Rig) -> None:
    rig.stage.fail = {3: MotionStoppedError("xy_stage XY")}

    with pytest.raises(MotionStoppedError):
        _scan(rig)

    assert _stored(rig).status is StageStatus.failed
    assert _stored(rig).checkpoint is None
    assert rig.stage.moves == 3


def _fail_write(monkeypatch: pytest.MonkeyPatch, call: int, error: OSError) -> None:
    """Make the ``call``-th frame write of the scan raise ``error``; the others are real."""
    real = scan_plugin.write_atomically
    calls = 0

    def write(path: Path, data: bytes, *, make_parents: bool = True) -> None:
        nonlocal calls
        calls += 1
        if calls == call:
            raise error
        real(path, data, make_parents=make_parents)

    monkeypatch.setattr(scan_plugin, "write_atomically", write)


def _token(rig: _Rig) -> str:
    """The folder of the frames under ``scan/``: the token the scan chose."""
    (folder,) = (rig.run_dir / "scan").iterdir()
    return folder.name


def test_a_full_disk_writing_a_frame_ends_the_scan_with_what_to_do(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fail_write(
        monkeypatch,
        2,
        AtomicWriteError(OSError(errno.ENOSPC, "No space left on device")),
    )

    with pytest.raises(PluginRunError) as raised:
        _scan(rig)

    assert raised.value.reason == (
        f"the frame scan/{_token(rig)}/A1/A1_0001.tif could not be written (No "
        "space left on device): free some space if the disk is full, or check the "
        "network share, then run scan --resume"
    )
    assert raised.value.__context__ is None  # raised outside the handler (FM-98)
    stored = _stored(rig)
    assert stored.status is StageStatus.failed
    assert stored.checkpoint is None  # no well was done: no failed field anywhere
    assert rig.stage.moves == 2


@pytest.mark.parametrize(
    "error",
    [
        AtomicWriteError(
            OSError(64, "The specified network name is no longer available")
        ),
        OSError(64, "The specified network name is no longer available"),
        # Only the final rename failed, so the temporary file is kept: a share
        # that dropped is still not a viewer holding the file open.
        AtomicWriteError(
            OSError(64, "The specified network name is no longer available"),
            kept=Path("kept.smc-tmp"),
        ),
    ],
    ids=["atomic-write-error", "plain-oserror", "rename-failed-with-kept"],
)
def test_a_share_that_drops_while_a_frame_is_written_says_check_the_share(
    error: OSError, rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FM-116: a share that drops is an ``OSError`` of the write, whoever raises it, and never a ``ValueError``."""
    _fail_write(monkeypatch, 3, error)

    with pytest.raises(PluginRunError) as raised:
        _scan(rig)

    assert raised.value.reason == (
        f"the frame scan/{_token(rig)}/A1/A1_0002.tif could not be written (The "
        "specified network name is no longer available): free some space if the "
        "disk is full, or check the network share, then run scan --resume"
    )
    assert rig.stage.moves == 3


def test_a_frame_held_open_is_a_plugin_run_error_that_says_close_it(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows refuses to replace a file a viewer holds open: ``kept`` is set, the cause is a ``PermissionError``."""
    held = AtomicWriteError(
        PermissionError(errno.EACCES, "Permission denied"), kept=Path("held.smc-tmp")
    )
    # An AtomicWriteError is an OSError, not a PermissionError: the cause says which.
    assert not isinstance(held, PermissionError)
    _fail_write(monkeypatch, 2, held)

    with pytest.raises(PluginRunError) as raised:
        _scan(rig)

    assert raised.value.reason == (
        f"the frame scan/{_token(rig)}/A1/A1_0001.tif cannot be replaced: another "
        "program holds it open (a viewer, a backup or antivirus agent): close it, "
        "then run scan --resume"
    )
    assert raised.value.__context__ is None  # raised outside the handler (FM-98)
    assert rig.stage.moves == 2
    assert _stored(rig).status is StageStatus.failed


def test_a_permission_error_with_nothing_kept_is_not_a_held_file(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A read-only folder refuses the temporary file: nothing is kept, and no viewer holds anything."""
    _fail_write(
        monkeypatch,
        2,
        AtomicWriteError(PermissionError(errno.EACCES, "Permission denied")),
    )

    with pytest.raises(PluginRunError) as raised:
        _scan(rig)

    assert raised.value.reason == (
        f"the frame scan/{_token(rig)}/A1/A1_0001.tif could not be written "
        "(Permission denied): free some space if the disk is full, or check the "
        "network share, then run scan --resume"
    )


def test_an_interrupt_writing_a_frame_is_not_turned_into_a_run_error(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only an ``OSError`` is the write's failure: the operator's Ctrl-C passes through."""

    def interrupted(path: Path, data: bytes, *, make_parents: bool = True) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(scan_plugin, "write_atomically", interrupted)

    with pytest.raises(KeyboardInterrupt):
        _scan(rig)


class _Held:
    """Something only a callee's frame holds: alive exactly as long as that frame is."""

    def __init__(self, run_dir: Path | None = None) -> None:
        self.run_dir = run_dir


def test_a_failed_write_leaves_no_reference_cycle(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """FM-98: the caught ``OSError``'s traceback reaches ``_write_frame``'s frame, so no local may keep it.

    A frame kept alive keeps what it holds (the core, through ``run()``'s frame)
    until the cyclic collector, which an exception escaping the command does not
    wait for. The collector is off here, so only reference counts free it.
    """
    plan = _plan(rig)
    planned = plan.fields[0]
    target = scan_plugin._Target("scan/tok/A1/A1_0000.tif", tmp_path / "A1_0000.tif")
    meta = ScanFrame(
        well=planned.well,
        index=planned.index,
        name=planned.name,
        file=target.relative,
        x_um=planned.x_um,
        y_um=planned.y_um,
        z_um=None,
        focus="none",
        pfs_offset=None,
        t_s=0.0,
    )

    def full_disk(path: Path, data: bytes, *, make_parents: bool = True) -> None:
        raise AtomicWriteError(OSError(errno.ENOSPC, "No space left on device"))

    monkeypatch.setattr(scan_plugin, "write_atomically", full_disk)
    pixels = np.zeros(SHAPE, dtype=np.uint16)
    alive = weakref.ref(pixels)
    gc.disable()
    try:
        with contextlib.suppress(PluginRunError):
            scan_plugin._write_frame(plan, planned, target, pixels, meta)
        del pixels
        assert alive() is None
    finally:
        gc.enable()


def test_a_refused_path_check_leaves_no_reference_cycle(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FM-98: the dropped share's ``OSError`` carries the resolver's frame, whose caller is ``_paths``."""
    plan = _plan(rig)

    def dropped(run_dir: Path, relative: str) -> Path:
        try:
            raise OSError(64, "The specified network name is no longer available")
        except OSError as exc:
            raise ValueError(f"{relative!r} cannot be resolved") from exc

    monkeypatch.setattr(scan_plugin, "resolve_in_run", dropped)
    ctx = _Held(rig.run_dir)
    alive = weakref.ref(ctx)
    gc.disable()
    try:
        with contextlib.suppress(PluginRunError):
            scan_plugin._paths(ctx, plan, "0123456789ab")  # type: ignore[arg-type]
        del ctx
        assert alive() is None
    finally:
        gc.enable()


# ---------------------------------------------------------------- the landing


def _off_target_line(planned: PlannedField, by_um: float) -> str:
    """A failed field's error for a landing ``by_um`` along x, against the 10x's 4.8 µm.

    Built from the plan's field and the error the test added, not read from
    the code: the demo rounds a command by up to 0.015 µm, which no ``.1f``
    digit of these numbers shows.
    """
    return (
        f"StageOffTarget: the readback is {by_um:.1f} µm from the target, more "
        f"than 4.8 µm (target ({planned.x_um:.1f}, {planned.y_um:.1f}), readback "
        f"({planned.x_um + by_um:.1f}, {planned.y_um:.1f}))"
    )


def test_a_field_that_lands_off_target_is_a_failed_field_and_nothing_else_is_done(
    rig: _Rig,
) -> None:
    """FM-104: a move that returned is not a move that arrived; no frame of the wrong place."""
    plan = _plan(rig)
    af = _Autofocus(engaged=True, locked=True)
    rig.microscope.override(Autofocus, af)
    rig.stage.landing_error_um = {2: (6.0, 0.0)}
    _marking_moves(rig, af, lambda _n: None)

    result = _result(_scan(rig))

    second = plan.fields[1]
    assert len(result.failed) == 1
    failed = result.failed[0]
    assert (failed.well, failed.index, failed.name) == (
        second.well,
        second.index,
        second.name,
    )
    assert (failed.x_um, failed.y_um) == (second.x_um, second.y_um)  # the target
    assert failed.error == _off_target_line(second, 6.0)
    assert len(result.frames) == 11
    assert second.name not in {f.name for f in result.frames}
    assert len(_tiffs(rig)) == 11
    assert rig.camera.snaps == 11
    # The failed field read nothing from the autofocus: the lock once before the
    # scan and once for each of the 11 frames, the offset for the frames only.
    assert af.calls.count("is_locked") == 12
    assert af.calls.count("offset_native") == 11
    # Nothing at all between the failed field's move and the next; the
    # engages are the three wells' first fields' (#416).
    assert _between_moves(af)[2] == []
    assert af.calls.count("engage") == 3


def test_a_field_off_target_does_not_engage_the_autofocus(rig: _Rig) -> None:
    """An ``engage()`` drives Z: it is not spent on a field that is not photographed."""
    af = _Autofocus(engaged=True, locked=True)
    rig.microscope.override(Autofocus, af)
    rig.stage.landing_error_um = {2: (6.0, 0.0)}
    _marking_moves(rig, af, lambda n: af.lose_lock() if n in (2, 3) else None)

    result = _result(_scan(rig))

    assert len(result.failed) == 1
    cut = _between_moves(af)
    assert "engage" not in cut[2]  # field 2's lost lock is left to field 3
    assert cut[3].count("engage") == 1
    # Field 3's and the three wells' first fields' (#416).
    assert af.calls.count("engage") == 4
    assert [f.focus for f in result.frames] == ["locked"] * 11


def test_a_landing_within_the_tolerance_is_a_frame(rig: _Rig) -> None:
    plan = _plan(rig)
    rig.stage.landing_error_um = {2: (4.0, 0.0)}

    result = _result(_scan(rig))

    assert len(result.frames) == 12
    assert result.failed == ()
    assert result.frames[1].x_um == pytest.approx(plan.fields[1].x_um + 4.0, abs=0.05)


@pytest.mark.parametrize(
    ("landing", "failed"),
    [((3.5, 3.5), 1), ((3.5, 0.0), 0), ((0.0, -3.5), 0), ((-3.5, -3.5), 1)],
    ids=["both-axes", "x-only", "y-only", "both-negative"],
)
def test_the_landing_error_is_the_distance_not_one_axis(
    landing: tuple[float, float], failed: int, rig: _Rig
) -> None:
    """3.5 µm on each axis is 4.95 µm off, past the 4.8 µm that neither axis reaches."""
    rig.stage.landing_error_um = {2: landing}

    result = _result(_scan(rig))

    assert len(result.failed) == failed
    assert len(result.frames) == 12 - failed


@pytest.mark.parametrize(
    "landing", [(5.5, 0.0), (0.0, 5.5)], ids=["along-x", "along-y"]
)
def test_the_tolerance_is_of_the_smaller_side_of_the_field(
    landing: tuple[float, float], rig: _Rig
) -> None:
    """FM-73: the field is 128 x 96 µm; 5 % of the larger side (6.4 µm) would take a 5.5 µm landing."""
    plan = _plan(rig)
    assert plan.fov_um == (128.0, 96.0)
    rig.stage.landing_error_um = {2: landing}

    result = _result(_scan(rig))

    assert [f.name for f in result.failed] == [plan.fields[1].name]
    assert len(result.frames) == 11


def test_the_tolerance_is_a_parameter(rig: _Rig) -> None:
    rig.stage.landing_error_um = {2: (6.0, 0.0)}

    # 10 % of 96 µm is 9.6 µm: the 6.0 µm landing is a frame.
    result = _result(_scan(rig, landing_tolerance=0.1))

    assert len(result.frames) == 12
    assert result.failed == ()
    for bad in (0.0, 0.6, math.nan):
        with pytest.raises(ValueError, match="landing_tolerance"):
            ScanParams(landing_tolerance=bad)


def test_the_tolerance_bound_is_open_below_and_closed_above() -> None:
    """FM-43: a fraction of nothing fails every field, and half a side is the most one may take."""
    assert ScanParams(landing_tolerance=0.5).landing_tolerance == 0.5
    assert ScanParams(landing_tolerance=1e-9).landing_tolerance == 1e-9
    with pytest.raises(ValueError, match=r"less than or equal to 0\.5"):
        ScanParams(landing_tolerance=0.5000001)
    with pytest.raises(ValueError, match="greater than 0"):
        ScanParams(landing_tolerance=0.0)


def test_failures_off_target_not_in_a_row_do_not_fail_the_scan(rig: _Rig) -> None:
    """The next frame resets the count: two off-target fields apart are not two in a row."""
    rig.stage.landing_error_um = {2: (6.0, 0.0), 4: (6.0, 0.0)}

    result = _result(_scan(rig, max_failed_in_row=2))

    assert [f.name for f in result.failed] == ["A1_0001", "A1_0003"]
    assert len(result.frames) == 10


def test_a_readback_that_is_not_a_number_is_a_failed_field(rig: _Rig) -> None:
    """FM-104: ``nan`` is not within any tolerance, and is not a pydantic error out of ``ScanFrame``."""
    plan = _plan(rig)
    rig.stage.report = {2: XY(math.nan, math.nan)}

    result = _result(_scan(rig))

    second = plan.fields[1]
    assert len(result.failed) == 1
    assert result.failed[0].error == (
        "StageOffTarget: the readback is nan µm from the target, more than 4.8 µm "
        f"(target ({second.x_um:.1f}, {second.y_um:.1f}), readback (nan, nan))"
    )
    assert len(result.frames) == 11


def test_three_fields_off_target_in_a_row_fail_the_scan(rig: _Rig) -> None:
    """A stage that is stuck lands off target at every field: ``max_failed_in_row`` ends it."""
    plan = _plan(rig)
    rig.stage.landing_error_um = {n: (6.0, 0.0) for n in (1, 2, 3)}

    with pytest.raises(PluginRunError) as raised:
        _scan(rig)

    assert raised.value.reason == (
        f"3 fields failed in a row, the last A1_0002: "
        f"{_off_target_line(plan.fields[2], 6.0)}; the checkpoint keeps 0 wells: "
        "check the stage, then run scan --resume"
    )
    assert rig.stage.moves == 3
    assert rig.camera.snaps == 0


def test_a_dry_run_does_not_compare_the_readback(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    """The layer's dry-run readback is the target: nothing is measured, so nothing is compared."""
    rig = _build(demo_microscope_dry, tmp_path)
    plan = _plan(rig)
    rig.stage.report = {2: XY(1e6, 1e6)}

    result = _result(_scan(rig))

    assert result.failed == ()
    assert rig.stage.moves == len(plan.fields)
    assert result.assumed == (_DRY, "dry run: 12 fields walked, no frame taken")


def test_the_same_readback_on_a_real_stand_is_a_failed_field(rig: _Rig) -> None:
    rig.stage.report = {2: XY(1e6, 1e6)}

    result = _result(_scan(rig))

    assert [f.name for f in result.failed] == ["A1_0001"]
    assert result.failed[0].error.endswith("readback (1000000.0, 1000000.0))")


@pytest.mark.parametrize(
    "fov", [(0.0, 96.0), (128.0, -1.0)], ids=["no-width", "negative"]
)
def test_a_plan_with_no_field_of_view_is_refused_before_anything_moves(
    fov: tuple[float, float], rig: _Rig
) -> None:
    """An edited run document: a tolerance of nothing would fail every field, or none."""

    def edit(result: dict[str, Any]) -> None:
        result["fov_um"] = list(fov)

    _edit_plan_result(rig, edit)

    assert _refused(rig) == (
        f"the plan's field of view {fov} µm is not positive: run scan-plan again "
        "with the stand as it is now"
    )


# ------------------------------------------------------------------- resume


@pytest.fixture
def stopped(rig: _Rig) -> _Rig:
    """The rig after a scan stopped by the operator after the first field of A2."""
    stop = threading.Event()
    record = _scan(rig, stop=stop, on_progress=_at(5, stop.set))
    assert record.status is StageStatus.stopped
    assert _checkpoint(rig).wells_done == ("A1",)
    # The stop is honoured before the next move, not after it.
    assert rig.stage.moves == 5
    assert rig.camera.snaps == 5
    rig.stage.moves = 0
    rig.camera.snaps = 0
    return rig


def test_a_stopped_scan_resumes_with_the_same_token(stopped: _Rig) -> None:
    checkpoint = _checkpoint(stopped)
    token = checkpoint.frames[0].file.split("/")[1]

    result = _result(_scan(stopped, resume=True))

    assert result.folder == f"scan/{token}"
    assert len(result.frames) == 12
    names = [f.name for f in result.frames]
    assert len(set(names)) == 12
    assert result.frames[:4] == checkpoint.frames
    # A2 was not done, so it is scanned whole again, and then B2.
    assert stopped.stage.moves == 8
    assert len(_tiffs(stopped)) == 12


def test_a_resume_keeps_the_failed_fields_of_the_wells_done(rig: _Rig) -> None:
    rig.stage.fail = {2: HardwareError("no answer")}
    stop = threading.Event()
    _scan(rig, stop=stop, on_progress=_at(5, stop.set))
    assert [f.name for f in _checkpoint(rig).failed] == ["A1_0001"]
    rig.stage.fail = {}

    result = _result(_scan(rig, resume=True))

    assert [f.name for f in result.failed] == ["A1_0001"]
    assert result.failed[0].error == "HardwareError: no answer"
    assert len(result.frames) == 11


def test_a_resume_whose_checkpoint_names_a_well_the_plan_lacks_is_refused(
    stopped: _Rig,
) -> None:
    record = _stored(stopped)
    assert record.checkpoint is not None
    write_stage(
        stopped.run_doc,
        record.model_copy(
            update={"checkpoint": {**record.checkpoint, "wells_done": ["A1", "Z9"]}}
        ),
    )

    with pytest.raises(PluginRunError) as raised:
        _scan(stopped, resume=True)

    assert raised.value.reason == (
        "the checkpoint names well Z9, which the scan plan does not have: run scan "
        "without --resume"
    )
    assert stopped.stage.moves == 0


def test_a_run_folder_that_cannot_be_read_is_not_a_missing_frame(
    stopped: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FM-116: Windows raises a dropped share out of ``resolve``; ``--resume`` must stay the advice."""

    def dropped(run_dir: Path, relative: str) -> Path:
        cause = OSError(64, "The specified network name is no longer available")
        raise ValueError(f"{relative!r} cannot be resolved") from cause

    monkeypatch.setattr(scan_plugin, "resolve_in_run", dropped)

    with pytest.raises(PluginRunError) as raised:
        _scan(stopped, resume=True)

    assert raised.value.reason == (
        "the run folder cannot be read (The specified network name is no longer "
        "available): check the disk or the network share, then run scan --resume"
    )
    assert stopped.stage.moves == 0
    assert _checkpoint(stopped).wells_done == ("A1",)  # kept for that --resume


def test_a_resume_after_a_frame_held_open_rewrites_the_well(
    stopped: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The well a viewer blocked is scanned again whole once the viewer is closed."""
    token = _checkpoint(stopped).token
    with monkeypatch.context() as patch:
        _fail_write(
            patch,
            1,
            AtomicWriteError(
                PermissionError(errno.EACCES, "Permission denied"),
                kept=Path("held.smc-tmp"),
            ),
        )
        with pytest.raises(PluginRunError) as raised:
            _scan(stopped, resume=True)

    assert raised.value.reason == (
        f"the frame scan/{token}/A2/A2_0000.tif cannot be replaced: another "
        "program holds it open (a viewer, a backup or antivirus agent): close it, "
        "then run scan --resume"
    )
    assert _stored(stopped).status is StageStatus.failed
    assert _checkpoint(stopped).wells_done == ("A1",)  # kept for that --resume

    result = _result(_scan(stopped, resume=True))

    assert len(result.frames) == 12
    assert result.folder == f"scan/{token}"
    assert len(_tiffs(stopped)) == 12


def test_a_resume_after_the_plan_was_made_again_is_refused(stopped: _Rig) -> None:
    """FM-111: the checkpoint's wells and frames are of the earlier plan."""
    _plan(stopped)

    with pytest.raises(ResumeError) as raised:
        _scan(stopped, resume=True)

    assert raised.value.reason == (
        "scan read its inputs from an earlier run, so its checkpoint no longer "
        "matches them; run it without --resume"
    )
    assert stopped.stage.moves == 0


def test_a_resume_whose_frames_are_missing_is_refused(stopped: _Rig) -> None:
    lost = _checkpoint(stopped).frames[1]
    (stopped.run_dir / lost.file).unlink()

    with pytest.raises(PluginRunError) as raised:
        _scan(stopped, resume=True)

    assert raised.value.reason == (
        f"1 of the checkpoint's 4 frame files are missing from the run folder, "
        f"the first {lost.file}: run scan without --resume"
    )
    assert stopped.stage.moves == 0


def test_a_checkpoint_token_that_is_not_a_token_is_refused(
    stopped: _Rig, tmp_path: Path
) -> None:
    record = _stored(stopped)
    assert record.checkpoint is not None
    write_stage(
        stopped.run_doc,
        record.model_copy(
            update={"checkpoint": {**record.checkpoint, "token": "../../evil"}}
        ),
    )

    with pytest.raises(ResumeError) as raised:
        _scan(stopped, resume=True)

    assert raised.value.reason.startswith(
        "the saved checkpoint is not what scan expects (token: String should match "
        "pattern"
    )
    assert stopped.stage.moves == 0
    assert not (tmp_path.parent / "evil").exists()
    assert not (tmp_path / "evil").exists()


# ---------------------------------------------------------------- autofocus


def test_an_unlocked_autofocus_is_engaged_once_per_field(rig: _Rig) -> None:
    af = _Autofocus(engaged=True, locked=True)
    rig.microscope.override(Autofocus, af)
    rig.stage.after_move = lambda n: af.lose_lock() if n in (2, 3) else None

    result = _result(_scan(rig))

    # Fields 2 and 3, and the three wells' first fields (#416).
    assert af.calls.count("engage") == 5
    assert [f.focus for f in result.frames] == ["locked"] * 12
    assert {f.pfs_offset for f in result.frames} == {af.offset}
    assert result.assumed == (
        _SEED,
        "the autofocus was engaged again on 2 fields and locked on 2 of them",
        _wall_line(3, 3, 3),
    )
    # Switched off at the three walls only; the offset never written.
    assert af.calls.count("disengage") == 3
    assert not {"set_offset_native", "offset_by_native"} & set(af.calls)


def test_a_failed_engage_records_unlocked_frames(rig: _Rig) -> None:
    af = _Autofocus(engaged=True, locked=True)
    af.engage_results = [True, False, True]  # A1's wall, field 2, field 3
    rig.microscope.override(Autofocus, af)
    rig.stage.after_move = lambda n: af.lose_lock() if n == 2 else None

    result = _result(_scan(rig))

    assert [f.focus for f in result.frames] == ["locked", "unlocked"] + ["locked"] * 10
    # Field 2 failed to lock, field 3 locked; and the three walls'.
    assert af.calls.count("engage") == 5
    # Item 9: two attempts, one lock: the line counts both.
    assert result.assumed == (
        _SEED,
        "the autofocus was engaged again on 2 fields and locked on 1 of them",
        _wall_line(3, 3, 3),
    )


def test_an_engage_that_raises_is_the_scans_own_failure_and_is_retried(
    rig: _Rig,
) -> None:
    """FM-129: the protocol leaves PFS off when it gives up; the next field must not read that as the operator's switch-off."""
    af = _Autofocus(engaged=True, locked=True)
    # A1's wall's engage locks; field 2's raises.
    af.engage_results = [True, HardwareError("engage gave up")]
    rig.microscope.override(Autofocus, af)
    rig.stage.after_move = lambda n: af.lose_lock() if n == 2 else None

    result = _result(_scan(rig, max_unlocked_in_row=3))

    assert [f.error for f in result.failed] == ["HardwareError: engage gave up"]
    assert len(result.frames) == 11
    assert [f.focus for f in result.frames] == ["locked"] * 11
    # Field 2's raised, field 3's locked; and the three walls'.
    assert af.calls.count("engage") == 5
    assert result.assumed == (
        _SEED,
        "the autofocus was engaged again on 2 fields and locked on 1 of them",
        _wall_line(3, 3, 3),
    )


def test_a_lock_the_operator_took_ends_the_scans_own_failure(rig: _Rig) -> None:
    """The flag is the scan's own failure only: a lock someone else took clears it.

    The scan's engage fails at field 2; the operator locks PFS by hand before
    field 3 and switches it off before field 4: that switch-off is theirs, and
    the scan must not engage it again (it did, measured while planning #228).
    """
    af = _Autofocus(engaged=True, locked=True)
    af.engage_results = [True, False]  # A1's wall's, field 2's
    rig.microscope.override(Autofocus, af)

    def operator(n: int) -> None:
        if n == 2:
            af.lose_lock()
        elif n == 3:
            af.engaged = af.locked = True
        elif n == 4:
            af.engaged = af.locked = False

    rig.stage.after_move = operator

    result = _result(_scan(rig, max_unlocked_in_row=100))

    # A1's wall's and field 2's: none after the operator's switch-off, not at
    # A2's or B2's wall either.
    assert af.calls.count("engage") == 2
    assert [f.focus for f in result.frames] == ["locked", "unlocked", "locked"] + [
        "unlocked"
    ] * 9
    assert result.assumed == (
        _SEED,
        "the autofocus was engaged again on 1 fields and locked on 0 of them",
        _wall_line(1, 1, 1),
    )


def test_unlocked_fields_in_a_row_fail_the_scan(rig: _Rig) -> None:
    af = _Autofocus(engaged=True, locked=True)
    af.engage_results = [True] + [False] * 12  # A1's wall's locks
    rig.microscope.override(Autofocus, af)
    rig.stage.after_move = lambda n: af.lose_lock() if n >= 2 else None

    with pytest.raises(PluginRunError) as raised:
        _scan(rig, max_unlocked_in_row=2)

    assert raised.value.reason == (
        "the autofocus did not lock on 2 fields in a row, the last A1_0002; the "
        "checkpoint keeps 0 wells: lock it on the sample, then run scan --resume"
    )
    assert rig.camera.snaps == 2


def test_unlocked_fields_not_in_a_row_do_not_fail_the_scan(rig: _Rig) -> None:
    """The count resets on a lock: two lost locks far apart are not two in a row."""
    af = _Autofocus(engaged=True, locked=True)
    # A1's wall's, then fields 2 to 5 (A2's wall finds it off after field 4).
    af.engage_results = [True, False, True, False, True]
    rig.microscope.override(Autofocus, af)
    rig.stage.after_move = lambda n: af.lose_lock() if n in (2, 4) else None

    result = _result(_scan(rig, max_unlocked_in_row=2))

    focus = [f.focus for f in result.frames]
    assert focus == ["locked", "unlocked", "locked", "unlocked"] + ["locked"] * 8


def test_an_autofocus_switched_off_during_the_scan_is_not_engaged_again(
    rig: _Rig,
) -> None:
    """The operator's switch wins: engaging would drive Z to the stored offset's plane (#205)."""
    af = _Autofocus(engaged=True, locked=True)
    rig.microscope.override(Autofocus, af)

    def switch_off(n: int) -> None:
        if n == 3:
            af.engaged = af.locked = False

    rig.stage.after_move = switch_off

    result = _result(_scan(rig, max_unlocked_in_row=20))

    assert af.calls.count("engage") == 1  # A1's wall's, before the switch-off
    assert [f.focus for f in result.frames] == ["locked"] * 2 + ["unlocked"] * 10
    assert result.assumed == (_SEED, _wall_line(1, 1, 1))

    # With the default, the unlocked fields end the scan before the 5th of them.
    rig.camera.snaps = 0
    rig.stage.moves = 0
    af.engaged = af.locked = True
    with pytest.raises(PluginRunError, match="did not lock on 5 fields in a row"):
        _scan(rig)
    assert af.calls.count("engage") == 2  # and this run's A1 wall's
    assert rig.camera.snaps == 6


def test_an_autofocus_left_off_is_never_engaged(rig: _Rig) -> None:
    af = _Autofocus(engaged=False, locked=False)
    rig.microscope.override(Autofocus, af)

    result = _result(_scan(rig))

    assert not MUTATING & set(af.calls)
    assert [f.focus for f in result.frames] == ["off"] * 12
    assert {f.pfs_offset for f in result.frames} == {None}


def test_autofocus_off_reads_only_whether_the_autofocus_is_on(rig: _Rig) -> None:
    """The one read ``off`` makes (m3 §5.7 D2): an autofocus that is off is then never touched."""
    af = RecordingAutofocus(engaged=False)
    rig.microscope.override(Autofocus, af)

    result = _result(_scan(rig, autofocus="off"))

    assert af.calls == ["is_engaged"]
    assert [f.focus for f in result.frames] == ["off"] * 12


_OFF_AND_ON = (
    "autofocus=off, and the autofocus is on: the scan would carry its lock over "
    "every well's wall with no guard (m2 §12.2 D2): run with autofocus=if-engaged "
    "to use it, or switch it off first"
)
_OFF_AND_UNREAD = (
    "autofocus=off, and whether the autofocus is on could not be read ({cause}): a "
    "lock would cross every well's wall: switch it off at the stand, then run the "
    "scan again"
)


@pytest.mark.parametrize("locked", [True, False], ids=["locked", "searching"])
def test_autofocus_off_refuses_an_autofocus_that_is_on_before_anything_moves(
    rig: _Rig, locked: bool
) -> None:
    """``off`` promises not to touch PFS, so a lock the operator left on would cross every wall (m3 §5.7 D2)."""
    af = _Autofocus(engaged=True, locked=locked)
    rig.microscope.override(Autofocus, af)

    reason = _refused(rig, autofocus="off")

    assert reason == _OFF_AND_ON
    # One read, and nothing that acts: the scan does not switch it off for the operator.
    assert af.calls == ["is_engaged"]
    assert af.engaged is True


def test_autofocus_off_refuses_an_autofocus_on_in_a_dry_run_too(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    """It only reads, and a dry run rehearses the refusal the run would meet."""
    rig = _build(demo_microscope_dry, tmp_path)
    _plan(rig)
    af = _Autofocus(engaged=True, locked=True)
    demo_microscope_dry.override(Autofocus, af)

    reason = _refused(rig, autofocus="off")

    assert reason == _OFF_AND_ON
    assert af.calls == ["is_engaged"]


def test_autofocus_off_refuses_an_autofocus_whose_state_cannot_be_read(
    rig: _Rig,
) -> None:
    """Unknown counts as on (FM-19), and the refusal is raised outside the handler (FM-98)."""
    af = RecordingAutofocus(engaged=False, fails="is_engaged")
    rig.microscope.override(Autofocus, af)

    with pytest.raises(PluginRunError) as raised:
        _scan(rig, autofocus="off")

    assert raised.value.reason == _OFF_AND_UNREAD.format(
        cause="CoreError: is_engaged failed on the fake"
    )
    assert raised.value.__context__ is None
    assert raised.value.__cause__ is None
    assert af.calls == ["is_engaged"]
    assert rig.stage.moves == 0
    assert rig.camera.snaps == 0
    assert _stored(rig).status is StageStatus.failed


def test_autofocus_off_says_the_first_line_of_an_unreadable_state(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    af = RecordingAutofocus(engaged=False)

    def fails() -> bool:
        raise CoreError("PFS did not answer\nError in device PFS: 10")

    monkeypatch.setattr(af, "is_engaged", fails)
    rig.microscope.override(Autofocus, af)

    reason = _refused(rig, autofocus="off")

    assert reason == _OFF_AND_UNREAD.format(cause="CoreError: PFS did not answer")


@pytest.mark.parametrize(
    "fault",
    [MicroscopeHaltedError(), MotionStoppedError("the stage was stopped")],
    ids=["halt", "motion-stopped"],
)
def test_a_halt_from_the_read_of_autofocus_off_reaches_the_caller_unchanged(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch, fault: Exception
) -> None:
    """A halt or a stop is not a state that cannot be read (FM-64)."""
    af = RecordingAutofocus(engaged=False)

    def fails() -> bool:
        raise fault

    monkeypatch.setattr(af, "is_engaged", fails)
    rig.microscope.override(Autofocus, af)

    with pytest.raises(type(fault)) as raised:
        _scan(rig, autofocus="off")

    assert raised.value is fault
    assert rig.stage.moves == 0


def test_autofocus_off_on_a_stand_without_an_autofocus_reads_nothing(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_get = rig.microscope.get
    monkeypatch.setattr(
        rig.microscope,
        "get",
        lambda wanted: None if wanted is Autofocus else real_get(wanted),
    )

    result = _result(_scan(rig, autofocus="off"))

    assert [f.focus for f in result.frames] == ["none"] * 12


def test_a_stand_without_an_autofocus_records_none(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_get = rig.microscope.get
    monkeypatch.setattr(
        rig.microscope,
        "get",
        lambda wanted: None if wanted is Autofocus else real_get(wanted),
    )

    result = _result(_scan(rig))

    assert [f.focus for f in result.frames] == ["none"] * 12


# ------------------------------- an autofocus that holds focus one shot at a time (#583)

#: What the scan says of a one-shot autofocus (DF2), words pinned (m4 §11.9 D4).
_REQUIRED_ONE_SHOT = (
    "autofocus=required, and this stand's autofocus holds focus one shot at a time: "
    "it never locks"
)
_PERIODIC_MODE_ON = (
    "the autofocus is on (a periodic mode that another program switched on)"
)


@pytest.mark.parametrize("mode", ["if-engaged", "off"])
def test_a_scan_on_a_one_shot_autofocus_records_no_focus_and_no_offset(
    rig: _Rig, mode: str
) -> None:
    """DF2 never locks: the scan does not use it and says ``none``, as on a stand with no autofocus (m4 §11.9 D3)."""
    af = _Autofocus(engaged=False, locked=False, can_engage=False)
    rig.microscope.override(Autofocus, af)

    result = _result(_scan(rig, autofocus=mode))

    assert [f.focus for f in result.frames] == ["none"] * 12
    assert {f.pfs_offset for f in result.frames} == {None}
    # Read once, at the start; never engaged, never switched off, no offset read.
    assert af.calls == ["is_engaged"]


def test_autofocus_required_is_refused_on_a_one_shot_autofocus_before_anything_moves(
    rig: _Rig,
) -> None:
    af = _Autofocus(engaged=False, locked=False, can_engage=False)
    rig.microscope.override(Autofocus, af)
    where = rig.stage.position_um()

    reason = _refused(rig, autofocus="required")

    assert reason.startswith(_REQUIRED_ONE_SHOT)
    assert reason.endswith("run with autofocus=if-engaged or autofocus=off")
    # Not even a read: it never locks, whatever it reads.
    assert af.calls == []
    assert rig.stage.position_um() == where


@pytest.mark.parametrize("mode", ["if-engaged", "off"])
def test_a_periodic_mode_left_on_refuses_the_scan_before_anything_moves(
    rig: _Rig, mode: str
) -> None:
    """Another program's periodic mode would run over every well's wall: it is no lock to use and is not switched off for the operator."""
    af = _Autofocus(engaged=True, locked=True, can_engage=False)
    rig.microscope.override(Autofocus, af)

    reason = _refused(rig, autofocus=mode)

    assert reason.startswith(_PERIODIC_MODE_ON)
    assert "smc autofocus disengage" in reason
    assert af.calls == ["is_engaged"]
    assert af.engaged is True


@pytest.mark.parametrize("mode", ["if-engaged", "off"])
def test_a_periodic_mode_that_cannot_be_read_counts_as_on(rig: _Rig, mode: str) -> None:
    """FM-19: unknown is refused, said as unknown; raised outside the handler (FM-98)."""
    af = RecordingAutofocus(engaged=False, fails="is_engaged", can_engage=False)
    rig.microscope.override(Autofocus, af)

    with pytest.raises(PluginRunError) as raised:
        _scan(rig, autofocus=mode)

    assert raised.value.reason.startswith(
        "whether the autofocus is on could not be read "
        "(CoreError: is_engaged failed on the fake)"
    )
    assert "smc autofocus disengage" in raised.value.reason
    assert raised.value.__context__ is None
    assert raised.value.__cause__ is None
    assert af.calls == ["is_engaged"]
    assert rig.stage.moves == 0
    assert rig.camera.snaps == 0
    assert _stored(rig).status is StageStatus.failed


def test_a_periodic_mode_left_on_refuses_the_scan_in_a_dry_run_too(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    """The refusal only reads, and a dry run rehearses the refusal the run would meet."""
    rig = _build(demo_microscope_dry, tmp_path)
    _plan(rig)
    af = _Autofocus(engaged=True, locked=True, can_engage=False)
    demo_microscope_dry.override(Autofocus, af)

    reason = _refused(rig)

    assert reason.startswith(_PERIODIC_MODE_ON)
    assert af.calls == ["is_engaged"]


@pytest.mark.parametrize(
    "fault",
    [MicroscopeHaltedError(), MotionStoppedError("the stage was stopped")],
    ids=["halt", "motion-stopped"],
)
def test_a_halt_from_the_read_of_a_periodic_mode_reaches_the_caller_unchanged(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch, fault: Exception
) -> None:
    """A halt or a stop is not a state that cannot be read (FM-64)."""
    af = RecordingAutofocus(engaged=False, can_engage=False)

    def fails() -> bool:
        raise fault

    monkeypatch.setattr(af, "is_engaged", fails)
    rig.microscope.override(Autofocus, af)

    with pytest.raises(type(fault)) as raised:
        _scan(rig)

    assert raised.value is fault
    assert rig.stage.moves == 0


def test_a_scan_on_a_one_shot_autofocus_that_is_stopped_resumes_from_its_checkpoint_with_no_refusal(
    rig: _Rig,
) -> None:
    """A one-shot stand switches nothing off between wells, so a stop leaves nothing the resume must refuse (m3 §8, m4 §11.9)."""
    af = _Autofocus(engaged=False, locked=False, can_engage=False)
    rig.microscope.override(Autofocus, af)
    stop = threading.Event()

    stopped_record = _scan(rig, stop=stop, on_progress=_at(5, stop.set))

    assert stopped_record.status is StageStatus.stopped
    checkpoint = _checkpoint(rig)
    assert checkpoint.wells_done == ("A1",)
    assert {frame.focus for frame in checkpoint.frames} == {"none"}
    rig.stage.moves = 0

    result = _result(_scan(rig, resume=True))

    # Went on from the checkpoint: A1 was not run again, A2 and B2 were.
    assert result.frames[:4] == checkpoint.frames
    assert [f.focus for f in result.frames] == ["none"] * 12
    assert rig.stage.moves == 8
    assert not MUTATING & set(af.calls)


# ------------------------------------------- PFS across a well's wall (m3 §8, #416)


def _wall_line(wells: int, engages: int, locks: int) -> str:
    return (
        f"the autofocus was switched off before the first field of {wells} wells, so "
        "that no lock crossed a well's wall, and engaged again after it on "
        f"{engages} fields, locked on {locks} of them"
    )


def _marking_moves(rig: _Rig, af: _Autofocus, then: Callable[[int], None]) -> None:
    """Write ``"move"`` into ``af.calls`` after every move, then run ``then``."""

    def after(n: int) -> None:
        af.calls.append("move")
        then(n)

    rig.stage.after_move = after


def _between_moves(af: _Autofocus) -> list[list[str]]:
    """``af.calls`` cut at each move: ``[0]`` before move 1, ``[n]`` after move ``n``."""
    cut: list[list[str]] = [[]]
    for call in af.calls:
        if call == "move":
            cut.append([])
        else:
            cut[-1].append(call)
    return cut


def _trip() -> AutofocusExcursionError:
    return AutofocusExcursionError(
        "autofocus PFS: Z went from 4000.00 µm to 4060.00 µm while it engaged",
        4000.0,
        4060.0,
    )


_TRIP_LINE = (
    "AutofocusExcursionError: autofocus PFS: Z went from 4000.00 µm to 4060.00 µm "
    "while it engaged"
)


def _tripped(field: str, well: str, kept: int) -> str:
    return (
        f"the autofocus moved Z out of its bound while it locked at {field} (well "
        f"{well}): {_TRIP_LINE}; the checkpoint keeps {kept} wells. Its offset names "
        "another plane here than where it held (m2 §12.11): with PFS off, focus on "
        f"the sample in well {well} by eye and lock it from below (m2 §12.10), then "
        "run scan --resume (the well is scanned again whole)"
    )


def test_the_autofocus_is_switched_off_before_each_wells_first_field_and_engaged_there(
    rig: _Rig,
) -> None:
    """F11: PFS locked over a wall follows its reference to another plane, with no guard."""
    af = _Autofocus(engaged=True, locked=True)
    rig.microscope.override(Autofocus, af)
    _marking_moves(rig, af, lambda _n: None)

    result = _result(_scan(rig))

    cut = _between_moves(af)
    # Before each well's first move: read on, switched off, read back off.
    for before in (0, 4, 8):
        assert cut[before][-3:] == ["is_engaged", "disengage", "is_engaged"]
    # At each well's first field: one engage, at the operator's offset.
    for first in (1, 5, 9):
        assert cut[first][:2] == ["is_locked", "engage"]
    assert af.calls.count("disengage") == 3
    assert af.calls.count("engage") == 3
    assert [f.focus for f in result.frames] == ["locked"] * 12
    assert result.assumed == (_SEED, _wall_line(3, 3, 3))


def test_a_lost_lock_inside_a_well_is_counted_apart_from_the_walls(rig: _Rig) -> None:
    af = _Autofocus(engaged=True, locked=True)
    rig.microscope.override(Autofocus, af)
    rig.stage.after_move = lambda n: af.lose_lock() if n in (2, 6) else None

    result = _result(_scan(rig))

    assert af.calls.count("engage") == 5
    assert [f.focus for f in result.frames] == ["locked"] * 12
    assert result.assumed == (
        _SEED,
        "the autofocus was engaged again on 2 fields and locked on 2 of them",
        _wall_line(3, 3, 3),
    )


def test_an_autofocus_the_operator_switched_off_is_not_switched_on_at_the_next_wall(
    rig: _Rig,
) -> None:
    """FM-129: the operator's switch-off wins at a wall too."""
    af = _Autofocus(engaged=True, locked=True)
    rig.microscope.override(Autofocus, af)

    def switch_off(n: int) -> None:
        if n == 4:
            af.engaged = af.locked = False

    _marking_moves(rig, af, switch_off)

    result = _result(_scan(rig, max_unlocked_in_row=20))

    after = [call for calls in _between_moves(af)[4:] for call in calls]
    assert "disengage" not in after
    assert "engage" not in after
    assert [f.focus for f in result.frames] == ["locked"] * 3 + ["unlocked"] * 9
    assert result.assumed == (_SEED, _wall_line(1, 1, 1))


def test_a_wall_engage_that_fails_leaves_the_next_field_to_engage_as_the_scans_own(
    rig: _Rig,
) -> None:
    af = _Autofocus(engaged=True, locked=True)
    af.engage_results = [True, False]  # A1's wall engage locks, A2's gives up
    rig.microscope.override(Autofocus, af)

    result = _result(_scan(rig))

    assert {f.name for f in result.frames if f.focus == "unlocked"} == {"A2_0000"}
    assert len(result.frames) == 12
    assert af.calls.count("engage") == 4
    # A2_0001's engage is §8's: the wall's engage was made at A2_0000.
    assert result.assumed == (
        _SEED,
        "the autofocus was engaged again on 1 fields and locked on 1 of them",
        _wall_line(3, 3, 2),
    )


def test_a_wells_first_field_off_target_leaves_the_walls_engage_to_the_next(
    rig: _Rig,
) -> None:
    """An engage drives Z: not for a field that is not photographed (FM-167), the wall's either."""
    af = _Autofocus(engaged=True, locked=True)
    rig.microscope.override(Autofocus, af)
    rig.stage.landing_error_um = {1: (6.0, 0.0)}
    _marking_moves(rig, af, lambda _n: None)

    result = _result(_scan(rig))

    assert [f.name for f in result.failed] == ["A1_0000"]
    cut = _between_moves(af)
    assert cut[1] == []
    assert cut[2][:2] == ["is_locked", "engage"]
    assert result.assumed == (_SEED, _wall_line(3, 3, 3))


def test_a_lock_the_operator_took_after_a_wall_ends_the_walls_claim(
    rig: _Rig,
) -> None:
    """A field that reads locked ends the wall's count: a later lost lock is §8's."""
    af = _Autofocus(engaged=True, locked=True)
    rig.microscope.override(Autofocus, af)
    rig.stage.landing_error_um = {1: (6.0, 0.0)}

    def operator(n: int) -> None:
        if n == 2:
            af.engaged = af.locked = True  # locked by hand before field 2
        elif n == 3:
            af.lose_lock()

    rig.stage.after_move = operator

    result = _result(_scan(rig))

    assert [f.focus for f in result.frames] == ["locked"] * 11
    assert result.assumed == (
        _SEED,
        "the autofocus was engaged again on 1 fields and locked on 1 of them",
        _wall_line(3, 2, 2),
    )


def test_a_dry_run_never_switches_the_autofocus_off(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    """``disengage()`` acts in a dry run (m2 §3.2), and a dry run never engages."""
    rig = _build(demo_microscope_dry, tmp_path)
    _plan(rig)
    af = _Autofocus(engaged=True, locked=True)
    demo_microscope_dry.override(Autofocus, af)

    result = _result(_scan(rig))

    assert not {"disengage", "engage"} & set(af.calls)
    assert af.engaged
    assert result.assumed == (_DRY, "dry run: 12 fields walked, no frame taken")


class _FailingAtWall(_Autofocus):
    """An autofocus that fails at A2's wall: after the scan's 4th move, before its 5th."""

    def __init__(self, stage: _Stage, how: str, error: BaseException | None) -> None:
        super().__init__(engaged=True, locked=True)
        self.stage = stage
        self.how = how
        self.error = error

    def is_engaged(self) -> bool:
        engaged = super().is_engaged()
        if self.stage.moves == 4:
            read_back = self.calls[-2] == "disengage"
            if self.error is not None and (
                self.how == "read" or (self.how == "read-back" and read_back)
            ):
                raise self.error
            if self.how == "still-on" and read_back:
                return True
        return engaged

    def disengage(self) -> None:
        if self.stage.moves == 4 and self.how == "disengage":
            self.calls.append("disengage")
            assert self.error is not None
            raise self.error
        super().disengage()


_NOT_OFF = (
    "the autofocus could not be switched off before well A2 (HardwareError: PFS did "
    "not answer): nothing moved to it, and PFS may still be on: switch it off at the "
    "stand, then run scan --resume"
)
_STILL_ON = (
    "the autofocus still reads on after it was switched off before well A2: nothing "
    "moved to it: switch it off at the stand, then run scan --resume"
)


@pytest.mark.parametrize(
    ("how", "error", "reason"),
    [
        ("disengage", HardwareError("PFS did not answer"), _NOT_OFF),
        ("read", HardwareError("PFS did not answer"), _NOT_OFF),
        ("read-back", HardwareError("PFS did not answer"), _NOT_OFF),
        ("still-on", None, _STILL_ON),
    ],
    ids=["switch-off-raises", "read-raises", "read-back-raises", "still-on"],
)
def test_a_switch_off_that_fails_at_a_wall_ends_the_scan_before_the_well(
    rig: _Rig, how: str, error: BaseException | None, reason: str
) -> None:
    """FM-19: a switch-off not read back counts as on; nothing moves to the well."""
    af = _FailingAtWall(rig.stage, how, error)
    rig.microscope.override(Autofocus, af)

    with pytest.raises(PluginRunError) as raised:
        _scan(rig)

    assert raised.value.reason == reason
    assert rig.stage.moves == 4
    assert rig.camera.snaps == 4
    assert _checkpoint(rig).wells_done == ("A1",)
    assert _stored(rig).status is StageStatus.failed


@pytest.mark.parametrize(
    ("how", "error"),
    [
        ("read", MicroscopeHaltedError()),
        ("read", MotionStoppedError("pfs")),
        ("disengage", MotionStoppedError("pfs")),
    ],
    ids=["halt-at-the-read", "stop-at-the-read", "stop-at-the-switch-off"],
)
def test_a_halt_at_a_wall_passes_as_a_halt(
    rig: _Rig, how: str, error: HardwareError
) -> None:
    """FM-64: a halt or a stopped motion is not a switch-off that failed."""
    af = _FailingAtWall(rig.stage, how, error)
    rig.microscope.override(Autofocus, af)

    with pytest.raises(type(error)):
        _scan(rig)

    assert rig.stage.moves == 4


class _TurnedAtRead(_Turret):
    """A turret that reads the 40x from its ``turned_at``-th read of ``current()`` on."""

    def __init__(self, turned_at: int) -> None:
        super().__init__()
        self.turned_at = turned_at
        self.reads = 0

    def current(self) -> str:
        self.reads += 1
        return FORTY if self.reads >= self.turned_at else IN_PLACE


def test_a_start_check_that_refuses_at_a_well_leaves_the_autofocus_locked(
    rig: _Rig,
) -> None:
    """FM-130: the well's start check comes before the wall's switch-off."""
    af = _Autofocus(engaged=True, locked=True)
    rig.microscope.override(Autofocus, af)
    # Reads: before the scan, A1's start and end, A2's start.
    rig.microscope.override(ObjectiveTurret, _TurnedAtRead(4))

    with pytest.raises(PluginRunError, match="at well A2;"):
        _scan(rig)

    assert af.engaged
    assert af.calls.count("disengage") == 1  # A1's wall's
    assert rig.stage.moves == 4
    assert _checkpoint(rig).wells_done == ("A1",)


def test_a_wall_engage_that_raises_is_counted_and_left_to_the_next_field(
    rig: _Rig,
) -> None:
    """FM-129: counted before the call; the next field's engage is §8's."""
    af = _Autofocus(engaged=True, locked=True)
    af.engage_results = [HardwareError("engage gave up")]
    rig.microscope.override(Autofocus, af)

    result = _result(_scan(rig))

    assert [(f.name, f.error) for f in result.failed] == [
        ("A1_0000", "HardwareError: engage gave up")
    ]
    assert [f.focus for f in result.frames] == ["locked"] * 11
    assert result.assumed == (
        _SEED,
        "the autofocus was engaged again on 1 fields and locked on 1 of them",
        _wall_line(3, 3, 2),
    )


def test_a_stop_after_a_well_ends_with_the_autofocus_off_and_the_resume_says_why(
    rig: _Rig,
) -> None:
    """Decided in #416's plan: a stop honoured after a wall leaves PFS off (FM-88)."""
    af = _Autofocus(engaged=True, locked=True)
    rig.microscope.override(Autofocus, af)
    stop = threading.Event()

    record = _scan(rig, stop=stop, on_progress=_at(4, stop.set))

    assert record.status is StageStatus.stopped
    assert af.calls[-3:] == ["is_engaged", "disengage", "is_engaged"]
    assert af.engaged is False
    assert _checkpoint(rig).wells_done == ("A1",)
    assert rig.stage.moves == 4
    with pytest.raises(PluginRunError, match="the scan switches it off between wells"):
        _scan(rig, resume=True)
    af.engaged = af.locked = True
    assert len(_result(_scan(rig, resume=True)).frames) == 12


class _Trips(_Autofocus):
    """An engage that trips as the layer's does: a fresh error, held by no local of its own.

    ``_Autofocus.engage`` raises the error it holds in a local, which makes a
    cycle of the fake's own (its frame holds the error, the error's traceback
    the frame).
    """

    def engage(
        self, timeout_s: float | None = None, *, first_lock: bool = True
    ) -> bool:
        self.calls.append("engage")
        self.engaged = self.locked = False
        raise _trip()


def test_a_trip_leaves_no_reference_cycle(rig: _Rig) -> None:
    """FM-98: the excursion caught at a field is not kept where the frame that raises holds it."""
    af = _Trips(engaged=True, locked=True)
    rig.microscope.override(Autofocus, af)
    alive = weakref.ref(af)
    gc.collect()
    gc.disable()
    try:
        # Not ``pytest.raises``: its record keeps the error's traceback, and
        # with it ``_run``'s frame, alive.
        raised = False
        try:
            _scan(rig)
        except PluginRunError:
            raised = True
        assert raised
        rig.microscope.override(Autofocus, _Autofocus(engaged=False, locked=False))
        del af
        assert alive() is None
    finally:
        gc.enable()


def test_a_trip_at_a_wells_first_field_ends_the_scan_with_the_checkpoint_kept(
    rig: _Rig,
) -> None:
    """The layer forgot the offset: every later engage would be refused (m2 §12.2 D2)."""
    af = _Autofocus(engaged=True, locked=True)
    af.engage_results = [True, _trip()]
    rig.microscope.override(Autofocus, af)

    with pytest.raises(PluginRunError) as raised:
        _scan(rig)

    assert raised.value.reason == _tripped("A2_0000", "A2", 1)
    assert af.calls.count("engage") == 2
    assert rig.camera.snaps == 4
    checkpoint = _checkpoint(rig)
    assert checkpoint.wells_done == ("A1",)
    assert checkpoint.failed == ()
    assert len(checkpoint.frames) == 4


def test_a_trip_after_a_lost_lock_ends_the_scan(rig: _Rig) -> None:
    af = _Autofocus(engaged=True, locked=True)
    af.engage_results = [True, _trip()]
    rig.microscope.override(Autofocus, af)
    rig.stage.after_move = lambda n: af.lose_lock() if n == 2 else None

    with pytest.raises(PluginRunError) as raised:
        _scan(rig)

    assert raised.value.reason == _tripped("A1_0001", "A1", 0)
    assert af.calls.count("engage") == 2
    assert rig.stage.moves == 2
    assert rig.camera.snaps == 1


# ----------------------------------------------------------------- dry run


def test_a_dry_run_scan_writes_nothing(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    rig = _build(demo_microscope_dry, tmp_path)
    plan = _plan(rig)
    af = _Autofocus(engaged=True, locked=True)
    demo_microscope_dry.override(Autofocus, af)
    rig.stage.after_move = lambda _n: af.lose_lock()
    before = rig.stage.position_um()

    record = _scan(rig)

    result = _result(record)
    assert record.dry_run is True
    assert rig.camera.snaps == 0
    assert "engage" not in af.calls
    assert rig.stage.moves == len(plan.fields)
    after = rig.stage.position_um()
    assert (after.x_um, after.y_um) == pytest.approx((before.x_um, before.y_um))
    assert result.frames == ()
    assert result.failed == ()
    assert result.assumed == (_DRY, "dry run: 12 fields walked, no frame taken")
    assert [p.name for p in tmp_path.rglob("*") if p.is_file()] == ["run.json"]


# ------------------------------------------------- the focus on the cells (m3 §21.6)

#: The plane the autofocus double holds: the plate's bottom, 3 µm from the cells'
#: plane, where the sample camera is sharp (Z = 0).
PFS_PLANE_UM = 3.0
LOGGER = "smc.plugins.scan"
#: Eleven planes, ±10 µm: on the rig's 96 x 128 frames with the sample's noise,
#: ±5 µm in steps of 1 rises too little and some fields read two peaks (D4),
#: while this range found a peak in 36 sweeps of 36 (measured, #341).
FOCUS: dict[str, object] = {"focus_range_um": 10.0, "focus_step_um": 2.0}


class _LimitedZ:
    """The demo's focus drive with the soft limits a test gives; every method written out."""

    def __init__(self, inner: ZStage, limits: Limits | None) -> None:
        self._inner = inner
        self.limits = limits
        self.moves = 0

    def position_um(self) -> float:
        return self._inner.position_um()

    def move_to_um(self, z_um: float, *, keep_autofocus: bool = True) -> float:
        self.moves += 1
        return self._inner.move_to_um(z_um, keep_autofocus=keep_autofocus)

    def move_by_um(
        self, dz_um: float, *, force: bool = False, keep_autofocus: bool = True
    ) -> float:
        self.moves += 1
        return self._inner.move_by_um(dz_um, force=force, keep_autofocus=keep_autofocus)

    def wait(self, timeout_s: float | None = None) -> None:
        self._inner.wait(timeout_s)

    def is_busy(self) -> bool:
        return self._inner.is_busy()

    def stop(self) -> None:
        self._inner.stop()

    def limits_um(self) -> Limits | None:
        return self.limits


class _OffAtMoves:
    """The demo's focus drive that misreports the readback of the moves numbered in ``off_at`` (from 1).

    A later ``position_um()`` is true: the drive is where it was told, as when
    one read in 504 returned the plane before (F17, #622). Every method is
    written out, because ``Microscope.override`` refuses a delegate.
    """

    def __init__(self, inner: ZStage, off_at: set[int], off_um: float) -> None:
        self._inner = inner
        self.off_at = off_at
        self.off_um = off_um
        self.moves = 0

    def position_um(self) -> float:
        return self._inner.position_um()

    def move_to_um(self, z_um: float, *, keep_autofocus: bool = True) -> float:
        self.moves += 1
        readback = self._inner.move_to_um(z_um, keep_autofocus=keep_autofocus)
        return readback + self.off_um if self.moves in self.off_at else readback

    def move_by_um(
        self, dz_um: float, *, force: bool = False, keep_autofocus: bool = True
    ) -> float:
        raise AssertionError("the focus step makes no relative move")

    def wait(self, timeout_s: float | None = None) -> None:
        self._inner.wait(timeout_s)

    def is_busy(self) -> bool:
        return self._inner.is_busy()

    def stop(self) -> None:
        self._inner.stop()

    def limits_um(self) -> Limits | None:
        return self._inner.limits_um()


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The seconds the scan asked its context to wait, recorded (the wait still happens).

    The reread's wait must be the context's ``wait_s``, never ``time.sleep``
    (FM-83) and never nothing, so that a stop ends it (FM-64) and a slow drive
    has the time (FM-188).
    """
    asked: list[float] = []
    real = RunContext.wait_s

    def record(self: RunContext, seconds: float) -> None:
        asked.append(seconds)
        real(self, seconds)

    monkeypatch.setattr(RunContext, "wait_s", record)
    return asked


@pytest.mark.parametrize(
    ("cell_focus", "off_at", "what"),
    [
        # A field's sweep is moves 1 to 11 (FOCUS: ±10 µm in steps of 2), the
        # move to its best plane the 12th; per-well, the well's next field has
        # no sweep and one move, the 13th.
        pytest.param("per-field", {4}, "a plane of the sweep", id="sweep"),
        pytest.param("per-field", {12}, "the move to the best plane", id="best"),
        pytest.param("per-well", {13}, "the move to the well's known plane", id="well"),
    ],
)
def test_a_focus_readback_off_once_is_read_again_through_the_contexts_wait(
    rig: _Rig,
    waits: list[float],
    cell_focus: str,
    off_at: set[int],
    what: str,
) -> None:
    # No autofocus: every sweep is centred on the Z read before anything moved,
    # 3 µm from the sample's sharp plane. A step is 2 µm: a quarter is 0.5 µm.
    z = _OffAtMoves(rig.microscope.require(ZStage), off_at, 0.7)
    z.move_to_um(PFS_PLANE_UM)
    z.moves = 0
    rig.microscope.override(ZStage, z)

    result = _result(_scan(rig, cell_focus=cell_focus, **FOCUS))

    assert result.failed == (), what
    assert len(result.frames) == 12
    assert waits == [REREAD_WAIT_S], what


def _locked_on_the_plate(rig: _Rig) -> _Autofocus:
    """An autofocus locked on the plate's bottom, at ``PFS_PLANE_UM``; the camera notes whether it is on at each snap."""
    z = rig.microscope.require(ZStage)
    z.move_to_um(PFS_PLANE_UM)
    af = _Autofocus(engaged=True, locked=True, plane_um=PFS_PLANE_UM, z=z)
    rig.microscope.override(Autofocus, af)
    rig.camera.watch = lambda: af.engaged
    return af


def test_per_field_focus_takes_each_frame_at_the_sharp_plane(rig: _Rig) -> None:
    af = _locked_on_the_plate(rig)

    result = _result(_scan(rig, cell_focus="per-field", **FOCUS))

    assert len(result.frames) == 12
    assert result.failed == ()
    for frame in result.frames:
        assert frame.focus == "locked"
        # The lock's offset, read before the switch-off: the plane PFS held.
        assert frame.pfs_offset == 4242.0
        assert frame.z_um is not None
        assert abs(frame.z_um) <= 1.0
        focus = frame.cell_focus
        assert focus is not None
        assert focus.source == "swept"
        assert focus.sweep is not None
        assert focus.sweep.centre_um == pytest.approx(PFS_PLANE_UM, abs=0.01)
        assert len(focus.sweep.z_um) == 11
        assert focus.sweep.outcome == "peak"
        assert focus.dz_um == pytest.approx(-PFS_PLANE_UM, abs=1.0)
        assert focus.frame_score > 0.0
        assert focus.duration_s > 0.0
    # Off at every snap, the sweep's and the frame's, and locked after the scan.
    assert rig.camera.snaps == 12 * 12
    assert rig.camera.seen == [False] * (12 * 12)
    assert af.engaged
    assert af.locked


def test_per_well_focus_sweeps_until_a_peak_then_reuses_its_dz(rig: _Rig) -> None:
    # No autofocus: every sweep is centred on the Z read before anything moved.
    rig.microscope.require(ZStage).move_to_um(PFS_PLANE_UM)
    # The first field's sweep sees nothing: a flat sweep does not decide a well.
    rig.camera.flat_snaps = set(range(1, 12))

    result = _result(_scan(rig, cell_focus="per-well", **FOCUS))

    by_well: dict[str, list[ScanFrame]] = {}
    for frame in result.frames:
        by_well.setdefault(frame.well, []).append(frame)
    first, second, *later = by_well["A1"]
    assert first.cell_focus is not None
    assert first.cell_focus.sweep is not None
    assert first.cell_focus.sweep.outcome == "flat"
    assert first.cell_focus.dz_um == 0.0
    assert first.z_um == pytest.approx(PFS_PLANE_UM, abs=0.01)
    assert second.cell_focus is not None
    assert second.cell_focus.source == "swept"
    assert second.cell_focus.dz_um == pytest.approx(-PFS_PLANE_UM, abs=1.0)
    for frame in later:
        assert frame.cell_focus is not None
        assert frame.cell_focus.source == "well"
        assert frame.cell_focus.sweep is None
        assert frame.cell_focus.dz_um == second.cell_focus.dz_um
        assert frame.z_um is not None
        assert abs(frame.z_um) <= 1.0
    # Every well decides its own offset, from its own first field with a peak.
    for well in ("A2", "B2"):
        sources = [f.cell_focus.source for f in by_well[well] if f.cell_focus]
        assert sources == ["swept", "well", "well", "well"]
    # A1: two sweeps and a frame each, two frames; A2 and B2: one sweep, four frames.
    assert rig.camera.snaps == (2 * 12 + 2) + 2 * (11 + 4)
    assert (
        "the focus on the cells found a peak on 3 of 4 sweeps (flat 1, at an edge "
        "0, two peaks 0): the others kept the centre"
    ) in result.assumed


def test_an_unlocked_field_gets_no_focus_step(rig: _Rig) -> None:
    af = _locked_on_the_plate(rig)
    af.engage_results = [True, False]  # A1's wall's; the relock of the second field

    result = _result(_scan(rig, cell_focus="per-field", **FOCUS))

    frames = result.frames
    assert frames[1].focus == "unlocked"
    assert frames[1].cell_focus is None
    assert [i for i, f in enumerate(frames) if f.cell_focus is None] == [1]
    assert (
        "the focus on the cells was skipped on 1 fields whose autofocus did not lock"
        in result.assumed
    )


def test_a_failed_sweep_is_a_failed_field_and_leaves_the_autofocus_off(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    af = _locked_on_the_plate(rig)
    rig.camera.fail = {3: DeviceTimeoutError("the camera did not answer in 5 s")}

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        result = _result(_scan(rig, cell_focus="per-field", **FOCUS))

    assert [(f.name, f.error) for f in result.failed] == [
        ("A1_0000", "DeviceTimeoutError: the camera did not answer in 5 s")
    ]
    assert len(result.frames) == 11
    # The autofocus was off when the sweep failed, and nothing put it back
    # there: the next field's re-engage did (FM-88).
    assert rig.camera.seen[2] is False
    assert af.calls.index("engage") > af.calls.index("disengage")
    warnings = [
        r.getMessage()
        for r in caplog.records
        if r.name == LOGGER and r.levelno == logging.WARNING
    ]
    assert warnings == [
        _SEED,
        "A1_0000: the focus on the cells failed (DeviceTimeoutError: the camera did "
        "not answer in 5 s); the autofocus is left off",
    ]


def test_a_sweep_outside_the_limits_at_a_field_fails_it_with_nothing_moved(
    rig: _Rig,
) -> None:
    z = _LimitedZ(rig.microscope.require(ZStage), Limits(-1000.0, 14.0))
    rig.microscope.override(ZStage, z)
    af = _locked_on_the_plate(rig)
    z_moves_at: dict[int, int] = {}

    def hold_high(n: int) -> None:
        # From the second field on, PFS holds 8 µm: a sweep of ±10 µm passes 14.
        z_moves_at[n] = z.moves
        if n == 2:
            af.plane_um = 8.0

    rig.stage.after_move = hold_high

    result = _result(_scan(rig, cell_focus="per-field", max_failed_in_row=12, **FOCUS))

    assert [f.name for f in result.frames] == ["A1_0000"]
    assert len(result.failed) == 11
    assert {f.error for f in result.failed} == {
        "SweepOutsideLimits: the focus sweep around 8 µm would reach 16 µm, "
        "outside the soft limits [-1000, 14] µm"
    }
    # The relock of the second field moved Z (PFS drove it to 8); after it,
    # no refused field moved Z: the sweep's switch-off was never made again.
    # What moved Z after it are the relocks at A2's and B2's first fields,
    # whose walls switched it off (#416).
    assert z_moves_at[4] == z_moves_at[3]
    assert z.moves == z_moves_at[3] + 2
    # The first field's step, and the three walls'.
    assert af.calls.count("disengage") == 4
    assert af.engaged
    assert af.locked


def test_the_next_field_relocks_after_the_focus(rig: _Rig) -> None:
    af = _locked_on_the_plate(rig)

    result = _result(_scan(rig, cell_focus="per-field", **FOCUS))

    # Eleven relocks for the next fields, one after the last field, and A1's
    # wall's switch-off and engage (#416).
    assert af.calls.count("engage") == 13
    assert af.calls.count("disengage") == 13
    # §8's line counts the scan's own re-engages, not the focus's (FM-165).
    assert not [a for a in result.assumed if a.startswith("the autofocus was engaged")]


def test_a_focus_steps_switch_off_is_not_counted_at_a_wall(rig: _Rig) -> None:
    """FM-165: a well that starts with PFS off from the focus step has no wall's engage."""
    af = _locked_on_the_plate(rig)
    _marking_moves(rig, af, lambda _n: None)

    result = _result(_scan(rig, cell_focus="per-field", **FOCUS))

    cut = _between_moves(af)
    # The first well's wall, before any sweep.
    assert cut[0][-3:] == ["is_engaged", "disengage", "is_engaged"]
    # A2's and B2's: the last field's step switched it off and read it back
    # off; the wall reads it once more, off, and does nothing.
    for before in (4, 8):
        assert cut[before][-3:] == ["disengage", "is_engaged", "is_engaged"]
    # One wall's switch-off and twelve steps'; one wall's engage, eleven
    # relocks after a step and one after the last field.
    assert af.calls.count("disengage") == 13
    assert af.calls.count("engage") == 13
    assert _wall_line(1, 1, 1) in result.assumed
    assert not [a for a in result.assumed if a.startswith("the autofocus was engaged")]
    assert [
        a for a in result.assumed if a.startswith("the focus on the cells added")
    ] != []


def test_a_trip_after_a_focus_step_ends_the_scan_with_the_trips_own_text(
    rig: _Rig,
) -> None:
    """The trip left PFS off, not the focus step: §8's text, without ``run``'s suffix."""
    af = _locked_on_the_plate(rig)
    af.engage_results = [True, _trip()]  # A1's wall's; the relock after field 1's step

    with pytest.raises(PluginRunError) as raised:
        _scan(rig, cell_focus="per-field", **FOCUS)

    assert raised.value.reason == _tripped("A1_0001", "A1", 0)
    assert af.calls.count("engage") == 2
    assert af.engaged is False


def test_the_focus_time_per_field_is_reported(rig: _Rig) -> None:
    _locked_on_the_plate(rig)

    result = _result(_scan(rig, cell_focus="per-field", **FOCUS))

    lines = [a for a in result.assumed if a.startswith("the focus on the cells added")]
    assert len(lines) == 1
    assert re.fullmatch(
        r"the focus on the cells added \d+\.\d\d s per field \(12 fields: \d+\.\d\d s "
        r"to sweep and move, \d+\.\d\d s for the lock after\)",
        lines[0],
    ), lines[0]
    caveat = [a for a in result.assumed if a.startswith("each frame's pfs_offset")]
    assert len(caveat) == 1
    assert re.fullmatch(
        r"each frame's pfs_offset names the plane PFS held, not the cells' plane "
        r"-?\d+\.\d\d…-?\d+\.\d\d µm from it: an export that engages PFS at that "
        r"offset images the plane PFS held",
        caveat[0],
    ), caveat[0]


def test_the_focus_time_without_an_autofocus_has_no_lock_part(rig: _Rig) -> None:
    result = _result(_scan(rig, cell_focus="per-field", **FOCUS))

    lines = [a for a in result.assumed if a.startswith("the focus on the cells added")]
    assert len(lines) == 1
    assert re.fullmatch(
        r"the focus on the cells added \d+\.\d\d s per field \(12 fields: \d+\.\d\d s "
        r"to sweep and move\)",
        lines[0],
    ), lines[0]
    assert not [a for a in result.assumed if a.startswith("each frame's pfs_offset")]


def test_cell_focus_without_soft_limits_is_refused_before_anything_moves(
    rig: _Rig,
) -> None:
    z = _LimitedZ(rig.microscope.require(ZStage), None)
    rig.microscope.override(ZStage, z)

    reason = _refused(rig, cell_focus="per-field", **FOCUS)

    assert (
        reason == "cell_focus moves Z: the profile must set [safety] z_soft_limits_um"
    )
    assert z.moves == 0


def test_a_first_sweep_past_the_soft_limit_is_refused_before_anything_moves(
    rig: _Rig,
) -> None:
    z = _LimitedZ(rig.microscope.require(ZStage), None)
    start = z.position_um()
    z.limits = Limits(-1000.0, start + 3.0)
    rig.microscope.override(ZStage, z)

    reason = _refused(rig, cell_focus="per-field", **FOCUS)

    # Planes 2 µm apart around the start: the first past the limit is start + 4.
    assert reason == (
        f"the focus sweep around {start:g} µm would reach {start + 4.0:g} µm, "
        f"outside the soft limits [-1000, {start + 3.0:g}] µm"
    )
    assert z.moves == 0


def test_cell_focus_off_never_moves_z_and_needs_no_limits(rig: _Rig) -> None:
    z = _LimitedZ(rig.microscope.require(ZStage), None)
    rig.microscope.override(ZStage, z)

    result = _result(_scan(rig))

    assert z.moves == 0
    assert {f.cell_focus for f in result.frames} == {None}


@pytest.mark.parametrize("cell_focus", ["off", "per-field"])
def test_a_resume_after_the_autofocus_was_left_off_is_refused(
    rig: _Rig, cell_focus: str
) -> None:
    af = _locked_on_the_plate(rig)
    stop = threading.Event()
    record = _scan(
        rig,
        cell_focus=cell_focus,
        stop=stop,
        on_progress=_at(5, stop.set),
        **FOCUS,
    )
    assert record.status is StageStatus.stopped
    # The checkpoint carries each frame's focus step, or none.
    kept = _checkpoint(rig).frames
    assert [f.focus for f in kept] == ["locked"] * 4
    assert all((f.cell_focus is not None) == (cell_focus != "off") for f in kept)
    if cell_focus == "off":
        # The operator switched it off; with the step, the stop left it off.
        af.engaged = af.locked = False
    assert af.engaged is False
    moves, snaps = rig.stage.moves, rig.camera.snaps

    with pytest.raises(PluginRunError) as raised:
        _scan(rig, cell_focus=cell_focus, resume=True, **FOCUS)

    assert raised.value.reason == (
        "the scan being resumed used the autofocus, which is not locked now (the "
        "scan switches it off between wells, and a stop during the focus on the "
        "cells leaves it off): lock it on the sample, then run scan --resume"
    )
    assert (rig.stage.moves, rig.camera.snaps) == (moves, snaps)
    # Locked again on the sample, the resume runs.
    af.engaged = af.locked = True
    resumed = _result(_scan(rig, cell_focus=cell_focus, resume=True, **FOCUS))
    assert len(resumed.frames) == 12


def test_a_frame_without_cell_focus_is_written_as_before(rig: _Rig) -> None:
    stop = threading.Event()
    assert _scan(rig, stop=stop, on_progress=_at(5, stop.set)).status is (
        StageStatus.stopped
    )
    checkpoint = _stored(rig).checkpoint
    assert checkpoint is not None
    assert len(checkpoint["frames"]) == 4
    assert [k for f in checkpoint["frames"] for k in f if k == "cell_focus"] == []

    result = _result(_scan(rig, resume=True))

    stored = _stored(rig).result
    assert stored is not None
    assert [k for f in stored["frames"] for k in f if k == "cell_focus"] == []
    assert set(stored["frames"][0]) == {
        "well",
        "index",
        "name",
        "file",
        "x_um",
        "y_um",
        "z_um",
        "focus",
        "pfs_offset",
        "t_s",
        # A scan since #430 records the frame's place in its well, and one since
        # #778 where its time went; the key that stays out of the record is the
        # focus step's.
        "well_dx_um",
        "well_dy_um",
        "timing",
    }
    with tifffile.TiffFile(rig.run_dir / result.frames[0].file) as tiff:
        written = tiff.shaped_metadata
    assert written is not None
    assert "cell_focus" not in written[0]
    assert not [a for a in result.assumed if "focus on the cells" in a]


def test_a_dry_run_plans_the_focus_and_runs_none(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    rig = _build(demo_microscope_dry, tmp_path)
    _plan(rig)
    af = _Autofocus(engaged=True, locked=True)
    demo_microscope_dry.override(Autofocus, af)

    result = _result(_scan(rig, cell_focus="per-field", **FOCUS))

    assert rig.camera.snaps == 0
    assert not MUTATING & set(af.calls)
    assert result.assumed == (
        _DRY,
        "dry run: 12 fields walked, no frame taken",
        "dry run: the focus on the cells was planned (11 planes per sweep), not run",
    )


def test_scan_params_refuse_a_focus_step_above_its_range() -> None:
    with pytest.raises(ValueError, match=r"focus_step_um=2 is above focus_range_um=1"):
        ScanParams(focus_range_um=1.0, focus_step_um=2.0)
    with pytest.raises(ValueError, match=r"makes 1001 planes, more than 101"):
        ScanParams(focus_range_um=50.0, focus_step_um=0.1)
    # Fewer than 9 planes cannot tell a peak's curvature from noise (#622).
    with pytest.raises(
        ValueError,
        match=r"focus_range_um=3 with focus_step_um=1 makes 7 planes, fewer than 9",
    ):
        ScanParams(focus_range_um=3.0, focus_step_um=1.0)
    ScanParams(focus_range_um=4.0, focus_step_um=1.0)  # 9 planes, the bound


@pytest.mark.parametrize(
    ("given", "accepted"),
    [
        ({"focus_range_um": 50.0}, True),
        ({"focus_range_um": 50.1}, False),
        ({"focus_step_um": 0.1, "focus_range_um": 5.0}, True),
        ({"focus_step_um": 0.09}, False),
        ({"focus_step_um": 10.0, "focus_range_um": 40.0}, True),
        ({"focus_step_um": 10.1, "focus_range_um": 20.0}, False),
    ],
)
def test_scan_params_hold_the_focus_bounds_from_both_sides(
    given: dict[str, float], accepted: bool
) -> None:
    if accepted:
        ScanParams(**given)  # type: ignore[arg-type]
    else:
        with pytest.raises(ValueError, match=r"should be (less|greater) than or equal"):
            ScanParams(**given)  # type: ignore[arg-type]


def test_the_relock_after_focus_failing_in_a_row_says_the_focus_left_it_off(
    rig: _Rig,
) -> None:
    af = _locked_on_the_plate(rig)
    # A1's wall's locks and the first field is swept; the next three relocks fail.
    af.engage_results = [True, False, False, False]

    with pytest.raises(PluginRunError) as raised:
        _scan(rig, cell_focus="per-field", max_unlocked_in_row=3, **FOCUS)

    assert raised.value.reason.startswith("the autofocus did not lock on 3 fields")
    assert raised.value.reason.endswith(
        "then run scan --resume; the focus on the cells left the autofocus off"
    )
    assert af.engaged is False


@pytest.mark.parametrize("who", ["the scan", "the operator"])
def test_a_lock_after_the_focus_clears_its_flag(rig: _Rig, who: str) -> None:
    # Field 1 is swept and left off; field 2 is locked again (by the scan's
    # re-engage, or by the operator before the scan reads it) at 8 µm, where
    # a sweep of ±10 µm passes the limit of 14: nothing more switches PFS off,
    # so the scan's refusal must not say the focus left it off. The scan ends
    # at that field, so no later locked read can clear the flag in its place.
    z = _LimitedZ(rig.microscope.require(ZStage), Limits(-1000.0, 14.0))
    rig.microscope.override(ZStage, z)
    af = _locked_on_the_plate(rig)

    def at_move(n: int) -> None:
        if n == 2:
            af.plane_um = 8.0
            if who == "the operator":
                af.engage()

    rig.stage.after_move = at_move

    with pytest.raises(PluginRunError) as raised:
        _scan(rig, cell_focus="per-field", max_failed_in_row=1, **FOCUS)

    assert raised.value.reason.startswith("1 fields failed in a row, the last A1_0001")
    assert not raised.value.reason.endswith("left the autofocus off")
    assert af.engaged
    assert af.locked


@pytest.mark.parametrize(
    ("last", "why"),
    [
        (False, "no lock came"),
        (
            DeviceTimeoutError("PFS did not answer"),
            "DeviceTimeoutError: PFS did not answer",
        ),
    ],
)
def test_a_relock_after_the_last_field_that_fails_is_said_not_a_failure(
    rig: _Rig,
    caplog: pytest.LogCaptureFixture,
    last: bool | BaseException,
    why: str,
) -> None:
    af = _locked_on_the_plate(rig)
    # A1's wall's, the eleven relocks of the next fields, the one after the last.
    af.engage_results = [True] * 12 + [last]

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        result = _result(_scan(rig, cell_focus="per-field", **FOCUS))

    line = f"the autofocus did not lock again after the last field ({why}): it is off"
    assert len(result.frames) == 12
    assert line in result.assumed
    assert [r.getMessage() for r in caplog.records if r.name == LOGGER] == [
        _SEED,
        line,
    ]
    assert af.calls.count("engage") == 13


def test_a_stop_during_a_sweep_is_honoured_at_the_next_plane(rig: _Rig) -> None:
    af = _locked_on_the_plate(rig)
    stop = threading.Event()

    def watch() -> bool:
        if rig.camera.snaps == 4:
            stop.set()
        return af.engaged

    rig.camera.watch = watch

    record = _scan(rig, cell_focus="per-field", stop=stop, **FOCUS)

    assert record.status is StageStatus.stopped
    # The fourth plane of the first sweep was the last: no fifth move, no frame.
    assert rig.camera.snaps == 4
    assert rig.stage.moves == 1
    # Nothing locks it again after a stop (FM-88): the one engage is A1's
    # wall's, before the sweep's switch-off.
    assert af.engaged is False
    assert af.calls.count("engage") == 1
    assert "engage" not in af.calls[af.calls.index("engage") + 1 :]
    assert "disengage" in af.calls[af.calls.index("engage") :]


def test_cell_focus_with_autofocus_off_refuses_an_autofocus_that_is_on(
    rig: _Rig,
) -> None:
    af = _Autofocus(engaged=True, locked=True)
    rig.microscope.override(Autofocus, af)

    reason = _refused(rig, autofocus="off", cell_focus="per-field", **FOCUS)

    # The refusal of every ``autofocus=off`` on an autofocus that is on, one text for
    # both (m3 §5.7 D2, §21): the focus on the cells reads it no more than the scan.
    assert reason == _OFF_AND_ON
    assert af.calls == ["is_engaged"]


def test_cell_focus_with_an_autofocus_left_off_says_so(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    # A stop in the first well leaves no checkpoint and the autofocus off: the
    # resume cannot be refused, so the run says it went on without it.
    af = _Autofocus(engaged=False, locked=False)
    rig.microscope.override(Autofocus, af)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        result = _result(_scan(rig, cell_focus="per-field", **FOCUS))

    line = (
        "the autofocus was off when the scan started: the focus on the cells swept "
        "around the Z read then, and no frame was taken with it (a stop during the "
        "focus on the cells leaves it off: if it was locked on this plate, lock it "
        "again and run scan again)"
    )
    assert line in result.assumed
    assert [r.getMessage() for r in caplog.records if r.name == LOGGER] == [
        _SEED,
        line,
    ]
    assert not MUTATING & set(af.calls)


# ------------------------------------------- a frame's place in its well (m3 §8, #430)

#: The rig's three wells' centres in stage µm, written out from the plate's 9 mm
#: pitch and A1 at the origin (measured on the demo): the oracle of these tests
#: does not call ``well_geometry``, which the scan does (FM-124).
CENTRES_UM = {"A1": (0.0, 0.0), "A2": (9000.0, 0.0), "B2": (9000.0, -9000.0)}
OFFSET_KEYS = ("well_dx_um", "well_dy_um")
_OFFSETS_OF = (
    "the frames' offsets from their well's centre (well_dx_um, well_dy_um) are "
)
_NOT_MOVED = (
    _OFFSETS_OF + "against the plate as the plan holds it, registered with {p} and "
    "not moved to the frame of {o}: they carry any difference between the two "
    "(scan-plan's assumed says why)"
)
_MOVED = (
    _OFFSETS_OF + "against the plate moved from {p}'s frame to {o}'s by ({sx}, {sy}) "
    "µm, the profile's offsets between objectives"
)


def test_a_frame_at_a_wells_centre_reads_zero_zero(rig: _Rig) -> None:
    # One field per well: it lies at the well's centre, which for A2 and B2 is
    # 9 mm from the origin, so a scan that forgot the subtraction reads 9 000.
    plan = _plan(rig, rows=1, columns=1)
    assert [(f.well, f.x_um, f.y_um) for f in plan.fields] == [
        (well, *centre) for well, centre in CENTRES_UM.items()
    ]

    result = _result(_scan(rig))

    assert [f.well for f in result.frames] == ["A1", "A2", "B2"]
    for frame in result.frames:
        assert (frame.x_um, frame.y_um) == pytest.approx(
            CENTRES_UM[frame.well], abs=0.05
        )
        assert (frame.well_dx_um, frame.well_dy_um) == pytest.approx(
            (0.0, 0.0), abs=0.05
        )


def test_a_frame_that_landed_off_reads_the_readbacks_offset(rig: _Rig) -> None:
    plan = _plan(rig)
    rig.stage.offset_um = (3.0, -2.0)  # within the landing tolerance (4.8 µm)

    result = _result(_scan(rig))

    assert len(result.frames) == 12
    for frame, planned in zip(result.frames, plan.fields, strict=True):
        centre_x_um, centre_y_um = CENTRES_UM[frame.well]
        # The readback's place: the target's, 3 µm right and 2 µm down. The
        # frame is not square, so a swapped pair reads other numbers (FM-73).
        assert frame.well_dx_um == pytest.approx(
            planned.x_um - centre_x_um + 3.0, abs=0.05
        )
        assert frame.well_dy_um == pytest.approx(
            planned.y_um - centre_y_um - 2.0, abs=0.05
        )
        # And exactly the record's own readback minus the centre: not the target.
        assert frame.well_dx_um == frame.x_um - centre_x_um
        assert frame.well_dy_um == frame.y_um - centre_y_um


def test_the_tiff_alone_places_the_frame_in_its_well(rig: _Rig) -> None:
    _plan(rig)
    rig.stage.offset_um = (3.0, -2.0)

    result = _result(_scan(rig))

    for frame in result.frames:
        with tifffile.TiffFile(rig.run_dir / frame.file) as tiff:
            stored = tiff.shaped_metadata
        assert stored is not None
        written = dict(stored[0])
        centre_x_um, centre_y_um = CENTRES_UM[frame.well]
        # Nothing but the file: where the stage was, and where that is in the well.
        assert written["x_um"] - written["well_dx_um"] == pytest.approx(
            centre_x_um, abs=1e-6
        )
        assert written["y_um"] - written["well_dy_um"] == pytest.approx(
            centre_y_um, abs=1e-6
        )
        assert (written["well_dx_um"], written["well_dy_um"]) == (
            frame.well_dx_um,
            frame.well_dy_um,
        )


def test_a_translated_plate_is_measured_from_the_plans_centre_not_the_registrations(
    rig: _Rig,
) -> None:
    # The plate was registered with the 10x and is scanned with the 40x, whose
    # offset from it is (31.5, -22.5): the plan's fields are the translated
    # centres (m3 §18.3), and the offsets are against those, so a frame
    # planned at a centre reads (0, 0). Against the registration's centre it
    # would read the shift.
    turret = _Turret(
        current=FORTY, offsets={IN_PLACE: (0.0, 0.0), FORTY: (31.5, -22.5)}
    )
    rig.microscope.override(ObjectiveTurret, turret)
    plan = _plan(rig, rows=1, columns=1)
    assert (plan.objective, plan.plate_objective) == (FORTY, IN_PLACE)
    assert plan.objective_shift_um == (31.5, -22.5)

    result = _result(_scan(rig))

    for frame in result.frames:
        centre_x_um, centre_y_um = CENTRES_UM[frame.well]
        assert (frame.x_um, frame.y_um) == pytest.approx(
            (centre_x_um + 31.5, centre_y_um - 22.5), abs=0.05
        )
        assert (frame.well_dx_um, frame.well_dy_um) == pytest.approx(
            (0.0, 0.0), abs=0.05
        )
    assert result.assumed == (
        _SEED,
        _MOVED.format(p=IN_PLACE, o=FORTY, sx="31.5", sy="-22.5"),
    )


_NOT_HELD = (
    "the plan has fields in well 'Z9', which its plate does not hold: run "
    "scan-plan again with the stand as it is now"
)


def _a_field_in_a_well_no_plate_holds(result: dict[str, Any]) -> None:
    result["wells"] = [*result["wells"], "Z9"]
    result["fields"].append(
        {"well": "Z9", "index": 0, "name": "Z9_0000", "x_um": 1.0, "y_um": 2.0}
    )


def test_a_plan_with_fields_in_a_well_the_plate_does_not_hold_is_refused_before_anything_moves(
    rig: _Rig,
) -> None:
    # An edited run document: Z9 is listed, so the path check passes, and no
    # plate holds it. Today's scan photographs it and the report then fails.
    _edit_plan_result(rig, _a_field_in_a_well_no_plate_holds)

    with pytest.raises(PluginRunError) as raised:
        _scan(rig)

    assert raised.value.reason == _NOT_HELD
    # Raised outside the handler of the lookup's ``ValueError``: inside it the
    # error would carry that one as its context, and its traceback holds the
    # frames that hold the plan and the microscope (FM-98).
    assert raised.value.__context__ is None
    assert rig.stage.moves == 0
    assert rig.camera.snaps == 0
    assert not (rig.run_dir / "scan").exists()


def test_a_dry_run_refuses_a_well_the_plate_does_not_hold_too(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    # A dry run is the check of a plan: one that walked a plan its real scan
    # refuses would pass it.
    rig = _build(demo_microscope_dry, tmp_path)
    _plan(rig)
    _edit_plan_result(rig, _a_field_in_a_well_no_plate_holds)

    assert _refused(rig) == _NOT_HELD


def test_a_plate_that_records_no_objective_says_the_offsets_were_not_moved_to_the_frame(
    demo_microscope: Microscope, tmp_path: Path
) -> None:
    rig = _build(demo_microscope, tmp_path, plate_objective=None)
    plan = _plan(rig)
    assert plan.objective_shift_um is None

    result = _result(_scan(rig))

    assert result.assumed == (
        _SEED,
        _NOT_MOVED.format(p="an unknown objective", o=IN_PLACE),
    )
    assert all(f.well_dx_um is not None for f in result.frames)


def test_the_offset_lines_come_after_every_line_the_scan_already_writes(
    demo_microscope: Microscope, tmp_path: Path
) -> None:
    rig = _build(demo_microscope, tmp_path, plate_objective=None)
    _plan(rig)
    af = _Autofocus(engaged=True, locked=True)
    rig.microscope.override(Autofocus, af)
    rig.stage.after_move = lambda n: af.lose_lock() if n in (2, 3) else None

    result = _result(_scan(rig))

    assert result.assumed == (
        _SEED,
        "the autofocus was engaged again on 2 fields and locked on 2 of them",
        _wall_line(3, 3, 3),
        _NOT_MOVED.format(p="an unknown objective", o=IN_PLACE),
    )


def test_the_offset_line_comes_after_the_focus_lines_too(
    demo_microscope: Microscope, tmp_path: Path
) -> None:
    # The focus on the cells writes its lines after the autofocus's, and an
    # autofocus left off writes one of its own: the offsets' line is after all.
    rig = _build(demo_microscope, tmp_path, plate_objective=None)
    _plan(rig)
    af = _Autofocus(engaged=False, locked=False)
    rig.microscope.override(Autofocus, af)

    result = _result(_scan(rig, cell_focus="per-field", **FOCUS))

    offsets = _NOT_MOVED.format(p="an unknown objective", o=IN_PLACE)
    assert result.assumed.count(offsets) == 1
    assert result.assumed[-1] == offsets
    before = result.assumed[:-1]
    assert any(line.startswith("the autofocus was off when") for line in before)
    assert any(line.startswith("the focus on the cells ") for line in before)


def test_a_plate_registered_with_the_objective_in_place_says_nothing_of_offsets(
    rig: _Rig,
) -> None:
    assert _plan(rig).objective_shift_um == (0.0, 0.0)

    result = _result(_scan(rig))

    assert [line for line in result.assumed if "well_dx_um" in line] == []
    assert len(result.frames) == 12
    assert all(f.well_dx_um is not None for f in result.frames)


def test_a_dry_run_says_nothing_of_offsets(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    # The plate records no objective, so a real scan would say so: a dry run
    # takes no frame, and has no offsets to say anything about.
    rig = _build(demo_microscope_dry, tmp_path, plate_objective=None)
    _plan(rig)

    result = _result(_scan(rig))

    assert result.frames == ()
    assert result.assumed == (_DRY, "dry run: 12 fields walked, no frame taken")


def test_a_resume_across_an_older_smc_says_which_frames_carry_no_offsets(
    rig: _Rig,
) -> None:
    stop = threading.Event()
    assert _scan(rig, stop=stop, on_progress=_at(4, stop.set)).status is (
        StageStatus.stopped
    )
    stored = _stored(rig)
    assert stored.checkpoint is not None
    assert _checkpoint(rig).wells_done == ("A1",)
    kept = _checkpoint(rig).frames
    assert len(kept) == 4
    assert all(f.well_dx_um is not None for f in kept)
    before = {f.file: (rig.run_dir / f.file).read_bytes() for f in kept}
    # The checkpoint as an smc that did not record the offsets wrote it.
    older = {
        **stored.checkpoint,
        "frames": [
            {k: v for k, v in frame.items() if k not in OFFSET_KEYS}
            for frame in stored.checkpoint["frames"]
        ],
    }
    write_stage(rig.run_doc, stored.model_copy(update={"checkpoint": older}))

    result = _result(_scan(rig, resume=True))

    assert len(result.frames) == 12
    # The four kept carry none, and are not filled in; the other eight have them.
    assert [f.well_dx_um is None for f in result.frames] == [True] * 4 + [False] * 8
    assert [f.well_dy_um is None for f in result.frames] == [True] * 4 + [False] * 8
    # Their TIFFs are untouched: the record never disagrees with its file.
    assert {f.file: (rig.run_dir / f.file).read_bytes() for f in kept} == before
    assert result.assumed == (
        _SEED,
        "4 of the 4 frames kept from the checkpoint were written before a frame's "
        "offset from its well's centre was recorded: they carry no well_dx_um or "
        "well_dy_um",
    )


def test_a_resume_of_a_scan_that_recorded_the_offsets_says_nothing_of_them(
    stopped: _Rig,
) -> None:
    checkpoint = _checkpoint(stopped)

    result = _result(_scan(stopped, resume=True))

    assert result.frames[:4] == checkpoint.frames
    assert all(f.well_dx_um is not None for f in result.frames)
    assert result.assumed == (_SEED,)


# ------------------------------------- the focus from the 10x lock map (m3 §21.12)

#: The map's slope across each well (m3 §21.12.6): 10 µm of Z per mm of X.
MAP_SLOPE = 0.01
#: The map's Z at a well's centre: the plate's bottom under the 10x's lock, far
#: from the 40x's sharp plane at 0, as the 10x -> 40x difference is (21.12.1).
MAP_BASE_UM = 50.0
#: The map's locked frames: a 5 x 5 grid, 100 µm apart, over each well.
MAP_GRID_UM = (-200.0, -100.0, 0.0, 100.0, 200.0)
#: What a frame Z off the bottom reads: an unlocked frame's (FM-154).
UNLOCKED_Z_UM = 500.0
_DRY_PLATE = _DRY


def _map_frames(
    *,
    base_um: dict[str, float] | None = None,
    locked_in: dict[str, int] | None = None,
    slope: dict[str, float] | None = None,
) -> list[ScanFrame]:
    """The map's frames: a grid over each of the rig's wells, Z on a slope across each.

    ``base_um`` moves a well's map; ``locked_in`` keeps that many of a well's
    frames locked and makes the others unlocked, at ``UNLOCKED_Z_UM``; ``slope``
    gives a well its own slope (µm of Z per µm of X) instead of ``MAP_SLOPE``.
    """
    frames: list[ScanFrame] = []
    for well, (cx, cy) in CENTRES_UM.items():
        base = (base_um or {}).get(well, MAP_BASE_UM)
        well_slope = (slope or {}).get(well, MAP_SLOPE)
        keep = (locked_in or {}).get(well)
        k = 0
        for dy in MAP_GRID_UM:
            for dx in MAP_GRID_UM:
                locked = keep is None or k < keep
                frames.append(
                    ScanFrame(
                        well=well,
                        index=k,
                        name=f"{well}_{k:04d}",
                        file=f"scan/000000000000/{well}/{well}_{k:04d}.tif",
                        x_um=cx + dx,
                        y_um=cy + dy,
                        z_um=base + well_slope * dx if locked else UNLOCKED_Z_UM,
                        focus="locked" if locked else "unlocked",
                        pfs_offset=4242.0,
                        t_s=float(k),
                    )
                )
                k += 1
    return frames


def _locked_points(frames: list[ScanFrame]) -> list[MapPoint]:
    """The oracle's map: the locked frames as points, read without the scan's loader."""
    return [
        MapPoint(f.well, f.x_um, f.y_um, f.z_um)
        for f in frames
        if f.focus == "locked" and f.z_um is not None
    ]


def _seed_map(
    rig: _Rig,
    *,
    frames: list[ScanFrame] | None = None,
    reads: str | None = "a1",
    attempt: str = "m1",
    name: str = "run-10x.json",
    record: dict[str, Any] | None = None,
) -> Path:
    """A copy of the rig's run document with a 10x scan taken under the lock: the map.

    ``record`` replaces fields of the map's stage record (its status, profile,
    dry run or result).

    ``reads`` is the plate attempt its scan read, ``None`` for none. Another
    attempt than the rig's ``a1`` is a map scanned on another registration of
    the plate: the copy's own plate record is that attempt, so its scan is not
    stale there, as in a real document.
    """
    path = rig.run_dir / name
    shutil.copyfile(rig.run_doc, path)
    if reads not in (None, "a1"):
        plate = RunDocument.load(path).stages["plate-registration"]
        write_stage(path, plate.model_copy(update={"attempt": reads}))
    then = datetime(2026, 11, 24, 13, 40, 5, tzinfo=timezone.utc)
    write_stage(
        path,
        StageRecord(
            plugin="scan",
            provides="scan",
            attempt=attempt,
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={},
            result=ScanResult(
                folder="scan/000000000000",
                objective=IN_PLACE,
                pixel_size_um=PIXEL_UM,
                matrix_um_per_px=pixel_matrix(PIXEL_UM),
                image_shape_px=SHAPE,
                exposure_ms=10.0,
                frames=tuple(_map_frames() if frames is None else frames),
                failed=(),
            ).model_dump(mode="json"),
            reads=(
                {}
                if reads is None
                else {"plate": ReadRecord(plugin="plate-registration", attempt=reads)}
            ),
        ).model_copy(update=record or {}),
    )
    return path


def _focused_at_a1(rig: _Rig, *, x_um: float = 0.0, y_um: float = 0.0) -> ZStage:
    """The operator's focus by eye: Z 3 µm above the sharp plane, XY at A1's centre.

    The moves go to the inner stage, so the rig counts none of them.
    """
    rig.stage.inner.move_to_um(x_um, y_um)
    z = rig.microscope.require(ZStage)
    z.move_to_um(PFS_PLANE_UM)
    return z


def _map_scan(rig: _Rig, path: Path, **params: object) -> StageRecord:
    return _scan(rig, cell_focus="map", focus_map=path, **{**FOCUS, **params})


#: The start anchor on the rig: Z 3.0 at A1's centre, where the map reads 50.
START_ANCHOR_UM = PFS_PLANE_UM - MAP_BASE_UM


def test_map_focus_takes_each_frame_at_the_maps_z_plus_its_wells_anchor(
    rig: _Rig,
) -> None:
    _focused_at_a1(rig)
    path = _seed_map(rig)
    oracle = FocusMap(_locked_points(_map_frames()))
    # Every landing 3 µm right and 2 µm down, inside the tolerance: the map read at
    # the target would read 0.03 µm off (FM-142).
    rig.stage.offset_um = (3.0, -2.0)

    result = _result(_map_scan(rig, path))

    assert result.failed == ()
    assert len(result.frames) == 12
    focus_map = result.focus_map
    assert focus_map is not None
    assert focus_map.run_doc == path.as_posix()
    assert focus_map.scan_attempt == "m1"
    assert focus_map.measured == "2026-11-24T13:40:05+00:00"
    assert focus_map.start_anchor_um == pytest.approx(START_ANCHOR_UM, abs=1e-9)
    anchors = {a.well: a.anchor_um for a in focus_map.anchors}
    assert list(anchors) == ["A1", "A2", "B2"]
    for frame in result.frames:
        focus = frame.cell_focus
        assert focus is not None
        assert focus.source == "map"
        assert focus.sweep is None
        assert focus.dz_um == 0.0
        assert focus.map_z_um is not None
        assert focus.anchor_um is not None
        # At the readback, from the seeded frames (FM-142).
        assert focus.map_z_um == pytest.approx(
            oracle.z_at(frame.well, frame.x_um, frame.y_um), abs=1e-9
        )
        assert focus.anchor_um == anchors[frame.well]
        assert frame.z_um is not None
        assert frame.z_um == pytest.approx(focus.map_z_um + focus.anchor_um, abs=0.25)
        # The sample is sharp at 0 everywhere; the map's slope moves a field's Z
        # by at most 1.3 µm across the plan.
        assert abs(frame.z_um) <= 1.5
        # The autofocus is not used: a stop's Z is the frame's own (route, §26).
        assert frame.focus in ("off", "none")
        assert frame.pfs_offset is None
    # One snap a field, and three sweeps of 11 planes for each well's anchor.
    assert rig.camera.snaps == 12 + 3 * 3 * 11
    assert result.assumed[1] == (
        f"the focus came from the map in {path.as_posix()}, scanned "
        "2026-11-24T13:40:05+00:00: each field's Z is the map's at its XY, from the "
        "4 nearest locked frames of its well, plus its well's anchor"
    )
    assert re.fullmatch(
        r"the focus from the map added \d+\.\d\d s per field \(12 fields\), and the "
        r"anchors \d+\.\d\d s \(3 wells\)",
        result.assumed[5],
    ), result.assumed[5]
    assert result.assumed[6] == (
        "the map's Z was not checked against a sweep (map_check_every=0)"
    )


def test_the_anchor_is_swept_near_the_wells_centre_and_found_on_the_sharp_plane(
    rig: _Rig,
) -> None:
    # Three by three fields: the centre's field is nearest, then four at one side.
    plan = _plan(rig, rows=3, columns=3)
    _focused_at_a1(rig)
    path = _seed_map(rig)
    oracle = FocusMap(_locked_points(_map_frames()))
    # The tries read the map at their readback, not their target (FM-142).
    rig.stage.offset_um = (3.0, -2.0)

    result = _result(_map_scan(rig, path))

    assert result.focus_map is not None
    assert len(result.focus_map.anchors) == 3
    for tried in (t for a in result.focus_map.anchors for t in a.tries):
        assert tried.x_um is not None
        assert tried.y_um is not None
        assert tried.map_z_um == pytest.approx(
            oracle.z_at(tried.name[:2], tried.x_um, tried.y_um), abs=1e-9
        )
        planned = next(f for f in plan.fields if f.name == tried.name)
        assert (tried.x_um, tried.y_um) == pytest.approx(
            (planned.x_um + 3.0, planned.y_um - 2.0), abs=0.05
        )
    for anchor in result.focus_map.anchors:
        fields = [f for f in plan.fields if f.well == anchor.well]
        order = nearest_first(
            [(f.x_um, f.y_um) for f in fields], CENTRES_UM[anchor.well], 8
        )
        assert fields[order[0]].x_um == pytest.approx(CENTRES_UM[anchor.well][0])
        assert [t.name for t in anchor.tries] == [fields[i].name for i in order[:3]]
        assert anchor.source == "swept"
        offsets = []
        for tried in anchor.tries:
            assert tried.error is None
            assert tried.sweep is not None
            assert tried.map_z_um is not None
            assert tried.sweep.outcome == "peak"
            assert tried.sweep.best_z_um is not None
            assert abs(tried.sweep.best_z_um) <= 0.5
            # Centred on the map plus the operator's anchor, never on a peak (D18).
            assert tried.sweep.centre_um == pytest.approx(
                tried.map_z_um + START_ANCHOR_UM, abs=1e-9
            )
            offsets.append(tried.sweep.best_z_um - tried.map_z_um)
        assert anchor.anchor_um == pytest.approx(statistics.median(offsets), abs=1e-9)
        assert (
            f"{anchor.well}: anchored {anchor.anchor_um:.2f} µm from the map by 3 "
            "peaks of 3 sweeps near its centre"
        ) in result.assumed


def test_a_well_whose_anchor_sweeps_are_flat_keeps_the_operators_anchor_and_says_so(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    _plan(rig, rows=3, columns=3)
    _focused_at_a1(rig)
    path = _seed_map(rig)
    # A1's eight tries see nothing: 8 sweeps of 11 planes.
    rig.camera.flat_snaps = set(range(1, 8 * 11 + 1))

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        result = _result(_map_scan(rig, path))

    assert result.focus_map is not None
    # The operator focused at A1's centre: A1 is the well of check 5 (D23, #688).
    assert result.focus_map.start_well == "A1"
    first = result.focus_map.anchors[0]
    assert first.well == "A1"
    assert first.source == "start"
    assert len(first.tries) == 8
    assert {t.sweep.outcome for t in first.tries if t.sweep is not None} == {"flat"}
    assert first.anchor_um == pytest.approx(START_ANCHOR_UM, abs=1e-9)
    line = (
        "A1: no sweep near its centre found a peak (8 tried): the operator's focus "
        f"anchors it, {START_ANCHOR_UM:.2f} µm from the map"
    )
    assert line in result.assumed
    assert line in [r.getMessage() for r in caplog.records if r.name == LOGGER]
    # The other wells find their own.
    assert [a.source for a in result.focus_map.anchors[1:]] == ["swept", "swept"]
    assert len(result.frames) == 27


def test_a_flat_well_the_operator_did_not_focus_in_is_not_scanned_and_the_scan_goes_on(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    plan = _plan(rig)
    _focused_at_a1(rig)
    path = _seed_map(rig)
    # A1: three sweeps of 11 planes, then its four frames: 37 snaps. A2's four tries
    # (its plan holds four fields) see nothing, 4 sweeps of 11 planes.
    rig.camera.flat_snaps = set(range(37 + 1, 37 + 4 * 11 + 1))
    progress: list[Progress] = []

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        result = _result(_map_scan(rig, path, on_progress=progress.append))

    assert result.focus_map is not None
    assert result.focus_map.start_well == "A1"
    assert [(a.well, a.source) for a in result.focus_map.anchors] == [
        ("A1", "swept"),
        ("A2", "none"),
        ("B2", "swept"),
    ]
    none = result.focus_map.anchors[1]
    assert (none.anchor_um, len(none.tries)) == (None, 4)
    assert {t.sweep.outcome for t in none.tries if t.sweep is not None} == {"flat"}
    # The four fields of A2 are failed fields, in the plan's order, at their planned
    # XY, with the text of D23. That they leave the run of failures as it is (neither
    # counted nor reset) is what the two tests after this one pin: here B2's first
    # field succeeds, and nothing reads the counter.
    text = (
        "MapNotAnchored: no sweep near the centre of A2 found a peak (4 tried), and "
        "the operator focused in A1: the well was not scanned"
    )
    a2 = [f for f in plan.fields if f.well == "A2"]
    assert [
        (f.well, f.index, f.name, f.x_um, f.y_um, f.error) for f in result.failed
    ] == [(f.well, f.index, f.name, f.x_um, f.y_um, text) for f in a2]
    assert [f.well for f in result.frames] == ["A1"] * 4 + ["B2"] * 4
    # Nothing moved for them: the XY moves are the 3 + 4 of A1, A2's 4 tries, and the
    # 3 + 4 of B2; the Z moves and the snaps are those of the tries and the frames.
    assert rig.stage.moves == 7 + 4 + 7
    assert rig.camera.snaps == 37 + 44 + 37
    line = (
        "A2: no sweep near its centre found a peak (4 tried), and the operator "
        "focused in A1: the well was not scanned"
    )
    assert line in result.assumed
    # The well's WARNING says it, and the fields have none of their own.
    warnings = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert line in warnings
    assert not [w for w in warnings if "the focus on the cells failed" in w]
    # The progress counts each of them, with the field's name.
    assert [(p.done, p.message) for p in progress if p.message.startswith("A2_")] == [
        (4 + k, f.name) for k, f in enumerate(a2, start=1)
    ]
    assert progress[-1].done == progress[-1].total == 12


#: The XY moves of the rig's map scan with A2 not scanned: A1's 3 tries and 4 fields
#: are moves 1 to 7, A2's 4 tries 8 to 11, B2's 3 tries 12 to 14, its first field 15.
_A2_TRIES_FIRST_MOVE = 8
_B2_FIRST_FIELD_MOVE = 15


def test_a_failure_after_a_well_not_scanned_starts_its_own_run_of_failures(
    rig: _Rig,
) -> None:
    # One field of B2 fails: with A2's four fields counted in the run (mutant: an
    # increment in the not-scanned branch) the run would read 5 and end the scan.
    _focused_at_a1(rig)
    path = _seed_map(rig)
    rig.camera.flat_snaps = set(range(37 + 1, 37 + 44 + 1))
    rig.stage.fail = {_B2_FIRST_FIELD_MOVE: HardwareError("no answer 15")}

    result = _result(_map_scan(rig, path))

    assert [f.name for f in result.failed] == [
        "A2_0000",
        "A2_0001",
        "A2_0002",
        "A2_0003",
        "B2_0000",
    ]
    assert [f.well for f in result.frames] == ["A1"] * 4 + ["B2"] * 3


def test_a_run_of_failures_is_neither_counted_nor_reset_by_a_well_not_scanned(
    rig: _Rig,
) -> None:
    # The last two fields of A1 fail, A2 is not scanned, and B2's first field fails:
    # three in a row around the well that is not scanned, which leaves the run as
    # it is (mutant: a reset to 0 in the not-scanned branch lets the scan go on).
    _focused_at_a1(rig)
    path = _seed_map(rig)
    # A1's two failed fields take no snap: its tries and two frames are 35 snaps.
    rig.camera.flat_snaps = set(range(35 + 1, 35 + 44 + 1))
    rig.stage.fail = {
        6: HardwareError("no answer 6"),
        7: HardwareError("no answer 7"),
        _B2_FIRST_FIELD_MOVE: HardwareError("no answer 15"),
    }

    with pytest.raises(PluginRunError) as raised:
        _map_scan(rig, path)

    assert raised.value.reason.startswith(
        "3 fields failed in a row, the last B2_0000: HardwareError: no answer 15; "
        "the checkpoint keeps 2 wells"
    )


def test_a_well_whose_anchor_tries_all_failed_ends_the_scan_and_is_not_called_not_scanned(
    rig: _Rig,
) -> None:
    # #688's review: a stand that fails in every try of a well is not a well with no
    # peak. Read as one, a dead stage after A1 would end the scan ``done`` with every
    # later well "not scanned"; on main it ended after three failed fields.
    _focused_at_a1(rig)
    path = _seed_map(rig)
    rig.stage.fail = {
        n: HardwareError("stage lost") for n in range(_A2_TRIES_FIRST_MOVE, 100)
    }

    with pytest.raises(PluginRunError) as raised:
        _map_scan(rig, path)

    assert raised.value.reason == (
        "the anchor of A2 could not be measured: none of its 4 tries ran a sweep "
        "and 4 of them failed (the first: HardwareError: stage lost): check the "
        "stage and the camera, then run scan --resume"
    )
    assert _stored(rig).status is StageStatus.failed
    # A1 is kept, and nothing of A2 is recorded as failed: a resume anchors it again.
    checkpoint = _checkpoint(rig)
    assert checkpoint.wells_done == ("A1",)
    assert len(checkpoint.frames) == 4
    assert checkpoint.failed == ()


def test_a_well_where_one_try_failed_and_the_others_swept_flat_is_not_scanned(
    rig: _Rig,
) -> None:
    # The other side of the same rule: one try that swept is a well with no peak.
    _focused_at_a1(rig)
    path = _seed_map(rig)
    rig.stage.fail = {_A2_TRIES_FIRST_MOVE: HardwareError("one lost")}
    # A2's first try ends before its sweep (no snap); its other three sweep flat.
    rig.camera.flat_snaps = set(range(37 + 1, 37 + 33 + 1))

    result = _result(_map_scan(rig, path))

    assert result.focus_map is not None
    none = result.focus_map.anchors[1]
    assert (none.well, none.source, len(none.tries)) == ("A2", "none", 4)
    assert [t.error is None for t in none.tries] == [False, True, True, True]
    assert [f.well for f in result.failed] == ["A2"] * 4
    # Three sweeps ran and found nothing: the text says a sweep found no peak, not
    # that none could run (#712).
    assert {f.error for f in result.failed} == {
        "MapNotAnchored: no sweep near the centre of A2 found a peak (4 tried), and "
        "the operator focused in A1: the well was not scanned"
    }
    assert [f.well for f in result.frames] == ["A1"] * 4 + ["B2"] * 4


def test_the_operators_well_is_the_one_check_5_read_and_not_the_first_planned_well(
    rig: _Rig,
) -> None:
    # The operator focused at A2's centre: A2 keeps the start anchor when its sweeps
    # are flat, and A1, flat too, is not scanned.
    _focused_at_a1(rig, x_um=9000.0, y_um=0.0)
    path = _seed_map(rig)
    rig.camera.flat_snaps = set(range(1, 2 * 44 + 1))

    result = _result(_map_scan(rig, path))

    assert result.focus_map is not None
    assert result.focus_map.start_well == "A2"
    assert [(a.well, a.source) for a in result.focus_map.anchors] == [
        ("A1", "none"),
        ("A2", "start"),
        ("B2", "swept"),
    ]
    assert result.focus_map.anchors[1].anchor_um == pytest.approx(
        START_ANCHOR_UM, abs=1e-9
    )
    assert [f.well for f in result.failed] == ["A1"] * 4
    assert [f.well for f in result.frames] == ["A2"] * 4 + ["B2"] * 4


def test_the_operators_well_is_kept_when_it_is_not_a_planned_well(rig: _Rig) -> None:
    # The operator focused in A3, which the plan does not hold (D23: whether or not
    # it is planned). A1's flat sweeps are then in no operator's well.
    _focused_at_a1(rig, x_um=18000.0)
    path = _seed_map(rig, frames=[*_map_frames(), *_frames_of_a3()])
    rig.camera.flat_snaps = set(range(1, 44 + 1))

    result = _result(_map_scan(rig, path))

    assert result.focus_map is not None
    assert result.focus_map.start_well == "A3"
    assert [(a.well, a.source) for a in result.focus_map.anchors] == [
        ("A1", "none"),
        ("A2", "swept"),
        ("B2", "swept"),
    ]
    assert [f.well for f in result.failed] == ["A1"] * 4
    assert (
        "A1: no sweep near its centre found a peak (4 tried), and the operator "
        "focused in A3: the well was not scanned"
    ) in result.assumed


def test_a_flat_well_with_no_well_the_operator_focused_in_says_so(
    rig: _Rig,
) -> None:
    # A resume of a checkpoint written before #688 holds no start_well: the text says
    # no well was the operator's, and a flat well is not scanned there either.
    _focused_at_a1(rig)
    path = _seed_map(rig)
    stop = threading.Event()
    stopped = _map_scan(rig, path, stop=stop, on_progress=_at(4, stop.set))
    assert stopped.status is StageStatus.stopped
    stored = _stored(rig)
    assert stored.checkpoint is not None
    older = {
        **stored.checkpoint,
        "focus_map": {
            k: v for k, v in stored.checkpoint["focus_map"].items() if k != "start_well"
        },
    }
    write_stage(rig.run_doc, stored.model_copy(update={"checkpoint": older}))
    kept = _checkpoint(rig).focus_map
    assert kept is not None
    assert kept.start_well is None
    snaps = rig.camera.snaps
    # A2's four tries see nothing, B2's are sharp.
    rig.camera.flat_snaps = set(range(snaps + 1, snaps + 4 * 11 + 1))

    result = _result(_map_scan(rig, path, resume=True))

    assert result.focus_map is not None
    assert result.focus_map.start_well is None
    assert [(a.well, a.source) for a in result.focus_map.anchors] == [
        ("A1", "swept"),
        ("A2", "none"),
        ("B2", "swept"),
    ]
    assert [f.error for f in result.failed] == [
        "MapNotAnchored: no sweep near the centre of A2 found a peak (4 tried), and "
        "the operator focused in no well of this scan: the well was not scanned"
    ] * 4
    assert (
        "A2: no sweep near its centre found a peak (4 tried), and the operator "
        "focused in no well of this scan: the well was not scanned"
    ) in result.assumed


def _frames_of_a3() -> list[ScanFrame]:
    """Four locked frames of A3, a well the rig's plan does not hold."""
    return [
        ScanFrame(
            well="A3",
            index=k,
            name=f"A3_{k:04d}",
            file=f"scan/000000000000/A3/A3_{k:04d}.tif",
            x_um=18000.0 + 100.0 * k,
            y_um=0.0,
            z_um=MAP_BASE_UM,
            focus="locked",
            pfs_offset=4242.0,
            t_s=0.0,
        )
        for k in range(4)
    ]


def test_a_scan_in_which_no_well_was_anchored_ends_failed_and_names_the_sample(
    rig: _Rig,
) -> None:
    # The operator focused in A3, which the plan does not hold, and every anchor
    # sweep of the three wells is flat: no well is scanned, and "check the stage"
    # would send the operator to the wrong place (#712).
    _focused_at_a1(rig, x_um=18000.0)
    path = _seed_map(rig, frames=[*_map_frames(), *_frames_of_a3()])
    # 3 wells, 4 tries of 11 planes each.
    rig.camera.flat_snaps = set(range(1, 3 * 4 * 11 + 1))

    with pytest.raises(PluginRunError) as raised:
        _map_scan(rig, path)

    assert raised.value.reason == (
        "no well was scanned: no sweep anchored A1, A2, B2 (the first field "
        "A1_0000: MapNotAnchored: no sweep near the centre of A1 found a peak (4 "
        "tried), and the operator focused in A3: the well was not scanned): in a "
        "copy of the run document, plan one of these wells alone (scan-plan with "
        "wells=A1), focus by eye on its cells, and scan it there"
    )
    assert _stored(rig).status is StageStatus.failed
    assert _tiffs(rig) == []


def test_a_scan_with_a_well_not_anchored_and_the_others_failed_by_the_stage_keeps_the_stages_text(
    rig: _Rig,
) -> None:
    # A1 is flat (not scanned); every field of A2 and B2 fails by the stage. Only
    # a scan whose every failed field is in a well no sweep anchored names the
    # sample (#712): this one has fields the stage failed, and keeps its text.
    _focused_at_a1(rig, x_um=18000.0)
    path = _seed_map(rig, frames=[*_map_frames(), *_frames_of_a3()])
    # A1's four tries sweep flat (44 snaps); A2's and B2's are sharp.
    rig.camera.flat_snaps = set(range(1, 4 * 11 + 1))
    # XY moves: A1's 4 tries (1-4), A2's 3 tries (5-7) and 4 fields (8-11), B2's 3
    # tries (12-14) and 4 fields (15-18).
    rig.stage.fail = {
        n: HardwareError("no answer") for n in (*range(8, 12), *range(15, 19))
    }

    with pytest.raises(PluginRunError) as raised:
        _map_scan(rig, path, max_failed_in_row=100)

    assert raised.value.reason.startswith(
        "every field failed (12), the first A1_0000: MapNotAnchored: "
    )
    assert raised.value.reason.endswith(
        "check the stage and the camera, then run scan again without --resume (a "
        "resume skips the wells already walked)"
    )


def test_a_scan_whose_last_well_is_not_anchored_and_the_stage_failed_before_keeps_the_stages_text(
    rig: _Rig,
) -> None:
    # The reverse mix: the stage failed every field of A1 and A2, and B2, the last
    # well, is flat. The sample's text would send the operator to focus by eye in
    # a well when it is the stage that failed first (#712).
    _focused_at_a1(rig, x_um=18000.0)
    path = _seed_map(rig, frames=[*_map_frames(), *_frames_of_a3()])
    # A1's and A2's tries (3 sweeps of 11 planes each) are sharp: 66 snaps; B2's
    # four tries sweep flat.
    rig.camera.flat_snaps = set(range(66 + 1, 66 + 4 * 11 + 1))
    # XY moves: A1's 3 tries (1-3) and 4 fields (4-7), A2's 3 tries (8-10) and 4
    # fields (11-14), then B2's 4 tries.
    rig.stage.fail = {
        n: HardwareError("no answer") for n in (*range(4, 8), *range(11, 15))
    }

    with pytest.raises(PluginRunError) as raised:
        _map_scan(rig, path, max_failed_in_row=100)

    assert raised.value.reason.startswith(
        "every field failed (12), the first A1_0000: HardwareError: no answer: "
    )


def test_a_resume_lists_a_well_an_earlier_attempt_did_not_scan_with_the_operators_well(
    rig: _Rig,
) -> None:
    # A2 was anchored ``none`` by the first attempt, which the operator stopped at
    # B2: the resumed line says it as the first attempt did, with A1 as the
    # operator's well, and that it is an earlier attempt's.
    _focused_at_a1(rig)
    path = _seed_map(rig)
    # A1: three sweeps and four frames (37 snaps); A2's four tries sweep flat.
    rig.camera.flat_snaps = set(range(37 + 1, 37 + 4 * 11 + 1))
    stop = threading.Event()
    stopped = _map_scan(rig, path, stop=stop, on_progress=_at(8, stop.set))
    assert stopped.status is StageStatus.stopped
    assert _checkpoint(rig).wells_done == ("A1", "A2")

    result = _result(_map_scan(rig, path, resume=True))

    assert result.focus_map is not None
    assert [(a.well, a.source) for a in result.focus_map.anchors] == [
        ("A1", "swept"),
        ("A2", "none"),
        ("B2", "swept"),
    ]
    assert (
        "A2: no sweep near its centre found a peak (4 tried), and the operator "
        "focused in A1: the well was not scanned (an earlier attempt)"
    ) in result.assumed
    assert [f.well for f in result.failed] == ["A2"] * 4


def test_a_resume_with_every_well_done_reads_no_start_and_names_no_operators_well(
    rig: _Rig,
) -> None:
    # Item 4c of #712: nothing is left to scan, so nothing is read from the stage
    # (check 5 would refuse it, far from every frame of the map) and no well is the
    # operator's.
    _focused_at_a1(rig)
    path = _seed_map(rig)
    stop = threading.Event()
    stopped = _map_scan(rig, path, stop=stop, on_progress=_at(5, stop.set))
    assert stopped.status is StageStatus.stopped
    stored = _stored(rig)
    assert stored.checkpoint is not None
    done = {**stored.checkpoint, "wells_done": ["A1", "A2", "B2"], "focus_map": None}
    write_stage(rig.run_doc, stored.model_copy(update={"checkpoint": done}))
    _focused_at_a1(rig, x_um=50000.0)
    moves, snaps = rig.stage.moves, rig.camera.snaps

    result = _result(_map_scan(rig, path, resume=True))

    assert result.focus_map is not None
    assert result.focus_map.start_well is None
    assert result.focus_map.start_anchor_um == 0.0
    assert result.focus_map.anchors == ()
    assert len(result.frames) == 4
    assert (rig.stage.moves, rig.camera.snaps) == (moves, snaps)


def _far_from_the_map(
    plan: ScanPlanResult, frames: list[ScanFrame], bound_um: float
) -> tuple[int, str, float]:
    """The oracle of D22: how many fields lie farther than ``bound_um`` from every locked frame of their well.

    Plain ``math.hypot`` over the locked frames, never ``FocusMap``; returns the
    count, the farthest field's name (the first in the plan's order on a tie) and
    its distance.
    """
    points = _locked_points(frames)
    count, name, farthest = 0, "", 0.0
    for planned in plan.fields:
        nearest = min(
            math.hypot(p.x_um - planned.x_um, p.y_um - planned.y_um)
            for p in points
            if p.well == planned.well
        )
        if nearest > bound_um:
            count += 1
            if nearest > farthest:
                name, farthest = planned.name, nearest
    return count, name, farthest


#: The rig's map scan's larger field side: its frames are 128 x 96 µm.
FOV_SIDE_UM = float(max(SHAPE)) * PIXEL_UM


def _far_line(count: int, total: int, name: str, farthest: float) -> str:
    return (
        f"{count} of {total} fields lie more than {FOV_SIDE_UM:.1f} µm from every "
        f"locked frame of their well, the farthest {name} at {farthest:.1f} µm: "
        "where they are scanned, their Z is read from frames that far (the bound, "
        "the map scan's larger field side, is assumed, not measured)"
    )


def test_a_field_far_from_every_locked_frame_is_scanned_and_counted(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    plan = _plan(rig)
    _focused_at_a1(rig)
    # A2 keeps its first two rows of frames, 10 of 25: its fields in the upper half
    # lie farther than a field side from every one of them.
    frames = _map_frames(locked_in={"A2": 10})
    path = _seed_map(rig, frames=frames)
    count, name, farthest = _far_from_the_map(plan, frames, FOV_SIDE_UM)
    assert 1 <= count < 12  # the guard: the oracle sees the case it counts
    assert name.startswith("A2_")

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        result = _result(_map_scan(rig, path))

    # Scanned as the others: all 12 frames are written, none failed.
    assert len(result.frames) == 12
    assert result.failed == ()
    line = _far_line(count, 12, name, farthest)
    assert result.assumed[1].startswith("the focus came from the map in ")
    assert result.assumed[2] == line
    assert result.assumed.count(line) == 1
    assert [r.getMessage() for r in caplog.records if r.name == LOGGER].count(line) == 1


def test_a_dry_run_says_the_fields_beyond_the_bound_after_its_own_line(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    rig = _build(demo_microscope_dry, tmp_path)
    plan = _plan(rig)
    frames = _map_frames(locked_in={"A2": 10})
    path = _seed_map(rig, frames=frames)
    count, name, farthest = _far_from_the_map(plan, frames, FOV_SIDE_UM)
    assert 1 <= count < 12

    result = _result(_map_scan(rig, path))

    assert result.assumed[:2] == (
        _DRY_PLATE,
        "dry run: 12 fields walked, no frame taken",
    )
    assert result.assumed[2].startswith(
        "dry run: the focus from the map was planned for 12 fields, Z "
    )
    assert result.assumed[3:] == (_far_line(count, 12, name, farthest),)


def test_a_complete_map_counts_no_field_beyond_the_bound(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    plan = _plan(rig)
    _focused_at_a1(rig)
    frames = _map_frames()
    path = _seed_map(rig, frames=frames)
    assert _far_from_the_map(plan, frames, FOV_SIDE_UM)[0] == 0

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        result = _result(_map_scan(rig, path))

    assert not [a for a in result.assumed if "from every locked frame" in a]
    assert not [
        r for r in caplog.records if "from every locked frame" in r.getMessage()
    ]


def _seed_route(path: Path, stops: dict[str, list[tuple[float, float]]]) -> None:
    """A ``route`` record in the map's document, its stops in the wells given, usable there.

    Its reads name the document's ``scan-plan`` and ``scan`` attempts, so that
    ``unusable("route", ...)`` is ``None`` (the route rests on that scan); its
    fields are the rig's objective's, of the rig's footprint.
    """
    doc = RunDocument.load(path)
    plan = doc.stages["scan-plan"]
    scan = doc.stages["scan"]
    positions = [
        RoutePosition(
            order=order,
            well=well,
            name=f"{well}_r{k:03d}",
            x_um=CENTRES_UM[well][0] + dx,
            y_um=CENTRES_UM[well][1] + dy,
            z_um=MAP_BASE_UM,
            pfs_offset=4242.0,
            counts={"single": 1},
        )
        for order, (well, k, (dx, dy)) in enumerate(
            (well, k, place)
            for well, places in stops.items()
            for k, place in enumerate(places)
        )
    ]
    then = datetime(2026, 11, 24, 13, 45, 0, tzinfo=timezone.utc)
    write_stage(
        path,
        StageRecord(
            plugin="route",
            provides="route",
            attempt="r1",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile="demo",
            dry_run=False,
            smc_version="0",
            params={"selector": "most-cells"},
            result=RouteResult(
                objective=IN_PLACE,
                matrix_um_per_px=pixel_matrix(PIXEL_UM),
                image_shape_px=SHAPE,
                fov_um=(SHAPE[1] * PIXEL_UM, SHAPE[0] * PIXEL_UM),
                labels=("single",),
                positions=tuple(positions),
                uncovered={well: 0 for well in stops},
                distance_um=0.0,
                travel_s=None,
            ).model_dump(mode="json"),
            reads={
                "scan-plan": ReadRecord(plugin="scan-plan", attempt=plan.attempt),
                "scan": ReadRecord(plugin="scan", attempt=scan.attempt),
            },
        ),
    )


def test_a_map_scan_of_a_selection_that_left_a_named_well_empty_anchors_only_the_planned_well(
    rig: _Rig,
) -> None:
    # The review of PR #682: the anchor pass and check 3 index every planned well,
    # so a named well that a selection left without a field must not be planned
    # (m3 §28.2 D2). A1 and A2 are named; the route's two stops lie in A1.
    path = _seed_map(rig)
    _seed_route(path, {"A1": [(-50.0, 30.0), (60.0, -40.0)]})
    record = run_plugin(
        ScanPlanPlugin(),
        rig.microscope,
        ScanPlanParams(wells="A1,A2", fields_from=path),
        rig.run_doc,
    )
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    plan = ScanPlanResult.model_validate(record.result)
    assert plan.wells == ("A1",)
    assert plan.selection is not None
    assert plan.selection.wells_without_fields == ("A2",)
    assert [(f.x_um, f.y_um) for f in plan.fields] == [(-50.0, 30.0), (60.0, -40.0)]
    _focused_at_a1(rig)

    result = _result(_map_scan(rig, path))

    assert result.failed == ()
    assert [frame.well for frame in result.frames] == ["A1", "A1"]
    assert result.focus_map is not None
    assert [anchor.well for anchor in result.focus_map.anchors] == ["A1"]
    assert result.assumed[-1] == (
        f"the plan's 2 fields in 1 wells were chosen by selector 'most-cells' in "
        f"{path.as_posix()}: the rest of each well was not scanned"
    )


def test_map_focus_is_refused_with_the_autofocus_locked(rig: _Rig) -> None:
    af = _locked_on_the_plate(rig)
    path = _seed_map(rig)

    reason = _refused(rig, cell_focus="map", focus_map=path, **FOCUS)

    assert reason == (
        "cell_focus=map takes each field's Z from the map with the autofocus off, "
        "and the autofocus is locked: switch it off, or use per-field or per-well"
    )
    assert not MUTATING & set(af.calls)


@pytest.mark.parametrize(
    ("reads", "shown"),
    [("zz", "zz against this run's a1"), (None, "none against this run's a1")],
)
def test_a_map_from_another_plate_registration_is_refused_before_anything_moves(
    rig: _Rig, reads: str | None, shown: str
) -> None:
    _focused_at_a1(rig)
    path = _seed_map(rig, reads=reads)

    reason = _refused(rig, cell_focus="map", focus_map=path, **FOCUS)

    assert reason == (
        f"the focus map in {path.as_posix()} was scanned on another registration "
        f"of the plate ({shown})"
    )


def test_the_run_document_itself_as_focus_map_is_refused_before_anything_is_written(
    rig: _Rig,
) -> None:
    _focused_at_a1(rig)
    before = rig.run_doc.read_bytes()

    with pytest.raises(ParamsError) as raised:
        _map_scan(rig, rig.run_doc)

    assert "focus_map names the run document this run writes" in str(raised.value)
    assert rig.run_doc.read_bytes() == before
    assert (rig.stage.moves, rig.camera.snaps) == (0, 0)


def test_unlocked_map_frames_are_not_read_and_a_well_left_with_three_is_refused_by_name(
    rig: _Rig,
) -> None:
    _focused_at_a1(rig)
    # A2 keeps 12 locked frames of 25, the far rows unlocked at Z 500: a map that
    # read them would put A2's fields hundreds of µm off.
    frames = _map_frames(locked_in={"A2": 12})
    path = _seed_map(rig, frames=frames)
    oracle = FocusMap(_locked_points(frames))

    result = _result(_map_scan(rig, path))

    for frame in result.frames:
        assert frame.cell_focus is not None
        assert frame.cell_focus.map_z_um == pytest.approx(
            oracle.z_at(frame.well, frame.x_um, frame.y_um), abs=1e-9
        )
        assert frame.cell_focus.map_z_um < 60.0

    # With three locked frames in A2 and B2, the scan is refused, naming both.
    rig.stage.moves = rig.camera.snaps = 0
    shutil.rmtree(rig.run_dir / "scan")
    path = _seed_map(rig, frames=_map_frames(locked_in={"A2": 3, "B2": 3}))

    reason = _refused(rig, cell_focus="map", focus_map=path, **FOCUS)

    assert reason == (
        f"the focus map in {path.as_posix()} holds fewer than 4 locked frames in "
        "A2, B2: scan them with the autofocus locked first"
    )


def test_a_start_away_from_every_mapped_frame_is_refused(rig: _Rig) -> None:
    # Between the wells: A1's corner frame (200, 200) is the map's nearest.
    _focused_at_a1(rig, x_um=4000.0, y_um=4500.0)
    path = _seed_map(rig)

    reason = _refused(rig, cell_focus="map", focus_map=path, **FOCUS)

    distance = math.hypot(4000.0 - 200.0, 4500.0 - 200.0)
    assert reason == (
        f"the stage at (4000.0, 4500.0) µm is {distance:.1f} µm from the map's "
        "nearest locked frame (A1_0024 in A1): focus by eye on the cells inside a "
        "mapped well, then start the scan"
    )


def _first_reach_outside(
    plan: ScanPlanResult, frames: list[ScanFrame], beyond: Callable[[float], bool]
) -> tuple[str, float]:
    """The first field, in the plan's order, whose reach ``beyond`` refuses, and that reach."""
    oracle = FocusMap(_locked_points(frames))
    for planned in plan.fields:
        centre = oracle.z_at(planned.well, planned.x_um, planned.y_um) + START_ANCHOR_UM
        for reach in (centre - 10.0, centre + 10.0):
            if beyond(reach):
                return planned.name, reach
    raise AssertionError("no field reaches beyond")


def test_a_map_reach_beyond_the_soft_limits_or_the_z_jog_limit_is_refused_before_anything_moves(
    rig: _Rig,
) -> None:
    plan = _plan(rig)
    _focused_at_a1(rig)
    # The first sweep around the start reaches 13 µm, inside; a field right of
    # A1's centre reaches 13.6 µm from the map.
    z = _LimitedZ(rig.microscope.require(ZStage), Limits(-1000.0, 13.5))
    rig.microscope.override(ZStage, z)
    path = _seed_map(rig)
    name, reach = _first_reach_outside(plan, _map_frames(), lambda r: r > 13.5)

    reason = _refused(rig, cell_focus="map", focus_map=path, **FOCUS)

    assert reason == (
        f"the focus from the map would reach {reach:.2f} µm at {name}, outside the "
        "soft limits [-1000, 13.5] µm"
    )
    assert z.moves == 0

    # B2's map lies 95 µm below the others': its reach is 105 µm from the start's
    # Z, beyond the demo's Z jog limit of 100 µm, and inside the soft limits.
    z.limits = Limits(-1000.0, 1000.0)
    frames = _map_frames(base_um={"B2": MAP_BASE_UM - 95.0})
    path = _seed_map(rig, frames=frames)
    name, reach = _first_reach_outside(
        plan, frames, lambda r: abs(r - PFS_PLANE_UM) > 100.0
    )
    assert name.startswith("B2_")

    reason = _refused(rig, cell_focus="map", focus_map=path, **FOCUS)

    assert reason == (
        f"the focus from the map would reach {reach:.2f} µm at {name}, "
        f"{abs(reach - PFS_PLANE_UM):.2f} µm from the Z the scan starts at, beyond "
        "the Z jog limit of 100 µm"
    )
    assert z.moves == 0


def test_every_nth_field_checks_the_map_and_keeps_its_frame_at_the_maps_z(
    rig: _Rig,
) -> None:
    _focused_at_a1(rig)
    path = _seed_map(rig)

    result = _result(_map_scan(rig, path, map_check_every=3))

    checked = [f for f in result.frames if f.cell_focus and f.cell_focus.sweep]
    # Indices 0 and 3 of each well's four fields.
    assert [(f.well, f.index) for f in checked] == [
        (well, index) for well in ("A1", "A2", "B2") for index in (0, 3)
    ]
    for frame in result.frames:
        focus = frame.cell_focus
        assert focus is not None
        assert focus.map_z_um is not None
        assert focus.anchor_um is not None
        target = focus.map_z_um + focus.anchor_um
        # The check measures, it does not correct (D20): the frame is the map's.
        assert frame.z_um == pytest.approx(target, abs=0.25)
        if focus.sweep is not None:
            assert focus.sweep.centre_um == pytest.approx(target, abs=1e-9)
            assert focus.sweep.outcome == "peak"
    distances = sorted(
        abs(
            f.cell_focus.sweep.best_z_um
            - f.cell_focus.map_z_um
            - f.cell_focus.anchor_um
        )
        for f in checked
        if f.cell_focus is not None
        and f.cell_focus.sweep is not None
        and f.cell_focus.sweep.best_z_um is not None
        and f.cell_focus.map_z_um is not None
        and f.cell_focus.anchor_um is not None
    )
    within_1 = sum(d <= 1.0 for d in distances)
    within_2 = sum(d <= 2.0 for d in distances)
    median = statistics.median(distances)
    assert (
        f"the map's Z was checked on 6 fields: a peak on 6, within 1 µm of the "
        f"map's Z on {within_1} and within 2 µm on {within_2}, the median distance "
        f"{median:.2f} µm"
    ) in result.assumed
    # One snap a field, 11 for each check, and the anchors' three sweeps a well.
    assert rig.camera.snaps == 12 + 6 * 11 + 3 * 3 * 11


class _SlowZ(_LimitedZ):
    """The focus drive of ``_LimitedZ`` whose every move takes ``cost_s`` of the test's clock."""

    def __init__(
        self, inner: ZStage, limits: Limits | None, now: list[float], cost_s: float
    ) -> None:
        super().__init__(inner, limits)
        self.now = now
        self.cost_s = cost_s

    def move_to_um(self, z_um: float, *, keep_autofocus: bool = True) -> float:
        self.now[0] += self.cost_s
        return super().move_to_um(z_um, keep_autofocus=keep_autofocus)


def _tick(now: list[float], seconds: float) -> None:
    now[0] += seconds


def test_the_maps_assumed_times_are_what_the_moves_and_snaps_took(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-43, FM-157: the times of assumed were asserted by their shape. Here the test
    # owns the clock, and each timed call moves it: an XY move 2 s, a Z move 0.5 s, a
    # snap 0.25 s. Every figure below is written out from those three costs.
    _focused_at_a1(rig)
    path = _seed_map(rig)
    now = [1000.0]
    # The two modules' ``time`` attributes, never ``time.perf_counter`` itself:
    # pymmcore-plus and the runner read the real clock.
    monkeypatch.setattr(
        scan_plugin,
        "time",
        SimpleNamespace(perf_counter=lambda: now[0], monotonic=time.monotonic),
    )
    monkeypatch.setattr(map_focus, "time", SimpleNamespace(perf_counter=lambda: now[0]))
    z = _SlowZ(rig.microscope.require(ZStage), Limits(-1000.0, 1000.0), now, 0.5)
    rig.microscope.override(ZStage, z)
    rig.stage.after_move = lambda _n: _tick(now, 2.0)
    rig.camera.watch = lambda: _tick(now, 0.25)

    result = _result(_map_scan(rig, path, map_check_every=3))

    assert result.focus_map is not None
    # An anchor try: the XY move, then 11 planes of a Z move and a snap. Three tries
    # find a peak in each well.
    assert 2.0 + 11 * (0.5 + 0.25) == 10.25
    for anchor in result.focus_map.anchors:
        assert len(anchor.tries) == 3
        assert anchor.duration_s == pytest.approx(3 * 10.25, abs=1e-9)
    # A field, from its Z move to the end of its snap: the XY move is before it. An
    # unchecked field is a Z move and a snap; a checked one (indices 0 and 3 of each
    # well) a Z move, 11 planes, a Z move back and its snap.
    unchecked = 0.5 + 0.25
    checked = 0.5 + 11 * (0.5 + 0.25) + 0.5 + 0.25
    durations = [
        f.cell_focus.duration_s for f in result.frames if f.cell_focus is not None
    ]
    assert durations == pytest.approx([checked, unchecked, unchecked, checked] * 3)
    # 3 wells of 2 checked and 2 unchecked fields: 61.5 s over 12 fields is 5.125,
    # which is written 5.12 (the exact tie goes to the even digit); the anchors
    # 3 * 30.75 s.
    assert result.assumed[5] == (
        "the focus from the map added 5.12 s per field (12 fields), and the anchors "
        "92.25 s (3 wells)"
    )


def test_the_check_bins_and_median_are_counted_against_one_and_two_um(
    rig: _Rig,
) -> None:
    _focused_at_a1(rig)
    # A slope for each well: the target of a field differs from its peak by the slope
    # times its distance from where the anchor was measured, so the three wells spread
    # the distances over the two bins. With the rig's one slope of 0.01 the 2 µm bin
    # held all 12 (measured, #688's plan).
    frames = _map_frames(slope={"A1": 0.005, "A2": 0.015, "B2": 0.03})
    path = _seed_map(rig, frames=frames)

    result = _result(_map_scan(rig, path, map_check_every=1))

    distances = sorted(
        abs(
            f.cell_focus.sweep.best_z_um
            - f.cell_focus.map_z_um
            - f.cell_focus.anchor_um
        )
        for f in result.frames
        if f.cell_focus is not None
        and f.cell_focus.sweep is not None
        and f.cell_focus.sweep.best_z_um is not None
        and f.cell_focus.map_z_um is not None
        and f.cell_focus.anchor_um is not None
    )
    within_1 = sum(d <= 1.0 for d in distances)
    within_2 = sum(d <= 2.0 for d in distances)
    # The guard: the two bins tell apart, and neither holds everything or nothing.
    assert 0 < within_1 < within_2 < len(distances) == 12
    assert (within_1, within_2) == (8, 10)
    assert f"{statistics.median(distances):.2f}" == "0.44"
    assert result.assumed[6] == (
        "the map's Z was checked on 12 fields: a peak on 12, within 1 µm of the "
        "map's Z on 8 and within 2 µm on 10, the median distance 0.44 µm"
    )


def test_a_check_sweep_beyond_the_soft_limits_is_skipped_and_counted(
    rig: _Rig,
) -> None:
    plan = _plan(rig)
    _focused_at_a1(rig)
    frames = _map_frames()
    path = _seed_map(rig, frames=frames)
    # The lowest reach of check 6, as ``_first_reach_outside`` reads a reach: the map
    # plus the start anchor, less the range: -7.6 µm. The anchors then put each
    # field's target on the sharp plane, 0 µm, less the map's slope over the field's
    # distance from the anchor's fields: 1.1 µm lower for the fields left of their
    # well's centre than for those right of it, so that their check sweeps reach
    # -11.1 and -10.0 µm. A lower limit of -10.5 µm passes check 6 and every target,
    # and only the first of the two leave it.
    oracle = FocusMap(_locked_points(frames))
    lowest = min(
        oracle.z_at(f.well, f.x_um, f.y_um) + START_ANCHOR_UM - 10.0
        for f in plan.fields
    )
    low = -10.5
    assert low < lowest
    z = _LimitedZ(rig.microscope.require(ZStage), Limits(low, 1000.0))
    rig.microscope.override(ZStage, z)

    result = _result(_map_scan(rig, path, map_check_every=1))

    targets = [
        f.cell_focus.map_z_um + f.cell_focus.anchor_um
        for f in result.frames
        if f.cell_focus is not None
        and f.cell_focus.map_z_um is not None
        and f.cell_focus.anchor_um is not None
    ]
    assert len(targets) == 12
    assert all(target >= low for target in targets)
    # The oracle: a checked field whose lowest plane (target - 10) is below the limit.
    skipped = sum(target - 10.0 < low for target in targets)
    assert 0 < skipped < 12  # the guard: some are checked, some are not
    assert (
        sum(f.cell_focus.sweep is None for f in result.frames if f.cell_focus)
        == skipped
    )
    assert (
        f"the map's Z was not checked on {skipped} fields whose check sweep would "
        "have left the soft limits or the Z jog limit"
    ) in result.assumed
    assert result.assumed[6].startswith(
        f"the map's Z was checked on {12 - skipped} fields: a peak on "
    )


def test_a_resume_keeps_the_anchors_of_the_wells_done_and_refuses_another_map(
    rig: _Rig,
) -> None:
    _focused_at_a1(rig)
    path = _seed_map(rig)
    stop = threading.Event()
    # Stopped at A2's first field, after its anchor.
    record = _map_scan(rig, path, stop=stop, on_progress=_at(5, stop.set))
    assert record.status is StageStatus.stopped
    checkpoint = _checkpoint(rig)
    assert checkpoint.wells_done == ("A1",)
    assert checkpoint.focus_map is not None
    assert [a.well for a in checkpoint.focus_map.anchors] == ["A1"]
    kept = checkpoint.focus_map.anchors[0]
    snaps = rig.camera.snaps

    result = _result(_map_scan(rig, path, resume=True))

    assert result.focus_map is not None
    assert result.focus_map.anchors[0] == kept
    assert [a.well for a in result.focus_map.anchors] == ["A1", "A2", "B2"]
    # A1 is not anchored again: A2 and B2 each three sweeps, then their frames.
    assert rig.camera.snaps - snaps == 2 * 3 * 11 + 8
    # A1's anchor is listed, as the earlier attempt's and before this attempt's
    # own (#712); the time line counts this attempt's two wells only.
    earlier = (
        f"A1: anchored {kept.anchor_um:.2f} µm from the map by 3 peaks of 3 sweeps "
        "near its centre (an earlier attempt)"
    )
    lines = list(result.assumed)
    assert lines.count(earlier) == 1
    (a2,) = [a for a in lines if a.startswith("A2: anchored")]
    assert lines.index(earlier) + 1 == lines.index(a2)
    assert not [a for a in lines if a.startswith("A1: ") and a != earlier]
    assert [a for a in lines if a.endswith("s (2 wells)")] != []
    assert all(
        f.cell_focus is not None and f.cell_focus.anchor_um == kept.anchor_um
        for f in result.frames
        if f.well == "A1"
    )

    # Stopped again, and resumed with a map of another scan: refused (FM-111).
    stop.clear()
    record = _map_scan(rig, path, stop=stop, on_progress=_at(5, stop.set))
    assert record.status is StageStatus.stopped
    path = _seed_map(rig, attempt="m2")
    moves, snaps = rig.stage.moves, rig.camera.snaps

    with pytest.raises(PluginRunError) as raised:
        _map_scan(rig, path, resume=True)

    assert raised.value.reason == (
        f"the focus map in {path.as_posix()} is not the one the scan being resumed "
        "used: run scan again without --resume"
    )
    assert (rig.stage.moves, rig.camera.snaps) == (moves, snaps)


def test_a_resumed_map_scan_tells_the_start_plane_check_it_is_resumed(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m3 §29.6 step 3: the check skips a map scan resumed from its checkpoint, and
    # `_run` is what tells it so (the check's own branch is tested on its own, in
    # test_scan_start_plane_demo.py).
    calls: list[bool] = []
    real = scan_plugin._check_start_plane

    def spy(*args: Any, **kwargs: Any) -> str | None:
        calls.append(kwargs["resumed_map"])
        return real(*args, **kwargs)

    monkeypatch.setattr(scan_plugin, "_check_start_plane", spy)
    _focused_at_a1(rig)
    path = _seed_map(rig)
    stop = threading.Event()
    record = _map_scan(rig, path, stop=stop, on_progress=_at(5, stop.set))
    assert record.status is StageStatus.stopped

    _result(_map_scan(rig, path, resume=True))

    assert calls == [False, True]


def test_a_dry_run_plans_the_maps_z_and_moves_no_z(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    rig = _build(demo_microscope_dry, tmp_path)
    _plan(rig)
    z = _LimitedZ(rig.microscope.require(ZStage), Limits(-1000.0, 1000.0))
    rig.microscope.override(ZStage, z)
    path = _seed_map(rig)
    z_start = z.position_um()

    result = _result(_map_scan(rig, path))

    assert z.moves == 0
    assert rig.camera.snaps == 0
    assert result.frames == ()
    start = z_start - MAP_BASE_UM
    assert result.assumed[:2] == (
        _DRY_PLATE,
        "dry run: 12 fields walked, no frame taken",
    )
    (line,) = result.assumed[2:]
    match = re.fullmatch(
        r"dry run: the focus from the map was planned for 12 fields, Z "
        r"(-?\d+\.\d\d)…(-?\d+\.\d\d) µm with the operator's anchor (-?\d+\.\d\d) µm, "
        r"not run",
        line,
    )
    assert match is not None, line
    lo, hi, anchor = (float(v) for v in match.groups())
    assert anchor == pytest.approx(start, abs=0.005)
    # The targets of the plan's fields with the operator's anchor, by the oracle.
    oracle = FocusMap(_locked_points(_map_frames()))
    plan = ScanPlanResult.model_validate(
        RunDocument.load(rig.run_doc).stages["scan-plan"].result
    )
    targets = [oracle.z_at(f.well, f.x_um, f.y_um) + start for f in plan.fields]
    assert (lo, hi) == pytest.approx((min(targets), max(targets)), abs=0.005)
    assert hi - lo > 1.0  # the map's slope is seen: lo and hi are not one number
    assert result.focus_map is not None
    assert result.focus_map.anchors == ()


def test_focus_map_and_map_check_every_are_refused_without_cell_focus_map_and_map_without_focus_map() -> (
    None
):
    with pytest.raises(
        ValueError,
        match=r"cell_focus=map takes each field's Z from a map: set focus_map to a "
        r"run document whose scan was taken with the autofocus locked",
    ):
        ScanParams(cell_focus="map")
    for cell_focus in ("off", "per-field", "per-well"):
        with pytest.raises(
            ValueError, match=r"focus_map is read only with cell_focus=map"
        ):
            ScanParams(cell_focus=cell_focus, focus_map=Path("run-10x.json"))  # type: ignore[arg-type]
        with pytest.raises(
            ValueError, match=r"map_check_every is read only with cell_focus=map"
        ):
            ScanParams(cell_focus=cell_focus, map_check_every=3)  # type: ignore[arg-type]
    given = ScanParams(
        cell_focus="map", focus_map=Path("run-10x.json"), map_check_every=25
    )
    assert given.map_check_every == 25
    with pytest.raises(ValueError, match=r"greater than or equal to 0"):
        ScanParams(cell_focus="map", focus_map=Path("m.json"), map_check_every=-1)


def test_a_halt_during_an_anchor_sweep_is_not_a_plugin_error(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    """FM-64: the emergency stop ends the scan from inside the anchor's sweep."""
    _focused_at_a1(rig)
    path = _seed_map(rig)
    rig.camera.watch = lambda: rig.microscope.stop() if rig.camera.snaps == 3 else None
    try:
        with (
            caplog.at_level(logging.WARNING, logger=LOGGER),
            pytest.raises(MicroscopeHaltedError),
        ):
            _map_scan(rig, path)
    finally:
        rig.microscope.resume()

    # Not swallowed as a failed try: no next try moved the stage, none is named.
    assert rig.stage.moves == 1
    assert not [r for r in caplog.records if "anchor's try" in r.getMessage()]

    stored = _stored(rig)
    assert stored.status is StageStatus.failed
    # The checkpoint saved before the first move (FM-141): no well, the map.
    checkpoint = _checkpoint(rig)
    assert (checkpoint.wells_done, checkpoint.frames, checkpoint.failed) == ((), (), ())
    assert checkpoint.focus_map is not None
    assert checkpoint.focus_map.anchors == ()
    # The third plane of A1's first try was the last: no frame, no field failed.
    assert rig.camera.snaps == 3
    assert _tiffs(rig) == []


class _RefusesZ:
    """The demo's focus drive that refuses the moves numbered in ``refuse_at`` (from 1).

    ``error`` is what a refused move raises: a guard's refusal by default.
    """

    def __init__(
        self,
        inner: ZStage,
        refuse_at: set[int],
        error: Callable[[], BaseException] | None = None,
    ) -> None:
        self._inner = inner
        self.refuse_at = refuse_at
        self.error = error
        self.moves = 0

    def position_um(self) -> float:
        return self._inner.position_um()

    def move_to_um(self, z_um: float, *, keep_autofocus: bool = True) -> float:
        self.moves += 1
        if self.moves in self.refuse_at:
            if self.error is not None:
                raise self.error()
            raise SafetyRefusedError("the target is outside the soft limits")
        return self._inner.move_to_um(z_um, keep_autofocus=keep_autofocus)

    def move_by_um(
        self, dz_um: float, *, force: bool = False, keep_autofocus: bool = True
    ) -> float:
        raise AssertionError("the map makes no relative move")

    def wait(self, timeout_s: float | None = None) -> None:
        self._inner.wait(timeout_s)

    def is_busy(self) -> bool:
        return self._inner.is_busy()

    def stop(self) -> None:
        self._inner.stop()

    def limits_um(self) -> Limits | None:
        return self._inner.limits_um()


def test_a_failed_anchor_try_is_recorded_and_the_next_try_runs(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    _focused_at_a1(rig)
    # The second plane of A1's first try is refused by a guard.
    rig.microscope.override(ZStage, _RefusesZ(rig.microscope.require(ZStage), {2}))
    path = _seed_map(rig)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        result = _result(_map_scan(rig, path))

    assert result.focus_map is not None
    first = result.focus_map.anchors[0]
    failed, *others = first.tries
    assert failed.error == ("SafetyRefusedError: the target is outside the soft limits")
    assert failed.sweep is None
    # The move landed: its readback and the map there are recorded.
    assert failed.x_um is not None
    assert failed.map_z_um is not None
    assert [t.sweep is not None and t.sweep.outcome for t in others] == ["peak"] * 3
    assert first.source == "swept"
    # Not a failed field: every field has its frame.
    assert result.failed == ()
    assert len(result.frames) == 12
    assert (
        f"A1: the anchor's try at {failed.name} failed (SafetyRefusedError: the "
        "target is outside the soft limits); the next field near the centre is tried"
    ) in [r.getMessage() for r in caplog.records if r.name == LOGGER]


def test_a_scan_without_the_map_writes_no_map_key(rig: _Rig) -> None:
    stop = threading.Event()
    assert _scan(
        rig, cell_focus="per-field", stop=stop, on_progress=_at(5, stop.set), **FOCUS
    ).status is (StageStatus.stopped)
    checkpoint = _stored(rig).checkpoint
    assert checkpoint is not None
    assert "focus_map" not in checkpoint
    assert {k for f in checkpoint["frames"] for k in f["cell_focus"]} == {
        "source",
        "sweep",
        "dz_um",
        "frame_score",
        "duration_s",
    }

    _result(_scan(rig, cell_focus="per-field", resume=True, **FOCUS))

    stored = _stored(rig)
    assert stored.result is not None
    assert "focus_map" not in stored.result
    assert {k for f in stored.result["frames"] for k in f["cell_focus"]} == {
        "source",
        "sweep",
        "dz_um",
        "frame_score",
        "duration_s",
    }
    # The parameters are recorded whole, defaults included, as every parameter
    # added before them was: the slot's result and checkpoint gain no key.
    assert (stored.params["focus_map"], stored.params["map_check_every"]) == (None, 0)
    text = rig.run_doc.read_text(encoding="utf-8")
    for key in ("map_z_um", "anchor_um", "start_anchor_um", "anchors"):
        assert key not in text


def test_a_motion_stop_during_an_anchor_sweep_ends_the_scan(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    """FM-64: the Stop button's motion stop is not a failed try: no next try runs."""
    _focused_at_a1(rig)
    rig.microscope.override(
        ZStage,
        _RefusesZ(
            rig.microscope.require(ZStage), {2}, lambda: MotionStoppedError("focus Z")
        ),
    )
    path = _seed_map(rig)

    with (
        caplog.at_level(logging.WARNING, logger=LOGGER),
        pytest.raises(MotionStoppedError),
    ):
        _map_scan(rig, path)

    assert _stored(rig).status is StageStatus.failed
    assert (rig.stage.moves, rig.camera.snaps) == (1, 1)
    assert not [r for r in caplog.records if "anchor's try" in r.getMessage()]


@pytest.mark.parametrize(
    ("record", "why"),
    [
        (
            {"status": StageStatus.stopped},
            "the last run of scan ended stopped; run it again",
        ),
        (
            {"profile": "another-stand"},
            "scan was run on another-stand, this is demo; run scan again on this profile",
        ),
        ({"dry_run": True}, "scan was a dry run; run it without --dry-run"),
    ],
)
def test_a_map_the_runner_would_not_read_is_refused_before_anything_moves(
    rig: _Rig, record: dict[str, Any], why: str
) -> None:
    # m3 §21.12.5 check 2: the runner's own rule, as calibration_from reads one.
    _focused_at_a1(rig)
    path = _seed_map(rig, record=record)

    reason = _refused(rig, cell_focus="map", focus_map=path, **FOCUS)

    assert reason == f"the focus map in {path.as_posix()}: {why}"


def test_a_relative_focus_map_is_read_from_the_working_folder_and_named_as_typed(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-24, FM-50: the path is recorded as typed, never resolved, and a relative
    # one is read from the working folder.
    _focused_at_a1(rig)
    monkeypatch.chdir(rig.run_dir)
    (rig.run_dir / "maps").mkdir()
    _seed_map(rig, name="maps/run-10x.json")

    result = _result(_map_scan(rig, Path("maps/run-10x.json")))

    assert result.focus_map is not None
    assert result.focus_map.run_doc == "maps/run-10x.json"
    assert len(result.frames) == 12


def test_a_relative_focus_map_naming_the_run_document_itself_is_refused(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    _focused_at_a1(rig)
    monkeypatch.chdir(rig.run_dir)
    before = rig.run_doc.read_bytes()

    with pytest.raises(ParamsError) as raised:
        _map_scan(rig, Path(rig.run_doc.name))

    assert "focus_map names the run document this run writes (run.json)" in str(
        raised.value
    )
    assert rig.run_doc.read_bytes() == before
    assert (rig.stage.moves, rig.camera.snaps) == (0, 0)


def test_a_map_that_cannot_be_read_is_refused_with_no_error_kept(rig: _Rig) -> None:
    _focused_at_a1(rig)
    missing = rig.run_dir / "nowhere.json"

    with pytest.raises(PluginRunError) as raised:
        _map_scan(rig, missing)

    assert raised.value.reason == f"the focus map {missing.as_posix()}: does not exist"
    # Raised outside the handler: no load error kept alive with its frames (FM-98).
    assert raised.value.__context__ is None
    assert (rig.stage.moves, rig.camera.snaps) == (0, 0)

    result = ScanResult(
        folder="scan/000000000000",
        objective=IN_PLACE,
        pixel_size_um=PIXEL_UM,
        matrix_um_per_px=pixel_matrix(PIXEL_UM),
        image_shape_px=SHAPE,
        exposure_ms=10.0,
        frames=(),
        failed=(),
    ).model_dump(mode="json")
    path = _seed_map(rig, record={"result": {**result, "exposure_ms": -1.0}})

    with pytest.raises(PluginRunError) as raised:
        _map_scan(rig, path)

    assert raised.value.reason == (
        f"the scan in {path.as_posix()} is not one this smc reads: it cannot be the "
        "focus map; run scan again there"
    )
    assert raised.value.__context__ is None
    assert (rig.stage.moves, rig.camera.snaps) == (0, 0)


def test_a_start_in_a_well_with_too_few_locked_frames_is_refused(rig: _Rig) -> None:
    # A3 is mapped with three locked frames and is not planned: check 3 passes,
    # and the operator's focus there cannot be read against the map.
    a3 = [
        ScanFrame(
            well="A3",
            index=k,
            name=f"A3_{k:04d}",
            file=f"scan/000000000000/A3/A3_{k:04d}.tif",
            x_um=18000.0 + 100.0 * k,
            y_um=0.0,
            z_um=MAP_BASE_UM,
            focus="locked",
            pfs_offset=4242.0,
            t_s=0.0,
        )
        for k in range(3)
    ]
    _focused_at_a1(rig, x_um=18000.0)
    path = _seed_map(rig, frames=[*_map_frames(), *a3])

    reason = _refused(rig, cell_focus="map", focus_map=path, **FOCUS)

    assert reason == (
        "the stage at (18000.0, 0.0) µm is nearest the map's locked frame A3_0000 in "
        f"A3, and the focus map in {path.as_posix()} holds 3 locked frames there, "
        "fewer than 4: focus by eye on the cells inside a mapped well, then start "
        "the scan"
    )


def test_a_map_reach_below_the_lower_soft_limit_or_past_the_profiles_jog_limit_is_refused(
    rig: _Rig,
) -> None:
    plan = _plan(rig)
    _focused_at_a1(rig)
    # The first sweep around the start reaches -7 µm, inside; a field left of
    # A1's centre reaches -7.6 µm from the map.
    z = _LimitedZ(rig.microscope.require(ZStage), Limits(-7.5, 1000.0))
    rig.microscope.override(ZStage, z)
    path = _seed_map(rig)
    name, reach = _first_reach_outside(plan, _map_frames(), lambda r: r < -7.5)

    reason = _refused(rig, cell_focus="map", focus_map=path, **FOCUS)

    assert reason == (
        f"the focus from the map would reach {reach:.2f} µm at {name}, outside the "
        "soft limits [-7.5, 1000] µm"
    )
    assert z.moves == 0

    # The profile's own jog limit, not the layer's default of 100 µm: 10.5 µm
    # takes the sweep's 10 at the start, and not a field's 10.6 from the map.
    z.limits = Limits(-1000.0, 1000.0)
    safety = rig.microscope.profile.safety.model_copy(update={"max_z_jog_um": 10.5})
    rig.microscope.profile = rig.microscope.profile.model_copy(
        update={"safety": safety}
    )
    name, reach = _first_reach_outside(
        plan, _map_frames(), lambda r: abs(r - PFS_PLANE_UM) > 10.5
    )

    reason = _refused(rig, cell_focus="map", focus_map=path, **FOCUS)

    assert reason == (
        f"the focus from the map would reach {reach:.2f} µm at {name}, "
        f"{abs(reach - PFS_PLANE_UM):.2f} µm from the Z the scan starts at, beyond "
        "the Z jog limit of 10.5 µm"
    )
    assert z.moves == 0


@pytest.mark.parametrize(
    "stop_at",
    [
        # The fourth plane of A1's first anchor try: no well is done, and only
        # the checkpoint saved before the first move holds the anchor (FM-141).
        pytest.param(4, id="first-well"),
        # The fourth plane of A2's second try, after A1's four frames.
        pytest.param(3 * 11 + 4 + 11 + 4, id="second-well"),
    ],
)
def test_a_resume_after_a_stop_in_a_sweep_keeps_the_operators_anchor(
    rig: _Rig, stop_at: int
) -> None:
    # A stop inside an anchor's sweep leaves Z on a sweep plane, up to 10 µm from
    # the operator's focus: a start anchor read there would centre every later
    # well's sweeps off the cells (#623's review).
    _focused_at_a1(rig)
    path = _seed_map(rig)
    stop = threading.Event()

    def watch() -> None:
        if rig.camera.snaps == stop_at:
            stop.set()

    rig.camera.watch = watch
    assert _map_scan(rig, path, stop=stop).status is StageStatus.stopped
    rig.camera.watch = None
    first = _checkpoint(rig).focus_map
    assert first is not None
    assert first.start_anchor_um == pytest.approx(START_ANCHOR_UM, abs=1e-9)
    assert first.start_well == "A1"
    assert abs(rig.microscope.require(ZStage).position_um() - PFS_PLANE_UM) > 2.0

    result = _result(_map_scan(rig, path, resume=True))

    assert result.focus_map is not None
    assert result.focus_map.start_anchor_um == first.start_anchor_um
    # The operator's well is kept with the operator's anchor (D23): the stage is
    # not at the operator's focus now, so check 5 is not read again.
    assert result.focus_map.start_well == "A1"
    assert [a.source for a in result.focus_map.anchors] == ["swept"] * 3
    for frame in result.frames:
        assert frame.z_um is not None
        assert abs(frame.z_um) <= 1.5


# ------------------------------------------ where each field's time goes (m3 §31, #778)


def _scripted_clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    """The scan's clock replaced by the test's own, and the function that moves it.

    ``perf_counter`` reads the test's clock, which only ``advance`` moves;
    ``monotonic`` ticks one second a reading, so that a frame's ``t_s`` says how
    many times the loop read it. The module's ``time`` attribute is the two
    names the scan reads and no other, never ``time.perf_counter`` itself:
    pymmcore-plus and the runner read the real clock.
    """
    now = [1000.0]
    reads = [0]

    def monotonic() -> float:
        reads[0] += 1
        return float(reads[0])

    monkeypatch.setattr(
        scan_plugin,
        "time",
        SimpleNamespace(monotonic=monotonic, perf_counter=lambda: now[0]),
    )

    def advance(seconds: float) -> None:
        now[0] += seconds

    return advance


def _timing_of(frame: ScanFrame) -> tuple[float, float, float, float]:
    assert frame.timing is not None, frame.name
    t = frame.timing
    return (t.move_s, t.focus_s, t.snap_s, t.write_s)


def test_each_part_of_a_fields_time_is_the_call_that_took_it(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-43, FM-157, FM-203: the test owns the clock and every call moves it by a
    # cost of its own, different in every field, so that a part that reads the
    # wrong marks, or a call counted in the wrong part, is another number. A field
    # with the focus on the cells takes 12 snaps: 11 of the sweep, then the
    # frame's. Every figure is written out from the costs below.
    af = _locked_on_the_plate(rig)
    advance = _scripted_clock(monkeypatch)
    rig.stage.after_move = lambda n: advance(0.1 + 0.01 * n)  # field k's move: n = k
    lock_read = af.is_locked

    def lock_read_with_a_cost() -> bool:
        advance(0.02)
        return lock_read()

    af.is_locked = lock_read_with_a_cost  # type: ignore[method-assign]
    on_snap = rig.camera.watch
    assert on_snap is not None

    def snapping() -> object:
        # The 12th snap of a field is the frame's: its own cost, per field.
        count = rig.camera.snaps
        advance(0.003 if count % 12 else 0.05 + 0.001 * (count // 12))
        return on_snap()

    rig.camera.watch = snapping
    score = scan_plugin.score_frame

    def scoring(*args: Any, **kwargs: Any) -> Any:
        advance(0.004)
        return score(*args, **kwargs)

    monkeypatch.setattr(scan_plugin, "score_frame", scoring)
    encode = scan_plugin.encode_frame
    encodes = [0]

    def encoding(pixels: Any, meta: ScanFrame) -> bytes:
        encodes[0] += 1
        advance(0.2 + 0.001 * encodes[0])
        return encode(pixels, meta)

    monkeypatch.setattr(scan_plugin, "encode_frame", encoding)

    result = _result(_scan(rig, cell_focus="per-field", **FOCUS))

    assert len(result.frames) == 12
    for k, frame in enumerate(result.frames, start=1):
        # move: the stage's move. focus: the lock read (0.02), the sweep's 11 snaps
        # (0.003 each) and the frame's focus score (0.004), after the snap and
        # counted here. snap: the frame's snap. write: the encoding.
        assert _timing_of(frame) == pytest.approx(
            (
                0.1 + 0.01 * k,
                0.02 + 11 * 0.003 + 0.004,
                0.05 + 0.001 * k,
                0.2 + 0.001 * k,
            ),
            abs=1e-9,
        ), frame.name
    # The scripts were all consumed: 12 moves, 12 encodes, 12 snaps of 12 planes.
    assert (rig.stage.moves, encodes[0], rig.camera.snaps) == (12, 12, 144)
    # The loop read ``monotonic`` once for ``t0`` and once for each frame: no
    # other reading was added (the plate check's tests count them the same way).
    assert [f.t_s for f in result.frames] == [float(k) for k in range(1, 13)]
    # The sums are the frames': four fields in each of the three wells.
    assert [(row.well, row.fields) for row in result.well_timing] == [
        ("A1", 4),
        ("A2", 4),
        ("B2", 4),
    ]
    first, second, third = result.well_timing
    assert first.move_s == pytest.approx(
        sum(0.1 + 0.01 * k for k in range(1, 5)), abs=1e-9
    )
    assert second.snap_s == pytest.approx(
        sum(0.05 + 0.001 * k for k in range(5, 9)), abs=1e-9
    )
    assert third.write_s == pytest.approx(
        sum(0.2 + 0.001 * k for k in range(9, 13)), abs=1e-9
    )
    assert third.focus_s == pytest.approx(4 * 0.057, abs=1e-9)


def test_the_focus_part_is_zero_without_a_focus_step_and_the_snap_is_the_whole_snap(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-203's neutral value, stated and not left to the test above: a field with
    # no focus step and no autofocus has a focus part of exactly 0.0, and what the
    # camera took is all of its snap.
    advance = _scripted_clock(monkeypatch)
    rig.stage.after_move = lambda n: advance(0.1 + 0.01 * n)
    rig.camera.watch = lambda: advance(0.05 + 0.001 * rig.camera.snaps)

    result = _result(_scan(rig, cell_focus="off"))

    assert len(result.frames) == 12
    for k, frame in enumerate(result.frames, start=1):
        assert _timing_of(frame) == pytest.approx(
            (0.1 + 0.01 * k, 0.0, 0.05 + 0.001 * k, 0.0), abs=1e-9
        ), frame.name
        assert frame.timing is not None
        assert frame.timing.focus_s == 0.0


class _CostlyZRead(_LimitedZ):
    """The focus drive of ``_LimitedZ`` whose position read takes ``cost_s()`` of the test's clock."""

    def __init__(
        self,
        inner: ZStage,
        limits: Limits | None,
        advance: Callable[[float], None],
        cost_s: Callable[[], float],
    ) -> None:
        super().__init__(inner, limits)
        self.advance = advance
        self.cost_s = cost_s

    def position_um(self) -> float:
        self.advance(self.cost_s())
        return super().position_um()


def test_the_snap_part_holds_the_z_and_offset_reads_and_the_tail_is_in_no_part(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM-157, FM-43: the Z read and the autofocus's offset read come before the
    # snap and are its (the focus part ends where they begin), and the frame handed
    # to the page after the write is in no part at all (the write ends where it
    # begins). Each has a cost of its own, different in every field (the stage's
    # move number is the field's), so that a mark moved past a read, or past the
    # hand-over, is another number.
    advance = _scripted_clock(monkeypatch)
    af = _Autofocus(engaged=True, locked=True)
    rig.microscope.override(Autofocus, af)
    z = _CostlyZRead(
        rig.microscope.require(ZStage),
        Limits(-1000.0, 1000.0),
        advance,
        lambda: 0.011 + 0.0002 * rig.stage.moves,
    )
    rig.microscope.override(ZStage, z)
    rig.stage.after_move = lambda n: advance(0.1 + 0.01 * n)
    lock_read = af.is_locked

    def lock_read_with_a_cost() -> bool:
        advance(0.02)
        return lock_read()

    af.is_locked = lock_read_with_a_cost  # type: ignore[method-assign]
    offset_read = af.offset_native

    def offset_read_with_a_cost() -> float:
        advance(0.007 + 0.0001 * rig.stage.moves)
        return offset_read()

    af.offset_native = offset_read_with_a_cost  # type: ignore[method-assign]
    rig.camera.watch = lambda: advance(0.05 + 0.001 * rig.camera.snaps)
    encode = scan_plugin.encode_frame
    encodes = [0]

    def encoding(pixels: Any, meta: ScanFrame) -> bytes:
        encodes[0] += 1
        advance(0.2 + 0.001 * encodes[0])
        return encode(pixels, meta)

    monkeypatch.setattr(scan_plugin, "encode_frame", encoding)

    result = _result(_scan(rig, cell_focus="off", on_frame=lambda _shown: advance(0.5)))

    assert len(result.frames) == 12
    for k, frame in enumerate(result.frames, start=1):
        # focus: the lock read only. snap: the loop's Z read and the sample
        # camera's own (it reads Z to blur what it images: measured, two reads a
        # field), the offset read and the camera's snap. write: the encoding, and
        # not the 0.5 s of the hand-over.
        z_read = 0.011 + 0.0002 * k
        snap_s = 2 * z_read + (0.007 + 0.0001 * k) + (0.05 + 0.001 * k)
        assert _timing_of(frame) == pytest.approx(
            (0.1 + 0.01 * k, 0.02, snap_s, 0.2 + 0.001 * k), abs=1e-9
        ), frame.name


@pytest.mark.wallclock
@pytest.mark.parametrize("stall_s", [0.0, 0.12], ids=["quiet", "stalled-at-each-well"])
def test_the_parts_add_up_to_the_time_between_frames(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch, stall_s: float
) -> None:
    # The real clock, with a sleep in each of the three calls a field makes: 50 ms
    # in the stage, 30 ms in the camera, 40 ms in the TIFF's encoding. What the parts
    # leave over in an interval is the time the loop spends between its timed calls:
    # measured on the demo, 15 to 43 µs inside a well and 0.7 to 1.6 ms on a well's
    # first field (the checkpoint a well ends with is a write of the run document,
    # which Windows retries four times 50 ms apart when antivirus holds the file, FM-24:
    # 218 ms is about what one such write costs, not observed). A part left out of the
    # sum leaves its 30 ms or more in *every* interval, and a runner that stalls, or a
    # write that is retried, leaves a stall in *some*, only ever added, and only in the
    # intervals that change well: so the claim is made on the median of the leftovers,
    # which two stalled intervals of eleven do not move. The
    # 5 % bound on the whole (194 ms) missed on the push to ``main`` of 2026-12-07,
    # Windows py3.14: 3.662 s of parts in a span of 3.880 s (#889). ``stall_s`` makes
    # that run's case by hand, a stall in the two checks of each well's start and end:
    # 0.48 s of the span, which the old bounds (5 % of the whole, 20 ms for each interval
    # inside a well) did not take and these do. The other side has no stall in it: the
    # parts lie inside the interval, on one clock, so a leftover is never short by more
    # than the few microseconds between a frame's ``t_s`` and its write (a part counted
    # twice is short by 30 ms or more). ``t_s`` and the parts read one clock here:
    # ``time.monotonic`` ticks every 15.625 ms on Windows below Python 3.13 (FM-197),
    # which would eat most of the smallest part.
    check_well = scan_plugin._check_well

    def stalled_check(*args: Any, **kwargs: Any) -> None:
        time.sleep(stall_s)
        check_well(*args, **kwargs)

    monkeypatch.setattr(scan_plugin, "_check_well", stalled_check)
    monkeypatch.setattr(
        scan_plugin,
        "time",
        SimpleNamespace(monotonic=time.perf_counter, perf_counter=time.perf_counter),
    )
    rig.stage.after_move = lambda _n: time.sleep(0.05)
    rig.camera.watch = lambda: time.sleep(0.03)
    encode = scan_plugin.encode_frame

    def slow_encode(pixels: Any, meta: ScanFrame) -> bytes:
        time.sleep(0.04)
        return encode(pixels, meta)

    monkeypatch.setattr(scan_plugin, "encode_frame", slow_encode)

    frames = _result(_scan(rig)).frames

    def between(a: ScanFrame, b: ScanFrame) -> float:
        # The write of the first, then the move, focus and snap of the next.
        (_, _, _, write_s), (move_s, focus_s, snap_s, _) = _timing_of(a), _timing_of(b)
        return write_s + move_s + focus_s + snap_s

    left_over = [(b.t_s - a.t_s) - between(a, b) for a, b in itertools.pairwise(frames)]
    shown = [round(seconds * 1000, 1) for seconds in left_over]
    assert len(left_over) == 11, shown
    # The median is robust to the intervals that change well only while they are a few.
    assert sum(a.well != b.well for a, b in itertools.pairwise(frames)) == 2, shown
    if stall_s:
        # The stall landed between the timed calls, or the case is the quiet one again.
        assert max(left_over) > stall_s, shown
    smallest_part_s = 0.03
    assert min(left_over) > -smallest_part_s / 2, shown
    assert statistics.median(left_over) < smallest_part_s / 2, shown
    for frame in frames:
        move_s, _, snap_s, write_s = _timing_of(frame)
        # A tenth under the sleep: the call took at least what it slept.
        assert move_s >= 0.045, frame.name
        assert snap_s >= 0.027, frame.name
        assert write_s >= 0.036, frame.name


def test_a_resumed_scan_sums_the_frames_of_every_attempt(rig: _Rig) -> None:
    stop = threading.Event()
    assert _scan(rig, stop=stop, on_progress=_at(5, stop.set)).status is (
        StageStatus.stopped
    )
    kept = _checkpoint(rig).frames
    assert len(kept) == 4
    assert all(frame.timing is not None for frame in kept)

    result = _result(_scan(rig, resume=True))

    assert len(result.frames) == 12
    assert all(frame.timing is not None for frame in result.frames)
    # The first attempt's four frames keep the times they were taken with.
    assert [f.timing for f in result.frames[:4]] == [f.timing for f in kept]
    assert sum(row.fields for row in result.well_timing) == 12
    a1 = result.well_timing[0]
    assert (a1.well, a1.fields) == ("A1", 4)
    assert a1.move_s == pytest.approx(sum(_timing_of(f)[0] for f in kept), abs=1e-12)


def test_a_failed_field_has_no_timing_and_is_not_summed(rig: _Rig) -> None:
    rig.stage.landing_error_um = {2: (6.0, 0.0)}

    result = _result(_scan(rig))

    assert len(result.failed) == 1
    assert len(result.frames) == 11
    assert all(frame.timing is not None for frame in result.frames)
    assert [(row.well, row.fields) for row in result.well_timing] == [
        ("A1", 3),
        ("A2", 4),
        ("B2", 4),
    ]


def _says_nothing_of_its_time(caplog: pytest.LogCaptureFixture) -> None:
    """No frame, no line: the scan logs nothing of its time, and not the word ``None`` for it."""
    messages = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert not [m for m in messages if "own time" in m]
    assert "None" not in messages


def test_a_dry_run_records_no_timing(
    demo_microscope_dry: Microscope, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    rig = _build(demo_microscope_dry, tmp_path)
    _plan(rig)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        record = _scan(rig)

    result = _result(record)
    assert result.frames == ()
    assert result.well_timing == ()
    assert result.timing_line() is None
    stored = _stored(rig).result
    assert stored is not None
    assert "well_timing" not in stored
    _says_nothing_of_its_time(caplog)


def test_a_dry_run_that_resumes_a_real_scan_sums_no_frame_it_does_not_return(
    rig: _Rig, demo_microscope_dry: Microscope, caplog: pytest.LogCaptureFixture
) -> None:
    # A dry run takes no frame and returns none, whatever the checkpoint it
    # resumes holds: the sums are of the frames the result returns, so a record
    # that lists no frame has no row, and the scan logs no line for it.
    stop = threading.Event()
    assert _scan(rig, stop=stop, on_progress=_at(5, stop.set)).status is (
        StageStatus.stopped
    )
    assert len(_checkpoint(rig).frames) == 4
    camera = _Camera(demo_microscope_dry)
    demo_microscope_dry.override(Camera, camera)
    stage = _Stage(demo_microscope_dry.require(XYStage))
    demo_microscope_dry.override(XYStage, stage)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        record = _scan(
            _Rig(demo_microscope_dry, stage, camera, rig.run_doc), resume=True
        )

    result = _result(record)
    assert record.dry_run is True
    assert result.frames == ()
    assert result.well_timing == ()
    _says_nothing_of_its_time(caplog)


def test_a_clock_that_runs_backwards_does_not_end_the_scan(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Each part is clamped at zero before the model sees it: a negative part would
    # be a ValidationError in the middle of a night's scan.
    reads = [0]

    def backwards() -> float:
        reads[0] += 1
        return 1000.0 - reads[0]

    monkeypatch.setattr(
        scan_plugin,
        "time",
        SimpleNamespace(monotonic=time.monotonic, perf_counter=backwards),
    )

    result = _result(_scan(rig, cell_focus="off"))

    assert len(result.frames) == 12
    for frame in result.frames:
        assert _timing_of(frame) == (0.0, 0.0, 0.0, 0.0), frame.name
    assert reads[0] >= 6 * 12  # the six marks of each field, and the end of each write


def test_the_scan_logs_its_timing_line_once(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger=LOGGER):
        result = _result(_scan(rig))

    line = result.timing_line()
    assert line is not None
    assert line.startswith("the fields' own time: ")
    said = [
        record
        for record in caplog.records
        if record.name == LOGGER and "own time" in record.getMessage()
    ]
    assert [(r.levelno, r.getMessage()) for r in said] == [(logging.INFO, line)]
