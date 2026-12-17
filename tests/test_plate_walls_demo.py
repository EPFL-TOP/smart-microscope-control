"""``plate-walls`` on the demo devices and the fake core: the walk, the fit and what it leaves (m3 §17, #328).

The demo camera ignores the stage, so a ``PlateSample`` is put on the stand
through a camera whose frames follow it (``_Camera``, a ``SampleCamera`` that
also records where each frame was taken). The sample is a 96-well plate turned
1.2° with A1 at the origin, seen by a camera turned 30° and mirrored on a 384 x
512 frame (FM-73) at 0.65 µm per pixel. ``camera-calibration`` runs first on the
same run document through ``run_plugin`` (the seam, FM-124): the matrix the
plugin reads is a measured one, 2 % and a fraction of a degree off the truth.
The demo stage moves at its ``Velocity`` property, 10 mm/s by default: the demo
tests raise it to 100 000 on the demo's own core. The tests that are about the
loop's decisions and not about the stage run on ``fake_microscope``, whose
stage is instant, with a calibration written as the stage would leave it.

Expected values are written here, from the plate's geometry and the arithmetic
of the design, never read from the result's own fields (FM-124). The module runs
with ``RuntimeWarning`` as an error (FM-131).
"""

from __future__ import annotations

import errno
import io
import json
import logging
import math
import re
import threading
import weakref
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast

import numpy as np
import numpy.typing as npt
import pytest
import tifffile
import useq

from recording_autofocus import RecordingAutofocus
from smc.hardware import Microscope
from smc.hardware.capabilities import (
    XY,
    Autofocus,
    Camera,
    Limits,
    ObjectiveOffset,
    ObjectiveTurret,
    XYStage,
    ZStage,
)
from smc.hardware.errors import (
    CoreError,
    HardwareError,
    MicroscopeHaltedError,
    MotionStoppedError,
    SafetyRefusedError,
)
from smc.hardware.profile import Profile
from smc.plugins import PluginRunError, Progress, RunContext, load, run_plugin
from smc.plugins.camera_calibration.plugin import (
    CameraCalibrationParams,
    CameraCalibrationPlugin,
)
from smc.plugins.plate_walls import loop as loop_module
from smc.plugins.plate_walls.algorithm import (
    SIDES,
    STEP_FRACTION,
    find_wall,
    walk_offsets_um,
    why_no_wall,
)
from smc.plugins.plate_walls.loop import KEPT_WALK_FRAMES, frame_names
from smc.plugins.plate_walls.plugin import PlateWallsParams, PlateWallsPlugin
from smc.plugins.slots import CameraCalibration, PlateResult, WellRef
from smc.run import RunDocument, StageRecord, StageStatus, write_stage
from smc.run.files import temporary_path, write_atomically
from smc.testing.fixtures import SampleMicroscopeFactory
from smc.testing.synthetic import PlateSample, SampleCamera
from smc.ui.guide import walls_square_wells

pytestmark = [pytest.mark.demo, pytest.mark.filterwarnings("error::RuntimeWarning")]

SHAPE = (384, 512)  # (height, width): not square, on purpose (FM-73)
PIXEL_UM = 0.65
CAMERA_DEG = 30.0
MIRRORED = True
PLATE_DEG = 1.2
PITCH_UM = 9000.0  # the 96-well plate's
RADIUS_UM = 3200.0  # ... and its wells'
#: 0.75 of the 384-row side at 0.65 µm per pixel: the walk's step, by hand.
STEP_UM = 0.75 * 384 * PIXEL_UM
#: Half the radius, the default search: 1600 µm, which is 8 steps and 17 frames a walk.
FULL_WALK = 1 + 2 * math.floor(0.5 * RADIUS_UM / STEP_UM)
LOGGER = "smc.plugins.plate-walls"
#: Where each well is off from where the operator "centred" it: up to 300 µm.
ROUGH_UM = {
    "A1": (300.0, -200.0),
    "H12": (-250.0, 150.0),
    "H1": (200.0, 250.0),
    "A12": (-100.0, 200.0),
}
#: The wells' (column, row) indices, written out here and not read from useq.
INDEX = {"A1": (0, 0), "H1": (0, 7), "H12": (11, 7), "A12": (11, 0), "D7": (6, 3)}
#: What two wells say on the demo, whose profile sets no [holder] back and right: two
#: points fit either layout, so the rows' direction is assumed (m3 §35 D5, text 6).
LAYOUT_LINE = (
    "rows taken to run toward -Y from A1 on a plate that is not turned (the references "
    "lie on one line of the plate): this stand's profile sets no [holder] back and right, "
    "and a mirrored stand's rows run toward +Y"
)
#: The clause a refused rotation ends with on such a stand (m3 §35 D5, text 7).
LAYOUT_CLAUSE = (
    "; or this stand's rows run toward +Y, which its profile's [holder] back and right "
    "would say"
)


def _truth(
    well: str,
    *,
    pitch_um: float = PITCH_UM,
    rotation_deg: float = PLATE_DEG,
    a1: tuple[float, float] = (0.0, 0.0),
) -> tuple[float, float]:
    """A well's centre: ``A1 + R(theta) * (col * pitch, -row * pitch)``, as the plate is placed."""
    col, row = INDEX[well]
    angle = math.radians(rotation_deg)
    dx, dy = col * pitch_um, -row * pitch_um
    return (
        a1[0] + math.cos(angle) * dx - math.sin(angle) * dy,
        a1[1] + math.sin(angle) * dx + math.cos(angle) * dy,
    )


def _matrix(
    pixel_um: float = PIXEL_UM,
    rotation_deg: float = CAMERA_DEG,
    mirrored: bool = MIRRORED,
) -> tuple[tuple[float, float], tuple[float, float]]:
    """``ps * R(theta) * diag(s, -1)``: §3.1's formula, written out."""
    angle = math.radians(rotation_deg)
    cos, sin = math.cos(angle), math.sin(angle)
    flip = -1.0 if mirrored else 1.0
    return (
        (pixel_um * cos * flip, pixel_um * sin),
        (pixel_um * sin * flip, -pixel_um * cos),
    )


def _refs(
    *wells: str, plate_deg: float = PLATE_DEG, pitch_um: float = PITCH_UM
) -> tuple[WellRef, ...]:
    """The wells as the operator "centred" them: the true centre and a rough error."""
    refs = []
    for well in wells:
        x, y = _truth(well, pitch_um=pitch_um, rotation_deg=plate_deg)
        off_x, off_y = ROUGH_UM[well]
        refs.append(WellRef(well=well, x_um=x + off_x, y_um=y + off_y))
    return tuple(refs)


# ------------------------------------------------------------------ the stand


class _Camera(SampleCamera):
    """A sample camera that records where each frame was taken and can act at a numbered snap.

    ``before(n)`` runs at snap ``n`` before the frame is rendered, and ``spoil(n,
    frame)`` may replace it. ``reset()`` forgets the snaps of the calibration run
    that came first, so that a test counts the registration's own.
    """

    def __init__(
        self,
        microscope: Microscope,
        sample: PlateSample,
        *,
        shape: tuple[int, int] = SHAPE,
        before: Callable[[int], None] | None = None,
        spoil: Callable[[int, npt.NDArray[np.uint16]], npt.NDArray[Any]] | None = None,
    ) -> None:
        super().__init__(
            microscope,
            sample,
            pixel_size_um=PIXEL_UM,
            shape=shape,
            camera_rotation_deg=CAMERA_DEG,
            mirrored=MIRRORED,
        )
        self._stand = weakref.ref(microscope)
        self.snaps = 0
        #: True while the camera renders a frame: it reads Z through the stand then,
        #: and a test that makes the drive fail after a frame must not make it fail there.
        self.in_snap = False
        self.positions: list[tuple[float, float]] = []
        self._before = before
        self._spoil = spoil

    def reset(self) -> None:
        self.snaps = 0
        self.positions.clear()

    def snap(self) -> npt.NDArray[Any]:
        self.snaps += 1
        stand = self._stand()
        assert stand is not None
        here = stand.require(XYStage).position_um()
        self.positions.append((here.x_um, here.y_um))
        if self._before is not None:
            self._before(self.snaps)
        self.in_snap = True
        try:
            frame = super().snap()
        finally:
            self.in_snap = False
        return frame if self._spoil is None else self._spoil(self.snaps, frame)


class _EmptyTurret:
    """A turret at an empty position: the protocol lists them, and their label is ``""`` (FM-125)."""

    def labels(self) -> list[str]:
        return ["", "Nikon 10X S Fluor"]

    def current(self) -> str:
        return ""

    def select(self, label: str, *, confirm: bool = False) -> str:
        raise AssertionError("plate-walls never turns the turret")

    def pixel_size_um(self, label: str | None = None) -> float:
        return 0.0

    def offset(self, label: str) -> ObjectiveOffset:
        return ObjectiveOffset(label, None, None, None, "")


class _Stage:
    """The stand's XY stage, except where a test makes a move misbehave; the others delegate.

    ``raises`` maps a move number to what it raises; ``drift_um`` is added to
    every target, so the stage lands off it and reads back where it really is;
    ``nan_readback_at`` is a move that arrives and reads back a position that is
    not finite; ``limits`` is what ``limits_um()`` says (the demo has none);
    ``unreadable_after_fault`` makes the position unreadable once a move raised;
    ``travelling`` is the position a stage still on its way from an earlier move
    reads until ``wait()`` is called (FM-85). It implements the seven methods of
    ``XYStage``: ``Microscope.override`` refuses an implementation that lacks
    one, and it bypasses the ``Executor``.
    """

    def __init__(
        self,
        inner: XYStage,
        *,
        raises: dict[int, BaseException] | None = None,
        drift_um: tuple[float, float] = (0.0, 0.0),
        nan_readback_at: int | None = None,
        limits: tuple[Limits, Limits] | None = None,
        unreadable_after_fault: bool = False,
        travelling: tuple[float, float] | None = None,
    ) -> None:
        self._inner = inner
        self._raises = raises or {}
        self._drift_um = drift_um
        self._nan_readback_at = nan_readback_at
        self._limits = limits
        self._unreadable_after_fault = unreadable_after_fault
        self._travelling = travelling
        self._faulted = False
        self.moves = 0
        self.targets: list[tuple[float, float]] = []

    def position_um(self) -> XY:
        if self._faulted and self._unreadable_after_fault:
            raise HardwareError("the position cannot be read")
        if self._travelling is not None:
            return XY(*self._travelling)
        return self._inner.position_um()

    def move_to_um(self, x_um: float, y_um: float) -> XY:
        self.moves += 1
        self.targets.append((x_um, y_um))
        if self.moves in self._raises:
            self._faulted = True
            raise self._raises[self.moves]
        reached = self._inner.move_to_um(
            x_um + self._drift_um[0], y_um + self._drift_um[1]
        )
        if self.moves == self._nan_readback_at:
            return XY(math.nan, math.nan)
        return reached

    def move_by_um(self, dx_um: float, dy_um: float, *, force: bool = False) -> XY:
        raise AssertionError("plate-walls makes no relative move")

    def wait(self, timeout_s: float | None = None) -> None:
        self._travelling = None
        self._inner.wait(timeout_s)

    def is_busy(self) -> bool:
        return self._inner.is_busy()

    def stop(self) -> None:
        self._inner.stop()

    def limits_um(self) -> tuple[Limits, Limits] | None:
        return self._limits


def _plate(
    *, pitch_um: float = PITCH_UM, rotation_deg: float = PLATE_DEG
) -> PlateSample:
    """A 96-well plate with A1 at the origin; another pitch builds a plate of its own."""
    if pitch_um == PITCH_UM:
        return PlateSample("96-well", (0.0, 0.0), rotation_deg, seed=11)
    return PlateSample(
        useq.WellPlate(
            name="96-well-of-another-pitch",
            rows=8,
            columns=12,
            well_spacing=(pitch_um / 1000.0, pitch_um / 1000.0),
            well_size=(6.4, 6.4),
            circular_wells=True,
        ),
        (0.0, 0.0),
        rotation_deg,
        seed=11,
    )


def _on_demo(
    factory: SampleMicroscopeFactory, sample: PlateSample | None = None, **hooks: Any
) -> tuple[Microscope, _Camera]:
    """The demo stand with a camera that follows the stage, and a stage fast enough to walk.

    The demo's XY stage moves at its ``Velocity`` property, 10 mm/s by default:
    a 100 mm move takes 10 s. At 100 000 it takes 13 ms (measured). The property
    is the demo adapter's own, set on this stand's core and nowhere else.
    """
    sample = sample if sample is not None else _plate()
    stand = factory(
        sample,
        pixel_size_um=PIXEL_UM,
        shape=SHAPE,
        camera_rotation_deg=CAMERA_DEG,
        mirrored=MIRRORED,
    )
    stand.core.setProperty("XY", "Velocity", "100000")
    camera = _Camera(stand, sample, **hooks)
    stand.override(Camera, camera)
    return stand, camera


def _on_fake(
    fake_microscope: Microscope, sample: PlateSample | None = None, **hooks: Any
) -> _Camera:
    camera = _Camera(
        fake_microscope, sample if sample is not None else _plate(), **hooks
    )
    fake_microscope.override(Camera, camera)
    return camera


@pytest.fixture
def open_limited(mm_available: bool) -> Iterator[Callable[..., Microscope]]:
    """A demo stand whose XY soft limits are given (the layer's own refusal), closed afterwards."""
    opened: list[Microscope] = []

    def make(limits: tuple[tuple[float, float], tuple[float, float]]) -> Microscope:
        if not mm_available:
            pytest.skip("Micro-Manager demo adapters not installed")
        profile = Profile.demo()
        limited = profile.model_copy(
            update={
                "safety": profile.safety.model_copy(
                    update={"xy_soft_limits_um": limits}
                )
            }
        )
        microscope = Microscope.open(limited, dry_run=False)
        opened.append(microscope)
        return microscope

    yield make
    for microscope in opened:
        microscope.close()


# ----------------------------------------------------------------- the helpers


def _calibrate(stand: Microscope, camera: _Camera, run_doc: Path) -> CameraCalibration:
    """Measure the camera on the stand, on the run document the registration reads; forget its snaps."""
    record = run_plugin(
        CameraCalibrationPlugin(), stand, CameraCalibrationParams(), run_doc
    )
    assert record.status is StageStatus.done
    assert record.result is not None
    camera.reset()
    return CameraCalibration.model_validate(record.result)


def _seed(
    run_doc: Path,
    stand: Microscope,
    *,
    objective: str | object | None = "in place",
    shape: tuple[int, int] = SHAPE,
    matrix: tuple[tuple[float, float], tuple[float, float]] | None = None,
    dry_run: bool = False,
) -> None:
    """A ``camera-calibration`` record as an earlier run would have left it: the true matrix, no measuring."""
    if objective == "in place":
        objective = stand.require(ObjectiveTurret).current()
    result = CameraCalibration(
        objective=cast("str | None", objective),
        image_shape_px=shape,
        matrix_um_per_px=matrix if matrix is not None else _matrix(),
        pixel_size_um=PIXEL_UM,
        rotation_deg=CAMERA_DEG,
        mirrored=MIRRORED,
        residual_um=0.01,
        response=0.9,
        return_error_um=0.2,
        step_um=62.4,
    )
    then = datetime(2026, 11, 5, 9, 30, tzinfo=timezone.utc)
    write_stage(
        run_doc,
        StageRecord(
            plugin="camera-calibration",
            provides="camera-calibration",
            attempt="a1",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile="demo",
            dry_run=dry_run,
            smc_version="0",
            params={},
            result=result.model_dump(mode="json"),
        ),
    )


def _run(
    stand: Microscope,
    run_doc: Path,
    refs: tuple[WellRef, ...],
    *,
    on_progress: Callable[[Progress], None] | None = None,
    stop: threading.Event | None = None,
    **params: Any,
) -> StageRecord:
    return run_plugin(
        PlateWallsPlugin(),
        stand,
        PlateWallsParams(**{"plate": "96-well", "refs": refs, **params}),
        run_doc,
        on_progress=on_progress,
        stop=stop,
    )


def _result(record: StageRecord) -> PlateResult:
    assert record.status is StageStatus.done
    assert record.result is not None
    return PlateResult.model_validate(record.result)


def _stored(run_doc: Path) -> StageRecord:
    return RunDocument.load(run_doc).stages["plate-walls"]


def _here(stand: Microscope) -> tuple[float, float]:
    position = stand.require(XYStage).position_um()
    return position.x_um, position.y_um


def _refused(
    stand: Microscope, run_doc: Path, refs: tuple[WellRef, ...], **params: Any
) -> PluginRunError:
    with pytest.raises(PluginRunError) as raised:
        _run(stand, run_doc, refs, **params)
    assert raised.value.plugin == "plate-walls"
    # FM-98: a refusal is raised outside the handler of the error it stands for
    # (the layer's `SafetyRefusedError`, the fit's `ValueError`), so that error is
    # not on its traceback, where it would keep the core's frames alive.
    assert raised.value.__context__ is None
    assert raised.value.__cause__ is None
    return raised.value


def _engaged(stand: Microscope) -> RecordingAutofocus:
    """An engaged autofocus on the stand: a refusal before anything moves must leave it on (m3 §5.7 D1).

    The switch-off comes after every refusal that can happen before the first
    move; a refusal after it would switch PFS off for a run that never moves.
    """
    af = RecordingAutofocus(engaged=True)
    stand.override(Autofocus, af)
    return af


