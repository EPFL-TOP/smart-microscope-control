"""The stand's kept camera calibration on the demo stand: kept, reused, refused, checked (m3 §30.5).

A calibration that succeeds is kept in the stand's store (``SMC_STAND_DATA``, a
folder of each test's own: ``tests/conftest.py``), and ``from_kept=true`` reuses it
once it is young enough and a check on the plate (two probes of its own step and a
return) says the camera has not turned or rescaled since. The sparse field is two
cells of a ``PlateSample`` over a background fixed to the sensor, the one of
``test_camera_calibration_demo.py``'s ``_StillBackgroundCamera`` (#625), in a camera
class of this module's own.
"""

from __future__ import annotations

import logging
import math
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from smc.hardware import Microscope
from smc.hardware.capabilities import (
    XY,
    Camera,
    Limits,
    ObjectiveOffset,
    ObjectiveTurret,
    XYStage,
)
from smc.hardware.errors import HardwareError
from smc.hardware.profile import KeptSection, MicroscopeSection
from smc.plugins import Progress, run_plugin
from smc.plugins.camera_calibration.algorithm import measure_shift
from smc.plugins.camera_calibration.plugin import (
    CameraCalibrationParams,
    CameraCalibrationPlugin,
    calibration_dated,
    measured_of_a_reuse,
    precision_reasons_of,
)
from smc.plugins.errors import PluginRunError
from smc.plugins.kept import (
    STAND_DATA_ENV,
    KeptRecord,
    keep,
    kept_label,
    kept_path,
    read_kept,
    stand_data_root,
)
from smc.plugins.slots import CameraCalibration
from smc.plugins.slots.camera_calibration import FieldTried
from smc.run import RunDocument, StageRecord, StageStatus
from smc.testing.fixtures import SampleMicroscopeFactory
from smc.testing.synthetic import Blob, PlateSample, SampleCamera

SHAPE = (384, 512)  # (height, width): not square, on purpose (FM-73)
STEP_UM = 96.0  # 0.25 * 384 rows * 1.0 µm per pixel
LOGGER = "smc.plugins.camera-calibration"
pytestmark = pytest.mark.demo
KIND = "camera-calibration"
#: The Ti2-E's longest objective label and its profile's name (FM-205).
TI2_OBJECTIVE = "3-Plan Apo LmbdD0.25 40x"
TI2_PROFILE = "nikon-ti2"
#: The cells of the sparse field, in µm from the stage's start: within the frame
#: at the start and after each probe of 96 µm (the frame spans 512 x 384 µm).
TWO_CELLS_UM = ((-40.0, 30.0), (60.0, -50.0))


class _SparseCamera(SampleCamera):
    """A sample camera with a background fixed to the sensor: a gradient of 600 and a pattern of 30.

    ``_StillBackgroundCamera``'s background (``test_camera_calibration_demo.py``),
    added to what the ``PlateSample`` renders, so that the cells follow the stage
    and the camera's own pattern does not, and the camera can be turned.
    """

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        rows, cols = np.mgrid[0 : SHAPE[0], 0 : SHAPE[1]]
        self._still = (
            400.0 * cols / SHAPE[1]
            + 200.0 * rows / SHAPE[0]
            + np.random.default_rng(12).normal(0.0, 30.0, SHAPE)
        )

    def snap(self) -> np.ndarray:
        return np.rint(super().snap() + self._still).astype(np.uint16)


class _CountingStage:
    """The demo's stage, counting the moves it is asked for, and failing the numbered one.

    It implements the seven methods of ``XYStage``: ``Microscope.override`` refuses
    an implementation that lacks one.
    """

    def __init__(
        self, real: XYStage, *, fail_on_move: int | None = None, dead: bool = False
    ) -> None:
        self._real = real
        self._fail_on_move = fail_on_move
        # A dead stage accepts every move, goes nowhere and reads where it is (#614).
        self._dead = dead
        self.moves = 0

    def position_um(self) -> XY:
        return self._real.position_um()

    def move_to_um(self, x_um: float, y_um: float) -> XY:
        self.moves += 1
        if self.moves == self._fail_on_move:
            raise HardwareError("the stage did not answer")
        if self._dead:
            return self._real.position_um()
        return self._real.move_to_um(x_um, y_um)

    def move_by_um(self, dx_um: float, dy_um: float, *, force: bool = False) -> XY:
        return self._real.move_by_um(dx_um, dy_um, force=force)

    def wait(self, timeout_s: float | None = None) -> None:
        self._real.wait(timeout_s)

    def is_busy(self) -> bool:
        return self._real.is_busy()

    def stop(self) -> None:
        self._real.stop()

    def limits_um(self) -> tuple[Limits, Limits] | None:
        return self._real.limits_um()


class _NamedTurret:
    """The demo's turret, whose objective in place reads as another label (the Ti2-E's)."""

    def __init__(self, real: ObjectiveTurret, label: str) -> None:
        self._real = real
        self._label = label

    def labels(self) -> list[str]:
        return [self._label]

    def current(self) -> str:
        return self._label

    def select(self, label: str, *, confirm: bool = False) -> str:
        return self._label

    def pixel_size_um(self, label: str | None = None) -> float:
        return self._real.pixel_size_um()

    def offset(self, label: str) -> ObjectiveOffset:
        return self._real.offset(self._real.current())


def _here(microscope: Microscope) -> tuple[float, float]:
    position = microscope.require(XYStage).position_um()
    return position.x_um, position.y_um


def _objective(microscope: Microscope) -> str:
    return microscope.require(ObjectiveTurret).current()


def _run(
    microscope: Microscope,
    run_doc: Path,
    *,
    progress: list[Progress] | None = None,
    stop: threading.Event | None = None,
    **params: object,
) -> StageRecord:
    return run_plugin(
        CameraCalibrationPlugin(),
        microscope,
        CameraCalibrationParams(**params),  # type: ignore[arg-type]
        run_doc,
        on_progress=None if progress is None else progress.append,
        stop=stop,
    )


def _result(record: StageRecord) -> CameraCalibration:
    assert record.status is StageStatus.done, record
    assert record.result is not None
    return CameraCalibration.model_validate(record.result)


def _refusal(microscope: Microscope, run_doc: Path, **params: object) -> str:
    with pytest.raises(PluginRunError) as raised:
        _run(microscope, run_doc, **params)
    assert RunDocument.load(run_doc).stages[KIND].result is None
    return raised.value.reason


