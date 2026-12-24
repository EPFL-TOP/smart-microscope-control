"""``objective-shift`` on the demo-sample stand: a declared shift between the 10X and the 40X, recovered from two wall edges per well (m3 §34, #924).

The stand is ``profiles/demo-sample.toml`` with its ``[sample]`` turned as m3 §34.1 turned
it: the camera turned -0.93° (the Ti2-E's), the plate 1.2°, and a shift on both objectives
(10X ``(5.0, -2.5)``, 40X ``(21.0, -42.5)``) under which a feature is centred at its position
plus the shift (m3 §20.8). The shift to recover is written out as their difference, ``(16.0,
-40.0)``, never read from the code (FM-124, FM-203). The demo's 40X frame is 128 µm wide
(0.25 µm/px, 512 px), so a shift of -90 µm across the top edge is beyond half of it and the
40X must walk.

A module fixture builds the documents once, through ``run_plugin``: ``camera-calibration``
under the 40X into a document of its own, and ``camera-calibration`` and ``plate-walls`` (A1,
H12 and A12, recorded 300 µm off) under the 10X into ``run.json``. Each test copies
``run.json`` and opens a stand of its own, its stage fast enough to walk.

The doubles write out every method of the capability they stand for: the protocol check
refuses a ``__getattr__`` delegate (m3 §20.1).
"""

from __future__ import annotations

import logging
import math
import shutil
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import numpy as np
import numpy.typing as npt
import pytest
from skimage import morphology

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
from smc.hardware.profile import (
    ObjectiveOffsetEntry,
    ObjectivesSection,
    Profile,
    SampleSection,
)
from smc.plugins import PluginRunError, RunContext, load, run_plugin
from smc.plugins.camera_calibration.plugin import (
    CameraCalibrationParams,
    CameraCalibrationPlugin,
)
from smc.plugins.objective_shift import plugin as shift_module
from smc.plugins.objective_shift.plugin import (
    RUN_DOCUMENT,
    ObjectiveShiftParams,
    ObjectiveShiftPlugin,
)
from smc.plugins.plate_walls import loop as loop_module
from smc.plugins.plate_walls.algorithm import STEP_FRACTION, walk_offsets_um
from smc.plugins.plate_walls.loop import AUTOFOCUS_OFF_LINE, WallWalk, wall_here
from smc.plugins.plate_walls.plugin import PlateWallsParams, PlateWallsPlugin
from smc.plugins.slots import (
    CameraCalibration,
    ObjectiveShiftResult,
    PlateResult,
    WellRef,
)
from smc.run import RunDocument, StageRecord, StageStatus

pytestmark = [pytest.mark.demo, pytest.mark.filterwarnings("error::RuntimeWarning")]

DEMO_SAMPLE = Path(__file__).resolve().parents[1] / "profiles" / "demo-sample.toml"
TEN = "Nikon 10X S Fluor"
FORTY = "Nikon 40X Plan Fluor ELWD"
#: The demo turret's third label: neither objective of the run.
THIRD = "Objective-2"
PLATE_DEG = 1.2
CAMERA_DEG = -0.93
TEN_SHIFT = (5.0, -2.5)
FORTY_SHIFT = (21.0, -42.5)
#: The 40X's shift from the 10X, written out: (21.0 - 5.0, -42.5 + 2.5).
EXPECTED = (16.0, -40.0)
A1_UM = (-49_500.0, 31_500.0)
PITCH_UM = 9000.0
INDEX = {"A1": (0, 0), "H12": (11, 7), "A12": (11, 0)}
ROUGH_UM = {"A1": (300.0, -200.0), "H12": (-250.0, 150.0), "A12": (-100.0, 200.0)}
WELLS = ("B2", "C3")
#: Between B2's centre (x about -40 500) and C3's (about -31 500): a double tells them apart.
BETWEEN_B2_AND_C3_X_UM = -36_000.0
#: 8 µm at the demo 40X's 0.25 µm/px.
OFF_PX = 32
LOGGER = "smc.plugins.objective-shift"
NAME = "objective-shift"


def _truth(well: str) -> tuple[float, float]:
    col, row = INDEX[well]
    angle = math.radians(PLATE_DEG)
    dx, dy = col * PITCH_UM, -row * PITCH_UM
    return (
        A1_UM[0] + math.cos(angle) * dx - math.sin(angle) * dy,
        A1_UM[1] + math.sin(angle) * dx + math.cos(angle) * dy,
    )


def _profile(
    forty: tuple[float, float] = FORTY_SHIFT,
    objectives: ObjectivesSection | None = None,
) -> Profile:
    base = Profile.load(DEMO_SAMPLE)
    update: dict[str, Any] = {
        "sample": SampleSection(
            rotation_deg=PLATE_DEG,
            camera_rotation_deg=CAMERA_DEG,
            objective_shift_um={TEN: TEN_SHIFT, FORTY: forty},
        )
    }
    if objectives is not None:
        update["objectives"] = objectives
    return base.model_copy(update=update)


# ------------------------------------------------------------------ the doubles


class _Turret:
    """The stand's turret, counting the turns and calling ``on_turn(n)`` after the ``n``-th; each method is written out."""

    def __init__(
        self, inner: ObjectiveTurret, on_turn: Callable[[int], None] | None = None
    ) -> None:
        self._inner = inner
        self._on_turn = on_turn
        self.turns: list[str] = []

    def labels(self) -> list[str]:
        return self._inner.labels()

    def current(self) -> str:
        return self._inner.current()

    def select(self, label: str, *, confirm: bool = False) -> str:
        self.turns.append(label)
        result = self._inner.select(label, confirm=confirm)
        if self._on_turn is not None:
            self._on_turn(len(self.turns))
        return result

    def pixel_size_um(self, label: str | None = None) -> float:
        return self._inner.pixel_size_um(label)

    def offset(self, label: str) -> ObjectiveOffset:
        return self._inner.offset(label)