def _left_on(af: RecordingAutofocus) -> None:
    assert "disengage" not in af.calls
    assert af.engaged is True


def _hint(well: str) -> str:
    """The end of ``plate-walls``' "no wall found" refusal (m3 §17.8.4), written out."""
    return (
        "check that the light is on (the inside of a well is brighter than the "
        f"plastic in brightfield) and that the stage was in {well} when it was "
        "recorded, then record it again, or record another well if liquid lies at "
        "its wall"
    )


#: The end of every "lost in the frame centred on it" refusal (m3 §17.8.4).
LOST_END = (
    "; a bubble or a speck at the wall may end a frame as the plastic does: "
    "another well may have none"
)
ONE_LEVEL_2000 = (
    "reads 2000 to 2000 counts (2nd to 98th percentile) and is of one level: "
    "under 2% of it lies on one side of its midpoint"
)


def _kept_folder(tmp_path: Path) -> Path:
    """The run's one folder of frames: its token is random, so the test reads it from disk."""
    (folder,) = (tmp_path / "plate-walls").iterdir()
    return folder


def _frames_of_lost_sides(tmp_path: Path) -> list[str]:
    """The files a side that was not found leaves (m3 §17.8.3), wherever the run put them."""
    return sorted(
        p.name
        for p in (tmp_path / "plate-walls").rglob("*.tif")
        if re.search(r"_(walk\d+|seen|lost)\.tif$", p.name)
    )


def _read_frame(path: Path) -> tuple[npt.NDArray[Any], dict[str, Any]]:
    """A kept frame: its pixels, and the JSON metadata in its description."""
    with tifffile.TiffFile(io.BytesIO(path.read_bytes())) as handle:
        pixels = handle.asarray()
        meta = json.loads(handle.pages[0].tags["ImageDescription"].value)  # type: ignore[union-attr]
    return pixels, meta


def _predicate_of(
    path: Path,
    outward: tuple[float, float] = (1.0, 0.0),
    matrix: tuple[tuple[float, float], tuple[float, float]] | None = None,
) -> str:
    """What ``why_no_wall`` says of a kept frame, read back from its file."""
    pixels, _ = _read_frame(path)
    reason = why_no_wall(
        pixels, outward_xy=outward, matrix=matrix if matrix is not None else _matrix()
    )
    assert reason is not None
    return reason


# --------------------------------------------------------------- registration


def test_the_entry_point_loads_plate_walls() -> None:
    entry = load("plate-walls")

    assert entry.plugin.provides == "plate"
    assert entry.plugin.requires == (XYStage, Camera)
    assert entry.plugin.reads == ("camera-calibration",)
    assert entry.plugin.reads_optional == ()
    assert entry.target == "smc.plugins.plate_walls.plugin:PlateWallsPlugin"


def test_an_unknown_plate_is_a_parameter_error_before_the_stand_opens() -> None:
    with pytest.raises(ValueError, match="96-WELL"):
        PlateWallsParams(plate="96-WELL")


# ----------------------------------------------------------- the registration