def _upright(
    objective: str | None, *, shape: tuple[int, int] = SHAPE
) -> CameraCalibration:
    """The calibration of the demo's upright sample camera, 1 µm a pixel, as a measurement gives it."""
    return CameraCalibration(
        objective=objective,
        image_shape_px=shape,
        matrix_um_per_px=((1.0, 0.0), (0.0, -1.0)),
        pixel_size_um=1.0,
        rotation_deg=0.0,
        mirrored=False,
        residual_um=0.01,
        response=0.9,
        return_error_um=0.3,
        step_um=STEP_UM,
    )


def _seed(
    calibration: CameraCalibration,
    *,
    profile: str = "demo",
    measured_utc: datetime | None = None,
) -> KeptRecord:
    """Keep ``calibration`` in the test's store, as a measurement of ``measured_utc`` (now by default)."""
    record = KeptRecord(
        kind=KIND,
        profile=profile,
        objective=calibration.objective,
        measured_utc=measured_utc or datetime.now(timezone.utc).replace(microsecond=0),
        run_doc="runs/earlier/run.json",
        result=calibration.model_dump(mode="json"),
    )
    keep(record)
    return record


def _textured(
    factory: SampleMicroscopeFactory,
    *,
    rotation_deg: float = 0.0,
    mirrored: bool = False,
) -> Microscope:
    return factory(shape=SHAPE, camera_rotation_deg=rotation_deg, mirrored=mirrored)


def _sparse(
    microscope: Microscope,
    cells_um: tuple[tuple[float, float], ...] = TWO_CELLS_UM,
    *,
    rotation_deg: float = 0.0,
) -> _SparseCamera:
    """Two cells of 5 µm and 3000 counts over the sensor's own pattern, no texture, at the stage's start."""
    x_um, y_um = _here(microscope)
    sample = PlateSample(
        texture_std=0.0,
        blobs=[Blob(x_um + dx, y_um + dy, 5.0, 3000.0) for dx, dy in cells_um],
    )
    camera = _SparseCamera(
        microscope,
        sample,
        pixel_size_um=1.0,
        shape=SHAPE,
        camera_rotation_deg=rotation_deg,
    )
    microscope.override(Camera, camera)
    return camera


def _counting(microscope: Microscope, **kwargs: object) -> _CountingStage:
    stage = _CountingStage(microscope.require(XYStage), **kwargs)  # type: ignore[arg-type]
    microscope.override(XYStage, stage)
    return stage


def _turn_of(line: str) -> float:
    matched = re.search(r"turned ([+-]\d+\.\d+)°", line)
    assert matched is not None, line
    return float(matched.group(1))


# ---------------------------------------------------------------- the keep