class _Stage:
    """The stand's XY stage, counting the moves; each method is written out."""

    def __init__(self, inner: XYStage) -> None:
        self._inner = inner
        self.moves = 0

    def position_um(self) -> XY:
        return self._inner.position_um()

    def move_to_um(self, x_um: float, y_um: float) -> XY:
        self.moves += 1
        return self._inner.move_to_um(x_um, y_um)

    def move_by_um(self, dx_um: float, dy_um: float, *, force: bool = False) -> XY:
        raise AssertionError("objective-shift makes no relative move")

    def wait(self, timeout_s: float | None = None) -> None:
        self._inner.wait(timeout_s)

    def is_busy(self) -> bool:
        return self._inner.is_busy()

    def stop(self) -> None:
        self._inner.stop()

    def limits_um(self) -> tuple[Limits, Limits] | None:
        return self._inner.limits_um()


class _Camera:
    """The stand's camera, counting the snaps; ``spoil(frame)`` replaces a frame, ``before(n)`` is called before snap ``n``."""

    def __init__(
        self,
        inner: Camera,
        spoil: Callable[[npt.NDArray[np.generic]], npt.NDArray[np.generic]]
        | None = None,
        before: Callable[[int], None] | None = None,
    ) -> None:
        self._inner = inner
        self._spoil = spoil
        self._before = before
        self.snaps = 0

    def snap(self) -> npt.NDArray[np.generic]:
        self.snaps += 1
        if self._before is not None:
            self._before(self.snaps)
        frame = self._inner.snap()
        return frame if self._spoil is None else self._spoil(frame)

    def exposure_ms(self) -> float:
        return self._inner.exposure_ms()

    def set_exposure_ms(self, value_ms: float) -> float:
        return self._inner.set_exposure_ms(value_ms)

    def image_shape(self) -> tuple[int, int]:
        return self._inner.image_shape()

    def bit_depth(self) -> int:
        return self._inner.bit_depth()

    def pixel_size_um(self) -> float:
        return self._inner.pixel_size_um()


class _Z:
    """The focus drive, with ``extra_um`` added to every read; each method is written out."""

    def __init__(self, inner: ZStage) -> None:
        self._inner = inner
        self.extra_um = 0.0

    def position_um(self) -> float:
        return self._inner.position_um() + self.extra_um

    def move_to_um(self, z_um: float, *, keep_autofocus: bool = True) -> float:
        return self._inner.move_to_um(z_um, keep_autofocus=keep_autofocus)

    def move_by_um(
        self, dz_um: float, *, force: bool = False, keep_autofocus: bool = True
    ) -> float:
        return self._inner.move_by_um(dz_um, force=force, keep_autofocus=keep_autofocus)

    def wait(self, timeout_s: float | None = None) -> None:
        self._inner.wait(timeout_s)

    def is_busy(self) -> bool:
        return self._inner.is_busy()

    def stop(self) -> None:
        self._inner.stop()

    def limits_um(self) -> Limits | None:
        return self._inner.limits_um()


@dataclass
class _Rig:
    stand: Microscope
    turret: _Turret
    stage: _Stage
    camera: _Camera


def _rig(
    stand: Microscope,
    *,
    on_turn: Callable[[int], None] | None = None,
    spoil: Callable[[npt.NDArray[np.generic]], npt.NDArray[np.generic]] | None = None,
    before: Callable[[int], None] | None = None,
) -> _Rig:
    turret = _Turret(stand.require(ObjectiveTurret), on_turn)
    stage = _Stage(stand.require(XYStage))
    camera = _Camera(stand.require(Camera), spoil, before)
    stand.override(ObjectiveTurret, turret)
    stand.override(XYStage, stage)
    stand.override(Camera, camera)
    return _Rig(stand, turret, stage, camera)


class _Context:
    """What ``wall_here`` reads of a run's context: the stop, the wait and the logger (the runner builds the real one)."""

    logger = logging.getLogger(LOGGER)

    def raise_if_stopped(self) -> None:
        return None

    def wait_s(self, seconds: float) -> None:
        return None


def _blank(frame: npt.NDArray[np.generic]) -> npt.NDArray[np.generic]:
    """A frame of one level: no wall in it."""
    return np.full_like(frame, int(np.median(frame)))


# ------------------------------------------------------------------ the stands


@pytest.fixture
def open_stand(mm_available: bool) -> Iterator[Callable[..., Microscope]]:
    opened: list[Microscope] = []

    def make(
        profile: Profile | None = None, *, dry_run: bool = False, at: str = TEN
    ) -> Microscope:
        if not mm_available:
            pytest.skip("Micro-Manager demo adapters not installed")
        stand = Microscope.open(
            profile if profile is not None else _profile(), dry_run=dry_run
        )
        opened.append(stand)
        stand.core.setProperty("XY", "Velocity", "100000")
        if not dry_run:
            stand.require(ObjectiveTurret).select(at, confirm=True)
        return stand

    yield make
    for stand in opened:
        stand.close()


@dataclass(frozen=True)
class Documents:
    run: Path
    forty: Path