def test_two_wells_register_the_plate_of_the_sample(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    progress: list[Progress] = []

    record = _run(stand, run_doc, _refs("A1", "H12"), on_progress=progress.append)

    result = _result(record)
    assert result.method == "wall-images"
    # A1 at the origin and the plate turned 1.2°, from two wells 117 mm apart.
    assert result.a1_center_xy_um == pytest.approx((0.0, 0.0), abs=2.0)
    assert result.rotation_deg == pytest.approx(PLATE_DEG, abs=0.01)
    assert result.residual_um is not None
    assert result.residual_um < 2.0
    assert result.scale_error == pytest.approx(0.0, abs=2e-4)
    assert result.fit is None
    # The references are the fitted centres, in the order given, to a micrometre.
    assert [r.well for r in result.refs] == ["A1", "H12"]
    assert result.n_refs == 2
    for ref in result.refs:
        assert math.dist((ref.x_um, ref.y_um), _truth(ref.well)) < 1.0
    # The plate fitted is the sample's: where `goto-well` would drive to A12.
    assert result.well_center_um("A12") == pytest.approx(_truth("A12"), abs=2.0)
    assert result.assumed == (
        "the stage reports no soft limits, so the frames' moves were not checked "
        "against any travel",
        "two wells: the residual checks their distance only; a third well checks the fit",
        LAYOUT_LINE,
    )
    assert result.walls is not None
    assert result.walls.objective == stand.require(ObjectiveTurret).current()
    assert result.walls.image_shape_px == SHAPE
    assert result.walls.search_um == pytest.approx(0.5 * RADIUS_UM)
    assert result.walls.pixel_size_um == pytest.approx(PIXEL_UM, rel=0.03)
    assert [w.well for w in result.walls.wells] == ["A1", "H12"]
    assert result.walls.elapsed_s > 0.0
    # Every frame the stand took is counted, and none was taken for nothing.
    assert result.walls.frames == camera.snaps
    assert 2 * 4 * 2 <= camera.snaps <= 2 * 4 * (FULL_WALK + 1)
    assert [(p.done, p.total, p.message) for p in progress] == [
        (i + 1, 8, f"{well} {side}")
        for i, (well, side) in enumerate(
            (w, s) for w in ("A1", "H12") for s in ("+X", "+Y", "-X", "-Y")
        )
    ]
    assert _stored(run_doc) == record


def test_the_wall_registration_records_its_objective(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """The plate carries the objective of its frames (m3 §18.1), for the scan that may use another."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)

    record = _run(stand, run_doc, _refs("A1", "H12"))

    result = _result(record)
    assert result.objective == "Nikon 10X S Fluor"
    assert result.walls is not None
    assert result.walls.objective == result.objective
    stored = _stored(run_doc).result
    assert stored is not None
    assert stored["objective"] == "Nikon 10X S Fluor"


def test_three_wells_fill_the_plate_slot_with_their_walls(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)

    result = _result(_run(stand, run_doc, _refs("A1", "H1", "H12")))

    assert result.method == "wall-images"
    assert result.n_refs == 3
    assert [r.well for r in result.refs] == ["A1", "H1", "H12"]
    assert result.rotation_deg == pytest.approx(PLATE_DEG, abs=0.01)
    assert result.residual_um is not None
    assert result.residual_um < 2.0
    # Three wells check the fit: no line about two.
    assert not [line for line in result.assumed if line.startswith("two wells")]
    walls = result.walls
    assert walls is not None
    assert walls.frames == camera.snaps
    assert walls.folder is not None
    assert walls.folder.startswith("plate-walls/")
    folder = tmp_path / walls.folder
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        f"{well}_{side}.tif"
        for well in ("A1", "H1", "H12")
        for side in ("+X", "+Y", "-X", "-Y")
    )
    first = 0
    for fitted in walls.wells:
        truth = _truth(fitted.well)
        assert [w.side for w in fitted.walls] == ["+X", "+Y", "-X", "-Y"]
        assert fitted.recorded_xy_um == pytest.approx(
            (truth[0] + ROUGH_UM[fitted.well][0], truth[1] + ROUGH_UM[fitted.well][1])
        )
        assert math.dist(fitted.center_xy_um, truth) < 1.0
        assert fitted.diameter_um == pytest.approx(2 * RADIUS_UM, abs=2.0)
        assert fitted.size_error == pytest.approx(0.0, abs=1e-3)
        # The well's points are the walls' points, none trimmed on a clean circle,
        # and they lie a pixel or less from it: not 0 (the pixels are quantised).
        assert 0.0 < fitted.rms_um < 2.0
        assert fitted.n_points == sum(w.n_points for w in fitted.walls)
        for wall in fitted.walls:
            # Under a camera turned 30° and mirrored, +X and -X run along the 384
            # rows' bands (48 lines) and +Y and -Y along the 512 columns' (64); a
            # wall is found by at least half of them, and by no more than all.
            lines = 48 if wall.side in ("+X", "-X") else 64
            assert lines / 2 <= wall.n_points <= lines
            first += wall.frames
            # The frame was taken where the stage says it was (the camera read it
            # there), and it is centred on the wall: its distance from the well's
            # centre is the radius, to a few µm (the wall curves over the frame).
            assert (wall.x_um, wall.y_um) == pytest.approx(
                camera.positions[first - 1], abs=0.05
            )
            assert math.dist((wall.x_um, wall.y_um), truth) == pytest.approx(
                RADIUS_UM, abs=8.0
            )
            assert wall.file == f"{fitted.well}_{wall.side}.tif"
            saved = folder / wall.file
            with tifffile.TiffFile(io.BytesIO(saved.read_bytes())) as handle:
                assert handle.asarray().shape == SHAPE
                meta = json.loads(handle.pages[0].tags["ImageDescription"].value)  # type: ignore[union-attr]
            assert (meta["well"], meta["side"]) == (fitted.well, wall.side)
            assert (meta["x_um"], meta["y_um"]) == pytest.approx((wall.x_um, wall.y_um))
    assert first == camera.snaps


def test_a_frame_is_placed_where_the_stage_says_it_was(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """FM-142: a stage that lands 20 µm off every target and says where it is must not move the centres.

    Placed at the target, each frame's wall would be 20 µm off and so would the
    centre; placed at the readback the centre is the sample's to a micrometre.
    """
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    stage = _Stage(stand.require(XYStage), drift_um=(17.0, -11.0))
    stand.override(XYStage, stage)

    result = _result(_run(stand, run_doc, _refs("A1", "H12")))

    for ref in result.refs:
        assert math.dist((ref.x_um, ref.y_um), _truth(ref.well)) < 1.0
    # The drift is real: every frame was taken 20 µm from where it was sent.
    assert stage.moves == camera.snaps + 1  # the end move has no frame
    for (sent_x, sent_y), here in zip(stage.targets, camera.positions, strict=False):
        assert math.dist((sent_x, sent_y), here) == pytest.approx(20.2, abs=0.2)


def test_the_stage_ends_at_the_last_wells_centre(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)

    result = _result(_run(stand, run_doc, _refs("A1", "H12")))

    # One move to the last well's fitted centre, where the operator sees on Live
    # that the stage sits in the middle of a well.
    assert _here(stand) == pytest.approx(
        (result.refs[-1].x_um, result.refs[-1].y_um), abs=0.1
    )
    assert math.dist(_here(stand), _truth("H12")) < 1.0
    assert _here(stand) != pytest.approx(camera.positions[-1], abs=1.0)


def test_a_plate_of_another_pitch_is_refused_by_the_residual(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """A 9.03 mm pitch fitted as 9.0: 0.33 % over 117 mm is under the scale tolerance, over the residual bound.

    Each of two wells ends 196 µm from where the other puts it (the measured
    spread, §17.1), against the bound of 100.
    """
    sample = _plate(pitch_um=9030.0)
    stand, camera = _on_demo(demo_microscope_with_sample, sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)

    refused = _refused(
        stand, run_doc, _refs("A1", "H12", pitch_um=9030.0), max_residual_um=100.0
    )

    assert refused.reason.startswith("H12 is ") or refused.reason.startswith("A1 is ")
    assert refused.reason.endswith(
        " µm from where the other wells put it (bound 100 µm): record it again, "
        "or check the plate type" + LAYOUT_CLAUSE
    )
    distance = float(refused.reason.split(" is ")[1].split(" µm")[0])
    assert 150.0 <= distance <= 250.0
    assert _stored(run_doc).status is StageStatus.failed
    assert _stored(run_doc).result is None


def test_a_recorded_centre_outside_its_well_is_refused_and_named(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """H12 recorded 4.5 mm out of its well: the +X walk looks at plastic, in the 17 frames of the walk."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    calibration = _calibrate(stand, camera, run_doc)
    truth = _truth("H12")
    refs = (
        _refs("A1")[0],
        WellRef(well="H12", x_um=truth[0] + 4500.0, y_um=truth[1]),
    )
    here = _here(stand)

    refused = _refused(stand, run_doc, refs)

    recorded = (truth[0] + 4500.0, truth[1])
    folder = _kept_folder(tmp_path)
    nominal = _predicate_of(
        folder / "H12_+X_walk1.tif", matrix=calibration.matrix_um_per_px
    )
    assert refused.reason == (
        f"no wall found on H12's +X side in {FULL_WALK} frames, from 1600 to 4800 µm "
        f"out of the recorded centre ({recorded[0]:.1f}, {recorded[1]:.1f}) µm; "
        "+X is the first side walked, so no wall of H12 was seen; the frame at the "
        f"nominal wall {nominal}; {KEPT_WALK_FRAMES} of its {FULL_WALK} frames are "
        f"kept in plate-walls/{folder.name}/ as H12_+X_walk*.tif: {_hint('H12')}"
    )
    # The stage stays where it is: at the last frame of the walk, not at the start.
    assert _here(stand) == pytest.approx(camera.positions[-1], abs=0.1)
    assert _here(stand) != pytest.approx(here, abs=100.0)
    assert _stored(run_doc).status is StageStatus.failed


def test_a_side_with_no_wall_keeps_the_nearest_frames_of_its_walk(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """H12 recorded 4.5 mm out: 17 frames are walked and the 7 nearest the nominal wall are kept (m3 §17.8.3).

    The walk alternates out from the nominal wall, so the first frames taken are
    the nearest to it; the frames are named in the order they were taken, and each
    carries where the stage read, not where it was sent (FM-142), and the offset
    it was sent to, which is a target.
    """
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    calibration = _calibrate(stand, camera, run_doc)
    # The demo stand has a focus drive: each kept frame says where it read (#837).
    stand.require(ZStage).move_to_um(2.0)
    truth = _truth("H12")
    refs = (
        _refs("A1")[0],
        WellRef(well="H12", x_um=truth[0] + 4500.0, y_um=truth[1]),
    )

    _refused(stand, run_doc, refs)

    folder = _kept_folder(tmp_path)
    names = sorted(p.name for p in folder.iterdir())
    # The bound is the design's (m3 §17.8.3, FM-74): 7 of the walk's 17, written
    # here and not read from the constant that the test is about.
    assert (KEPT_WALK_FRAMES, FULL_WALK) == (7, 17)
    # A1's four walls, found, and H12's +X walk: seven frames, and no frame of a wall.
    assert [n for n in names if n.startswith("H12")] == sorted(
        f"H12_+X_walk{k}.tif" for k in range(1, 8)
    )
    assert sorted(n for n in names if n.startswith("A1")) == sorted(
        f"A1_{side}.tif" for side in ("+X", "+Y", "-X", "-Y")
    )
    offsets = walk_offsets_um(
        RADIUS_UM,
        0.5 * RADIUS_UM,
        STEP_FRACTION * min(SHAPE) * calibration.pixel_size_um,
    )
    assert len(offsets) == FULL_WALK
    walked = camera.positions[-FULL_WALK:]
    for k in range(1, KEPT_WALK_FRAMES + 1):
        pixels, meta = _read_frame(folder / f"H12_+X_walk{k}.tif")
        assert pixels.shape == SHAPE
        assert (meta["well"], meta["side"]) == ("H12", "+X")
        assert (meta["x_um"], meta["y_um"]) == pytest.approx(walked[k - 1], abs=0.05)
        assert meta["z_um"] == pytest.approx(2.0)
        assert meta["walk_offset_um"] == pytest.approx(offsets[k - 1])
    # The first frame is the nominal wall: its offset is the radius.
    assert _read_frame(folder / "H12_+X_walk1.tif")[1]["walk_offset_um"] == RADIUS_UM


def test_kept_frames_carry_where_the_stage_read_and_not_where_it_was_sent(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """FM-142: a stage that lands 20 µm off every target and says where it is: the kept frames are placed at the readback.

    The two coincide on a stage that lands on its target, which is why the
    others cannot tell them apart.
    """
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    stage = _Stage(stand.require(XYStage), drift_um=(17.0, -11.0))
    stand.override(XYStage, stage)
    truth = _truth("H12")
    refs = (
        _refs("A1")[0],
        WellRef(well="H12", x_um=truth[0] + 4500.0, y_um=truth[1]),
    )

    _refused(stand, run_doc, refs)

    folder = _kept_folder(tmp_path)
    read = camera.positions[-FULL_WALK:]
    sent = stage.targets[-FULL_WALK:]
    for k in range(1, 8):
        _, meta = _read_frame(folder / f"H12_+X_walk{k}.tif")
        assert (meta["x_um"], meta["y_um"]) == pytest.approx(read[k - 1], abs=0.05)
        assert math.dist((meta["x_um"], meta["y_um"]), sent[k - 1]) == pytest.approx(
            20.2, abs=0.2
        )


def test_the_frames_of_a_lost_wall_carry_where_the_stage_read_and_not_where_it_was_sent(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """FM-142 for ``_seen`` and ``_lost``: the stage lands 20 µm off both frames' targets."""

    def blank(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        return np.full_like(frame, 2000) if snap == 2 else frame

    camera = _on_fake(fake_microscope, spoil=blank)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    stage = _Stage(fake_microscope.require(XYStage), drift_um=(17.0, -11.0))
    fake_microscope.override(XYStage, stage)
    truth = _truth("A1")
    refs = (WellRef(well="A1", x_um=truth[0], y_um=truth[1]), _refs("H12")[0])

    _refused(fake_microscope, run_doc, refs)

    folder = _kept_folder(tmp_path)
    for name, k in (("A1_+X_seen.tif", 0), ("A1_+X_lost.tif", 1)):
        _, meta = _read_frame(folder / name)
        assert (meta["x_um"], meta["y_um"]) == pytest.approx(
            camera.positions[k], abs=0.05
        )
        assert math.dist(
            (meta["x_um"], meta["y_um"]), stage.targets[k]
        ) == pytest.approx(20.2, abs=0.2)


# ------------------------------------------------- stop, halt and faults: FM-88


def test_a_stop_leaves_the_stage_where_it_is(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    stop = threading.Event()
    stand, camera = _on_demo(
        demo_microscope_with_sample,
        before=lambda n: stop.set() if n == 7 else None,
    )
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    stage = _Stage(stand.require(XYStage))
    stand.override(XYStage, stage)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        record = _run(stand, run_doc, _refs("A1", "H12"), stop=stop)

    assert record.status is StageStatus.stopped
    # The stop came at the 7th frame; nothing moved after it, and no end move.
    assert camera.snaps == 7
    assert stage.moves == 7
    assert _here(stand) == pytest.approx(camera.positions[-1], abs=0.1)
    (line,) = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert line.startswith("plate-walls stopped at ")
    assert "the stage is left at (" in line
    assert "where it started" in line
    # A stop keeps no frame of a side it did not finish (FM-64).
    assert _frames_of_lost_sides(tmp_path) == []


def test_a_stop_in_the_middle_of_a_walk_keeps_no_frame_of_its_side(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """FM-64: three frames of H12's walk are held when the stop comes, and none is written.

    The stop of the test above comes where nothing is held (after a wall was
    found, before the next side's first frame): a loop that wrote what it holds
    on a stop would pass it.
    """
    stop = threading.Event()
    camera: _Camera | None = None
    in_h12: list[int] = []

    def stop_at_the_third_frame_of_h12(snap: int) -> None:
        # A1's frames lie within 5 mm of the origin and H12's 99 mm from it.
        assert camera is not None
        if camera.positions[-1][0] > 50_000.0:
            in_h12.append(snap)
            if len(in_h12) == 3:
                stop.set()

    camera = _on_fake(fake_microscope, before=stop_at_the_third_frame_of_h12)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    exact = _truth("A1")
    far = _truth("H12")
    refs = (
        WellRef(well="A1", x_um=exact[0], y_um=exact[1]),
        WellRef(well="H12", x_um=far[0] + 4500.0, y_um=far[1]),
    )

    record = _run(fake_microscope, run_doc, refs, stop=stop)

    assert record.status is StageStatus.stopped
    assert len(in_h12) == 3
    assert _frames_of_lost_sides(tmp_path) == []
    assert sorted(p.name for p in _kept_folder(tmp_path).iterdir()) == sorted(
        f"A1_{side}.tif" for side in ("+X", "+Y", "-X", "-Y")
    )


def test_a_snap_that_the_layer_refuses_as_halted_keeps_no_frame_of_its_side(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """FM-64: the camera's own snap raises the halt (the layer refuses an acquisition while halted) at the third frame of H12's walk."""
    camera: _Camera | None = None
    in_h12: list[int] = []

    def halted_at_the_third_frame_of_h12(snap: int) -> None:
        assert camera is not None
        if camera.positions[-1][0] > 50_000.0:
            in_h12.append(snap)
            if len(in_h12) == 3:
                raise MicroscopeHaltedError

    camera = _on_fake(fake_microscope, before=halted_at_the_third_frame_of_h12)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    exact = _truth("A1")
    far = _truth("H12")
    refs = (
        WellRef(well="A1", x_um=exact[0], y_um=exact[1]),
        WellRef(well="H12", x_um=far[0] + 4500.0, y_um=far[1]),
    )

    with pytest.raises(MicroscopeHaltedError):
        _run(fake_microscope, run_doc, refs)

    assert len(in_h12) == 3
    assert _stored(run_doc).status is StageStatus.failed
    assert _frames_of_lost_sides(tmp_path) == []


def test_a_halt_in_the_middle_of_a_walk_keeps_no_frame_of_its_side(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """FM-64: the halt comes at the third frame of H12's walk, with frames held, and none is written."""
    holder: list[Microscope] = []
    in_h12: list[int] = []

    def halt_at_the_third_frame_of_h12(snap: int) -> None:
        assert camera is not None
        if camera.positions[-1][0] > 50_000.0:
            in_h12.append(snap)
            if len(in_h12) == 3:
                holder[0].stop()

    stand, camera = _on_demo(
        demo_microscope_with_sample, before=halt_at_the_third_frame_of_h12
    )
    holder.append(stand)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    far = _truth("H12")
    refs = (
        _refs("A1")[0],
        WellRef(well="H12", x_um=far[0] + 4500.0, y_um=far[1]),
    )

    try:
        with pytest.raises(MicroscopeHaltedError):
            _run(stand, run_doc, refs)
    finally:
        stand.resume()

    assert len(in_h12) == 3
    assert _stored(run_doc).status is StageStatus.failed
    assert _frames_of_lost_sides(tmp_path) == []
    assert sorted(p.name for p in _kept_folder(tmp_path).iterdir()) == sorted(
        f"A1_{side}.tif" for side in ("+X", "+Y", "-X", "-Y")
    )


def test_a_stop_after_the_last_frame_makes_no_end_move(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The stop asked for as the last side is reported: the fit is fine, and the stage still does not go to the well's centre."""
    stop = threading.Event()
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    stage = _Stage(stand.require(XYStage))
    stand.override(XYStage, stage)

    def stop_on_the_last_side(progress: Progress) -> None:
        if progress.done == progress.total:
            stop.set()

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        record = _run(
            stand,
            run_doc,
            _refs("A1", "H12"),
            on_progress=stop_on_the_last_side,
            stop=stop,
        )

    assert record.status is StageStatus.stopped
    # Every move was a frame's: the move to the last well's centre was not made.
    assert stage.moves == camera.snaps
    assert _here(stand) == pytest.approx(camera.positions[-1], abs=0.1)
    (line,) = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert line.startswith("plate-walls stopped at H12's -Y wall: ")


def test_a_halt_leaves_the_stage_where_it_is(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """FM-64, FM-88: the halt is the layer's, so the stage is the real one, and nothing moves to put anything back."""
    holder: list[Microscope] = []

    def halt_at_5(snap: int) -> None:
        if snap == 5:
            holder[0].stop()

    stand, camera = _on_demo(demo_microscope_with_sample, before=halt_at_5)
    holder.append(stand)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    where = _here(stand)

    try:
        with (
            caplog.at_level(logging.WARNING, logger=LOGGER),
            pytest.raises(MicroscopeHaltedError),
        ):
            _run(stand, run_doc, _refs("A1", "H12"))
    finally:
        stand.resume()

    assert _stored(run_doc).status is StageStatus.failed
    assert _stored(run_doc).result is None
    assert camera.snaps == 5
    assert _here(stand) == pytest.approx(camera.positions[-1], abs=0.1)
    assert _here(stand) != pytest.approx(where, abs=50.0)
    (line,) = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert "the stage is left at (" in line
    # A halt keeps no frame of a side it did not finish (FM-64).
    assert _frames_of_lost_sides(tmp_path) == []


def test_a_move_the_stage_stopped_is_not_a_refusal_of_the_layer(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """FM-64: ``MotionStoppedError`` is not a ``SafetyRefusedError``, and passes unchanged."""
    camera = _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    stage = _Stage(
        fake_microscope.require(XYStage),
        raises={3: MotionStoppedError("xy_stage XY")},
    )
    fake_microscope.override(XYStage, stage)

    with pytest.raises(MotionStoppedError):
        _run(fake_microscope, run_doc, _refs("A1", "H12"))

    assert stage.moves == 3
    assert camera.snaps == 2


# ------------------------------------------------------ what is refused first


def test_a_refused_move_names_the_well_and_the_side(
    fake_microscope: Microscope,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    camera = _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    stage = _Stage(
        fake_microscope.require(XYStage),
        raises={3: SafetyRefusedError("the target is outside the soft limits")},
    )
    fake_microscope.override(XYStage, stage)
    refs = _refs("A1", "H12")

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        refused = _refused(fake_microscope, run_doc, refs)

    # A1 is recorded 300 µm off: the wall is further from the first frame (the
    # nominal radius, +X) than half of the 330 µm field, and from the second
    # (a step further out) more so. The third move is the walk's third offset,
    # r - s, a step in from the nominal wall along +X of the recorded centre.
    target = (refs[0].x_um + RADIUS_UM - STEP_UM, refs[0].y_um)
    assert stage.targets[2] == pytest.approx(target)
    assert refused.reason == (
        f"A1's +X wall: the move to ({target[0]:.1f}, {target[1]:.1f}) µm was "
        "refused: the target is outside the soft limits"
    )
    assert camera.snaps == 2
    # The stage is where the second frame left it, and a line says so.
    assert _here(fake_microscope) == pytest.approx(camera.positions[-1], abs=0.1)
    (line,) = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert line.startswith(
        "plate-walls stopped at A1's +X wall: the stage is left at ("
    )


def test_a_walk_outside_the_soft_limits_is_refused_before_anything_moves(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    camera = _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    refs = _refs("A1", "H12")
    # H12's search reaches 3200 + 1600 µm along +X of the recorded centre at its far
    # end (m3 §17.11 D1); the stage is limited to 1000 µm past the nominal wall.
    limit_x = refs[1].x_um + RADIUS_UM + 1000.0
    stage = _Stage(
        fake_microscope.require(XYStage),
        limits=(Limits(-1e6, limit_x), Limits(-1e6, 1e6)),
    )
    fake_microscope.override(XYStage, stage)
    af = _engaged(fake_microscope)

    refused = _refused(fake_microscope, run_doc, refs)

    # A1's search is well inside. H12's far end is 4800 µm out of its recorded
    # centre, the nominal wall's 3200 plus the search's 1600.
    x = refs[1].x_um + RADIUS_UM + 1600.0
    assert refused.reason == (
        f"H12's +X wall would be looked for at ({x:.1f}, {refs[1].y_um:.1f}) µm "
        "(the far end of its search of 1600 µm, 4800 µm out of the recorded "
        "centre), outside the stage's soft limits"
    )
    assert stage.moves == 0
    assert camera.snaps == 0
    _left_on(af)


@pytest.mark.parametrize(
    ("limit", "well", "side", "direction"),
    [
        ("y_high", "A1", "+Y", (0.0, 1.0)),
        ("y_low", "H12", "-Y", (0.0, -1.0)),
        ("x_low", "A1", "-X", (-1.0, 0.0)),
    ],
)
def test_a_walk_that_leaves_the_travel_on_any_axis_is_refused_before_anything_moves(
    fake_microscope: Microscope,
    tmp_path: Path,
    limit: str,
    well: str,
    side: str,
    direction: tuple[float, float],
) -> None:
    """The check is on both axes and both ends (FM-73): one limit short each time, 1000 µm past the nominal wall."""
    camera = _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    refs = _refs("A1", "H12")
    ref = next(r for r in refs if r.well == well)
    big = 1e6
    beyond = RADIUS_UM + 1000.0
    limits = {
        "y_high": (Limits(-big, big), Limits(-big, ref.y_um + beyond)),
        "y_low": (Limits(-big, big), Limits(ref.y_um - beyond, big)),
        "x_low": (Limits(ref.x_um - beyond, big), Limits(-big, big)),
    }[limit]
    stage = _Stage(fake_microscope.require(XYStage), limits=limits)
    fake_microscope.override(XYStage, stage)
    af = _engaged(fake_microscope)

    refused = _refused(fake_microscope, run_doc, refs)

    # The search's far end is the nominal wall's 3200 µm and the search's 1600 out of
    # the recorded centre, on the other axis the recorded coordinate (m3 §17.11 D1).
    d = RADIUS_UM + 1600.0
    x = ref.x_um + direction[0] * d
    y = ref.y_um + direction[1] * d
    assert refused.reason == (
        f"{well}'s {side} wall would be looked for at ({x + 0.0:.1f}, {y + 0.0:.1f}) "
        "µm (the far end of its search of 1600 µm, 4800 µm out of the recorded "
        "centre), outside the stage's soft limits"
    )
    assert stage.moves == 0
    _left_on(af)
    assert camera.snaps == 0


def test_a_frame_exactly_on_a_limit_is_inside_it_and_a_run_with_limits_says_nothing_of_none(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """The layer's own test is ``low <= v <= high``: the search's far end on each of four limits passes, and a micrometre short of one is refused."""
    camera = _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    refs = _refs("A1", "H12")
    a1, h12 = refs
    # The far end of the search is the nominal wall's 3200 µm and the search's 1600.
    d = RADIUS_UM + 1600.0
    inner = fake_microscope.require(XYStage)
    short = _Stage(
        inner,
        limits=(
            Limits(a1.x_um + -1.0 * d + 1.0, h12.x_um + 1.0 * d),
            Limits(h12.y_um + -1.0 * d, a1.y_um + 1.0 * d),
        ),
    )
    fake_microscope.override(XYStage, short)
    refused = _refused(fake_microscope, run_doc, refs)
    assert refused.reason.startswith("A1's -X wall would be looked for at (")
    assert short.moves == 0
    stage = _Stage(
        inner,
        limits=(
            Limits(a1.x_um + -1.0 * d, h12.x_um + 1.0 * d),
            Limits(h12.y_um + -1.0 * d, a1.y_um + 1.0 * d),
        ),
    )
    fake_microscope.override(XYStage, stage)

    result = _result(_run(fake_microscope, run_doc, refs))

    # The stage said where it can go, so there is no line about the travel that
    # was not checked: only the two-wells and the layout's lines.
    assert result.assumed == (
        "two wells: the residual checks their distance only; a third well checks the fit",
        LAYOUT_LINE,
    )
    assert result.walls is not None
    assert result.walls.frames == camera.snaps


def test_a_wall_found_at_the_end_of_the_search_is_refused_before_anything_moves_when_its_frame_would_leave_the_travel(
    open_limited: Callable[..., Microscope], tmp_path: Path
) -> None:
    """The frame centred on a wall found 1550 µm past the nominal one is not one of the walk's offsets (m3 §17.11 D1).

    H12 is recorded 1550 µm short of its centre in x, so its +X wall lies 4750 µm out
    of the recorded centre, inside the search of 1600 µm. The stage's upper x limit is
    the walk's furthest frame plus 10 µm: every frame of the walk is allowed, and the
    frame centred on the wall (4750 µm out) is not. The walk's own check passed this and
    the layer refused the centred move in the middle of the run, the stage left where
    the last frame put it. The search's far end (4800 µm out) is refused instead,
    before anything moves.
    """
    h12_truth = _truth("H12")
    h12 = WellRef(well="H12", x_um=h12_truth[0] - 1550.0, y_um=h12_truth[1])
    # 8 steps of 187.2 µm: the furthest offset of the walk is r + 8s.
    limit_x = h12.x_um + RADIUS_UM + 8 * STEP_UM + 10.0
    stand = open_limited(((-100_000.0, limit_x), (-100_000.0, 100_000.0)))
    stand.core.setProperty("XY", "Velocity", "100000")
    camera = _Camera(stand, _plate())
    stand.override(Camera, camera)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, stand)
    af = _engaged(stand)
    start = _here(stand)

    refused = _refused(stand, run_doc, (_refs("A1")[0], h12))

    x = h12.x_um + RADIUS_UM + 1600.0
    assert refused.reason == (
        f"H12's +X wall would be looked for at ({x:.1f}, {h12.y_um + 0.0:.1f}) µm "
        "(the far end of its search of 1600 µm, 4800 µm out of the recorded "
        "centre), outside the stage's soft limits"
    )
    assert camera.snaps == 0
    assert _here(stand) == start
    _left_on(af)


def test_a_recorded_centre_outside_the_travel_is_refused_at_the_near_end_of_the_search(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """A lower x limit between the +X wall's near end (1600 µm out) and its far end (4800) refuses the near end, which names it (m3 §17.11 D1)."""
    camera = _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    refs = _refs("A1", "H12")
    a1 = refs[0]
    stage = _Stage(
        fake_microscope.require(XYStage),
        limits=(Limits(a1.x_um + 3200.0, 1e6), Limits(-1e6, 1e6)),
    )
    fake_microscope.override(XYStage, stage)
    af = _engaged(fake_microscope)

    refused = _refused(fake_microscope, run_doc, refs)

    # A1 is the first ref and +X the first side; the far end (4800 µm out) is inside.
    x = a1.x_um + RADIUS_UM - 1600.0
    assert refused.reason == (
        f"A1's +X wall would be looked for at ({x:.1f}, {a1.y_um:.1f}) µm (the near "
        "end of its search of 1600 µm, 1600 µm out of the recorded centre), "
        "outside the stage's soft limits"
    )
    assert stage.moves == 0
    assert camera.snaps == 0
    _left_on(af)


def test_a_calibration_of_another_frame_is_refused_before_anything_moves(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    camera = _on_fake(fake_microscope)
    stage = _Stage(fake_microscope.require(XYStage))
    fake_microscope.override(XYStage, stage)
    # A refusal that comes before anything moves comes before the autofocus is
    # touched too: a PFS switched off for a run that never moves is a loss (#478).
    af = RecordingAutofocus(engaged=True)
    fake_microscope.override(Autofocus, af)
    run_doc = tmp_path / "run.json"
    now = fake_microscope.require(ObjectiveTurret).current()
    ask = (
        f"run camera-calibration with {now} in place, on a field with texture: a "
        "well's wall will do"
    )
    cases: list[tuple[dict[str, Any], str]] = [
        (
            {"shape": (512, 384)},
            "the camera calibration is not of this stand: it is of a frame of "
            f"(512, 384), the camera gives (384, 512); {ask}",
        ),
        (
            {"objective": "Nikon 40X Plan Fluor ELWD"},
            "the camera calibration is not of this stand: it is of Nikon 40X Plan "
            f"Fluor ELWD, the camera is at {now}; {ask}",
        ),
        (
            {"objective": None},
            "the camera calibration is not of this stand: it is of an unknown "
            f"objective, the camera is at {now}; {ask}",
        ),
        (
            {"matrix": ((1.0, 2.0), (2.0, 4.0))},
            "the camera calibration's matrix cannot be inverted (determinant "
            f"0.0); {ask}",
        ),
    ]
    for seeded, reason in cases:
        run_doc.unlink(missing_ok=True)
        _seed(run_doc, fake_microscope, **seeded)

        refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"))

        assert refused.reason == reason
    assert stage.moves == 0
    assert camera.snaps == 0
    assert "disengage" not in af.calls
    assert af.engaged is True


def test_a_dry_run_is_refused(demo_microscope_dry: Microscope, tmp_path: Path) -> None:
    run_doc = tmp_path / "run.json"
    _seed(run_doc, demo_microscope_dry, dry_run=True)

    refused = _refused(demo_microscope_dry, run_doc, _refs("A1", "H12"))

    assert refused.reason == (
        "a dry run cannot image the walls; run it without --dry-run"
    )


def test_square_wells_are_refused(fake_microscope: Microscope, tmp_path: Path) -> None:
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)

    # No references at all: the plate is judged before them.
    refused = _refused(fake_microscope, run_doc, (), plate="384-well")

    assert refused.reason == (
        "plate-walls fits round wells, and the 384-well plate's are square: "
        "register it with plate-registration"
    )
    # The plate page says the same words beside the button and refuses by them (m5
    # §12.3, #375): whichever side changes its sentence, this fails.
    assert refused.reason == walls_square_wells("384-well")


@pytest.mark.parametrize(
    ("refs", "reason"),
    [
        (
            (WellRef(well="A1", x_um=0.0, y_um=0.0),),
            "give at least two wells in refs, each with the stage position where "
            "it was centred by eye",
        ),
        (
            tuple(
                WellRef(well=f"A{i}", x_um=9000.0 * i, y_um=0.0) for i in range(1, 8)
            ),
            "give at most 6 wells in refs, got 7",
        ),
        (
            (
                WellRef(well="A1", x_um=0.0, y_um=0.0),
                WellRef(well="I13", x_um=9000.0, y_um=0.0),
            ),
            "I13 is not a well of the 96-well plate",
        ),
        (
            (
                WellRef(well="a1", x_um=0.0, y_um=0.0),
                WellRef(well="A01", x_um=9000.0, y_um=0.0),
            ),
            "A1 is given twice in refs",
        ),
        (
            (
                WellRef(well="A1", x_um=0.0, y_um=0.0),
                WellRef(well="A2", x_um=9.0e9, y_um=0.0),
            ),
            "A2's recorded position (9e+09, 0) µm is beyond ±1e+06 µm: is it in µm?",
        ),
        (
            (
                WellRef(well="A1", x_um=0.0, y_um=0.0),
                WellRef(well="A2", x_um=0.0, y_um=-9.0e9),
            ),
            "A2's recorded position (0, -9e+09) µm is beyond ±1e+06 µm: is it in µm?",
        ),
    ],
    ids=["one", "seven", "off the plate", "twice", "a unit slip", "a unit slip in y"],
)
def test_the_references_are_checked_before_anything_moves(
    fake_microscope: Microscope,
    tmp_path: Path,
    refs: tuple[WellRef, ...],
    reason: str,
) -> None:
    camera = _on_fake(fake_microscope)
    stage = _Stage(fake_microscope.require(XYStage))
    fake_microscope.override(XYStage, stage)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)

    refused = _refused(fake_microscope, run_doc, refs)

    assert refused.reason == reason
    assert stage.moves == 0
    assert camera.snaps == 0


def _apart_text(a: str, b: str, recorded_um: float, nominal_um: float) -> str:
    """The refusal of two recorded wells that are not the plate's distance apart (m3 §17.11.3), for the 96-well plate: r = 3200 µm, the bound 6400 µm and 2 % of the nominal distance."""
    bound_um = 6400.0 + 0.02 * nominal_um
    return (
        f"{a} and {b} were recorded {recorded_um:.0f} µm apart and the 96-well "
        f"plate's wells are {nominal_um:.0f} µm apart; a well centred by eye lies "
        f"within 3200 µm of its centre, so they may differ by {bound_um:.0f} µm at "
        "most: are the positions in µm, and is each recorded in the well it is named "
        "for?"
    )


def test_references_recorded_ten_times_too_far_are_refused_before_anything_moves(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """A unit slip is inside the bound of ±1 000 000 µm; with no soft limits nothing else refuses it (m3 §17.11 D2).

    A1 and D7 are typed ten times too far. On ``main`` the stage made 17 moves and took
    17 frames at A1 before "no wall found".
    """
    camera = _on_fake(fake_microscope)
    stage = _Stage(fake_microscope.require(XYStage))
    fake_microscope.override(XYStage, stage)
    af = _engaged(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    refs = (
        WellRef(well="A1", x_um=3000.0, y_um=-2000.0),
        WellRef(well="D7", x_um=543036.0, y_um=-257132.0),
    )

    refused = _refused(fake_microscope, run_doc, refs)

    # D7 is 6 pitches and 3 rows from A1: 9000 µm times sqrt(45).
    assert refused.reason == _apart_text(
        "A1",
        "D7",
        math.hypot(543036.0 - 3000.0, -257132.0 + 2000.0),
        9000.0 * math.sqrt(45.0),
    )
    assert stage.moves == 0
    assert camera.snaps == 0
    _left_on(af)


def test_a_well_recorded_in_the_wrong_well_is_refused_before_anything_moves(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """D7's position is given as H12's: the pair is the plate's 117 mm apart, not its 60 mm (m3 §17.11 D2)."""
    camera = _on_fake(fake_microscope)
    stage = _Stage(fake_microscope.require(XYStage))
    fake_microscope.override(XYStage, stage)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    a1 = _refs("A1")[0]
    h12 = _truth("H12")
    refs = (a1, WellRef(well="D7", x_um=h12[0], y_um=h12[1]))

    refused = _refused(fake_microscope, run_doc, refs)

    assert refused.reason == _apart_text(
        "A1",
        "D7",
        math.hypot(h12[0] - a1.x_um, h12[1] - a1.y_um),
        9000.0 * math.sqrt(45.0),
    )
    assert stage.moves == 0
    assert camera.snaps == 0


@pytest.mark.parametrize(
    ("shape", "params", "reason"),
    [
        (
            (100, 120),
            {},
            "a frame of 100 \N{MULTIPLICATION SIGN} 120 px is too small to find a wall in",
        ),
        # Short on one axis only, each way (FM-73): the smaller side decides.
        (
            (100, 512),
            {},
            "a frame of 100 \N{MULTIPLICATION SIGN} 512 px is too small to find a wall in",
        ),
        (
            (512, 100),
            {},
            "a frame of 512 \N{MULTIPLICATION SIGN} 100 px is too small to find a wall in",
        ),
        (
            SHAPE,
            {"search_um": 4000.0},
            "search_um 4000 is more than the well's radius 3200 µm",
        ),
    ],
    ids=[
        "small frame",
        "short in rows",
        "short in columns",
        "search beyond the radius",
    ],
)
def test_the_frame_and_the_search_are_checked_before_anything_moves(
    fake_microscope: Microscope,
    tmp_path: Path,
    shape: tuple[int, int],
    params: dict[str, Any],
    reason: str,
) -> None:
    camera = _on_fake(fake_microscope, shape=shape)
    stage = _Stage(fake_microscope.require(XYStage))
    fake_microscope.override(XYStage, stage)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope, shape=shape)
    af = _engaged(fake_microscope)

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"), **params)

    assert refused.reason == reason
    assert stage.moves == 0
    assert camera.snaps == 0
    _left_on(af)


@pytest.mark.parametrize(
    ("shape", "field_um"),
    [((1412, 1412), 7060), ((200, 2000), 10000), ((2000, 200), 10000)],
    ids=["square", "long in columns", "long in rows"],
)
def test_a_field_that_holds_a_whole_well_is_refused(
    fake_microscope: Microscope,
    tmp_path: Path,
    shape: tuple[int, int],
    field_um: int,
) -> None:
    """At 5 µm per pixel a 1412-px frame is a 7 mm field; a 200 x 2000 one is 1 mm by 10 mm: the larger extent is wider than a 6.4 mm well."""
    camera = _on_fake(fake_microscope, shape=shape)
    stage = _Stage(fake_microscope.require(XYStage))
    fake_microscope.override(XYStage, stage)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope, shape=shape, matrix=_matrix(5.0, 0.0, False))
    af = _engaged(fake_microscope)

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"))

    assert refused.reason == (
        f"the field of {field_um} µm holds a whole well of 6400 µm: use a higher "
        "magnification"
    )
    assert stage.moves == 0
    assert camera.snaps == 0
    _left_on(af)


def test_a_walk_of_too_many_frames_is_refused_before_anything_moves(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """Six wells at the widest search: 36 offsets and the centred frame, four sides, six wells: 864 > 600 (FM-74)."""
    camera = _on_fake(fake_microscope)
    stage = _Stage(fake_microscope.require(XYStage))
    fake_microscope.override(XYStage, stage)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    refs = tuple(
        WellRef(well=f"{row}1", x_um=0.0, y_um=-9000.0 * i)
        for i, row in enumerate("ABCDEF")
    )
    af = _engaged(fake_microscope)

    refused = _refused(fake_microscope, run_doc, refs, search_um=3200.0)

    walk = 1 + 2 * math.floor(3200.0 / STEP_UM)
    assert refused.reason == (
        f"up to {6 * 4 * (walk + 1)} frames: use a lower magnification or a "
        "smaller search_um"
    )
    assert stage.moves == 0
    assert camera.snaps == 0
    _left_on(af)


# ---------------------------------------------------- what a frame can be wrong


def test_a_frame_of_another_shape_than_the_calibrations_is_refused(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    def binned(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        return frame[::2, ::2] if snap == 2 else frame

    camera = _on_fake(fake_microscope, spoil=binned)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    z = _Z(fake_microscope.require(ZStage), camera)
    fake_microscope.override(ZStage, z)

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"))

    assert refused.reason == (
        "the frame has shape (192, 256), the calibration (384, 512): check the "
        "camera's binning and region"
    )
    assert camera.snaps == 2
    # Z is read after the shape check (#837): the first frame's read was made, and the
    # refused second frame cost none.
    assert z.reads_after_a_frame == 1


def _not_finite_at(
    snap_number: int, value: float, dtype: type[np.floating[Any]] = np.float32
) -> Callable[[int, npt.NDArray[np.uint16]], npt.NDArray[Any]]:
    """A ``spoil`` that gives a floating frame (``float32`` unless told) with three pixels of ``value`` at one snap, and leaves the others."""

    def spoil(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        if snap != snap_number:
            return frame
        bad = frame.astype(dtype)
        for row, col in ((0, 0), (5, 7), (100, 200)):
            bad[row, col] = value
        return bad

    return spoil


@pytest.mark.parametrize(
    "value", [math.nan, math.inf, -math.inf], ids=["nan", "inf", "-inf"]
)
@pytest.mark.parametrize(
    "snap",
    [1, 2, 4],
    ids=["the nominal frame", "a later frame of the walk", "the centred frame"],
)
def test_a_frame_with_a_pixel_that_is_not_finite_ends_the_run_and_names_the_camera(
    fake_microscope: Microscope,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    value: float,
    snap: int,
) -> None:
    """A1 is recorded 300 µm off: the walk's 1st and 2nd frames have no wall, the 3rd finds it and the 4th is centred on it (m3 §17.11 D3)."""
    camera = _on_fake(fake_microscope, spoil=_not_finite_at(snap, value))
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    z = _Z(fake_microscope.require(ZStage), camera)
    fake_microscope.override(ZStage, z)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"))

    assert refused.reason == (
        f"the camera's frame for A1's +X wall has 3 of {SHAPE[0] * SHAPE[1]} pixels "
        "that are not finite numbers (a float32 frame): give the camera a mode that "
        "returns numbers"
    )
    # The run is over: the next frame of the walk was not asked for, nothing was
    # written, and Z was read for the frames before and for none after.
    assert camera.snaps == snap
    assert not (tmp_path / "plate-walls").exists()
    assert z.reads_after_a_frame == snap - 1
    # The stage is where the last frame left it, and a line says so.
    assert _here(fake_microscope) == pytest.approx(camera.positions[-1], abs=0.1)
    (line,) = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert line.startswith(
        "plate-walls stopped at A1's +X wall: the stage is left at ("
    )


@pytest.mark.parametrize("dtype", [np.float16, np.float64], ids=["float16", "float64"])
def test_a_floating_frame_of_any_width_with_a_pixel_that_is_not_finite_is_refused(
    fake_microscope: Microscope, tmp_path: Path, dtype: type[np.floating[Any]]
) -> None:
    """The rule is the frame's kind, not one dtype: a ``float64`` frame is what numpy hands over by default, and it is named for what it is (m3 §17.11 D3)."""
    camera = _on_fake(fake_microscope, spoil=_not_finite_at(1, math.nan, dtype))
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"))

    assert refused.reason == (
        f"the camera's frame for A1's +X wall has 3 of {SHAPE[0] * SHAPE[1]} pixels "
        f"that are not finite numbers (a {np.dtype(dtype)} frame): give the camera a "
        "mode that returns numbers"
    )
    assert camera.snaps == 1


def test_a_float_frame_with_every_pixel_finite_is_measured_as_any_other(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """Only a pixel that is not a number is refused: a ``float32`` camera mode registers the plate as before (m3 §17.11 D3)."""

    def floating(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        return frame.astype(np.float32)

    _on_fake(fake_microscope, spoil=floating)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)

    result = _result(_run(fake_microscope, run_doc, _refs("A1", "H12")))

    assert result.rotation_deg == pytest.approx(PLATE_DEG, abs=0.5)


def test_a_wall_lost_in_the_frame_centred_on_it_is_refused(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """A recorded centre that is exact finds the wall at the first frame; the second is the centred one."""

    def blank(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        return np.full_like(frame, 2000) if snap == 2 else frame

    camera = _on_fake(fake_microscope, spoil=blank)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    truth = _truth("A1")
    refs = (
        WellRef(well="A1", x_um=truth[0], y_um=truth[1]),
        _refs("H12")[0],
    )

    refused = _refused(fake_microscope, run_doc, refs)

    x, y = camera.positions[1]
    folder = _kept_folder(tmp_path)
    # The walk saw the wall where the recorded (exact) centre has it, to a few µm.
    prefix = (
        f"the wall of A1's +X side was lost in the frame centred on it at "
        f"({x:.1f}, {y:.1f}) µm: the walk saw it "
    )
    rest = (
        " µm out of the recorded centre, and the centred frame "
        f"{ONE_LEVEL_2000}; both are kept in plate-walls/{folder.name}/ as "
        f"A1_+X_seen.tif and A1_+X_lost.tif{LOST_END}"
    )
    found = re.fullmatch(re.escape(prefix) + r"(\d+)" + re.escape(rest), refused.reason)
    assert found is not None, refused.reason
    assert int(found[1]) == pytest.approx(RADIUS_UM, abs=8.0)
    assert camera.snaps == 2


def test_a_lost_wall_keeps_the_frame_that_saw_it_and_the_frame_that_lost_it(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """The frame of the walk that saw the wall, and the one centred on it that lost it, as they were (m3 §17.8.3)."""
    first: list[npt.NDArray[Any]] = []

    def blank(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        if snap == 1:
            first.append(frame.copy())
        return np.full_like(frame, 2000) if snap == 2 else frame

    camera = _on_fake(fake_microscope, spoil=blank)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    # The fake stand has a focus drive too: both frames say where it read (#837).
    fake_microscope.require(ZStage).move_to_um(2.0)
    truth = _truth("A1")
    refs = (
        WellRef(well="A1", x_um=truth[0], y_um=truth[1]),
        _refs("H12")[0],
    )

    refused = _refused(fake_microscope, run_doc, refs)

    folder = _kept_folder(tmp_path)
    assert sorted(p.name for p in folder.iterdir()) == [
        "A1_+X_lost.tif",
        "A1_+X_seen.tif",
    ]
    seen, seen_meta = _read_frame(folder / "A1_+X_seen.tif")
    assert seen_meta["z_um"] == pytest.approx(2.0)
    assert _read_frame(folder / "A1_+X_lost.tif")[1]["z_um"] == pytest.approx(2.0)
    assert np.array_equal(seen, first[0])
    assert (seen_meta["well"], seen_meta["side"]) == ("A1", "+X")
    assert (seen_meta["x_um"], seen_meta["y_um"]) == pytest.approx(
        camera.positions[0], abs=0.05
    )
    # The walk's frame was sent to the nominal wall.
    assert seen_meta["walk_offset_um"] == RADIUS_UM
    lost, lost_meta = _read_frame(folder / "A1_+X_lost.tif")
    assert np.array_equal(lost, np.full(SHAPE, 2000, dtype=np.uint16))
    assert (lost_meta["x_um"], lost_meta["y_um"]) == pytest.approx(
        camera.positions[1], abs=0.05
    )
    # The centred frame was sent to the distance the walk found: a target, and
    # what the reason says the walk saw.
    walk_saw = re.search(r"the walk saw it (\d+) µm out", refused.reason)
    assert walk_saw is not None
    assert lost_meta["walk_offset_um"] == pytest.approx(int(walk_saw[1]), abs=0.5)
    assert lost_meta["walk_offset_um"] != seen_meta["walk_offset_um"]


def test_a_dim_light_is_named_by_the_dark_part_of_the_frame_at_the_nominal_wall(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """F9's suspect: every frame at 5 % of its contrast above the 100 counts of black loses the wall, and says why (m3 §17.8.1).

    The dark part's ratio is taken on raw counts, so a dim frame has a plastic
    that is not a twentieth of the inside's. The premise is asserted: the same
    frame, unscaled, has a wall.
    """
    originals: list[npt.NDArray[Any]] = []
    dimmed: list[npt.NDArray[Any]] = []

    def dim(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        scaled = (100.0 + 0.05 * (frame.astype(np.float64) - 100.0)).astype(frame.dtype)
        if snap == 1:
            originals.append(frame.copy())
            dimmed.append(scaled.copy())
        return scaled

    _on_fake(fake_microscope, spoil=dim)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    truth = _truth("A1")
    refs = (WellRef(well="A1", x_um=truth[0], y_um=truth[1]), _refs("H12")[0])

    refused = _refused(fake_microscope, run_doc, refs)

    assert find_wall(originals[0], outward_xy=(1.0, 0.0), matrix=_matrix()) is not None
    assert find_wall(dimmed[0], outward_xy=(1.0, 0.0), matrix=_matrix()) is None
    assert (
        "; +X is the first side walked, so no wall of A1 was seen; the frame at "
        "the nominal wall reads "
    ) in refused.reason
    assert "counts (2nd to 98th percentile) and its dark part is 0." in refused.reason
    assert ", where the plastic is at most 0.5; " in refused.reason


def test_the_first_side_without_a_wall_says_no_wall_of_the_well_was_seen(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """+X is the first side walked: a refusal there means that no wall of the well was found at all (#732)."""

    def blank(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        return np.full_like(frame, 2000)

    _on_fake(fake_microscope, spoil=blank)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"))

    folder = _kept_folder(tmp_path)
    assert refused.reason == (
        f"no wall found on A1's +X side in {FULL_WALK} frames, from 1600 to 4800 µm "
        "out of the recorded centre (300.0, -200.0) µm; +X is the first side "
        f"walked, so no wall of A1 was seen; the frame at the nominal wall "
        f"{ONE_LEVEL_2000}; {KEPT_WALK_FRAMES} of its {FULL_WALK} frames are kept "
        f"in plate-walls/{folder.name}/ as A1_+X_walk*.tif: {_hint('A1')}"
    )


def test_a_later_side_without_a_wall_does_not_say_it_is_the_first(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """The -Y walk's frames are blank: the three walls before it were found, and the refusal does not say that none was seen."""
    camera: _Camera | None = None
    centre_y = _truth("A1")[1]

    def blank_the_minus_y_walk(
        snap: int, frame: npt.NDArray[np.uint16]
    ) -> npt.NDArray[Any]:
        assert camera is not None
        below = camera.positions[-1][1] < centre_y - RADIUS_UM / 2.0
        return np.full_like(frame, 2000) if below else frame

    camera = _on_fake(fake_microscope, spoil=blank_the_minus_y_walk)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"))

    folder = _kept_folder(tmp_path)
    assert refused.reason == (
        f"no wall found on A1's -Y side in {FULL_WALK} frames, from 1600 to 4800 µm "
        "out of the recorded centre (300.0, -200.0) µm; the frame at the nominal "
        f"wall {ONE_LEVEL_2000}; {KEPT_WALK_FRAMES} of its {FULL_WALK} frames are "
        f"kept in plate-walls/{folder.name}/ as A1_-Y_walk*.tif: {_hint('A1')}"
    )
    assert "first side walked" not in refused.reason
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        [f"A1_{side}.tif" for side in ("+X", "+Y", "-X")]
        + [f"A1_-Y_walk{k}.tif" for k in range(1, KEPT_WALK_FRAMES + 1)]
    )


def test_kept_frames_of_a_walk_are_copies_when_the_camera_reuses_its_buffer(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """``Camera.snap`` does not say that its frame is a new array: the frames held for a refusal must not change under the next snap (FM-142)."""
    buffer = np.zeros(SHAPE, dtype=np.uint16)
    originals: list[npt.NDArray[Any]] = []

    def reuse(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        originals.append(frame.copy())
        buffer[...] = frame
        return buffer

    _on_fake(fake_microscope, spoil=reuse)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)

    _refused(fake_microscope, run_doc, _refs("A1", "H12"), search_um=200.0)

    folder = _kept_folder(tmp_path)
    assert len(originals) == 3
    assert not np.array_equal(originals[0], originals[2])
    for k in (1, 2, 3):
        kept, _ = _read_frame(folder / f"A1_+X_walk{k}.tif")
        assert np.array_equal(kept, originals[k - 1])


def test_the_frame_that_saw_a_lost_wall_is_a_copy_when_the_camera_reuses_its_buffer(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    buffer = np.zeros(SHAPE, dtype=np.uint16)
    originals: list[npt.NDArray[Any]] = []

    def reuse_and_blank(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        originals.append(frame.copy())
        buffer[...] = np.full_like(frame, 2000) if snap == 2 else frame
        return buffer

    _on_fake(fake_microscope, spoil=reuse_and_blank)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    truth = _truth("A1")
    refs = (WellRef(well="A1", x_um=truth[0], y_um=truth[1]), _refs("H12")[0])

    _refused(fake_microscope, run_doc, refs)

    folder = _kept_folder(tmp_path)
    seen, _ = _read_frame(folder / "A1_+X_seen.tif")
    lost, _ = _read_frame(folder / "A1_+X_lost.tif")
    assert np.array_equal(seen, originals[0])
    assert np.array_equal(lost, np.full(SHAPE, 2000, dtype=np.uint16))


def test_a_wall_in_the_frame_at_the_nominal_wall_but_outside_the_search_is_said_so(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """A1 recorded 100 µm in from its wall and a search of 60: the first frame has a wall, 100 µm too far out, and it is that frame's predicate (m3 §17.8.4)."""
    _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    truth = _truth("A1")
    refs = (
        WellRef(well="A1", x_um=truth[0] - 100.0, y_um=truth[1]),
        _refs("H12")[0],
    )

    refused = _refused(fake_microscope, run_doc, refs, search_um=60.0)

    folder = _kept_folder(tmp_path)
    prefix = (
        "no wall found on A1's +X side in 1 frames, from 3140 to 3260 µm out of the "
        f"recorded centre ({truth[0] - 100.0:.1f}, {truth[1]:.1f}) µm; +X is the "
        "first side walked, so no wall of A1 was seen; the frame at the nominal "
        "wall shows a wall "
    )
    rest = (
        " µm out of the recorded centre, outside the search; 1 of its 1 frames are "
        f"kept in plate-walls/{folder.name}/ as A1_+X_walk*.tif: {_hint('A1')}"
    )
    found = re.fullmatch(re.escape(prefix) + r"(\d+)" + re.escape(rest), refused.reason)
    assert found is not None, refused.reason
    assert int(found[1]) == pytest.approx(RADIUS_UM + 100.0, abs=8.0)


def test_kept_frames_that_cannot_be_written_are_said_in_the_refusal(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """A file where the folder should be: no frame is written, whatever the OS, and the refusal says what it was told, with no path (FM-50)."""

    def blank(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        return np.full_like(frame, 2000)

    _on_fake(fake_microscope, spoil=blank)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    (tmp_path / "plate-walls").write_text("in the way", encoding="utf-8")

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"))

    start = (
        f"no wall found on A1's +X side in {FULL_WALK} frames, from 1600 to 4800 µm "
        "out of the recorded centre (300.0, -200.0) µm; +X is the first side "
        f"walked, so no wall of A1 was seen; the frame at the nominal wall "
        f"{ONE_LEVEL_2000}; its frames could not be saved: "
    )
    end = f": {_hint('A1')}"
    assert refused.reason.startswith(start)
    assert refused.reason.endswith(end)
    said = refused.reason[len(start) : -len(end)]
    assert said
    assert "\n" not in said
    assert str(tmp_path) not in refused.reason
    assert "kept in" not in refused.reason


@pytest.mark.parametrize("failing", [(2,), (2, 3)], ids=["one", "two"])
def test_kept_frames_that_cannot_be_written_are_counted_in_the_refusal(
    fake_microscope: Microscope,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failing: tuple[int, ...],
) -> None:
    """A disk that fills at the second frame (and the third): the others are kept, and the refusal says how many were not."""

    def blank(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        return np.full_like(frame, 2000)

    def full_at_some_frames(path: Path, data: bytes) -> None:
        if any(path.name.endswith(f"_walk{k}.tif") for k in failing):
            raise OSError(errno.ENOSPC, "No space left on device")
        write_atomically(path, data)

    monkeypatch.setattr(
        "smc.plugins.plate_walls.loop.write_atomically", full_at_some_frames
    )
    _on_fake(fake_microscope, spoil=blank)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"))

    folder = _kept_folder(tmp_path)
    assert refused.reason == (
        f"no wall found on A1's +X side in {FULL_WALK} frames, from 1600 to 4800 µm "
        "out of the recorded centre (300.0, -200.0) µm; +X is the first side "
        f"walked, so no wall of A1 was seen; the frame at the nominal wall "
        f"{ONE_LEVEL_2000}; {7 - len(failing)} of its {FULL_WALK} frames are "
        f"kept in plate-walls/{folder.name}/ as A1_+X_walk*.tif, {len(failing)} "
        f"could not be saved: OSError: No space left on device: {_hint('A1')}"
    )
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        f"A1_+X_walk{k}.tif" for k in range(1, 8) if k not in failing
    )


def test_without_save_frames_a_refusal_keeps_nothing_and_still_says_what_the_frame_showed(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    def blank(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        return np.full_like(frame, 2000)

    _on_fake(fake_microscope, spoil=blank)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"), save_frames=False)

    assert not (tmp_path / "plate-walls").exists()
    assert refused.reason == (
        f"no wall found on A1's +X side in {FULL_WALK} frames, from 1600 to 4800 µm "
        "out of the recorded centre (300.0, -200.0) µm; +X is the first side "
        f"walked, so no wall of A1 was seen; the frame at the nominal wall "
        f"{ONE_LEVEL_2000}: {_hint('A1')}"
    )


def _lost_refusal_parts(reason: str, camera: _Camera, kept: str) -> str:
    """The refusal of a lost wall, checked up to and after ``kept``; the part that says what could not be saved."""
    x, y = camera.positions[1]
    start = (
        f"the wall of A1's +X side was lost in the frame centred on it at "
        f"({x:.1f}, {y:.1f}) µm: the walk saw it "
    )
    middle = (
        f" µm out of the recorded centre, and the centred frame {ONE_LEVEL_2000}{kept}"
    )
    found = re.fullmatch(
        re.escape(start)
        + r"(\d+)"
        + re.escape(middle)
        + r"(.*?)"
        + re.escape(LOST_END),
        reason,
    )
    assert found is not None, reason
    return found[2]


def test_frames_of_a_lost_wall_that_cannot_be_written_are_said_in_the_refusal(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """A file where the folder should be: neither frame is written, and the refusal says what it was told, with no path (FM-50)."""

    def blank(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        return np.full_like(frame, 2000) if snap == 2 else frame

    camera = _on_fake(fake_microscope, spoil=blank)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    (tmp_path / "plate-walls").write_text("in the way", encoding="utf-8")
    truth = _truth("A1")
    refs = (WellRef(well="A1", x_um=truth[0], y_um=truth[1]), _refs("H12")[0])

    refused = _refused(fake_microscope, run_doc, refs)

    said = _lost_refusal_parts(refused.reason, camera, "; neither could be saved: ")
    # `<Type>: <what the OS said>`, which is the OS's and so not written out.
    assert re.fullmatch(r"[A-Za-z]+: [^\n]+", said), said
    assert str(tmp_path) not in refused.reason
    assert "kept in" not in refused.reason


def test_one_frame_of_a_lost_wall_that_cannot_be_written_is_said_in_the_refusal(
    fake_microscope: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disk that fills at the frame that lost the wall: the frame that saw it is kept, and the refusal says which."""

    def blank(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        return np.full_like(frame, 2000) if snap == 2 else frame

    def full_at_the_lost_frame(path: Path, data: bytes) -> None:
        if path.name.endswith("_lost.tif"):
            raise OSError(errno.ENOSPC, "No space left on device")
        write_atomically(path, data)

    monkeypatch.setattr(
        "smc.plugins.plate_walls.loop.write_atomically", full_at_the_lost_frame
    )
    camera = _on_fake(fake_microscope, spoil=blank)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    truth = _truth("A1")
    refs = (WellRef(well="A1", x_um=truth[0], y_um=truth[1]), _refs("H12")[0])

    refused = _refused(fake_microscope, run_doc, refs)

    folder = _kept_folder(tmp_path)
    said = _lost_refusal_parts(
        refused.reason,
        camera,
        f"; A1_+X_seen.tif is kept in plate-walls/{folder.name}/, the other could "
        "not be saved: OSError: No space left on device",
    )
    assert said == ""
    assert [p.name for p in folder.iterdir()] == ["A1_+X_seen.tif"]


def test_a_lost_wall_without_save_frames_says_what_the_centred_frame_showed(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    def blank(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        return np.full_like(frame, 2000) if snap == 2 else frame

    camera = _on_fake(fake_microscope, spoil=blank)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    truth = _truth("A1")
    refs = (WellRef(well="A1", x_um=truth[0], y_um=truth[1]), _refs("H12")[0])

    refused = _refused(fake_microscope, run_doc, refs, save_frames=False)

    x, y = camera.positions[1]
    assert not (tmp_path / "plate-walls").exists()
    assert refused.reason.startswith(
        f"the wall of A1's +X side was lost in the frame centred on it at "
        f"({x:.1f}, {y:.1f}) µm: the walk saw it "
    )
    assert refused.reason.endswith(
        f" µm out of the recorded centre, and the centred frame {ONE_LEVEL_2000}"
        f"{LOST_END}"
    )
    assert "kept in" not in refused.reason


def test_a_readback_that_is_not_a_position_is_refused(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    camera = _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    stage = _Stage(fake_microscope.require(XYStage), nan_readback_at=2)
    fake_microscope.override(XYStage, stage)

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"))

    assert refused.reason == "the stage's readback is not a finite position"
    assert camera.snaps == 1


def test_a_well_of_another_size_is_refused_and_named(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """The sample's wells are 4.8 mm and the plate is called a 96-well plate: 25 % under 6.4 mm."""
    sample = PlateSample(
        useq.WellPlate(
            name="narrow-wells",
            rows=8,
            columns=12,
            well_spacing=(9.0, 9.0),
            well_size=(4.8, 4.8),
            circular_wells=True,
        ),
        (0.0, 0.0),
        PLATE_DEG,
        seed=11,
    )
    camera = _on_fake(fake_microscope, sample)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    # Recorded exactly, and the wall is 800 µm in from where the 6.4 mm well puts it.
    refs = (
        WellRef(well="A1", x_um=_truth("A1")[0], y_um=_truth("A1")[1]),
        WellRef(well="H12", x_um=_truth("H12")[0], y_um=_truth("H12")[1]),
    )

    refused = _refused(fake_microscope, run_doc, refs)

    assert refused.reason.startswith(
        "A1 measures 4800 µm across and the 96-well plate's wells 6400 µm: is it the right plate type?"
    )
    assert "walls were imaged at +X (" in refused.reason
    assert camera.snaps > 0


def test_a_frame_that_cannot_be_saved_does_not_fail_the_registration(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    # A file where the folder should be: every write fails, whatever the OS.
    (tmp_path / "plate-walls").write_text("in the way", encoding="utf-8")

    result = _result(_run(stand, run_doc, _refs("A1", "H12")))

    assert result.rotation_deg == pytest.approx(PLATE_DEG, abs=0.01)
    assert result.walls is not None
    assert result.walls.folder is not None
    assert [w.file for f in result.walls.wells for w in f.walls] == [None] * 8
    saving = [line for line in result.assumed if "could not be saved" in line]
    assert len(saving) == 1
    assert saving[0].startswith("8 frames could not be saved: ")
    # The line says what the OS said and never where (FM-50).
    assert str(tmp_path) not in saving[0]
    assert "\n" not in saving[0]


def test_frames_are_not_saved_when_asked_not_to(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)

    result = _result(
        _run(fake_microscope, run_doc, _refs("A1", "H12"), save_frames=False)
    )

    assert result.walls is not None
    assert result.walls.folder is None
    assert [w.file for f in result.walls.wells for w in f.walls] == [None] * 8
    assert not (tmp_path / "plate-walls").exists()
    assert [line for line in result.assumed if "could not be saved" in line] == []


# ------------------------------------- the longest path a run writes (m3 §17.11 D4)


def _temporary_length(run_dir: Path, name: str) -> int:
    """The length of the temporary file's path that ``write_atomically`` makes for ``name`` in a run's folder (a token of 12 characters): written out from the path, never read from the check."""
    return len(
        str(temporary_path(run_dir.resolve() / "plate-walls" / ("0" * 12) / name))
    )


def _too_long_text(length: int, limit: int) -> str:
    """The refusal of a path that reaches the limit (m3 §17.11.5), whole."""
    return (
        f"a frame's path would reach {length} characters while it is written, and "
        f"Windows takes {limit - 1} at most unless long paths are enabled (not "
        "assumed): move the run document to a shorter folder, or give "
        "save_frames=false, then run plate-walls again"
    )


def test_a_run_folder_too_long_for_windows_is_refused_before_any_move(
    fake_microscope: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The longest file is the seventh frame of H12's +X walk, written through its temporary name (FM-24)."""
    camera = _on_fake(fake_microscope)
    stage = _Stage(fake_microscope.require(XYStage))
    fake_microscope.override(XYStage, stage)
    af = _engaged(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    longest = _temporary_length(tmp_path, "H12_+X_walk7.tif")
    monkeypatch.setattr(loop_module, "ON_WINDOWS", True)
    monkeypatch.setattr(loop_module, "MAX_PATH", longest)

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"))

    assert refused.reason == _too_long_text(longest, longest)
    assert stage.moves == 0
    assert camera.snaps == 0
    assert not (tmp_path / "plate-walls").exists()
    _left_on(af)


def test_a_frame_path_one_character_under_the_limit_is_written(
    fake_microscope: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    longest = _temporary_length(tmp_path, "H12_+X_walk7.tif")
    monkeypatch.setattr(loop_module, "ON_WINDOWS", True)
    monkeypatch.setattr(loop_module, "MAX_PATH", longest + 1)

    result = _result(_run(fake_microscope, run_doc, _refs("A1", "H12")))

    assert result.walls is not None
    assert all(w.file is not None for f in result.walls.wells for w in f.walls)
    assert len(list(_kept_folder(tmp_path).iterdir())) == 8


def test_a_long_path_is_not_refused_off_windows(
    fake_microscope: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    monkeypatch.setattr(loop_module, "ON_WINDOWS", False)
    monkeypatch.setattr(loop_module, "MAX_PATH", 10)

    result = _result(_run(fake_microscope, run_doc, _refs("A1", "H12")))

    assert len(list(_kept_folder(tmp_path).iterdir())) == 8
    assert result.walls is not None


def test_a_long_path_is_not_refused_without_save_frames(
    fake_microscope: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    monkeypatch.setattr(loop_module, "ON_WINDOWS", True)
    monkeypatch.setattr(loop_module, "MAX_PATH", 10)

    result = _result(
        _run(fake_microscope, run_doc, _refs("A1", "H12"), save_frames=False)
    )

    assert result.walls is not None
    assert not (tmp_path / "plate-walls").exists()


def test_the_longest_name_of_the_run_is_the_one_checked(
    fake_microscope: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A limit one over the found frame's temporary name still refuses: the longest file is a walk frame's, six characters (``_walk7``) longer."""
    camera = _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    found = _temporary_length(tmp_path, "H12_+X.tif")
    walk = _temporary_length(tmp_path, "H12_+X_walk7.tif")
    assert walk == found + len("_walk7")
    monkeypatch.setattr(loop_module, "ON_WINDOWS", True)
    monkeypatch.setattr(loop_module, "MAX_PATH", found + 1)

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"))

    assert refused.reason == _too_long_text(walk, found + 1)
    assert camera.snaps == 0


def test_a_run_folder_that_cannot_be_read_is_refused_before_any_move_on_windows(
    fake_microscope: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``resolve_in_run`` wraps the OS's refusal (a share that dropped, FM-116); the refusal is raised outside the handler (FM-98)."""
    camera = _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)

    def dropped(run_dir: Path, relative: str) -> Path:
        try:
            raise OSError(errno.EIO, "the share dropped")
        except OSError as exc:
            raise ValueError(f"{relative!r} cannot be resolved") from exc

    monkeypatch.setattr(loop_module, "ON_WINDOWS", True)
    monkeypatch.setattr(loop_module, "resolve_in_run", dropped)

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"))

    assert refused.reason == (
        "the run folder cannot be read (the share dropped): check the disk or the "
        "network share, then run plate-walls again"
    )
    assert camera.snaps == 0


def test_a_frames_folder_that_leads_out_of_the_run_folder_is_refused_with_a_remedy(
    fake_microscope: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``resolve_in_run`` refuses a link that leads outside the run folder with no OS error behind it: the refusal is still raised, names the folder and the remedy, and keeps the run folder's path and the file nobody typed out of the result (FM-50)."""
    camera = _on_fake(fake_microscope)
    stage = _Stage(fake_microscope.require(XYStage))
    fake_microscope.override(XYStage, stage)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)

    def escaping(run_dir: Path, relative: str) -> Path:
        raise ValueError(f"{relative!r} leads outside the run folder {run_dir}")

    monkeypatch.setattr(loop_module, "ON_WINDOWS", True)
    monkeypatch.setattr(loop_module, "resolve_in_run", escaping)

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"))

    assert re.fullmatch(
        r"plate-walls/[0-9a-f]{12} cannot be used inside the run folder \(a link that "
        r"leads outside it is the usual cause\): move the run document to a folder "
        r"with no such link, or give save_frames=false, then run plate-walls again",
        refused.reason,
    )
    assert str(tmp_path) not in refused.reason
    assert stage.moves == 0
    assert camera.snaps == 0


@pytest.mark.parametrize("scenario", ["registered", "lost", "no wall"])
def test_every_file_a_run_writes_is_a_name_the_check_knows(
    fake_microscope: Microscope, tmp_path: Path, scenario: str
) -> None:
    """The names the check measures are the names the writes use: a found wall's frame, the frames that saw a wall and lost it, and the frames of a walk that found none."""

    def spoil(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        blank = (scenario == "lost" and snap == 2) or scenario == "no wall"
        return np.full_like(frame, 2000) if blank else frame

    _on_fake(fake_microscope, spoil=spoil)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    a1 = _truth("A1")
    refs = (WellRef(well="A1", x_um=a1[0], y_um=a1[1]), _refs("H12")[0])
    expected = {
        "registered": {
            f"{well}_{side}.tif" for well in ("A1", "H12") for side in SIDES
        },
        "lost": {"A1_+X_seen.tif", "A1_+X_lost.tif"},
        "no wall": {f"A1_+X_walk{k}.tif" for k in range(1, 8)},
    }[scenario]
    if scenario == "registered":
        _result(_run(fake_microscope, run_doc, refs))
    else:
        _refused(fake_microscope, run_doc, refs)

    written = {p.name for p in _kept_folder(tmp_path).iterdir()}

    assert written == expected
    assert written <= set(frame_names("A1")) | set(frame_names("H12"))


def test_the_soft_limits_of_the_layer_refuse_a_move_and_name_it(
    open_limited: Callable[..., Microscope], tmp_path: Path
) -> None:
    """The demo has none, so the stand is opened with them: the layer's own refusal reaches the plugin."""
    stand = open_limited(((-500.0, 500.0), (-500.0, 500.0)))
    stand.core.setProperty("XY", "Velocity", "100000")
    sample = _plate()
    camera = _Camera(stand, sample)
    stand.override(Camera, camera)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, stand)
    # A2 is where the plate's pitch puts it (9000 µm from A1): a recorded distance that
    # the plate does not have is refused first (m3 §17.11 D2).
    refs = (
        WellRef(well="A1", x_um=0.0, y_um=0.0),
        WellRef(well="A2", x_um=9000.0, y_um=0.0),
    )

    refused = _refused(stand, run_doc, refs)

    # The check before anything moves is the same test the layer makes: the
    # search of A1 reaches +4800 µm in x (3200 and the search's 1600), past 500.
    assert refused.reason == (
        "A1's +X wall would be looked for at (4800.0, 0.0) µm (the far end of its "
        "search of 1600 µm, 4800 µm out of the recorded centre), outside the "
        "stage's soft limits"
    )
    assert camera.snaps == 0


def test_walls_that_make_no_circle_are_refused_and_named(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """The X walls are seen 90 µm further out than they are and the Y walls 90 µm further in: four arcs and no circle."""
    sample = _plate()
    camera: _Camera | None = None
    #: Where each centred frame is really rendered, from where the stage is:
    #: A1 is recorded exactly, so each side's walk ends at its first frame and
    #: the centred frame is the second, snaps 2 (+X), 4 (+Y), 6 (-X) and 8 (-Y).
    #: The frame rendered 90 µm in from the wall shows it 90 µm further out of
    #: the stage's position than it is; rendered 90 µm out, 90 µm further in.
    shifts = {2: (-90.0, 0.0), 4: (0.0, 90.0), 6: (90.0, 0.0), 8: (0.0, -90.0)}

    def oval(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        if snap not in shifts:
            return frame
        assert camera is not None
        x, y = camera.positions[-1]
        dx, dy = shifts[snap]
        return sample.render(
            x + dx,
            y + dy,
            0.0,
            shape=SHAPE,
            pixel_size_um=PIXEL_UM,
            camera_rotation_deg=CAMERA_DEG,
            mirrored=MIRRORED,
        )

    camera = _on_fake(fake_microscope, sample, spoil=oval)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    truth = _truth("A1")
    refs = (WellRef(well="A1", x_um=truth[0], y_um=truth[1]), _refs("H12")[0])

    refused = _refused(fake_microscope, run_doc, refs)

    # Four tight arcs that no circle passes through: the trim of the fit keeps
    # none of them, which is the fit's own refusal (the oval is 90 µm from the
    # circle, and the MAD of the points is a fraction of a µm).
    assert refused.reason.startswith("A1's walls do not fit a circle: only 0 of ")
    assert refused.reason.endswith(" points lie near a circle")
    assert camera.snaps == 8


def test_a_circle_that_does_not_hold_is_refused_by_its_rms_and_named(
    fake_microscope: Microscope,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A bound of 0.02 µm on the circle's rms: the well's own pixel noise is over it, and the first well is refused."""
    _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    monkeypatch.setattr("smc.plugins.plate_walls.loop.MAX_RMS_FRACTION", 0.02 / 3200)

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"))

    assert refused.reason.startswith("A1's wall points lie ")
    rms = float(refused.reason.split("lie ")[1].split(" µm")[0])
    assert 0.02 < rms < 3.0
    assert (
        " µm from a circle on average, more than 0.02 µm: a frame may show something "
        "else than the wall (a bubble, a scratch, a label); look at its frames, "
        "imaged at +X ("
    ) in refused.reason
    assert refused.reason.endswith(" µm")


def test_a_turret_at_an_empty_position_is_no_objective(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """FM-125: the label ``""`` is no objective, and is not one called nothing that a calibration can be of."""
    camera = _on_fake(fake_microscope)
    stage = _Stage(fake_microscope.require(XYStage))
    fake_microscope.override(XYStage, stage)
    fake_microscope.override(ObjectiveTurret, _EmptyTurret())
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope, objective="")

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"))

    assert refused.reason == (
        "no objective is in place: the turret is at an empty position; turn it to "
        "an objective and run camera-calibration there"
    )
    assert stage.moves == 0
    assert camera.snaps == 0


def test_a_plate_turned_the_other_way_is_refused_by_the_rotation_bound(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """The Ti2-E's open question (#327): columns towards -X fit a rotation near 180°, which is refused.

    The wells are imaged as they are: the walls are found and the centres fitted.
    It is the plate that is refused, with the fit's own words, and the stage is
    left in the last well. The words say that the plate lies turned, or two wells
    are swapped (m3 §24.4 (1)).
    """
    sample = _plate(rotation_deg=179.0)
    camera = _on_fake(fake_microscope, sample)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12", plate_deg=179.0))

    assert refused.reason == (
        "the fit turns the plate by 179.0°: it lies turned 180° from the declared "
        "orientation (not-turned), or two reference wells are swapped; if A1 is at "
        "the other corner, declare orientation=turned-180, else check the well names"
        + LAYOUT_CLAUSE
    )
    assert _here(fake_microscope) == pytest.approx(camera.positions[-1], abs=0.1)
    assert _stored(run_doc).status is StageStatus.failed


def test_a_plate_declared_turned_is_registered_from_its_walls(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """The same plate declared ``turned-180``: registered, its wells named from the plate (m3 §24 D3)."""
    _on_fake(fake_microscope, _plate(rotation_deg=179.0))
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)

    result = _result(
        _run(
            fake_microscope,
            run_doc,
            _refs("A1", "H12", plate_deg=179.0),
            orientation="turned-180",
        )
    )

    assert result.orientation == "turned-180"
    assert result.rotation_deg == pytest.approx(179.0, abs=0.1)
    assert [r.well for r in result.refs] == ["A1", "H12"]
    assert result.walls is not None
    assert [w.well for w in result.walls.wells] == ["A1", "H12"]
    assert result.well_center_um("H12") == pytest.approx(
        _truth("H12", rotation_deg=179.0), abs=5.0
    )


def test_a_narrower_search_is_the_one_used_and_reported(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)

    result = _result(
        _run(fake_microscope, run_doc, _refs("A1", "H12"), search_um=500.0)
    )

    assert result.walls is not None
    assert result.walls.search_um == 500.0
    for ref in result.refs:
        assert math.dist((ref.x_um, ref.y_um), _truth(ref.well)) < 1.0


def test_a_settle_time_is_waited_after_every_frames_move(
    fake_microscope: Microscope,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    camera = _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    waited: list[float] = []
    monkeypatch.setattr(RunContext, "wait_s", lambda _self, s: waited.append(s))

    _result(_run(fake_microscope, run_doc, _refs("A1", "H12"), settle_ms=250.0))

    # One wait before each frame, of the parameter in seconds.
    assert waited == [0.25] * camera.snaps


def test_the_warning_survives_a_stage_that_cannot_be_read(
    fake_microscope: Microscope,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A read that fails must not hide the error on its way: the stop is raised, and the line says the position is unknown."""
    _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    stage = _Stage(
        fake_microscope.require(XYStage),
        raises={3: MotionStoppedError("xy_stage XY")},
        unreadable_after_fault=True,
    )
    fake_microscope.override(XYStage, stage)

    with (
        caplog.at_level(logging.WARNING, logger=LOGGER),
        pytest.raises(MotionStoppedError),
    ):
        _run(fake_microscope, run_doc, _refs("A1", "H12"))

    (line,) = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert line.startswith(
        "plate-walls stopped at A1's +X wall: the stage is left at an unknown position"
    )


# ------------------------------------------- the operator's parameters reach the code


def test_a_search_narrower_than_the_error_finds_no_wall_and_says_so(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """A1 is recorded 300 µm off and the search is 200: its walk is 3 frames (the nominal wall and a step either side), and the wall is not in one of them."""
    camera = _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)

    refused = _refused(fake_microscope, run_doc, _refs("A1", "H12"), search_um=200.0)

    folder = _kept_folder(tmp_path)
    nominal = _predicate_of(folder / "A1_+X_walk1.tif")
    assert refused.reason == (
        "no wall found on A1's +X side in 3 frames, from 3000 to 3400 µm out of the "
        "recorded centre (300.0, -200.0) µm; +X is the first side walked, so no "
        f"wall of A1 was seen; the frame at the nominal wall {nominal}; 3 of its 3 "
        f"frames are kept in plate-walls/{folder.name}/ as A1_+X_walk*.tif: "
        f"{_hint('A1')}"
    )
    assert sorted(p.name for p in folder.iterdir()) == [
        f"A1_+X_walk{k}.tif" for k in (1, 2, 3)
    ]
    assert camera.snaps == 3


def test_a_wall_seen_beyond_the_search_in_the_centred_frame_is_lost(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """The centred frame shows the wall 90 µm further out than the walk's did, and the search is 60: it is not the wall that was found."""
    sample = _plate()
    camera: _Camera | None = None

    def further_out(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
        # A1 is recorded exactly and the search (60 µm) is under a step, so the walk
        # is its first frame alone and the centred frame is snap 2: rendered 90 µm
        # in from the wall, which then appears 90 µm further out of the stage's
        # position than it is.
        if snap != 2:
            return frame
        assert camera is not None
        x, y = camera.positions[-1]
        return sample.render(
            x - 90.0,
            y,
            0.0,
            shape=SHAPE,
            pixel_size_um=PIXEL_UM,
            camera_rotation_deg=CAMERA_DEG,
            mirrored=MIRRORED,
        )

    camera = _on_fake(fake_microscope, sample, spoil=further_out)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    truth = _truth("A1")
    refs = (WellRef(well="A1", x_um=truth[0], y_um=truth[1]), _refs("H12")[0])

    refused = _refused(fake_microscope, run_doc, refs, search_um=60.0)

    x, y = camera.positions[1]
    folder = _kept_folder(tmp_path)
    prefix = (
        f"the wall of A1's +X side was lost in the frame centred on it at "
        f"({x:.1f}, {y:.1f}) µm: the walk saw it "
    )
    middle = " µm out of the recorded centre, and the centred frame shows it "
    rest = (
        " µm out, outside the search of 3140 to 3260 µm; both are kept in "
        f"plate-walls/{folder.name}/ as A1_+X_seen.tif and A1_+X_lost.tif{LOST_END}"
    )
    found = re.fullmatch(
        re.escape(prefix) + r"(\d+)" + re.escape(middle) + r"(\d+)" + re.escape(rest),
        refused.reason,
    )
    assert found is not None, refused.reason
    # The walk saw the wall at the nominal radius; the centred frame, 90 µm further.
    assert int(found[1]) == pytest.approx(RADIUS_UM, abs=8.0)
    assert int(found[2]) == pytest.approx(RADIUS_UM + 90.0, abs=8.0)
    assert camera.snaps == 2


def test_the_residual_bound_is_the_parameter_and_the_residual_is_the_worst_well(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """A plate of pitch 9.03 mm fitted as 9.0, three wells: 231 µm from where the others put it (§17.1), over 150 and under 300."""
    _on_fake(fake_microscope, _plate(pitch_um=9030.0))
    refs = _refs("A1", "A12", "H1", pitch_um=9030.0)
    below = tmp_path / "below.json"
    _seed(below, fake_microscope)

    refused = _refused(fake_microscope, below, refs, max_residual_um=150.0)

    assert refused.reason.endswith(
        " µm from where the other wells put it (bound 150 µm): record it again, "
        "or check the plate type" + LAYOUT_CLAUSE
    )
    shown = float(refused.reason.split(" is ")[1].split(" µm")[0])
    assert shown == pytest.approx(231.0, abs=6.0)

    above = tmp_path / "above.json"
    _seed(above, fake_microscope)

    result = _result(_run(fake_microscope, above, refs, max_residual_um=300.0))

    # The worst of the three, 231 µm, is what the result holds, and the scale
    # error is the 0.33 % of the plate's pitch, under the tolerance of 2 %.
    assert result.residual_um == pytest.approx(231.0, abs=6.0)
    assert result.scale_error == pytest.approx(0.0033, abs=3e-4)


def test_a_wider_rotation_bound_registers_a_plate_turned_30_degrees(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """The default bound is 10°; a plate really turned by 30° is registered when the operator says so (up to 45°)."""
    _on_fake(fake_microscope, _plate(rotation_deg=30.0))
    refs = _refs("A1", "H12", plate_deg=30.0)
    narrow = tmp_path / "narrow.json"
    _seed(narrow, fake_microscope)

    refused = _refused(fake_microscope, narrow, refs)

    assert refused.reason == (
        "the fit turns the plate by 30.0°, beyond ±10°: a reference well is "
        "misidentified (two references the same distance apart fit either way)"
        + LAYOUT_CLAUSE
    )

    wide = tmp_path / "wide.json"
    _seed(wide, fake_microscope)

    result = _result(_run(fake_microscope, wide, refs, max_rotation_deg=45.0))

    assert result.rotation_deg == pytest.approx(30.0, abs=0.01)


def test_a_well_a_little_smaller_than_the_plate_says_is_measured_and_reported(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """Wells of 6.0 mm on a plate that is called 6.4: 6.25 % under, which the tolerance of 10 % accepts."""
    sample = PlateSample(
        useq.WellPlate(
            name="small-wells",
            rows=8,
            columns=12,
            well_spacing=(9.0, 9.0),
            well_size=(6.0, 6.0),
            circular_wells=True,
        ),
        (0.0, 0.0),
        PLATE_DEG,
        seed=11,
    )
    _on_fake(fake_microscope, sample)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    refs = tuple(
        WellRef(well=well, x_um=_truth(well)[0], y_um=_truth(well)[1])
        for well in ("A1", "H12")
    )

    result = _result(_run(fake_microscope, run_doc, refs))

    assert result.walls is not None
    for fitted in result.walls.wells:
        assert fitted.diameter_um == pytest.approx(6000.0, abs=2.0)
        # The diameter over the plate's, minus 1: under, so negative.
        assert fitted.size_error == pytest.approx(6000.0 / 6400.0 - 1.0, abs=1e-3)
        assert math.dist(fitted.center_xy_um, _truth(fitted.well)) < 1.0


def test_the_start_is_read_after_the_stage_has_arrived(
    fake_microscope: Microscope,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """FM-85: a stage still on its way from an earlier move reads a fraction of it; the start is read after ``wait()``."""
    stop = threading.Event()
    _on_fake(
        fake_microscope,
        before=lambda n: stop.set() if n == 3 else None,
    )
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    stage = _Stage(fake_microscope.require(XYStage), travelling=(12345.0, -6789.0))
    fake_microscope.override(XYStage, stage)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        record = _run(fake_microscope, run_doc, _refs("A1", "H12"), stop=stop)

    assert record.status is StageStatus.stopped
    (line,) = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert line.endswith("not returned to (0.0, 0.0) µm where it started")


# ------------------------- PFS across a well's wall: the switch-off (m3 §5.7, #478)

AUTOFOCUS_OFF_LINE = (
    "the autofocus was switched off before anything moved, so that no lock crossed "
    "a well's wall: engage it again on the sample"
)
AUTOFOCUS_OFF_WARNING = (
    "plate-walls: the autofocus was switched off before anything moved, so that no "
    "lock crosses a well's wall (m2 §12.2 D2): engage it again after the run"
)
#: What a registration of two wells says today, with an autofocus that is off.
TODAY_ASSUMED = (
    "the stage reports no soft limits, so the frames' moves were not checked "
    "against any travel",
    "two wells: the residual checks their distance only; a third well checks the fit",
    LAYOUT_LINE,
)


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    """The plugin's own warnings: ``override`` warns too, on the layer's logger."""
    return [
        r.getMessage()
        for r in caplog.records
        if r.levelno >= logging.WARNING and r.name == LOGGER
    ]


def test_plate_walls_switches_an_engaged_autofocus_off_before_anything_moves_and_says_so_first(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    af = RecordingAutofocus(engaged=True)
    stand.override(Autofocus, af)

    with caplog.at_level(logging.WARNING, logger="smc"):
        result = _result(_run(stand, run_doc, _refs("A1", "H12")))

    # The whole list: one switch-off for the run, however many walls and wells.
    assert af.calls == ["is_engaged", "disengage", "is_engaged"]
    assert af.engaged is False
    assert result.assumed == (AUTOFOCUS_OFF_LINE, *TODAY_ASSUMED)
    assert _warnings(caplog) == [AUTOFOCUS_OFF_WARNING]


def test_plate_walls_switches_the_autofocus_off_before_its_first_move(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The order: the switch-off and its read back, then the first move of the walk."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    af = RecordingAutofocus(engaged=True)
    stand.override(Autofocus, af)
    stage = stand.require(XYStage)
    real_move = stage.move_to_um

    def move(x_um: float, y_um: float) -> XY:
        af.calls.append("move_to_um")
        return real_move(x_um, y_um)

    monkeypatch.setattr(stage, "move_to_um", move)

    _result(_run(stand, run_doc, _refs("A1", "H12")))

    assert af.calls[:4] == ["is_engaged", "disengage", "is_engaged", "move_to_um"]
    assert af.calls.count("disengage") == 1


def test_plate_walls_leaves_an_autofocus_that_is_off_alone(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    af = RecordingAutofocus(engaged=False)
    stand.override(Autofocus, af)

    with caplog.at_level(logging.WARNING, logger="smc"):
        result = _result(_run(stand, run_doc, _refs("A1", "H12")))

    assert af.calls == ["is_engaged"]
    assert result.assumed == TODAY_ASSUMED
    assert _warnings(caplog) == []


def test_plate_walls_switches_a_searching_autofocus_off_too(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """PFS on and searching drives Z the moment it finds its reference (m2 §12.11 D9)."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    af = RecordingAutofocus(engaged=True, locked=False)
    stand.override(Autofocus, af)

    result = _result(_run(stand, run_doc, _refs("A1", "H12")))

    assert af.calls == ["is_engaged", "disengage", "is_engaged"]
    assert result.assumed[0] == AUTOFOCUS_OFF_LINE


def test_a_stop_before_plate_walls_moves_keeps_the_autofocus_on(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    af = RecordingAutofocus(engaged=True)
    stand.override(Autofocus, af)
    before = _here(stand)
    stop = threading.Event()
    stop.set()

    with caplog.at_level(logging.WARNING, logger="smc"):
        record = _run(stand, run_doc, _refs("A1", "H12"), stop=stop)

    assert record.status is StageStatus.stopped
    # Nothing moved: no warning says where the stage was left.
    assert _warnings(caplog) == []
    assert "disengage" not in af.calls
    assert af.engaged is True
    assert _here(stand) == before
    assert camera.snaps == 0


_NOT_SWITCHED_OFF = (
    "the autofocus could not be switched off before anything moved ({cause}): "
    "nothing moved, and PFS may still be on: switch it off at the stand, then run "
    "plate-walls again"
)
_STILL_ON = (
    "the autofocus still reads on after it was switched off: nothing moved: switch "
    "it off at the stand, then run plate-walls again"
)


@pytest.mark.parametrize(
    ("options", "reason", "calls"),
    [
        (
            {"fails": "disengage"},
            _NOT_SWITCHED_OFF.format(cause="CoreError: disengage failed on the fake"),
            ["is_engaged", "disengage"],
        ),
        (
            {"fails": "is_engaged"},
            _NOT_SWITCHED_OFF.format(cause="CoreError: is_engaged failed on the fake"),
            ["is_engaged"],
        ),
        (
            {"read_fails_after_off": True},
            _NOT_SWITCHED_OFF.format(
                cause="CoreError: is_engaged failed on the fake after the switch-off"
            ),
            ["is_engaged", "disengage", "is_engaged"],
        ),
        ({"stays_on": True}, _STILL_ON, ["is_engaged", "disengage", "is_engaged"]),
    ],
    ids=["disengage-raises", "read-raises", "read-back-raises", "still-on"],
)
def test_a_switch_off_that_fails_ends_plate_walls_before_anything_moves(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    options: dict[str, Any],
    reason: str,
    calls: list[str],
) -> None:
    """Unknown counts as on (FM-19): the run fails with §5.7's text whole, and nothing moved."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    af = RecordingAutofocus(engaged=True, **options)
    stand.override(Autofocus, af)
    before = _here(stand)

    with caplog.at_level(logging.WARNING, logger="smc"):
        refused = _refused(stand, run_doc, _refs("A1", "H12"))

    assert refused.reason == reason
    # Raised outside the `try` that says where the stage was left: nothing moved,
    # so no "stopped at ... the stage is left at" warning, and no "switched off" one.
    assert _warnings(caplog) == []
    assert af.calls == calls
    assert _here(stand) == before
    assert camera.snaps == 0
    stored = _stored(run_doc)
    assert stored.status is StageStatus.failed
    assert stored.error == f"PluginRunError: plate-walls: {reason}"


def test_a_switch_off_error_of_several_lines_is_said_by_its_first_in_plate_walls(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A vendor's message can run over lines: the run's text keeps one.
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    af = RecordingAutofocus(engaged=True)

    def fails() -> None:
        raise CoreError("PFS did not answer\nError in device PFS: 10")

    monkeypatch.setattr(af, "disengage", fails)
    stand.override(Autofocus, af)

    refused = _refused(stand, run_doc, _refs("A1", "H12"))

    assert refused.reason == _NOT_SWITCHED_OFF.format(
        cause="CoreError: PFS did not answer"
    )


@pytest.mark.parametrize(
    "fault",
    [MicroscopeHaltedError(), MotionStoppedError("the stage was stopped")],
    ids=["halt", "motion-stopped"],
)
def test_a_halt_from_the_switch_off_reaches_the_caller_unchanged_in_plate_walls(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: Exception,
) -> None:
    """A halt or a stop is not a switch-off that failed: it passes first (FM-64)."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    af = RecordingAutofocus(engaged=True)

    def fails() -> None:
        raise fault

    monkeypatch.setattr(af, "disengage", fails)
    stand.override(Autofocus, af)
    before = _here(stand)

    with pytest.raises(type(fault)) as info:
        _run(stand, run_doc, _refs("A1", "H12"))

    assert info.value is fault
    assert _here(stand) == before
    assert camera.snaps == 0


def test_a_halted_stand_switches_the_autofocus_off_and_plate_walls_ends_on_the_halt(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """PFS off is the safe side; the first move then raises the halt (FM-64).

    The stand's stop switches the autofocus off itself; one switched on again
    while halted (at the stand) is what the tool's own switch-off meets.
    """
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    af = RecordingAutofocus(engaged=True)
    stand.override(Autofocus, af)
    before = _here(stand)
    stand.stop()
    assert af.engaged is False  # the stop's own switch-off
    af.engaged = True
    af.calls.clear()
    try:
        with pytest.raises(MicroscopeHaltedError):
            _run(stand, run_doc, _refs("A1", "H12"))
    finally:
        stand.resume()

    assert af.calls == ["is_engaged", "disengage", "is_engaged"]
    assert _stored(run_doc).status is StageStatus.failed
    assert _here(stand) == before
    assert camera.snaps == 0


def test_plate_walls_on_a_stand_without_an_autofocus_switches_nothing_off(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stand with no PFS: no call, no line, no warning, and the run is as it was."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    real_get = stand.get
    monkeypatch.setattr(
        stand, "get", lambda wanted: None if wanted is Autofocus else real_get(wanted)
    )

    with caplog.at_level(logging.WARNING, logger="smc"):
        result = _result(_run(stand, run_doc, _refs("A1", "H12")))

    assert result.assumed == TODAY_ASSUMED
    assert _warnings(caplog) == []


# ------------------- A failure after the switch-off says PFS was switched off (#497)

#: What a failure after the switch-off ends with (m3 §5.7 D3): the page's strip
#: shows the reason, and the switch-off's WARNING is only in the log.
AUTOFOCUS_LEFT_OFF = (
    "; the autofocus was switched off before anything moved and was not engaged "
    "again: engage it again on the sample"
)


def _a_walk_that_fails(
    kind: str, stand: Microscope, tmp_path: Path
) -> tuple[Path, tuple[WellRef, ...], dict[str, Any], str, str]:
    """A run on the fake stand that ends in a refusal after its first frame, and what its reason starts and ends with.

    The three come from three places of the run: the loop's move (the layer
    refuses the third), the loop's search (the frame centred on the wall is
    blank), and the plugin's fit (a plate of another pitch). All three are
    ``PluginRunError``s raised inside the ``try`` whose handler says where the
    stage was left.
    """
    run_doc = tmp_path / "run.json"
    refs = _refs("A1", "H12")
    if kind == "move":
        _on_fake(stand)
        _seed(run_doc, stand)
        refusal = SafetyRefusedError("the target is outside the soft limits")
        stand.override(XYStage, _Stage(stand.require(XYStage), raises={3: refusal}))
        x, y = refs[0].x_um + RADIUS_UM - STEP_UM, refs[0].y_um
        whole = (
            f"A1's +X wall: the move to ({x:.1f}, {y:.1f}) µm was refused: the "
            "target is outside the soft limits"
        )
        return run_doc, refs, {}, whole, whole
    if kind == "wall":

        def blank(snap: int, frame: npt.NDArray[np.uint16]) -> npt.NDArray[Any]:
            return np.full_like(frame, 2000) if snap == 2 else frame

        _on_fake(stand, spoil=blank)
        _seed(run_doc, stand)
        truth = _truth("A1")
        exact = (
            WellRef(well="A1", x_um=truth[0], y_um=truth[1]),
            _refs("H12")[0],
        )
        return (
            run_doc,
            exact,
            {},
            "the wall of A1's +X side was lost in the frame centred on it at (",
            "another well may have none",
        )
    assert kind == "fit"
    _on_fake(stand, _plate(pitch_um=9030.0))
    _seed(run_doc, stand)
    return (
        run_doc,
        _refs("A1", "H12", pitch_um=9030.0),
        {"max_residual_um": 100.0},
        "",
        " µm from where the other wells put it (bound 100 µm): record it again, "
        "or check the plate type" + LAYOUT_CLAUSE,
    )


@pytest.mark.parametrize("kind", ["move", "wall", "fit"])
def test_a_run_that_fails_after_the_autofocus_switch_off_says_so_in_its_reason_in_plate_walls(
    fake_microscope: Microscope,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    kind: str,
) -> None:
    """The reason the page shows ends with the sentence; the refusal's own words stay in front of it."""
    run_doc, refs, params, start, end = _a_walk_that_fails(
        kind, fake_microscope, tmp_path
    )
    af = _engaged(fake_microscope)

    with caplog.at_level(logging.WARNING, logger="smc"):
        refused = _refused(fake_microscope, run_doc, refs, **params)

    assert refused.reason.startswith(start)
    assert refused.reason.endswith(end + AUTOFOCUS_LEFT_OFF)
    assert refused.reason.count(AUTOFOCUS_LEFT_OFF) == 1
    # The record carries it too: the reason, whole, after the plugin's name.
    stored = _stored(run_doc)
    assert stored.status is StageStatus.failed
    assert stored.error == f"PluginRunError: plate-walls: {refused.reason}"
    # D1 is unchanged: switched off once, read back, and nothing engages it (FM-88).
    assert af.calls == ["is_engaged", "disengage", "is_engaged"]
    assert af.engaged is False
    assert AUTOFOCUS_OFF_WARNING in _warnings(caplog)


@pytest.mark.parametrize("kind", ["move", "wall", "fit"])
def test_a_failure_with_the_autofocus_already_off_says_nothing_of_it_in_plate_walls(
    fake_microscope: Microscope, tmp_path: Path, kind: str
) -> None:
    """Nothing was switched off, so there is nothing to say (FM-165: a sentence about this run, not the stand)."""
    run_doc, refs, params, start, end = _a_walk_that_fails(
        kind, fake_microscope, tmp_path
    )
    af = RecordingAutofocus(engaged=False)
    fake_microscope.override(Autofocus, af)

    refused = _refused(fake_microscope, run_doc, refs, **params)

    assert refused.reason.startswith(start)
    assert refused.reason.endswith(end)
    assert "autofocus" not in refused.reason
    assert af.calls == ["is_engaged"]


def test_a_second_run_that_fails_with_the_autofocus_the_first_switched_off_says_nothing_of_it_in_plate_walls(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """The operator fixes the walk and runs again: PFS is off since the first run, which this one did not switch off (FM-165)."""
    run_doc, refs, params, _, end = _a_walk_that_fails("fit", fake_microscope, tmp_path)
    af = _engaged(fake_microscope)

    first = _refused(fake_microscope, run_doc, refs, **params)
    second = _refused(fake_microscope, run_doc, refs, **params)

    assert first.reason.endswith(end + AUTOFOCUS_LEFT_OFF)
    assert second.reason.endswith(end)
    assert "autofocus" not in second.reason
    # One switch-off, by the first run; the second only reads.
    assert af.calls == ["is_engaged", "disengage", "is_engaged", "is_engaged"]


def _a_fault() -> Exception:
    return CoreError("the stage did not answer")


@pytest.mark.parametrize(
    "make_fault",
    [MicroscopeHaltedError, lambda: MotionStoppedError("xy_stage XY"), _a_fault],
    ids=["halt", "motion-stopped", "hardware-error"],
)
def test_a_halt_a_motion_stop_or_a_hardware_error_after_the_switch_off_keeps_its_type_in_plate_walls(
    fake_microscope: Microscope,
    tmp_path: Path,
    make_fault: Callable[[], Exception],
) -> None:
    """FM-64: the CLI's exit code and the page's ``stopped by STOP`` read the type, so the sentence is not theirs."""
    _on_fake(fake_microscope)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    fault = make_fault()
    fake_microscope.override(
        XYStage, _Stage(fake_microscope.require(XYStage), raises={3: fault})
    )
    af = _engaged(fake_microscope)

    with pytest.raises(type(fault)) as info:
        _run(fake_microscope, run_doc, _refs("A1", "H12"))

    assert info.value is fault
    assert AUTOFOCUS_LEFT_OFF not in str(info.value)
    # Switched off, and still not engaged again.
    assert af.engaged is False
    assert "engage" not in af.calls
    assert _stored(run_doc).status is StageStatus.failed


def test_a_stop_after_the_switch_off_ends_stopped_and_not_failed_in_plate_walls(
    fake_microscope: Microscope, tmp_path: Path
) -> None:
    """``StopRequested`` is an outcome of the runner, not a ``PluginRunError``: it is not given the sentence."""
    stop = threading.Event()
    _on_fake(fake_microscope, before=lambda n: stop.set() if n == 3 else None)
    run_doc = tmp_path / "run.json"
    _seed(run_doc, fake_microscope)
    af = _engaged(fake_microscope)

    record = _run(fake_microscope, run_doc, _refs("A1", "H12"), stop=stop)

    assert record.status is StageStatus.stopped
    assert af.engaged is False
    assert "engage" not in af.calls


# ------------------- The Z the registration ran at: the operator's focus (m3 §29, #731)

#: What the registration says when it cannot read Z: a WARNING, never a refusal.
Z_UNREAD_WARNING = (
    "plate-walls could not read Z for the registration's focus ({cause}): a scan at "
    "another objective will not check its start plane against it"
)


class _Z:
    """The stand's focus drive, except that a test makes ``position_um`` misbehave; the others delegate.

    The sample camera reads Z through the stand at every frame, so the drive
    misbehaves only until the camera has taken its first frame: the registration's
    own read comes before it, and ``reads_before_a_frame`` counts that one.
    ``raises`` is raised by such a read, ``reads_as`` replaces what it reads, and
    ``moves`` counts what the run asked of the drive. ``raises_after_a_frame`` is
    raised by the reads the loop makes once a frame was taken (m3 §17.9.4), not by
    the camera's own read inside ``snap``. It implements the seven
    methods of ``ZStage``: ``Microscope.override`` refuses an implementation that
    lacks one (a wrapper that delegates through ``__getattr__`` is refused).
    """

    def __init__(
        self,
        inner: ZStage,
        camera: _Camera,
        *,
        raises: BaseException | None = None,
        reads_as: float | None = None,
        raises_after_a_frame: BaseException | None = None,
        reads_as_after_a_frame: float | None = None,
    ) -> None:
        self._inner = inner
        self._camera = camera
        self._raises = raises
        self._reads_as = reads_as
        self._raises_after_a_frame = raises_after_a_frame
        self._reads_as_after_a_frame = reads_as_after_a_frame
        self.reads_before_a_frame = 0
        self.reads_after_a_frame = 0
        self.moves = 0

    def position_um(self) -> float:
        if self._camera.snaps == 0:
            self.reads_before_a_frame += 1
            if self._raises is not None:
                raise self._raises
            if self._reads_as is not None:
                return self._reads_as
        elif not self._camera.in_snap:
            self.reads_after_a_frame += 1
            if self._raises_after_a_frame is not None:
                raise self._raises_after_a_frame
            if self._reads_as_after_a_frame is not None:
                return self._reads_as_after_a_frame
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
        return self._inner.limits_um()


def test_the_wall_registration_records_the_z_it_ran_at(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """The operator's focus at the registration, for the scan that may use another objective (m3 §29 D2)."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    # The sample's blur grows with |z|: 3.0 µm is 0.3 px, which the walls survive.
    z = _Z(stand.require(ZStage), camera)
    z.move_to_um(3.0)
    z.moves = 0
    stand.override(ZStage, z)

    result = _result(_run(stand, run_doc, _refs("A1", "H12")))

    assert result.focus_z_um == pytest.approx(3.0)
    stored = _stored(run_doc).result
    assert stored is not None
    assert stored["focus_z_um"] == pytest.approx(3.0)
    # Read once, and nothing moved Z (FM-88); no line is added for it.
    assert (z.reads_before_a_frame, z.moves) == (1, 0)
    assert result.assumed == TODAY_ASSUMED


def test_a_registration_that_switched_the_autofocus_off_records_no_z(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """Z is then where PFS held it, not a focus by eye (FM-118, FM-154): none is recorded, and none is read."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    z = _Z(stand.require(ZStage), camera)
    stand.override(ZStage, z)
    af = RecordingAutofocus(engaged=True)
    stand.override(Autofocus, af)

    result = _result(_run(stand, run_doc, _refs("A1", "H12")))

    assert result.focus_z_um is None
    stored = _stored(run_doc).result
    assert stored is not None
    # Left out, not written as null: an older smc reads the plate (FM-107).
    assert "focus_z_um" not in stored
    assert z.reads_before_a_frame == 0
    # The autofocus's calls are as they are without this change.
    assert af.calls == ["is_engaged", "disengage", "is_engaged"]
    assert result.assumed == (AUTOFOCUS_OFF_LINE, *TODAY_ASSUMED)


def test_a_registration_with_an_autofocus_that_is_off_records_the_z(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """An autofocus that was off at the start held nothing: Z is the operator's focus."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    stand.require(ZStage).move_to_um(2.0)
    af = RecordingAutofocus(engaged=False)
    stand.override(Autofocus, af)

    result = _result(_run(stand, run_doc, _refs("A1", "H12")))

    assert result.focus_z_um == pytest.approx(2.0)
    assert af.calls == ["is_engaged"]


@pytest.mark.parametrize(
    ("fault", "reads_as", "cause"),
    [
        (HardwareError("the Z drive cannot be read"), None, None),
        (CoreError("Z did not answer\nsecond line"), None, None),
        (None, math.nan, "Z read nan µm"),
        (None, math.inf, "Z read inf µm"),
    ],
    ids=["hardware-error", "several-lines", "nan", "inf"],
)
def test_a_z_that_cannot_be_read_leaves_the_registration_without_one(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    fault: Exception | None,
    reads_as: float | None,
    cause: str | None,
) -> None:
    """The registration does not need Z: it is a WARNING, once, and the run is ``done`` (FM-104)."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    z = _Z(stand.require(ZStage), camera, raises=fault, reads_as=reads_as)
    stand.override(ZStage, z)

    with caplog.at_level(logging.WARNING, logger="smc"):
        record = _run(stand, run_doc, _refs("A1", "H12"))

    result = _result(record)
    assert result.focus_z_um is None
    stored = _stored(run_doc).result
    assert stored is not None
    assert "focus_z_um" not in stored
    assert result.assumed == TODAY_ASSUMED
    if cause is None:
        assert fault is not None
        first_line = str(fault).splitlines()[0]
        cause = f"{type(fault).__name__}: {first_line}"
    assert _warnings(caplog) == [Z_UNREAD_WARNING.format(cause=cause)]
    assert z.reads_before_a_frame == 1


@pytest.mark.parametrize(
    "fault",
    [MicroscopeHaltedError(), MotionStoppedError("the focus drive was stopped")],
    ids=["halt", "motion-stopped"],
)
def test_a_halt_while_reading_z_ends_plate_walls_on_the_halt(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    fault: Exception,
) -> None:
    """A halt is not a Z that could not be read: it passes unchanged, and nothing moved (FM-64)."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    z = _Z(stand.require(ZStage), camera, raises=fault)
    stand.override(ZStage, z)
    before = _here(stand)

    with pytest.raises(type(fault)) as info:
        _run(stand, run_doc, _refs("A1", "H12"))

    assert info.value is fault
    assert _stored(run_doc).status is StageStatus.failed
    assert _here(stand) == before
    assert camera.snaps == 0
    assert z.moves == 0


def test_a_stand_without_a_focus_drive_records_no_z_and_says_nothing(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No ``ZStage``: there is no Z to record and nothing to warn about."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    real_get = stand.get
    monkeypatch.setattr(
        stand, "get", lambda wanted: None if wanted is ZStage else real_get(wanted)
    )

    with caplog.at_level(logging.WARNING, logger="smc"):
        result = _result(_run(stand, run_doc, _refs("A1", "H12")))

    assert result.focus_z_um is None
    assert result.assumed == TODAY_ASSUMED
    assert _warnings(caplog) == []


# ------------------------------------- the Z of each wall frame (m3 §17.9.4, #837)

#: What the loop says of a frame whose Z it could not read: a WARNING, never a refusal.
FRAME_Z_UNREAD_WARNING = (
    "plate-walls could not read Z for the frame at {where} ({cause}): "
    "its z_um is not recorded"
)


def _wall_frames(result: PlateResult) -> list[Any]:
    """Every wall record of the plate, in the order the wells and their sides were measured."""
    assert result.walls is not None
    return [wall for fit in result.walls.wells for wall in fit.walls]


def _stored_walls(stored: dict[str, Any]) -> list[dict[str, Any]]:
    """The same records as the run document keeps them: plain dicts, a key left out when it holds nothing."""
    return [wall for fit in stored["walls"]["wells"] for wall in fit["walls"]]


def test_each_wall_frame_records_the_z_it_was_taken_at(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """The drive's readback right after each frame, in the record and in the saved frame (m3 §17.9.4)."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    # The sample's blur grows with |z|: 3.0 µm is 0.3 px, which the walls survive.
    z = _Z(stand.require(ZStage), camera)
    z.move_to_um(3.0)
    z.moves = 0
    stand.override(ZStage, z)

    result = _result(_run(stand, run_doc, _refs("A1", "H12")))

    frames = _wall_frames(result)
    assert len(frames) == 8
    assert [wall.z_um for wall in frames] == pytest.approx([3.0] * 8)
    stored = _stored(run_doc).result
    assert stored is not None
    assert [wall["z_um"] for wall in _stored_walls(stored)] == pytest.approx([3.0] * 8)
    assert result.walls is not None
    assert result.walls.folder is not None
    for wall in frames:
        _, meta = _read_frame(tmp_path / result.walls.folder / wall.file)
        assert meta["z_um"] == pytest.approx(3.0)
    # The registration's own read comes before the first frame, as it did, and
    # each frame is read once after it; nothing moved Z (FM-88).
    assert (z.reads_before_a_frame, z.moves) == (1, 0)
    assert z.reads_after_a_frame == camera.snaps


def test_a_wall_frame_whose_z_cannot_be_read_is_recorded_without_it(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Z is not what a wall is found by: a WARNING per frame, the run is ``done``, and the record is as before #837."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    z = _Z(
        stand.require(ZStage),
        camera,
        raises_after_a_frame=HardwareError("drive asleep"),
    )
    z.move_to_um(3.0)
    stand.override(ZStage, z)

    with caplog.at_level(logging.WARNING, logger="smc"):
        record = _run(stand, run_doc, _refs("A1", "H12"))

    result = _result(record)
    # The registration's focus is read before the first frame: it is still there.
    assert result.focus_z_um == pytest.approx(3.0)
    frames = _wall_frames(result)
    assert [wall.z_um for wall in frames] == [None] * 8
    stored = _stored(run_doc).result
    assert stored is not None
    assert all("z_um" not in wall for wall in _stored_walls(stored))
    assert result.walls is not None
    assert result.walls.folder is not None
    for wall in frames:
        _, meta = _read_frame(tmp_path / result.walls.folder / wall.file)
        assert "z_um" in meta
        assert meta["z_um"] is None
    warnings = _warnings(caplog)
    assert warnings[0] == FRAME_Z_UNREAD_WARNING.format(
        where="A1's +X wall", cause="HardwareError: drive asleep"
    )
    # Once per frame, and for no other reason.
    assert len(warnings) == camera.snaps
    assert all(" could not read Z for the frame at " in line for line in warnings)


@pytest.mark.parametrize(
    ("reads", "cause"),
    [(math.nan, "Z read nan µm"), (math.inf, "Z read inf µm")],
    ids=["nan", "inf"],
)
def test_a_z_that_is_not_a_number_after_a_frame_is_not_recorded_either(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    reads: float,
    cause: str,
) -> None:
    """A nan in a record would be written as ``NaN``, and the slot refuses it (FM-32): unknown is ``None``."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    z = _Z(stand.require(ZStage), camera, reads_as_after_a_frame=reads)
    stand.override(ZStage, z)

    with caplog.at_level(logging.WARNING, logger="smc"):
        result = _result(_run(stand, run_doc, _refs("A1", "H12")))

    assert [wall.z_um for wall in _wall_frames(result)] == [None] * 8
    assert _warnings(caplog)[0] == FRAME_Z_UNREAD_WARNING.format(
        where="A1's +X wall", cause=cause
    )


@pytest.mark.parametrize(
    "fault",
    [MicroscopeHaltedError(), MotionStoppedError("the focus drive was stopped")],
    ids=["halt", "motion-stopped"],
)
def test_a_halt_in_a_wall_frames_z_read_passes(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    fault: Exception,
) -> None:
    """A halt or a motion stop is not a Z that could not be read: it ends the run as what it is (FM-64), with the stage's place said."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    z = _Z(stand.require(ZStage), camera, raises_after_a_frame=fault)
    stand.override(ZStage, z)

    with (
        caplog.at_level(logging.WARNING, logger="smc"),
        pytest.raises(type(fault)) as info,
    ):
        _run(stand, run_doc, _refs("A1", "H12"))

    assert info.value is fault
    assert _stored(run_doc).status is StageStatus.failed
    # The first frame was taken, and its Z read raised: nothing else was.
    assert camera.snaps == 1
    (line,) = _warnings(caplog)
    assert line.startswith(
        "plate-walls stopped at A1's +X wall: the stage is left at ("
    )


def test_a_stand_without_a_focus_drive_saves_its_wall_frames_without_a_z(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No ``ZStage``: no Z to read and nothing to warn about, in the record and in each saved frame."""
    stand, camera = _on_demo(demo_microscope_with_sample)
    run_doc = tmp_path / "run.json"
    _calibrate(stand, camera, run_doc)
    real_get = stand.get
    monkeypatch.setattr(
        stand, "get", lambda wanted: None if wanted is ZStage else real_get(wanted)
    )

    with caplog.at_level(logging.WARNING, logger="smc"):
        result = _result(_run(stand, run_doc, _refs("A1", "H12")))

    assert [wall.z_um for wall in _wall_frames(result)] == [None] * 8
    stored = _stored(run_doc).result
    assert stored is not None
    assert all("z_um" not in wall for wall in _stored_walls(stored))
    assert result.walls is not None
    assert result.walls.folder is not None
    for wall in _wall_frames(result):
        _, meta = _read_frame(tmp_path / result.walls.folder / wall.file)
        assert meta["z_um"] is None
    assert _warnings(caplog) == []