def test_a_measured_calibration_is_kept_for_the_stand_and_its_objective(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    stand_data_in_a_folder_of_the_test: Path,
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    before = datetime.now(timezone.utc).replace(microsecond=0)

    result = _result(_run(microscope, tmp_path / "run.json"))

    record = read_kept(KIND, profile="demo", objective=_objective(microscope))
    assert record is not None
    assert record.profile == "demo"
    assert record.objective == _objective(microscope) == result.objective
    assert CameraCalibration.model_validate(record.result) == result
    assert before <= record.measured_utc <= datetime.now(timezone.utc)
    assert record.measured_utc.microsecond == 0
    assert record.run_doc == (tmp_path / "run.json").as_posix()
    # In the test's own store, never in the developer's home.
    assert stand_data_root() == stand_data_in_a_folder_of_the_test
    assert kept_path(
        stand_data_in_a_folder_of_the_test, KIND, "demo", result.objective
    ).is_file()


def test_a_dry_run_and_a_reuse_keep_nothing(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    _result(_run(microscope, tmp_path / "measured.json"))
    path = kept_path(stand_data_root(), KIND, "demo", _objective(microscope))
    kept_bytes = path.read_bytes()
    kept_stat = path.stat().st_mtime_ns

    _result(
        _run(
            microscope, tmp_path / "copy.json", from_run_doc=tmp_path / "measured.json"
        )
    )
    _result(_run(microscope, tmp_path / "checked.json", from_kept=True))

    assert path.read_bytes() == kept_bytes
    assert path.stat().st_mtime_ns == kept_stat
    assert [p.name for p in path.parent.iterdir()] == [path.name]


def test_a_dry_run_measures_nothing_and_keeps_nothing(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    demo_microscope_dry.override(
        Camera,
        SampleCamera(
            demo_microscope_dry, PlateSample(), pixel_size_um=1.0, shape=SHAPE
        ),
    )

    with pytest.raises(PluginRunError, match="dry run cannot measure"):
        _run(demo_microscope_dry, tmp_path / "run.json")

    assert not any(stand_data_root().iterdir())


def test_a_keep_that_fails_leaves_the_calibration_done_and_says_so(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    not_a_folder = tmp_path / "a-file"
    not_a_folder.write_text("x", encoding="utf-8")
    monkeypatch.setenv(STAND_DATA_ENV, str(not_a_folder))
    microscope = _textured(demo_microscope_with_sample)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        record = _run(microscope, tmp_path / "run.json")

    result = _result(record)
    assert result.pixel_size_um == pytest.approx(1.0, rel=0.02)
    last = result.assumed[-1]
    assert last.startswith("not kept for the stand (")
    assert last.endswith("): a from_kept will not find it")
    # The OS's own words, not the error's class name: the OS gives them here.
    why = last[
        len("not kept for the stand (") : -len("): a from_kept will not find it")
    ]
    assert why
    assert "Error" not in why
    # The run's document says the same: the measurement is its result.
    assert _result(RunDocument.load(tmp_path / "run.json").stages[KIND]) == result
    warnings = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert any(
        "not kept for the stand in" in line and not_a_folder.as_posix() in line
        for line in warnings
    ), warnings


# ------------------------------------------------------- the reuse, checked


def test_the_kept_calibration_is_checked_and_copied_with_the_date_of_its_measurement(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    measured = _result(_run(microscope, tmp_path / "measured.json"))
    record = read_kept(KIND, profile="demo", objective=_objective(microscope))
    assert record is not None
    start = _here(microscope)
    stage = _counting(microscope)
    progress: list[Progress] = []

    result = _result(
        _run(microscope, tmp_path / "run.json", progress=progress, from_kept=True)
    )

    label = kept_label(KIND, "demo", _objective(microscope))
    assert result.reused_from == label
    assert result.return_error_um is None
    assert result.matrix_um_per_px == measured.matrix_um_per_px
    assert result.step_um == measured.step_um
    when = record.measured_utc.isoformat(timespec="seconds")
    # A clean measurement wrote no line of its own: the reuse has none to label and adds no
    # well line (the labelled lines are the seeded tests' below).
    assert measured.assumed == ()
    assert result.assumed[:-2] == ()
    assert result.assumed[-2] == (
        f"camera calibration reused from {label}, measured {when}"
    )
    checked = result.assumed[-1]
    assert checked.startswith("checked on the plate: turned ")
    assert checked.endswith("since measured (0.5° and 1.5 % allowed)")
    assert abs(_turn_of(checked)) < 0.2
    assert measured_of_a_reuse(result.assumed) == when
    # Two probes and a return, the stage back at its start.
    assert stage.moves == 3
    assert _here(microscope) == pytest.approx(start, abs=0.05)
    assert [(p.done, p.total, p.message) for p in progress] == [
        (1, 3, "+X check"),
        (2, 3, "+Y check"),
        (3, 3, "return"),
    ]


#: What a search's measurement said in B3's neighbour well on an earlier day: the lines
#: of the Ti2-E's 2026-12-07 calibration that read as today's in a reuse of 2026-12-15 (#1048).
SEARCH_LINE = (
    "field search in C3 took the stage's start as the well's centre, not read from "
    "a plate: field 2 calibrated, 1 passed over"
)
RETURN_LINE = (
    "the return could not be checked: the frame after it did not correlate (0.4)"
)


def _searched(objective: str | None) -> CameraCalibration:
    """``_upright``'s calibration as a search in C3 leaves it: two fields tried, and the two lines above."""
    return CameraCalibration.model_validate(
        {
            **_upright(objective).model_dump(),
            "assumed": [SEARCH_LINE, RETURN_LINE],
            "well": "C3",
            "fields_tried": [
                FieldTried(x_um=1000.0, y_um=2000.0, why="dark or flat").model_dump(),
                FieldTried(x_um=1200.0, y_um=2100.0).model_dump(),
            ],
        }
    )


def test_a_kept_reuse_labels_the_measurements_lines_with_its_date_and_leaves_its_own_unlabelled(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    # #1048: in B3 on 2026-12-15 the result said "field search in C3 took the stage's start
    # as the well's centre" and "the return could not be checked", the words of the
    # measurement of 2026-12-07, and the write-up took them for a stage in the wrong well.
    microscope = _textured(demo_microscope_with_sample)
    then = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=8)
    _seed(_searched(_objective(microscope)), measured_utc=then)

    result = _result(_run(microscope, tmp_path / "run.json", from_kept=True))

    on = then.date().isoformat()
    label = kept_label(KIND, "demo", _objective(microscope))
    assert result.assumed[:-2] == (
        f"measured {on}: {SEARCH_LINE}",
        f"measured {on}: {RETURN_LINE}",
        f"measured {on}: well C3 and fields_tried are of that measurement; "
        "this run searched no field",
    )
    # Today's are the reuse's and the check's, unlabelled and last as the design has them.
    assert result.assumed[-2] == (
        f"camera calibration reused from {label}, "
        f"measured {then.isoformat(timespec='seconds')}"
    )
    assert result.assumed[-1].startswith("checked on the plate: turned ")
    assert measured_of_a_reuse(result.assumed) == then.isoformat(timespec="seconds")


def test_a_kept_reuse_of_a_search_names_well_and_fields_tried_as_the_measurements(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    kept = _searched(_objective(microscope))
    record = _seed(kept)

    result = _result(_run(microscope, tmp_path / "run.json", from_kept=True))

    # The record describes the measurement (m3 §32.4): the fields are its own, unchanged, and
    # one line names them as such, with the keys the result's reader sees them under.
    assert result.well == "C3"
    assert result.fields_tried == kept.fields_tried
    assert (
        f"measured {record.measured_utc.date().isoformat()}: well C3 and fields_tried "
        "are of that measurement; this run searched no field"
    ) in result.assumed
    # No line speaks of the search or of the well without saying whose it is.
    for line in result.assumed:
        if "field search in" in line or "well C3" in line:
            assert line.startswith("measured "), line


def test_a_calibration_measured_where_the_stage_stood_names_no_well_when_reused(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    plain = CameraCalibration.model_validate(
        {**_upright(_objective(microscope)).model_dump(), "assumed": [RETURN_LINE]}
    )
    then = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=1)
    _seed(plain, measured_utc=then)

    result = _result(_run(microscope, tmp_path / "run.json", from_kept=True))

    on = then.date().isoformat()
    assert result.well is None
    assert result.assumed[:-2] == (f"measured {on}: {RETURN_LINE}",)


def test_a_dry_run_reuse_of_the_kept_calibration_labels_the_lines_too(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    demo_microscope_dry.override(
        Camera,
        SampleCamera(
            demo_microscope_dry, PlateSample(), pixel_size_um=1.0, shape=SHAPE
        ),
    )
    then = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=2)
    _seed(_searched(_objective(demo_microscope_dry)), measured_utc=then)

    result = _result(_run(demo_microscope_dry, tmp_path / "run.json", from_kept=True))

    on = then.date().isoformat()
    assert result.assumed[0] == f"measured {on}: {SEARCH_LINE}"
    assert result.assumed[-1] == "not checked on the plate: a dry run moves nothing"


def test_a_reuse_of_a_checked_reuse_keeps_the_measurement_date(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    then = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=3)
    _seed(_upright(_objective(microscope)), measured_utc=then)
    _result(_run(microscope, tmp_path / "checked.json", from_kept=True))

    copied = _result(
        _run(microscope, tmp_path / "copy.json", from_run_doc=tmp_path / "checked.json")
    )

    when = then.isoformat(timespec="seconds")
    assert measured_of_a_reuse(copied.assumed) == when
    dated = calibration_dated(
        KIND, tmp_path / "copy.json", profile="demo", dry_run=False
    )
    assert dated.measured == when
    assert dated.reused is not None


@pytest.mark.parametrize("rotation_deg", [0.9, -0.9], ids=["plus", "minus"])
def test_a_camera_turned_by_0_9_degrees_is_refused_and_an_expert_is_named(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    rotation_deg: float,
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    _result(_run(microscope, tmp_path / "measured.json"))
    path = kept_path(stand_data_root(), KIND, "demo", _objective(microscope))
    kept_bytes = path.read_bytes()
    microscope = _textured(demo_microscope_with_sample, rotation_deg=rotation_deg)
    start = _here(microscope)

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    assert reason.startswith("the camera turned ")
    turn = _turn_of(reason)
    # Measured on this demo: +0.95 and -0.90 (m3 §30.1); the limit is 0.5.
    assert 0.8 <= turn * math.copysign(1.0, rotation_deg) <= 1.1
    assert reason.endswith("(0.5° and 1.5 % allowed): an expert redoes it")
    assert _here(microscope) == pytest.approx(start, abs=0.05)
    # A refusal keeps the kept calibration as it was: an expert redoes it.
    assert path.read_bytes() == kept_bytes


def test_the_kept_calibration_holds_on_a_field_of_two_cells_over_a_still_background(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    _result(_run(microscope, tmp_path / "measured.json"))
    camera = _sparse(microscope)
    start = _here(microscope)
    # The premise: the plain correlation reads the camera's own pattern at zero.
    reference = camera.snap()
    microscope.require(XYStage).move_to_um(start[0] + STEP_UM, start[1])
    probe = camera.snap()
    microscope.require(XYStage).move_to_um(*start)
    first = measure_shift(reference, probe)
    assert (first.d_col_px, first.d_row_px) == (0.0, 0.0)

    result = _result(_run(microscope, tmp_path / "run.json", from_kept=True))

    assert abs(_turn_of(result.assumed[-1])) < 0.5
    assert _here(microscope) == pytest.approx(start, abs=0.05)


def test_a_turn_of_0_9_degrees_is_refused_on_the_same_sparse_field(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    _result(_run(microscope, tmp_path / "measured.json"))
    _sparse(microscope, rotation_deg=0.9)

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    assert reason.startswith("the camera turned ")
    # Measured on this demo: +1.02 to +1.08 (m3 §30.1).
    assert 0.8 <= _turn_of(reason) <= 1.3
    assert reason.endswith("an expert redoes it")


def test_a_field_with_no_cell_is_refused_as_unreadable_with_one_next_action(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    _seed(_upright(_objective(microscope)))
    _sparse(microscope, cells_um=())
    start = _here(microscope)

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    assert reason.startswith("the check could not read this field (its peaks stand ")
    assert reason.endswith("1.5 asked): move to a field with cells and run again")
    # The stage came back before the field was judged.
    assert _here(microscope) == pytest.approx(start, abs=0.05)


def test_a_camera_turned_beyond_the_window_is_named_moved_not_unreadable(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    _seed(_upright(_objective(microscope)))
    microscope = _textured(demo_microscope_with_sample, rotation_deg=30.0)

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    assert reason.startswith("the image moved ")
    assert "px from where the kept calibration of " in reason
    assert reason.endswith("the camera was turned or changed; an expert redoes it")


def test_a_mirrored_image_is_refused(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    _seed(_upright(_objective(microscope)))
    microscope = _textured(demo_microscope_with_sample, mirrored=True)

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    # A mirror puts the +X probe's content 192 px from where the upright camera
    # does, far outside the window: the image moved, the camera was changed.
    assert reason.startswith("the image moved 192 px from where the kept calibration")


# ------------------------------------------------------------ the refusals


def test_nothing_kept_names_the_expert_step(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    stage = _counting(microscope)

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    assert reason == (
        f"no camera calibration is kept for demo at {_objective(microscope)}: an "
        "expert runs camera-calibration there, on a field with cells"
    )
    assert stage.moves == 0


def test_an_unreadable_record_is_refused_with_a_reason_of_sixty_characters_at_most(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    path = kept_path(stand_data_root(), KIND, "demo", _objective(microscope))
    path.parent.mkdir(parents=True)
    path.write_bytes(b"{ not json at all, hand-edited")
    stage = _counting(microscope)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    head = f"the kept calibration at {_objective(microscope)} cannot be read ("
    tail = "): an expert redoes it"
    assert reason.startswith(head)
    assert reason.endswith(tail)
    cut = reason[len(head) : -len(tail)]
    assert len(cut) == 60
    assert cut.endswith("…")
    assert cut.startswith("not JSON")
    # The WARNING carries the whole reason.
    warnings = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert any(cut[:-1] in line and len(line) > len(cut) + 40 for line in warnings)
    assert stage.moves == 0


def test_a_kept_result_that_is_not_a_calibration_is_refused(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    keep(
        KeptRecord(
            kind=KIND,
            profile="demo",
            objective=_objective(microscope),
            measured_utc=datetime.now(timezone.utc),
            run_doc=None,
            result={"pixel_size_um": 1.0},
        )
    )

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    assert "cannot be read (its result: " in reason
    assert reason.endswith("): an expert redoes it")


def test_a_kept_step_over_the_largest_probe_is_refused_before_anything_moves(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """FM-121: a hand-edited step would be sent as an absolute move no jog guard covers."""
    microscope = _textured(demo_microscope_with_sample)
    far = _upright(_objective(microscope)).model_dump()
    far["step_um"] = 50_000.0
    _seed(CameraCalibration.model_validate(far))
    stage = _counting(microscope)

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    assert "cannot be read (its step of 50000 µm is over 2000 µm)" in reason
    assert stage.moves == 0


def test_a_kept_step_too_short_to_check_is_refused_before_anything_moves(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    short = _upright(_objective(microscope)).model_dump()
    short["step_um"] = 30.0
    _seed(CameraCalibration.model_validate(short))
    stage = _counting(microscope)

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    assert reason.startswith(
        f"the kept calibration at {_objective(microscope)} probes 30 px, too short"
    )
    assert reason.endswith("an expert redoes it with a longer step_um")
    assert stage.moves == 0


def test_a_kept_calibration_older_than_the_profile_allows_is_refused_with_its_age_and_the_limit(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    microscope.profile = microscope.profile.model_copy(
        update={"kept": KeptSection(camera_calibration_max_age_days=14.0)}
    )
    then = datetime.now(timezone.utc) - timedelta(days=15.0)
    _seed(_upright(_objective(microscope)), measured_utc=then)
    stage = _counting(microscope)

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    assert reason == (
        f"the kept calibration at {_objective(microscope)} was measured "
        f"{then.date().isoformat()}, 15.0 days ago, over the 14 days the profile "
        "allows: an expert redoes it"
    )
    assert stage.moves == 0


def test_the_age_limit_is_the_profiles(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    microscope.profile = microscope.profile.model_copy(
        update={"kept": KeptSection(camera_calibration_max_age_days=2.5)}
    )
    _seed(
        _upright(_objective(microscope)),
        measured_utc=datetime.now(timezone.utc) - timedelta(days=3.0),
    )

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    assert "3.0 days ago, over the 2.5 days the profile allows" in reason


def test_a_kept_calibration_dated_in_the_future_is_refused(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    then = datetime.now(timezone.utc) + timedelta(hours=2)
    _seed(_upright(_objective(microscope)), measured_utc=then)
    stage = _counting(microscope)

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    assert reason == (
        f"the kept calibration at {_objective(microscope)} is dated "
        f"{then.date().isoformat()}, after this PC's clock: an expert redoes it"
    )
    assert stage.moves == 0


def test_a_kept_calibration_of_another_frame_shape_is_refused(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    _seed(_upright(_objective(microscope), shape=(512, 512)))
    stage = _counting(microscope)

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    assert reason == (
        f"the kept calibration at {_objective(microscope)} is of a 512 x 512 frame, "
        "the camera gives 384 x 512: an expert redoes it at this binning"
    )
    assert stage.moves == 0


def test_a_dry_run_reuses_the_kept_calibration_unchecked_and_says_so(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    demo_microscope_dry.override(
        Camera,
        SampleCamera(
            demo_microscope_dry, PlateSample(), pixel_size_um=1.0, shape=SHAPE
        ),
    )
    record = _seed(_upright(_objective(demo_microscope_dry)))
    stage = _counting(demo_microscope_dry)

    result = _result(_run(demo_microscope_dry, tmp_path / "run.json", from_kept=True))

    assert result.reused_from == kept_label(
        KIND, "demo", _objective(demo_microscope_dry)
    )
    assert result.assumed[-1] == "not checked on the plate: a dry run moves nothing"
    assert measured_of_a_reuse(result.assumed) == record.measured_utc.isoformat(
        timespec="seconds"
    )
    assert stage.moves == 0


def test_a_dry_run_refuses_as_a_real_run_does_for_nothing_kept(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    demo_microscope_dry.override(
        Camera,
        SampleCamera(
            demo_microscope_dry, PlateSample(), pixel_size_um=1.0, shape=SHAPE
        ),
    )

    reason = _refusal(demo_microscope_dry, tmp_path / "run.json", from_kept=True)

    assert reason.startswith("no camera calibration is kept for demo at ")


# ------------------------------------------- FM-88: a stop or a fault in the check


def test_a_stop_during_the_check_leaves_the_stage_where_it_is(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    _seed(_upright(_objective(microscope)))
    start = _here(microscope)
    stop = threading.Event()
    seen: list[Progress] = []

    def after_the_first_probe(progress: Progress) -> None:
        seen.append(progress)
        if progress.done == 1:
            stop.set()

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        record = run_plugin(
            CameraCalibrationPlugin(),
            microscope,
            CameraCalibrationParams(from_kept=True),
            tmp_path / "run.json",
            on_progress=after_the_first_probe,
            stop=stop,
        )

    assert record.status is StageStatus.stopped
    assert record.result is None
    assert _here(microscope) == pytest.approx((start[0] + STEP_UM, start[1]), abs=0.05)
    assert any("left at" in r.getMessage() for r in caplog.records if r.name == LOGGER)


def test_a_fault_during_the_check_leaves_the_stage_where_it_is(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    _seed(_upright(_objective(microscope)))
    start = _here(microscope)
    stage = _counting(microscope, fail_on_move=2)

    with (
        caplog.at_level(logging.WARNING, logger=LOGGER),
        pytest.raises(HardwareError, match="did not answer"),
    ):
        _run(microscope, tmp_path / "run.json", from_kept=True)

    # The +X probe and the +Y probe that failed: no return after a fault.
    assert stage.moves == 2
    assert _here(microscope) == pytest.approx((start[0] + STEP_UM, start[1]), abs=0.05)
    assert any("left at" in r.getMessage() for r in caplog.records if r.name == LOGGER)
    assert RunDocument.load(tmp_path / "run.json").stages[KIND].status is (
        StageStatus.failed
    )


# --------------------------------------------------------- the parameters


def test_from_kept_with_from_run_doc_is_refused_before_anything_is_written(
    tmp_path: Path,
) -> None:
    with pytest.raises(
        ValidationError, match="give from_run_doc or from_kept, not both"
    ):
        CameraCalibrationParams(from_kept=True, from_run_doc=tmp_path / "other.json")
    assert not any(tmp_path.iterdir())
    assert CameraCalibrationParams().from_kept is False


def test_from_kept_through_the_command_line_pairs(tmp_path: Path) -> None:
    from smc.plugins.params import ParamsError, parse_params

    assert parse_params(CameraCalibrationParams, ["from_kept=true"]).from_kept is True
    with pytest.raises(ParamsError, match="not both"):
        parse_params(
            CameraCalibrationParams,
            ["from_kept=true", f"from_run_doc={tmp_path / 'other.json'}"],
        )


# ----------------------------------------------------------- FM-205: lengths


def _ti2(microscope: Microscope) -> Microscope:
    """The demo stand named as the Ti2-E, its objective in place the Ti2-E's longest label."""
    microscope.profile = microscope.profile.model_copy(
        update={"microscope": MicroscopeSection(name=TI2_PROFILE)}
    )
    microscope.override(
        ObjectiveTurret,
        _NamedTurret(microscope.require(ObjectiveTurret), TI2_OBJECTIVE),
    )
    return microscope


def test_every_refusal_is_under_160_characters_with_the_ti2_longest_label(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    microscope = _ti2(_textured(demo_microscope_with_sample))
    assert _objective(microscope) == TI2_OBJECTIVE
    upright = _upright(TI2_OBJECTIVE)
    now = datetime.now(timezone.utc)
    reasons: dict[str, str] = {}

    reasons["nothing kept"] = _refusal(microscope, tmp_path / "a.json", from_kept=True)
    path = kept_path(stand_data_root(), KIND, TI2_PROFILE, TI2_OBJECTIVE)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"{ not json at all, hand-edited, and long enough to be cut")
    reasons["unreadable"] = _refusal(microscope, tmp_path / "b.json", from_kept=True)
    _seed(_upright(TI2_OBJECTIVE, shape=(1412, 1412)), profile=TI2_PROFILE)
    reasons["shape"] = _refusal(microscope, tmp_path / "c.json", from_kept=True)
    _seed(upright, profile=TI2_PROFILE, measured_utc=now + timedelta(days=300))
    reasons["future"] = _refusal(microscope, tmp_path / "d.json", from_kept=True)
    _seed(upright, profile=TI2_PROFILE, measured_utc=now - timedelta(days=364.9))
    microscope.profile = microscope.profile.model_copy(
        update={"kept": KeptSection(camera_calibration_max_age_days=364.5)}
    )
    reasons["age"] = _refusal(microscope, tmp_path / "e.json", from_kept=True)
    microscope.profile = microscope.profile.model_copy(update={"kept": KeptSection()})
    short = upright.model_dump()
    short["step_um"] = 30.0
    _seed(CameraCalibration.model_validate(short), profile=TI2_PROFILE)
    reasons["short"] = _refusal(microscope, tmp_path / "f.json", from_kept=True)
    _seed(upright, profile=TI2_PROFILE)
    microscope = _ti2(_textured(demo_microscope_with_sample, rotation_deg=-0.9))
    reasons["turned"] = _refusal(microscope, tmp_path / "g.json", from_kept=True)
    microscope = _ti2(_textured(demo_microscope_with_sample, rotation_deg=-30.0))
    reasons["moved"] = _refusal(microscope, tmp_path / "h.json", from_kept=True)
    _sparse(microscope, cells_um=())
    reasons["unread field"] = _refusal(microscope, tmp_path / "i.json", from_kept=True)
    # #793: a matrix that cannot be inverted, and a relative store (its value cut to 40).
    _seed(
        CameraCalibration.model_validate(
            {**upright.model_dump(), "matrix_um_per_px": ((1.0, 0.0), (0.0, 0.0))}
        ),
        profile=TI2_PROFILE,
    )
    reasons["matrix"] = _refusal(microscope, tmp_path / "j.json", from_kept=True)
    typed = "a-relative-folder-" + "x" * 80
    monkeypatch.setenv(STAND_DATA_ENV, typed)
    reasons["relative store"] = _refusal(
        microscope, tmp_path / "k.json", from_kept=True
    )

    for what, reason in reasons.items():
        assert len(reason) < 160, (what, len(reason), reason)
        # No angle bracket: the page puts the text in a pane parsed as HTML (#625).
        assert "<" not in reason, (what, reason)
        assert ">" not in reason, (what, reason)
    assert TI2_OBJECTIVE in reasons["nothing kept"]
    assert reasons["turned"].startswith("the camera turned -")
    assert TI2_OBJECTIVE in reasons["matrix"]
    assert "its matrix cannot be inverted, determinant 0" in reasons["matrix"]
    # The value is cut to 40 characters, the last one an ellipsis (the WARNING has it whole).
    assert reasons["relative store"] == (
        f'the stand\'s store is the relative path "{typed[:39]}…": set '
        "SMC_STAND_DATA to a full path and run again"
    )


# ------------------------------------- the review of #773: what each guard holds


class _FlatAfterCamera(SampleCamera):
    """A sample camera whose frames from the numbered snap on are flat: the light went off."""

    def __init__(self, *args: object, flat_from: int, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self._flat_from = flat_from
        self.snaps = 0

    def snap(self) -> np.ndarray:
        self.snaps += 1
        frame = super().snap()
        if self.snaps >= self._flat_from:
            return np.full_like(frame, 100)
        return frame


def test_a_pixel_size_changed_by_3_percent_is_refused(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = demo_microscope_with_sample(shape=SHAPE, pixel_size_um=1.03)
    _seed(_upright(_objective(microscope)))
    start = _here(microscope)

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    # The content lands 3 px off a 96-px probe: inside the window, so the scale is
    # what refuses it (a magnifier lever, a camera adapter changed).
    assert reason.startswith("the camera turned +0.00° and its pixel size changed ")
    scale = re.search(r"changed ([+-]\d+\.\d+) %", reason)
    assert scale is not None
    assert 2.5 <= float(scale.group(1)) <= 3.5
    assert reason.endswith("(0.5° and 1.5 % allowed): an expert redoes it")
    assert _here(microscope) == pytest.approx(start, abs=0.05)


def test_the_turn_and_scale_limits_are_the_profiles(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = demo_microscope_with_sample(
        shape=SHAPE, pixel_size_um=1.03, camera_rotation_deg=0.9
    )
    microscope.profile = microscope.profile.model_copy(
        update={
            "kept": KeptSection(
                camera_calibration_max_turn_deg=1.5,
                camera_calibration_max_scale_pct=5.0,
            )
        }
    )
    _seed(_upright(_objective(microscope)))

    result = _result(_run(microscope, tmp_path / "run.json", from_kept=True))

    assert result.assumed[-1].endswith("since measured (1.5° and 5 % allowed)")
    assert 0.8 <= _turn_of(result.assumed[-1]) <= 1.1


def test_an_image_mirrored_against_the_kept_calibration_is_refused(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    # A kept record that says mirrored over an upright matrix: the only way the demo
    # reaches the branch, since a real mirror moves a probe out of the window first.
    flipped = _upright(_objective(microscope)).model_dump()
    flipped["mirrored"] = True
    _seed(CameraCalibration.model_validate(flipped))

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    assert reason.startswith("the camera's image is mirrored against the kept ")
    assert reason.endswith(": an expert redoes it")


def test_a_dark_reference_is_refused_before_the_check_moves(
    demo_microscope: Microscope, tmp_path: Path
) -> None:
    demo_microscope.override(
        Camera,
        _FlatAfterCamera(
            demo_microscope, PlateSample(), pixel_size_um=1.0, shape=SHAPE, flat_from=1
        ),
    )
    _seed(_upright(_objective(demo_microscope)))
    stage = _counting(demo_microscope)

    reason = _refusal(demo_microscope, tmp_path / "run.json", from_kept=True)

    assert reason.startswith("the camera's frame is dark or flat")
    assert reason.endswith("nothing was moved")
    assert stage.moves == 0


def test_a_dark_probe_frame_is_refused_after_the_return_and_names_the_check_probe(
    demo_microscope: Microscope, tmp_path: Path
) -> None:
    camera = _FlatAfterCamera(
        demo_microscope, PlateSample(), pixel_size_um=1.0, shape=SHAPE, flat_from=2
    )
    demo_microscope.override(Camera, camera)
    _seed(_upright(_objective(demo_microscope)))
    stage = _counting(demo_microscope)
    start = _here(demo_microscope)

    reason = _refusal(demo_microscope, tmp_path / "run.json", from_kept=True)

    # The measurement's text, the probe named as the check's (m3 §30.5 step 5). It
    # is the measurement's 205 characters, over the strip's 160 there as well.
    assert reason.startswith("the frame after the +X check is dark or flat")
    assert reason.endswith("the stage was sent back to its start")
    assert stage.moves == 3
    assert _here(demo_microscope) == pytest.approx(start, abs=0.05)


def test_the_check_waits_for_the_stage_before_its_start_is_read(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """FM-85: the demo stage reports a fraction of a move that is still under way."""
    microscope = _textured(demo_microscope_with_sample)
    _seed(_upright(_objective(microscope)))
    microscope.core.setXYPosition(300.0, 200.0)  # not waited for, on purpose

    _result(_run(microscope, tmp_path / "run.json", from_kept=True))

    assert _here(microscope) == pytest.approx((300.0, 200.0), abs=0.05)


def test_a_stop_after_the_second_check_probe_sends_no_return(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    _seed(_upright(_objective(microscope)))
    stage = _counting(microscope)
    start = _here(microscope)
    stop = threading.Event()

    def after_the_second_probe(progress: Progress) -> None:
        if progress.done == 2:
            stop.set()

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        record = run_plugin(
            CameraCalibrationPlugin(),
            microscope,
            CameraCalibrationParams(from_kept=True),
            tmp_path / "run.json",
            on_progress=after_the_second_probe,
            stop=stop,
        )

    assert record.status is StageStatus.stopped
    assert stage.moves == 2
    assert _here(microscope) == pytest.approx((start[0], start[1] + STEP_UM), abs=0.05)
    assert any("left at" in r.getMessage() for r in caplog.records if r.name == LOGGER)


def test_the_check_waits_settle_ms_after_each_move(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from smc.plugins.api import RunContext

    microscope = _textured(demo_microscope_with_sample)
    _seed(_upright(_objective(microscope)))
    waits: list[float] = []
    real = RunContext.wait_s

    def recorded(self: RunContext, seconds: float) -> None:
        waits.append(seconds)
        real(self, seconds)

    monkeypatch.setattr(RunContext, "wait_s", recorded)

    _result(_run(microscope, tmp_path / "run.json", from_kept=True, settle_ms=20.0))

    assert waits == [0.02, 0.02, 0.02]


def test_a_stage_that_went_nowhere_is_named_not_the_field(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """#614, FM-222: the stage accepted the probes and read its start; the frames are not the cause."""
    microscope = _textured(demo_microscope_with_sample)
    _seed(_upright(_objective(microscope)))
    _counting(microscope, dead=True)

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    assert reason.startswith("the stage read its start after the +X check (0.0 µm")
    assert "so the frames are not the cause; check the stage" in reason
    assert "move to a field with cells" not in reason


def test_a_keep_with_no_home_folder_leaves_the_calibration_done(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_home() -> Path:
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.delenv(STAND_DATA_ENV)
    monkeypatch.setattr(Path, "home", staticmethod(no_home))
    microscope = _textured(demo_microscope_with_sample)

    result = _result(_run(microscope, tmp_path / "run.json"))

    assert result.assumed[-1] == (
        "not kept for the stand (RuntimeError): a from_kept will not find it"
    )

    reason = _refusal(microscope, tmp_path / "reuse.json", from_kept=True)

    assert reason == (
        "the stand's store has no folder (this account has no home folder): set "
        "SMC_STAND_DATA to the stand's store and run again"
    )


def test_a_keep_under_a_profile_with_an_empty_name_leaves_the_calibration_done(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    microscope.profile = microscope.profile.model_copy(
        update={"microscope": MicroscopeSection(name="")}
    )

    result = _result(_run(microscope, tmp_path / "run.json"))

    assert result.assumed[-1] == (
        "not kept for the stand (ValidationError): a from_kept will not find it"
    )


def test_a_failed_rename_leaves_no_temporary_file_and_no_repr_in_the_warning(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import os

    import smc.run.files as files_module

    real_replace = os.replace

    def refuse(src: str | Path, dst: str | Path) -> None:
        # Only the store's record is held open; the run document is written.
        if "camera-calibration@" not in str(dst):
            real_replace(src, dst)
            return
        raise PermissionError(13, "held open by another process", str(dst))

    microscope = _textured(demo_microscope_with_sample)
    monkeypatch.setattr(files_module.os, "replace", refuse)
    monkeypatch.setattr(files_module, "_LOCK_WAIT_S", 0.0)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        result = _result(_run(microscope, tmp_path / "run.json"))

    assert result.assumed[-1] == (
        "not kept for the stand (held open by another process): a from_kept will "
        "not find it"
    )
    folder = kept_path(stand_data_root(), KIND, "demo", result.objective).parent
    assert not list(folder.glob("*.smc-tmp"))
    warnings = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert any(line.endswith(": held open by another process") for line in warnings)
    assert not any("Errno" in line for line in warnings)


def test_a_kept_result_of_another_objective_is_refused(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    other = _upright("another objective")
    keep(
        KeptRecord(
            kind=KIND,
            profile="demo",
            objective=_objective(microscope),
            measured_utc=datetime.now(timezone.utc),
            run_doc=None,
            result=other.model_dump(mode="json"),
        )
    )

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    assert "cannot be read (its result is of another objective)" in reason


# --------------------------------- #793: what the review of #791 left, each guard held


#: The last ``assumed`` line of a measurement that fits poorly (m3 §30.9), written here.
NOT_KEPT_POOR_FIT = (
    "not kept for the stand: it fits poorly, so the calibration kept before, if any, "
    "stands"
)
POOR_FIT_LINE = (
    "step of 20 µm fits poorly (20 px, under a tenth of the 384 px frame): "
    "run again with step_um=96"
)


def _with(calibration: CameraCalibration, **changes: object) -> CameraCalibration:
    """``calibration`` with fields changed, through validation (never ``model_copy``)."""
    return CameraCalibration.model_validate({**calibration.model_dump(), **changes})


def test_a_measurement_that_fits_poorly_does_not_replace_the_kept_calibration(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    good = _result(_run(microscope, tmp_path / "good.json"))
    assert good.step_um == STEP_UM
    path = kept_path(stand_data_root(), KIND, "demo", _objective(microscope))
    before = path.read_bytes()

    with caplog.at_level(logging.INFO, logger=LOGGER):
        quick = _result(_run(microscope, tmp_path / "quick.json", step_um=20.0))

    # The precision line stays first, where the page's strip reads it; the new one is last.
    assert quick.assumed[0] == POOR_FIT_LINE
    assert quick.assumed[-1] == NOT_KEPT_POOR_FIT
    assert len(NOT_KEPT_POOR_FIT) == 86
    assert "<" not in NOT_KEPT_POOR_FIT
    assert ">" not in NOT_KEPT_POOR_FIT
    infos = [
        r.getMessage()
        for r in caplog.records
        if r.name == LOGGER and r.levelno == logging.INFO
    ]
    assert (
        "the camera calibration was not kept for the stand: it fits poorly "
        "(20 px, under a tenth of the 384 px frame)"
    ) in infos
    # The record is byte for byte as it was, and a reuse still reads the step of 96.
    assert path.read_bytes() == before
    assert [p.name for p in path.parent.iterdir()] == [path.name]
    reused = _result(_run(microscope, tmp_path / "reuse.json", from_kept=True))
    assert reused.step_um == STEP_UM
    # The run's own result is that measurement: its document says the same.
    assert _result(RunDocument.load(tmp_path / "quick.json").stages[KIND]) == quick


def test_a_measurement_that_fits_poorly_is_kept_nowhere_when_nothing_is_kept(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)

    quick = _result(_run(microscope, tmp_path / "quick.json", step_um=20.0))

    assert quick.assumed[-1] == NOT_KEPT_POOR_FIT
    assert list(stand_data_root().rglob("*")) == []
    reason = _refusal(microscope, tmp_path / "reuse.json", from_kept=True)
    assert reason.startswith("no camera calibration is kept for demo at ")


def test_a_measurement_that_fits_replaces_a_kept_one_that_fits_poorly(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _textured(demo_microscope_with_sample)
    seeded = _seed(_with(_upright(_objective(microscope)), step_um=20.0))
    assert seeded.result["step_um"] == 20.0
    path = kept_path(stand_data_root(), KIND, "demo", _objective(microscope))

    good = _result(_run(microscope, tmp_path / "good.json"))

    assert good.assumed == ()
    kept = read_kept(KIND, profile="demo", objective=_objective(microscope))
    assert kept is not None
    assert CameraCalibration.model_validate(kept.result).step_um == STEP_UM
    assert [p.name for p in path.parent.iterdir()] == [path.name]


@pytest.mark.parametrize("step_um", [20.0, STEP_UM])
def test_the_decision_to_keep_is_the_measurements_own_judgement(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path, step_um: float
) -> None:
    microscope = _textured(demo_microscope_with_sample)

    result = _result(_run(microscope, tmp_path / "run.json", step_um=step_um))

    # Not empty exactly when the measurement wrote its own precision line.
    says_so = any(
        line.startswith("step of ") and "fits poorly" in line for line in result.assumed
    )
    assert says_so is (step_um == 20.0)
    assert bool(precision_reasons_of(result)) is says_so
    kept = read_kept(KIND, profile="demo", objective=_objective(microscope))
    assert (kept is None) is says_so


def test_a_residual_over_its_share_of_the_step_is_a_reason_not_to_keep() -> None:
    base = _upright("10x")
    # 40 % of the step is far over the share the measurement tolerates (5 %); 1 % is not.
    over = _with(base, residual_um=0.4 * base.step_um)
    under = _with(base, residual_um=0.01 * base.step_um)
    assert len(precision_reasons_of(over)) == 1
    assert precision_reasons_of(over)[0].startswith(
        "residual 38.4 µm, 40 % of the step"
    )
    assert precision_reasons_of(under) == ()
    # A short step is a reason of its own: 20 px of a 384 px frame.
    assert precision_reasons_of(_with(base, step_um=20.0)) == (
        "20 px, under a tenth of the 384 px frame",
    )


@pytest.mark.parametrize(
    ("matrix", "determinant"),
    [
        (((1.0, 0.0), (0.0, 0.0)), "0"),
        (((1.0, 2.0), (0.5, 1.0)), "0"),
        # A determinant of -0.0 reads as "0", not as a sign; one under the floor of
        # 1e-12 is told as it is, to three figures.
        (((-1.0, 0.0), (0.0, 0.0)), "0"),
        (((1e-7, 0.0), (0.0, 1e-7)), "1e-14"),
    ],
    ids=["a-zero-row", "parallel-rows", "negative-zero", "under-the-floor"],
)
@pytest.mark.parametrize("dry_run", [False, True], ids=["real-run", "dry-run"])
def test_a_kept_matrix_that_cannot_be_inverted_is_refused_naming_the_matrix_before_anything_moves(
    request: pytest.FixtureRequest,
    tmp_path: Path,
    matrix: tuple[tuple[float, float], tuple[float, float]],
    determinant: str,
    dry_run: bool,
) -> None:
    if dry_run:
        microscope = request.getfixturevalue("demo_microscope_dry")
        microscope.override(
            Camera,
            SampleCamera(microscope, PlateSample(), pixel_size_um=1.0, shape=SHAPE),
        )
    else:
        microscope = _textured(request.getfixturevalue("demo_microscope_with_sample"))
    _seed(_with(_upright(_objective(microscope)), matrix_um_per_px=matrix))
    stage = _counting(microscope)

    reason = _refusal(microscope, tmp_path / "run.json", from_kept=True)

    assert reason == (
        f"the kept calibration at {_objective(microscope)} cannot be read (its "
        f"matrix cannot be inverted, determinant {determinant}): an expert redoes it"
    )
    # Not the probe that a longer step cannot cure.
    assert "too short" not in reason
    assert "step_um" not in reason
    assert stage.moves == 0


def test_a_relative_store_is_a_refusal_on_the_reuse_and_a_last_assumed_line_on_the_keep(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.setenv(STAND_DATA_ENV, "stand-data")
    microscope = _textured(demo_microscope_with_sample)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        result = _result(_run(microscope, tmp_path / "run.json"))

    assert result.assumed[-1] == (
        "not kept for the stand (SMC_STAND_DATA is a relative path): a from_kept "
        "will not find it"
    )
    warnings = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert any(
        'SMC_STAND_DATA is the relative path "stand-data"' in line for line in warnings
    ), warnings
    stage = _counting(microscope)

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        reason = _refusal(microscope, tmp_path / "reuse.json", from_kept=True)

    assert reason == (
        'the stand\'s store is the relative path "stand-data": set SMC_STAND_DATA to '
        "a full path and run again"
    )
    assert stage.moves == 0
    # The refusal's value is cut to 40 characters; the WARNING has it whole (FM-205).
    assert any(
        'SMC_STAND_DATA is the relative path "stand-data"' in r.getMessage()
        for r in caplog.records
        if r.name == LOGGER
    )
    # Neither the keep nor the reuse made the folder where the working directory is.
    assert list(cwd.iterdir()) == []


def test_a_measurement_that_fits_poorly_is_judged_before_the_store_is_touched(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A store that cannot be used (a relative path) changes nothing for a measurement
    # that is not kept anyway: the line says it fits poorly, not that the store failed.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(STAND_DATA_ENV, "stand-data")
    microscope = _textured(demo_microscope_with_sample)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        quick = _result(_run(microscope, tmp_path / "quick.json", step_um=20.0))

    assert quick.assumed[-1] == NOT_KEPT_POOR_FIT
    assert not any("SMC_STAND_DATA" in line for line in quick.assumed)
    records = [r for r in caplog.records if r.name == LOGGER]
    assert not [r for r in records if r.levelno >= logging.WARNING], records
    assert any("it fits poorly (" in r.getMessage() for r in records)


def test_the_info_of_a_measurement_that_fits_poorly_lists_every_reason(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(
        "smc.plugins.camera_calibration.plugin.precision_reasons",
        lambda fitted, step_um, image_shape_px: (
            "20 px, under a tenth of the 384 px frame",
            "residual 60.0 µm, 300 % of the step",
        ),
    )
    microscope = _textured(demo_microscope_with_sample)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        _result(_run(microscope, tmp_path / "run.json"))

    infos = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert (
        "the camera calibration was not kept for the stand: it fits poorly "
        "(20 px, under a tenth of the 384 px frame; residual 60.0 µm, 300 % of the step)"
    ) in infos