@pytest.fixture(scope="module")
def documents(
    mm_available: bool, tmp_path_factory: pytest.TempPathFactory
) -> Documents:
    """``camera-calibration`` under the 40X, then the 10X's and ``plate-walls`` under the 10X into ``run.json``."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    folder = tmp_path_factory.mktemp("shift")
    docs = Documents(folder / "run.json", folder / "cal-40x.json")
    stand = Microscope.open(_profile())
    try:
        stand.core.setProperty("XY", "Velocity", "100000")
        turret = stand.require(ObjectiveTurret)
        turret.select(FORTY, confirm=True)
        record = run_plugin(
            CameraCalibrationPlugin(), stand, CameraCalibrationParams(), docs.forty
        )
        assert record.status is StageStatus.done
        turret.select(TEN, confirm=True)
        record = run_plugin(
            CameraCalibrationPlugin(), stand, CameraCalibrationParams(), docs.run
        )
        assert record.status is StageStatus.done
        refs = tuple(
            WellRef(
                well=well,
                x_um=_truth(well)[0] + ROUGH_UM[well][0],
                y_um=_truth(well)[1] + ROUGH_UM[well][1],
            )
            for well in ("A1", "H12", "A12")
        )
        record = run_plugin(
            PlateWallsPlugin(),
            stand,
            PlateWallsParams(plate="96-well", refs=refs),
            docs.run,
        )
        assert record.status is StageStatus.done
    finally:
        stand.close()
    return docs


@pytest.fixture
def run_doc(documents: Documents, tmp_path: Path) -> Path:
    copy = tmp_path / "run.json"
    shutil.copy(documents.run, copy)
    return copy


def _run(
    stand: Microscope,
    run_doc: Path,
    documents: Documents,
    *,
    stop: threading.Event | None = None,
    **params: Any,
) -> StageRecord:
    given: dict[str, Any] = {
        "origin": TEN,
        "target": FORTY,
        "wells": WELLS,
        "calibrations": (documents.forty,),
        "confirm_turns": True,
        **params,
    }
    return run_plugin(
        ObjectiveShiftPlugin(), stand, ObjectiveShiftParams(**given), run_doc, stop=stop
    )


def _result(record: StageRecord) -> ObjectiveShiftResult:
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    return ObjectiveShiftResult.model_validate(record.result)


def _refused(
    stand: Microscope, run_doc: Path, documents: Documents, **params: Any
) -> PluginRunError:
    with pytest.raises(PluginRunError) as raised:
        _run(stand, run_doc, documents, **params)
    assert raised.value.plugin == NAME
    assert raised.value.__context__ is None
    return raised.value


# ---------------------------------------------------------------- registration


def test_the_entry_point_loads_objective_shift() -> None:
    entry = load(NAME)

    assert entry.plugin.provides == "objective-shift"
    assert entry.plugin.requires == (XYStage, Camera, ObjectiveTurret)
    assert entry.plugin.reads == ("plate",)
    assert entry.plugin.reads_optional == ("camera-calibration",)


def test_the_parameters_refuse_opposite_sides_a_well_twice_and_too_many_wells() -> None:
    base: dict[str, Any] = {"origin": TEN, "target": FORTY, "wells": ("B2",)}
    with pytest.raises(ValueError, match="one axis only"):
        ObjectiveShiftParams(**{**base, "sides": ("+Y", "-Y")})
    with pytest.raises(ValueError, match="given twice"):
        ObjectiveShiftParams(**{**base, "wells": ("B2", "b2")})
    with pytest.raises(ValueError, match="wells"):
        ObjectiveShiftParams(**{**base, "wells": ("A1", "A2", "A3", "A4", "A5")})
    assert ObjectiveShiftParams(**base).confirm_turns is False


# -------------------------------------------------------------------- recovered


def test_the_shift_is_recovered_within_2_um_with_the_camera_and_the_plate_turned(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    stand = open_stand()

    result = _result(_run(stand, run_doc, documents))

    assert (result.origin, result.target) == (TEN, FORTY)
    assert result.measured_from == "texture"
    assert result.shift_xy_um is not None
    assert result.shift_xy_um == pytest.approx(EXPECTED, abs=2.0)
    assert result.problem is None
    assert [w.well for w in result.wells] == ["B2", "C3"]
    for well in result.wells:
        assert well.shift_xy_um == pytest.approx(EXPECTED, abs=2.0)
        assert well.radius_um == pytest.approx(3200.0, abs=20.0)
        # Each edge's second frame was taken where the first was: no walk.
        assert [e.side for e in well.edges] == ["+Y", "-X"]
        for edge in well.edges:
            assert edge.problem is None
            assert edge.moved_um == pytest.approx(0.0, abs=0.5)
            assert edge.origin is not None
            assert edge.target is not None
        # The 40X's field is 128 µm: with the shift at -40 µm in Y its +Y wall lies 40 µm
        # inside the frame's centre and nothing of the well is left beyond the margin, so
        # that edge gives no texture shift and the well's is the -X edge's (m3 §34.8.1).
        top, side = well.edges
        assert top.texture is not None
        assert top.texture.shift_xy_um is None
        assert top.texture.problem is not None
        assert "too little" in top.texture.problem
        assert side.texture is not None
        assert side.texture.shift_xy_um == pytest.approx(EXPECTED, abs=2.0)
        assert side.texture.ratio is not None
        assert side.texture.ratio > 1.5
        assert well.shift_xy_um == side.texture.shift_xy_um
        assert well.walls_shift_xy_um == pytest.approx(EXPECTED, abs=2.0)
        assert any(
            f"{well.well}'s shift is the -X edge's texture alone" in line
            and "too little" in line
            for line in result.assumed
        )
    assert result.spread_um is not None
    assert result.spread_um < 2.0
    assert result.max_spread_um == 5.0
    assert result.folder is not None
    assert result.folder.startswith("objective-shift/")
    assert (run_doc.parent / result.folder / "origin" / "B2_+Y.tif").is_file()
    assert (run_doc.parent / result.folder / "target" / "B2_+Y.tif").is_file()
    assert any("profile holds no shift" in line for line in result.assumed)


def test_the_origins_calibration_comes_from_the_run_document_when_no_document_is_of_it(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    stand = open_stand()

    result = _result(_run(stand, run_doc, documents))

    assert result.calibration_origin == RUN_DOCUMENT
    assert result.calibration_target == documents.forty.as_posix()


def test_the_run_records_the_matrix_it_measured_each_objective_with(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    # m3 §34.9 D21: the overlay draws the frames with the matrices the measure used, not
    # with whatever the calibrations named in the record hold when it is read again.
    stand = open_stand()
    ten = CameraCalibration.model_validate(
        RunDocument.load(documents.run).stages["camera-calibration"].result
    )
    forty = CameraCalibration.model_validate(
        RunDocument.load(documents.forty).stages["camera-calibration"].result
    )
    assert (ten.objective, forty.objective) == (TEN, FORTY)
    # The two are different cameras' views (0.65 and 0.1625 µm a pixel): a record that
    # swapped them, or kept one for both, fails below.
    assert ten.matrix_um_per_px != forty.matrix_um_per_px

    result = _result(_run(stand, run_doc, documents))

    assert result.origin_matrix_um_per_px == ten.matrix_um_per_px
    assert result.target_matrix_um_per_px == forty.matrix_um_per_px
    assert result.origin_matrix_um_per_px != result.target_matrix_um_per_px


def test_no_calibration_of_the_target_is_refused_before_anything_turns(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    rig = _rig(open_stand())

    refused = _refused(rig.stand, run_doc, documents, calibrations=())

    assert f"no camera calibration of {FORTY}" in refused.reason
    assert rig.turret.turns == []
    assert rig.stage.moves == 0


def test_a_shift_beyond_half_the_forty_field_is_found_by_the_walk_and_recorded_as_moved(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    # The 40X's frame is 128 µm: a top edge 90 µm off is outside the frame where the 10X
    # centred it, so the 40X walks (m3 §34.1, D2). Expected (21.0 - 5.0, -92.5 + 2.5).
    stand = open_stand(_profile(forty=(21.0, -92.5)))

    result = _result(_run(stand, run_doc, documents))

    assert result.shift_xy_um == pytest.approx((16.0, -90.0), abs=2.0)
    top = [e for w in result.wells for e in w.edges if e.side == "+Y"]
    assert top
    for edge in top:
        assert edge.first == "origin"
        assert edge.moved_um is not None
        assert edge.moved_um > 50.0
    assert any("walked" in line and "repeatability" in line for line in result.assumed)
    # Both edges have texture here (the walk centred the 40X on its own wall): each says
    # the shift, and the well's is their mean.
    assert result.measured_from == "texture"
    for well in result.wells:
        assert well.shift_xy_um == pytest.approx((16.0, -90.0), abs=2.0)
        for edge in well.edges:
            assert edge.texture is not None
            assert edge.texture.problem is None
            assert edge.texture.shift_xy_um == pytest.approx((16.0, -90.0), abs=2.0)


def test_one_turn_per_edge_and_the_target_left_in_place(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    rig = _rig(open_stand(at=FORTY))

    result = _result(_run(rig.stand, run_doc, documents))

    assert rig.turret.turns == [TEN, FORTY, TEN, FORTY]
    assert rig.turret.current() == FORTY
    assert [e.first for w in result.wells for e in w.edges] == [
        "target",
        "origin",
        "target",
        "origin",
    ]
    assert result.shift_xy_um == pytest.approx(EXPECTED, abs=2.0)


def test_an_edge_lost_at_the_target_is_a_finding_and_the_run_ends_done_without_a_shift(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    rig_holder: list[_Rig] = []

    def no_wall_at_forty(frame: npt.NDArray[np.generic]) -> npt.NDArray[np.generic]:
        return _blank(frame) if rig_holder[0].turret.current() == FORTY else frame

    rig = _rig(open_stand(), spoil=no_wall_at_forty)
    rig_holder.append(rig)

    result = _result(_run(rig.stand, run_doc, documents))

    assert result.shift_xy_um is None
    assert result.problem is not None
    assert "no well gave a shift" in result.problem
    for well in result.wells:
        assert well.shift_xy_um is None
        assert well.problem is not None
        assert "+Y" in well.problem
        assert FORTY in well.problem
    # The target is in place at the end all the same.
    assert rig.turret.current() == FORTY


def test_two_wells_that_disagree_give_no_shift_and_name_both(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    # The sample renders where the stage reads, so the double moves the image instead: in
    # C3 only, under the 40X only, every frame's content 32 px (8 µm at 0.25 µm/px) along
    # its columns, the first columns filled with the edge's own.
    rig_holder: list[_Rig] = []

    def c3_off_at_forty(frame: npt.NDArray[np.generic]) -> npt.NDArray[np.generic]:
        rig = rig_holder[0]
        here = rig.stage.position_um()
        if rig.turret.current() != FORTY or here.x_um < BETWEEN_B2_AND_C3_X_UM:
            return frame
        moved = np.empty_like(frame)
        moved[:, OFF_PX:] = frame[:, :-OFF_PX]
        moved[:, :OFF_PX] = frame[:, :1]
        return moved

    rig = _rig(open_stand(), spoil=c3_off_at_forty)
    rig_holder.append(rig)

    result = _result(_run(rig.stand, run_doc, documents))

    assert result.shift_xy_um is None
    assert result.spread_um is not None
    assert result.spread_um > 5.0
    assert result.problem is not None
    assert "do not agree" in result.problem
    assert "B2 (" in result.problem
    assert "C3 (" in result.problem
    assert all(w.shift_xy_um is not None for w in result.wells)


def test_one_well_lost_gives_the_other_wells_shift_and_says_no_second_well_checked_it(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    rig_holder: list[_Rig] = []

    def b2_blank_at_forty(frame: npt.NDArray[np.generic]) -> npt.NDArray[np.generic]:
        rig = rig_holder[0]
        here = rig.stage.position_um()
        if rig.turret.current() == FORTY and here.x_um < BETWEEN_B2_AND_C3_X_UM:
            return _blank(frame)
        return frame

    rig = _rig(open_stand(), spoil=b2_blank_at_forty)
    rig_holder.append(rig)

    result = _result(_run(rig.stand, run_doc, documents))

    b2, c3 = result.wells
    assert b2.shift_xy_um is None
    assert b2.problem is not None
    assert c3.shift_xy_um == pytest.approx(EXPECTED, abs=2.0)
    assert result.shift_xy_um == c3.shift_xy_um
    assert result.spread_um is None
    assert any(
        line == "only C3 gave a shift: no second well checked it"
        for line in result.assumed
    )


def test_z_that_does_not_come_back_fails_before_the_next_move(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    stand = open_stand(at=FORTY)
    z = _Z(stand.require(ZStage))
    stand.override(ZStage, z)
    moves_at_turn: list[int] = []
    rig_holder: list[_Rig] = []

    def drift_after_the_first(n: int) -> None:
        # The first turn (to the 10X) sets its first Z; every turn after it lands 6 µm off,
        # against the 5.0 bound.
        if n >= 2:
            z.extra_um += 6.0
        moves_at_turn.append(rig_holder[0].stage.moves)

    rig = _rig(stand, on_turn=drift_after_the_first)
    rig_holder.append(rig)

    with pytest.raises(PluginRunError) as raised:
        _run(rig.stand, run_doc, documents)

    assert "more than 5 µm" in raised.value.reason
    assert f"turn back to {FORTY}" in raised.value.reason
    assert rig.turret.turns == [TEN, FORTY]
    # Nothing moved after the turn that brought Z back off.
    assert rig.stage.moves == moves_at_turn[-1]


def test_a_stop_mid_run_leaves_the_turret_and_the_stage_where_they_are(
    open_stand: Callable[..., Microscope],
    run_doc: Path,
    documents: Documents,
    caplog: pytest.LogCaptureFixture,
) -> None:
    stop = threading.Event()
    rig = _rig(open_stand(), before=lambda n: stop.set() if n == 3 else None)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        record = _run(rig.stand, run_doc, documents, stop=stop)

    assert record.status is StageStatus.stopped
    turned = list(rig.turret.turns)
    assert turned == [FORTY]
    assert rig.turret.current() == FORTY
    warnings = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert len(warnings) == 2
    assert warnings[0].startswith("objective-shift stopped at ")
    assert (
        warnings[1]
        == f"objective-shift: the turret is left at {FORTY}, not turned back"
    )


def test_a_stop_during_the_first_objectives_wall_turns_nothing(
    open_stand: Callable[..., Microscope],
    run_doc: Path,
    documents: Documents,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The adversarial review of #924: a STOP pressed during the last move, snap or save of
    # the walk is seen before the turn that follows it, not after (FM-14).
    stop = threading.Event()
    real = shift_module.measure_side

    def stopped_at_its_end(*args: Any, **kwargs: Any) -> Any:
        found = real(*args, **kwargs)
        stop.set()
        return found

    monkeypatch.setattr(shift_module, "measure_side", stopped_at_its_end)
    rig = _rig(open_stand())

    record = _run(rig.stand, run_doc, documents, stop=stop)

    assert record.status is StageStatus.stopped
    assert rig.turret.turns == []
    assert rig.turret.current() == TEN


def test_a_run_started_at_the_origin_turns_to_the_target_at_its_end(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    # m3 §34 D2: the objectives alternate edge by edge from the one in place, and the
    # target is in place at the end, turned to if needed.
    rig = _rig(open_stand(at=TEN))

    result = _result(_run(rig.stand, run_doc, documents))

    assert rig.turret.turns == [FORTY, TEN, FORTY, TEN, FORTY]
    assert rig.turret.current() == FORTY
    assert result.shift_xy_um == pytest.approx(EXPECTED, abs=2.0)


def test_a_run_started_at_a_third_objective_turns_to_the_target_before_any_frame(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    snaps_at_turn: list[int] = []
    rig_holder: list[_Rig] = []
    rig = _rig(
        open_stand(at=THIRD),
        on_turn=lambda n: snaps_at_turn.append(rig_holder[0].camera.snaps),
    )
    rig_holder.append(rig)

    result = _result(_run(rig.stand, run_doc, documents))

    assert rig.turret.turns[0] == FORTY
    assert snaps_at_turn[0] == 0
    assert result.wells[0].edges[0].first == "target"
    assert rig.turret.current() == FORTY
    assert result.shift_xy_um == pytest.approx(EXPECTED, abs=2.0)


def test_an_engaged_autofocus_is_switched_off_once_before_anything_moves(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    # m3 §34 D6, FM-223: no lock crosses a well's wall or a turn, and nothing engages it
    # again.
    stand = open_stand()
    autofocus = stand.require(Autofocus)
    autofocus.engage()
    assert autofocus.is_engaged()

    result = _result(_run(stand, run_doc, documents))

    assert result.assumed[0] == AUTOFOCUS_OFF_LINE
    assert autofocus.is_engaged() is False


def test_an_origin_finer_than_the_target_is_refused_before_anything_turns(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    # m3 §34.10 D25: the 40X as origin and the 10X as target. Every check of the calibrations
    # passes; the target's texture could not be looked for in the 40X's frame, so nothing is
    # turned or moved, and a lock the operator took stays.
    rig = _rig(open_stand())
    autofocus = rig.stand.require(Autofocus)
    autofocus.engage()

    refused = _refused(
        rig.stand,
        run_doc,
        documents,
        origin=FORTY,
        target=TEN,
        calibrations=(documents.forty, documents.run),
    )

    assert f"origin {FORTY}, target {TEN}: " in refused.reason
    assert "is finer than the target's" in refused.reason
    assert rig.turret.turns == []
    assert rig.stage.moves == 0
    assert rig.camera.snaps == 0
    assert autofocus.is_engaged()


@pytest.mark.parametrize(
    ("given", "said"),
    [
        ({"target": TEN}, f"origin and target are both {TEN}"),
        ({"target": "Nikon 100X"}, "objective Nikon 100X is not on the turret"),
        ({"wells": ("Z99",)}, "Z99"),
    ],
    ids=["same-objective", "not-on-the-turret", "well-not-on-the-plate"],
)
def test_the_objectives_and_the_wells_are_checked_before_anything_turns(
    open_stand: Callable[..., Microscope],
    run_doc: Path,
    documents: Documents,
    given: dict[str, Any],
    said: str,
) -> None:
    rig = _rig(open_stand())

    refused = _refused(rig.stand, run_doc, documents, **given)

    assert said in refused.reason
    assert rig.turret.turns == []
    assert rig.stage.moves == 0
    assert rig.camera.snaps == 0


def test_a_walk_past_the_soft_limits_is_refused_before_anything_turns(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    # C3 lies near x = -31 500 µm: a limit at -35 000 keeps it out of reach.
    base = _profile()
    limited = base.model_copy(
        update={
            "safety": base.safety.model_copy(
                update={
                    "xy_soft_limits_um": ((-60_000.0, -35_000.0), (-40_000.0, 40_000.0))
                }
            )
        }
    )
    rig = _rig(open_stand(limited))

    refused = _refused(rig.stand, run_doc, documents)

    assert "C3" in refused.reason
    assert rig.turret.turns == []
    assert rig.stage.moves == 0


def test_a_run_folder_too_long_for_the_frames_is_refused_before_anything_turns(
    open_stand: Callable[..., Microscope],
    run_doc: Path,
    documents: Documents,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-24: on Windows a path past MAX_PATH is not written; the check runs on every runner.
    monkeypatch.setattr(loop_module, "ON_WINDOWS", True)
    monkeypatch.setattr(loop_module, "MAX_PATH", 10)
    rig = _rig(open_stand())

    refused = _refused(rig.stand, run_doc, documents)

    assert "save_frames=false" in refused.reason
    assert rig.turret.turns == []
    assert rig.stage.moves == 0


@pytest.mark.parametrize(
    ("constant", "value", "said"),
    [
        ("DIAMETER_TOLERANCE", 1.0e-9, "radius"),
        ("RMS_PIXELS", 1.0e-9, "pixels"),
    ],
    ids=["radius", "rms"],
)
def test_a_walls_fit_past_its_bounds_is_a_line_and_the_texture_still_gives_the_shift(
    open_stand: Callable[..., Microscope],
    run_doc: Path,
    documents: Documents,
    monkeypatch: pytest.MonkeyPatch,
    constant: str,
    value: float,
    said: str,
) -> None:
    # m3 §34.8 D15: the walls' fit is a record. Past its radius or rms bound it is left
    # out and a line says so (it was the well's problem before #1043), and the shift is the
    # texture's all the same. The bounds are narrowed so that the demo's clean walls trip
    # them.
    monkeypatch.setattr(shift_module, constant, value)
    rig = _rig(open_stand(at=FORTY))

    result = _result(_run(rig.stand, run_doc, documents))

    assert result.shift_xy_um == pytest.approx(EXPECTED, abs=2.0)
    assert result.problem is None
    for well in result.wells:
        assert well.shift_xy_um == pytest.approx(EXPECTED, abs=2.0)
        assert well.problem is None
        assert well.walls_shift_xy_um is None
        assert well.origin_centre_xy_um is None
        assert well.radius_um is None
        assert any(said in line and "record only" in line for line in result.assumed), (
            result.assumed
        )


def _wall_seen_further_in(frame: npt.NDArray[np.generic]) -> npt.NDArray[np.generic]:
    """The frame with its dark part (below the midpoint of its 2nd and 98th percentiles) grown by ``OFF_PX`` and filled with the dark part's median: the wall as the 40X sees it on the Ti2-E, further in than the 10X's (m3 §34.8.1)."""
    low, high = np.percentile(frame, (2.0, 98.0))
    dark = frame < (low + high) / 2.0
    if not bool(dark.any()):
        return frame
    grown = dark
    for footprint in ((2 * OFF_PX + 1, 1), (1, 2 * OFF_PX + 1)):
        grown = morphology.dilation(grown, np.ones(footprint, dtype=bool))
    moved = frame.copy()
    moved[grown] = np.median(frame[dark])
    return moved


def test_a_wall_seen_further_in_at_the_target_does_not_move_the_shift(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    # The Ti2-E's failure (#1043): the 40X sees the wall further in than the 10X, 8 µm
    # here. The walls' fit then puts the 40X's circle 8 µm inside and gives (+23.9, -48.0)
    # with an rms of 0.19 µm, which passes every bound; the texture inside the well, which
    # the wall does not touch, still gives (+16.0, -40.0). On `main` the plate's shift is
    # the walls' and this test fails.
    rig_holder: list[_Rig] = []

    def further_in_at_forty(frame: npt.NDArray[np.generic]) -> npt.NDArray[np.generic]:
        if rig_holder[0].turret.current() != FORTY:
            return frame
        return _wall_seen_further_in(frame)

    rig = _rig(open_stand(), spoil=further_in_at_forty)
    rig_holder.append(rig)

    result = _result(_run(rig.stand, run_doc, documents))

    assert result.shift_xy_um == pytest.approx(EXPECTED, abs=2.0)
    assert result.problem is None
    for well in result.wells:
        assert well.shift_xy_um == pytest.approx(EXPECTED, abs=2.0)
        # The walls' fit passed its bounds and is the record of what the walls say: 8 µm and
        # more from the shift, which nothing applies.
        assert well.walls_shift_xy_um is not None
        assert math.dist(well.walls_shift_xy_um, EXPECTED) > 8.0
        assert well.rms_um is not None
        assert well.rms_um < 1.0
    assert any(
        "do not lie at one place under the two objectives" in line
        for line in result.assumed
    ), result.assumed


def test_a_texture_that_does_not_tell_gives_no_shift_and_the_walls_do_not_fill_in(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    # Under the 40X the bright part of every frame (the well's inside) is replaced by noise:
    # the walls are as before and the texture is gone. Each edge says it does not tell, no
    # well has a shift, the plate says its list is not corrected, and the walls' fit, which
    # still passes its bounds, is kept as a record and never as the shift (§34.8 D13, D15).
    rig_holder: list[_Rig] = []
    noise = np.random.default_rng(5)

    def no_texture_at_forty(frame: npt.NDArray[np.generic]) -> npt.NDArray[np.generic]:
        if rig_holder[0].turret.current() != FORTY:
            return frame
        low, high = np.percentile(frame, (2.0, 98.0))
        bright = frame >= (low + high) / 2.0
        spread = float(np.std(frame[bright]))
        level = float(np.median(frame[bright]))
        bare = frame.copy()
        bare[bright] = np.clip(
            np.round(noise.normal(level, spread, int(bright.sum()))), 0, 65535
        ).astype(frame.dtype)
        return bare

    rig = _rig(open_stand(at=FORTY), spoil=no_texture_at_forty)
    rig_holder.append(rig)

    result = _result(_run(rig.stand, run_doc, documents))

    assert result.shift_xy_um is None
    assert result.measured_from == "texture"
    assert result.problem is not None
    assert "no well gave a shift" in result.problem
    assert "the list is not corrected" in result.problem
    for well in result.wells:
        assert well.shift_xy_um is None
        assert well.problem is not None
        assert "does not tell" in well.problem or "too little" in well.problem
        assert well.walls_shift_xy_um == pytest.approx(EXPECTED, abs=2.0)
        for edge in well.edges:
            assert edge.texture is not None
            assert edge.texture.shift_xy_um is None
            assert edge.texture.problem is not None


def test_a_camera_that_hands_back_one_buffer_does_not_make_the_two_frames_one(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    # A driver may hand back the same array at every snap (MMCore's own buffer, a
    # preallocated one): the first objective's frame is held across the turn and the second
    # objective's snaps, so it is copied. Without the copy both frames are the second
    # objective's, the texture matches itself at no shift, and the run gives a confident
    # (0, 0) with no problem.
    held: list[npt.NDArray[np.generic]] = []

    def one_buffer(frame: npt.NDArray[np.generic]) -> npt.NDArray[np.generic]:
        if not held:
            held.append(np.empty_like(frame))
        held[0][...] = frame
        return held[0]

    rig = _rig(open_stand(), spoil=one_buffer)

    result = _result(_run(rig.stand, run_doc, documents))

    assert result.shift_xy_um == pytest.approx(EXPECTED, abs=2.0)
    assert result.problem is None


def test_a_texture_that_cannot_be_measured_is_the_edges_finding_and_not_a_failed_run(
    open_stand: Callable[..., Microscope],
    run_doc: Path,
    documents: Documents,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # `texture_shift` refuses what it cannot read (a matrix that cannot be inverted, wall
    # points that are not a wall) with a ValueError. After the turret has turned that must
    # be the edge's finding: an exception would end the run with the turret left at the
    # target and the stage off the well (FM-88). Here every `+Y` edge is refused.
    real = shift_module.texture_shift

    def refuses_the_top_edge(*args: Any, **kwargs: Any) -> Any:
        if kwargs["side"] == "+Y":
            raise ValueError("a wall that is not a wall")
        return real(*args, **kwargs)

    monkeypatch.setattr(shift_module, "texture_shift", refuses_the_top_edge)
    rig = _rig(open_stand())

    result = _result(_run(rig.stand, run_doc, documents))

    assert result.shift_xy_um == pytest.approx(EXPECTED, abs=2.0)
    for well in result.wells:
        top, side = well.edges
        assert top.texture is not None
        assert top.texture.shift_xy_um is None
        assert top.texture.problem is not None
        assert top.texture.problem.startswith("the texture could not be measured")
        assert "a wall that is not a wall" in top.texture.problem
        assert side.texture is not None
        assert well.shift_xy_um == side.texture.shift_xy_um
    assert rig.turret.current() == FORTY


def test_two_edges_that_disagree_give_the_well_no_shift_and_name_both(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    # B2's -X edge only, under the 40X only: its frames' content 32 px (8 µm) along the
    # columns, the first columns filled with the edge's own. At (+16, -90) both edges of a
    # well have texture, so B2's two edges are 8 µm apart against a bound of 5, and C3 gives
    # the plate's shift alone.
    rig_holder: list[_Rig] = []
    b2_minus_x_um = -42_000.0

    def b2_minus_x_off_at_forty(
        frame: npt.NDArray[np.generic],
    ) -> npt.NDArray[np.generic]:
        rig = rig_holder[0]
        here = rig.stage.position_um()
        if rig.turret.current() != FORTY or here.x_um >= b2_minus_x_um:
            return frame
        moved = np.empty_like(frame)
        moved[:, OFF_PX:] = frame[:, :-OFF_PX]
        moved[:, :OFF_PX] = frame[:, :1]
        return moved

    rig = _rig(open_stand(_profile(forty=(21.0, -92.5))), spoil=b2_minus_x_off_at_forty)
    rig_holder.append(rig)

    result = _result(_run(rig.stand, run_doc, documents))

    b2, c3 = result.wells
    assert b2.shift_xy_um is None
    assert b2.problem is not None
    assert "two edges do not agree" in b2.problem
    assert "+Y edge's" in b2.problem
    assert "-X edge's" in b2.problem
    assert all(e.texture is not None and e.texture.shift_xy_um for e in b2.edges)
    assert c3.shift_xy_um == pytest.approx((16.0, -90.0), abs=2.0)
    assert result.shift_xy_um == c3.shift_xy_um
    assert any(
        line == "only C3 gave a shift: no second well checked it"
        for line in result.assumed
    )


def test_a_frame_whose_wall_is_outside_the_search_is_not_taken(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    # m3 §34 D2: the second objective's frame counts only when its wall is inside the
    # search window. Under the 40X the wall lies about 40 µm off the nominal place the
    # 10X found: a 10 µm search puts it outside.
    rig = _rig(open_stand(at=FORTY))
    plate = PlateResult.model_validate(
        RunDocument.load(run_doc).stages["plate-walls"].result
    )
    calibration = CameraCalibration.model_validate(
        RunDocument.load(documents.forty).stages["camera-calibration"].result
    )
    assert calibration.objective == FORTY
    centre = plate.well_center_um("B2")
    shape = rig.camera.image_shape()
    walk = WallWalk(
        stage=NAME,
        plate="96-well",
        radius_um=3200.0,
        search_um=10.0,
        step_um=STEP_FRACTION * min(shape) * calibration.pixel_size_um,
        matrix=calibration.matrix_um_per_px,
        shape=(int(shape[0]), int(shape[1])),
        pixel_size_um=calibration.pixel_size_um,
        settle_s=0.0,
        folder=None,
        folder_text=None,
        no_wall_hint="",
        z=None,
        pass_over=True,
    )
    rig.stage.move_to_um(centre[0], centre[1] + 3200.0)
    ctx = cast(RunContext, _Context())

    said = wall_here(
        rig.stage, rig.camera, ctx, walk, "B2", centre, "+Y", save_errors=[]
    )

    assert isinstance(said, str)
    assert "outside the search" in said, said


def test_a_profile_within_the_bound_of_the_plate_adds_no_line(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    # m3 §34 D8: 3 µm from the simulated (16.0, -40.0), under the 10 µm bound.
    objectives = ObjectivesSection(
        reference=TEN,
        offsets={
            FORTY: ObjectiveOffsetEntry(xy_offset_um=(19.0, -40.0), measured="test")
        },
    )
    stand = open_stand(_profile(objectives=objectives))

    result = _result(_run(stand, run_doc, documents))

    assert result.profile_xy_um == pytest.approx((19.0, -40.0))
    assert not any("differs from the profile's" in line for line in result.assumed)
    assert not any("profile holds no shift" in line for line in result.assumed)


def test_the_sides_given_are_the_sides_measured(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    # FM-189: stage directions, as given; any two not opposite fix both axes.
    stand = open_stand()

    result = _result(_run(stand, run_doc, documents, sides=("-Y", "+X")))

    for well in result.wells:
        assert [e.side for e in well.edges] == ["-Y", "+X"]
    assert result.shift_xy_um == pytest.approx(EXPECTED, abs=2.0)


def test_a_dry_run_and_no_confirm_turns_are_refused_before_anything_turns(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    rig = _rig(open_stand())

    refused = _refused(rig.stand, run_doc, documents, confirm_turns=False)

    assert "confirm_turns=true" in refused.reason
    assert rig.turret.turns == []
    assert rig.stage.moves == 0
    assert rig.camera.snaps == 0

    dry = _rig(open_stand(dry_run=True))
    refused = _refused(dry.stand, run_doc, documents)
    assert "dry run" in refused.reason
    assert dry.turret.turns == []
    assert dry.stage.moves == 0


def test_wall_here_moves_nothing_and_says_why_when_its_frame_shows_no_wall(
    open_stand: Callable[..., Microscope], run_doc: Path
) -> None:
    rig = _rig(open_stand())
    document = RunDocument.load(run_doc)
    calibration = CameraCalibration.model_validate(
        document.stages["camera-calibration"].result
    )
    plate = PlateResult.model_validate(document.stages["plate-walls"].result)
    centre = plate.well_center_um("B2")
    shape = rig.camera.image_shape()
    step_um = STEP_FRACTION * min(shape) * calibration.pixel_size_um
    walk = WallWalk(
        stage=NAME,
        plate="96-well",
        radius_um=3200.0,
        search_um=300.0,
        step_um=step_um,
        matrix=calibration.matrix_um_per_px,
        shape=(int(shape[0]), int(shape[1])),
        pixel_size_um=calibration.pixel_size_um,
        settle_s=0.0,
        folder=None,
        folder_text=None,
        no_wall_hint="",
        z=None,
        pass_over=True,
    )
    assert walk_offsets_um(3200.0, 300.0, step_um)
    # Inside the well, far from its wall: the frame shows none.
    rig.stage.move_to_um(*centre)
    before = rig.stage.position_um()
    moves = rig.stage.moves
    ctx = cast(RunContext, _Context())
    said = wall_here(
        rig.stage, rig.camera, ctx, walk, "B2", centre, "+Y", save_errors=[]
    )

    assert isinstance(said, str)
    assert said
    assert rig.stage.moves == moves
    assert rig.stage.position_um() == before


def test_the_profiles_offset_is_compared_and_only_warns(
    open_stand: Callable[..., Microscope], run_doc: Path, documents: Documents
) -> None:
    # The profile says the 40X is (28.0, -40.0) from the 10X: 12 µm from the simulated
    # (16.0, -40.0), past the 10 µm bound.
    objectives = ObjectivesSection(
        reference=TEN,
        offsets={
            FORTY: ObjectiveOffsetEntry(xy_offset_um=(28.0, -40.0), measured="test")
        },
    )
    stand = open_stand(_profile(objectives=objectives))

    result = _result(_run(stand, run_doc, documents))

    assert result.profile_xy_um == pytest.approx((28.0, -40.0))
    assert result.shift_xy_um == pytest.approx(EXPECTED, abs=2.0)
    assert any(
        "differs from the profile's" in line and "the plate's is used" in line
        for line in result.assumed
    )
