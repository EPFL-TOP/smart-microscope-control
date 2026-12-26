"""``scan-plan`` on the demo devices: which pixel size and matrix a plan rests on (m3 §7.3, #21).

The plugin reads the camera's frame and pixel size and the turret, and moves
nothing. What these tests are about is where the numbers come from and what the
result says about them: the demo's camera reports 0.5 µm on a 300 x 512 frame
(``demo_microscope_with_sample``), while its turret's profile says 0.65 µm for
the 10x in place and 0.1625 µm for the 40x, so the camera's size and the turret's
cannot agree by accident, and a plan that took the wrong one is seen. The frame
is not square (FM-73). Every ``assumed`` line and every reason is asserted whole
(FM-45), because a word such as ``objective`` is also in the objective's name.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

import pytest
import useq
from pydantic import ValidationError

from log_lines import records_of
from objective_offsets_stand import (
    FORTY,
    NOT_MEASURED,
    SHIFT_TEN_TO_FORTY,
    TEN,
    opened,
    profile_with_offsets,
)
from recording_autofocus import RecordingAutofocus
from smc.hardware import Microscope
from smc.hardware.capabilities import Autofocus, Camera, ObjectiveTurret
from smc.plugins import PluginRunError, load, run_plugin
from smc.plugins.geometry import Matrix2, pixel_matrix, pixel_of_stage
from smc.plugins.scan_plan.algorithm import estimate_s, grid_size
from smc.plugins.scan_plan.plugin import ScanPlanParams, ScanPlanPlugin
from smc.plugins.slots import (
    CameraCalibration,
    PlateResult,
    ScanPlanResult,
    TimingsResult,
    well_geometry,
)
from smc.run import RunDocument, StageRecord, StageStatus, write_stage
from smc.testing.fixtures import SampleMicroscopeFactory
from smc.testing.synthetic import PlateSample, SampleCamera

pytestmark = pytest.mark.demo

SHAPE = (300, 512)  # (height, width): not square, on purpose (FM-73)
PIXEL_UM = 0.5  # what the camera reports; the profile says 0.65 for the 10x in place
IN_PLACE = TEN
#: The labels of the demo's turret, in position order.
LABELS = (
    "Nikon 40X Plan Fluor ELWD, Nikon 10X S Fluor, Objective-2, "
    "Nikon 20X Plan Fluor ELWD, Objective-4, Objective-5"
)
#: A small explicit grid, for the tests that are not about the grid.
SMALL = {"rows": 2, "columns": 2}
NO_PIXEL_SIZE = (
    "no pixel size for {objective}: run camera-calibration with it in place, "
    "or add it to the profile's [camera] pixel_size_um"
)
NO_CALIBRATION = (
    "no camera calibration for {objective}: rotation 0 and no mirror assumed"
)
#: What a calibration set aside for its objective says to do (m3 §23.3 (4)).
GIVE_CALIBRATION = (
    "; give calibration, a run document whose camera-calibration was made with "
    "{now} in place"
)
#: The refusal of a given calibration of another objective (m3 §23.3 (2)).
CALIBRATION_OF_ANOTHER_OBJECTIVE = (
    "the calibration in {where} is of {was}, the plan is for {now}: give "
    "calibration a run document whose camera-calibration was made with {now} in place"
)
#: The refusal of a given calibration of another frame (m3 §23.3 (2)).
CALIBRATION_OF_ANOTHER_FRAME = (
    "the calibration in {where} is of a frame of {was}, the camera gives {now} "
    "(binning or the region changed): run camera-calibration into it again with "
    "this camera setting"
)
#: When ``_seed`` says the calibration was measured.
SEEDED_AT = "2026-10-27T09:30:00+00:00"
#: The ``estimate:`` lines of m3 §7.4 D5, whole (FM-45): the lock line of a plan
#: that counts locks, and the line of what the figure leaves out, in its two forms.
LOCKS_ASSUMED = (
    "estimate: the autofocus holds its lock between fields and locks again once "
    "in each well ({n}); one that refocuses at each field would take longer"
)
LEFT_OUT_WITH_LOCKS = (
    "estimate: the timed moves, locks and snaps; it leaves out each frame's "
    "write, a lock lost in a well, a channel change, the cells, the report and "
    "the export"
)
LEFT_OUT_WITHOUT_LOCKS = (
    "estimate: the timed moves and snaps; it leaves out each frame's write, a "
    "channel change, the cells, the report and the export"
)
ONE_LOCK_LINES = (LOCKS_ASSUMED.format(n="1 lock"), LEFT_OUT_WITH_LOCKS)
TWO_LOCK_LINES = (LOCKS_ASSUMED.format(n="2 locks"), LEFT_OUT_WITH_LOCKS)


def _matrix(pixel_size_um: float, rotation_deg: float, mirrored: bool) -> Matrix2:
    """``ps * R(theta) * diag(s, -1)`` of m3 §3.1, written here and not taken from the code."""
    angle = math.radians(rotation_deg)
    cos, sin = math.cos(angle), math.sin(angle)
    sign = -1.0 if mirrored else 1.0
    return (
        (pixel_size_um * cos * sign, pixel_size_um * sin),
        (pixel_size_um * sin * sign, -pixel_size_um * cos),
    )


def _seed(
    path: Path,
    plugin: str,
    provides: str,
    result: PlateResult | CameraCalibration | TimingsResult,
    *,
    profile: str = "demo",
    dry_run: bool = False,
) -> None:
    """A stage record as an earlier run of ``plugin`` would have left it, ``done``."""
    then = datetime(2026, 10, 27, 9, 30, tzinfo=timezone.utc)
    write_stage(
        path,
        StageRecord(
            plugin=plugin,
            provides=provides,
            attempt="a1",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile=profile,
            dry_run=dry_run,
            smc_version="0",
            params={},
            result=result.model_dump(mode="json"),
        ),
    )


def _write_plate(
    path: Path,
    *,
    dry_run: bool = False,
    objective: str | None = IN_PLACE,
    plate: str = "96-well",
) -> PlateResult:
    """A registered plate; by default as ``plate-registration`` leaves it, with the objective in place."""
    registered = PlateResult(
        plate=plate,
        a1_center_xy_um=(1000.0, -500.0),
        rotation_deg=0.0,
        method="seed",
        residual_um=None,
        scale_error=None,
        n_refs=0,
        objective=objective,
    )
    _seed(path, "plate-registration", "plate", registered, dry_run=dry_run)
    return registered


def _write_calibration(
    path: Path,
    *,
    objective: str | None = IN_PLACE,
    shape: tuple[int, int] = SHAPE,
    pixel_size_um: float = 0.4,
    rotation_deg: float = 3.5,
    mirrored: bool = False,
    matrix: Matrix2 | None = None,
    dry_run: bool = False,
) -> CameraCalibration:
    """A calibration as measured; ``matrix`` overrides the one that its other fields imply."""
    calibration = CameraCalibration(
        objective=objective,
        image_shape_px=shape,
        matrix_um_per_px=(
            matrix
            if matrix is not None
            else _matrix(pixel_size_um, rotation_deg, mirrored)
        ),
        pixel_size_um=pixel_size_um,
        rotation_deg=rotation_deg,
        mirrored=mirrored,
        residual_um=0.01,
        response=0.97,
        return_error_um=0.4,
        step_um=48.0,
    )
    _seed(
        path, "camera-calibration", "camera-calibration", calibration, dry_run=dry_run
    )
    return calibration


def _write_timings(
    path: Path, assumed: tuple[str, ...] = (), *, refocus_ms: float | None = 400.0
) -> TimingsResult:
    timings = TimingsResult(
        move_overhead_ms=100.0,
        move_ms_per_mm=50.0,
        refocus_ms=refocus_ms,
        snap_ms=20.0,
        samples=5,
        assumed=assumed,
    )
    _seed(path, "timing", "timings", timings)
    return timings


def _stand(
    factory: SampleMicroscopeFactory,
    tmp_path: Path,
    *,
    pixel_size_um: float = PIXEL_UM,
    shape: tuple[int, int] = SHAPE,
) -> Microscope:
    """The demo stand with a 300 x 512 camera, and a registered 96-well plate in the run document."""
    _write_plate(tmp_path / "run.json")
    return factory(shape=shape, pixel_size_um=pixel_size_um)


def _run(microscope: Microscope, tmp_path: Path, **params: object) -> StageRecord:
    return run_plugin(
        ScanPlanPlugin(),
        microscope,
        ScanPlanParams(**params),  # type: ignore[arg-type]
        tmp_path / "run.json",
    )


def _result(record: StageRecord) -> ScanPlanResult:
    assert record.status is StageStatus.done
    assert record.result is not None
    return ScanPlanResult.model_validate(record.result)


def _stored(tmp_path: Path) -> StageRecord:
    return RunDocument.load(tmp_path / "run.json").stages["scan-plan"]


def _without(
    microscope: Microscope, monkeypatch: pytest.MonkeyPatch, capability: type
) -> None:
    """The stand as if no device filled this capability's role."""
    real_get = microscope.get
    monkeypatch.setattr(
        microscope,
        "get",
        lambda wanted: None if wanted is capability else real_get(wanted),
    )


# --------------------------------------------------------------- registration


def test_the_entry_point_loads_scan_plan() -> None:
    entry = load("scan-plan")

    assert entry.plugin.provides == "scan-plan"
    assert entry.plugin.requires == (Camera,)
    assert entry.plugin.reads == ("plate",)
    assert entry.plugin.reads_optional == ("camera-calibration", "timings")
    assert entry.target == "smc.plugins.scan_plan.plugin:ScanPlanPlugin"


# ------------------------------------------------------------ where the size is from


def test_the_objective_in_place_takes_the_cameras_pixel_size(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    record = _run(microscope, tmp_path, wells="A1", **SMALL)

    result = _result(record)
    assert result.objective == IN_PLACE
    # The camera's own size, 0.5, and not the profile's 0.65 for this objective.
    assert result.pixel_size_um == PIXEL_UM
    assert result.matrix_um_per_px == pixel_matrix(PIXEL_UM)
    assert result.matrix_source == "profile"
    assert result.image_shape_px == SHAPE
    # Width from the 512 columns, height from the 300 rows.
    assert result.fov_um == (256.0, 150.0)
    assert result.assumed == (NO_CALIBRATION.format(objective=IN_PLACE),)
    assert (result.calibration_from, result.calibration_measured) == (None, None)
    assert _stored(tmp_path) == record


def test_another_objective_takes_the_profiles_size_and_says_binning_is_not_applied(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    result = _result(_run(microscope, tmp_path, wells="A1", objective=FORTY, **SMALL))

    assert result.objective == FORTY
    assert result.pixel_size_um == 0.1625  # the turret's, not the camera's 0.5
    assert result.fov_um == pytest.approx((512 * 0.1625, 300 * 0.1625))
    assert result.matrix_source == "profile"
    assert result.assumed == (
        NOT_MEASURED.format(origin=IN_PLACE, target=FORTY),
        f"pixel size of {FORTY} from the profile, for binning 1: "
        "the camera's binning is not applied",
        NO_CALIBRATION.format(objective=FORTY),
    )


def test_the_matrix_comes_from_a_calibration_of_the_same_objective_only(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    calibration = _write_calibration(tmp_path / "run.json")

    result = _result(_run(microscope, tmp_path, wells="A1", **SMALL))

    assert result.matrix_source == "camera-calibration"
    assert result.matrix_um_per_px == calibration.matrix_um_per_px
    assert result.pixel_size_um == 0.4
    angle = math.radians(3.5)
    assert result.fov_um == pytest.approx(
        (
            0.4 * (512 * math.cos(angle) + 300 * math.sin(angle)),
            0.4 * (512 * math.sin(angle) + 300 * math.cos(angle)),
        )
    )
    # 3.5 degrees at 10 % overlap leaves gaps; 13 % closes them. No other line:
    # nothing here was assumed about the camera's rotation.
    assert result.assumed == (
        "the camera is turned 3.5° from the stage axes: at overlap 0.1 the grid "
        "leaves gaps between fields; use overlap=0.13",
    )
    # The document's own calibration is not "from another document".
    assert (result.calibration_from, result.calibration_measured) == (None, None)


@pytest.mark.parametrize(
    ("seeded", "why"),
    [
        (
            {"objective": FORTY},
            f"it is of {FORTY}, the plan is for {IN_PLACE}"
            + GIVE_CALIBRATION.format(now=IN_PLACE),
        ),
        (
            {"objective": None},
            f"it is of an unknown objective, the plan is for {IN_PLACE}"
            + GIVE_CALIBRATION.format(now=IN_PLACE),
        ),
        (
            {"shape": (512, 300)},
            "it is of a frame of (512, 300), the camera gives (300, 512)",
        ),
    ],
    ids=["another-objective", "unknown-objective", "transposed-frame"],
)
def test_a_calibration_of_another_objective_or_frame_is_ignored_and_says_why(
    seeded: dict[str, object],
    why: str,
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    _write_calibration(tmp_path / "run.json", **seeded)  # type: ignore[arg-type]

    result = _result(_run(microscope, tmp_path, wells="A1", **SMALL))

    assert result.matrix_source == "profile"
    assert result.pixel_size_um == PIXEL_UM
    assert result.matrix_um_per_px == pixel_matrix(PIXEL_UM)
    assert result.assumed == (
        f"camera calibration not used: {why}",
        NO_CALIBRATION.format(objective=IN_PLACE),
    )
    assert (result.calibration_from, result.calibration_measured) == (None, None)


def test_the_hint_is_not_given_for_a_plan_of_an_unknown_objective(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stand without a turret has no objective to give a calibration for (m3 §23.3 (4))."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    _write_plate(tmp_path / "run.json", objective=None)
    _write_calibration(tmp_path / "run.json", objective=FORTY)
    _without(microscope, monkeypatch, ObjectiveTurret)

    result = _result(_run(microscope, tmp_path, wells="A1", **SMALL))

    assert result.objective is None
    assert result.assumed == (
        f"camera calibration not used: it is of {FORTY}, the plan is for "
        "an unknown objective",
        NO_CALIBRATION.format(objective="this stand"),
    )


def test_a_calibration_of_the_objective_asked_for_is_used_though_another_is_in_place(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    _write_calibration(
        tmp_path / "run.json", objective=FORTY, pixel_size_um=0.2, rotation_deg=0.0
    )

    result = _result(_run(microscope, tmp_path, wells="A1", objective=FORTY, **SMALL))

    assert result.objective == FORTY
    assert result.matrix_source == "camera-calibration"
    assert result.pixel_size_um == 0.2
    # The camera is measured and says nothing; the plate was registered with the
    # 10x and the demo measures no offset to the 40x, which it does say.
    assert result.assumed == (NOT_MEASURED.format(origin=IN_PLACE, target=FORTY),)


def test_a_calibration_that_the_overlap_covers_says_nothing_and_one_beyond_it_says_so(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    _write_calibration(tmp_path / "run.json", rotation_deg=3.5, mirrored=True)

    covered = _result(_run(microscope, tmp_path, wells="A1", overlap=0.2, **SMALL))
    assert covered.matrix_source == "camera-calibration"
    assert covered.assumed == ()

    _write_calibration(tmp_path / "run.json", rotation_deg=30.0)
    turned = _result(_run(microscope, tmp_path, wells="A1", **SMALL))
    assert turned.assumed == (
        "the camera is turned 30.0° from the stage axes: no overlap below 0.9 "
        "closes the gaps between fields; straighten the camera",
    )


def test_a_parameter_pixel_size_wins_over_a_calibration(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    _write_calibration(tmp_path / "run.json")

    result = _result(_run(microscope, tmp_path, wells="A1", pixel_size_um=0.3, **SMALL))

    assert result.matrix_source == "parameter"
    assert result.pixel_size_um == 0.3
    assert result.matrix_um_per_px == pixel_matrix(0.3)
    assert result.assumed == (
        "pixel size given as a parameter; rotation 0 and no mirror assumed",
    )
    assert (result.calibration_from, result.calibration_measured) == (None, None)


# ----------------------------------------------- a calibration from another document


@pytest.mark.parametrize(
    "own_objective", [IN_PLACE, FORTY], ids=["same-objective", "another-objective"]
)
def test_a_calibration_document_wins_over_the_documents_own(
    own_objective: str,
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The document's own calibration is not read when one is given: it is not even set aside with a line."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    _write_calibration(
        tmp_path / "run.json",
        objective=own_objective,
        pixel_size_um=0.4,
        rotation_deg=3.5,
    )
    other = tmp_path / "cal-other.json"
    given = _write_calibration(other, pixel_size_um=0.2, rotation_deg=20.0)

    with caplog.at_level(logging.INFO, logger="smc"):
        result = _result(
            _run(microscope, tmp_path, wells="A1", calibration=other, **SMALL)
        )

    # 0.2 µm and 20°, the given document's, and not the 0.4 µm and 3.5° of run.json.
    assert result.matrix_source == "camera-calibration"
    assert result.pixel_size_um == 0.2
    assert result.matrix_um_per_px == given.matrix_um_per_px
    assert result.matrix_um_per_px != _matrix(0.4, 3.5, False)
    assert result.calibration_from == other.as_posix()
    assert result.calibration_measured == SEEDED_AT
    # Only the given calibration's own gap line: a calibration that was measured
    # assumes nothing, and the document's own is not mentioned.
    assert result.assumed == (
        "the camera is turned 20.0° from the stage axes: at overlap 0.1 the grid "
        "leaves gaps between fields; use overlap=0.69",
    )
    infos = [
        r.getMessage() for r in records_of(caplog, "smc") if r.levelno == logging.INFO
    ]
    assert (
        f"camera calibration of {IN_PLACE} from {other.as_posix()}, "
        f"measured {SEEDED_AT}" in infos
    )


def test_a_calibration_document_is_the_plans_whatever_objective_is_in_place(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """The 40x is asked for with the 10x in place: the calibration of the objective asked for is the one that fits."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    other = tmp_path / "cal-40x.json"
    given = _write_calibration(
        other, objective=FORTY, pixel_size_um=0.2, rotation_deg=0.0
    )

    result = _result(
        _run(
            microscope,
            tmp_path,
            wells="A1",
            objective=FORTY,
            calibration=other,
            **SMALL,
        )
    )

    assert result.objective == FORTY
    assert result.matrix_source == "camera-calibration"
    assert result.matrix_um_per_px == given.matrix_um_per_px
    assert result.calibration_from == other.as_posix()
    assert result.assumed == (NOT_MEASURED.format(origin=IN_PLACE, target=FORTY),)


def test_a_calibration_of_an_unknown_objective_is_given_to_a_plan_without_a_turret(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    _write_plate(tmp_path / "run.json", objective=None)
    other = tmp_path / "cal-other.json"
    _write_calibration(other, objective=None, rotation_deg=0.0)
    _without(microscope, monkeypatch, ObjectiveTurret)

    with caplog.at_level(logging.INFO, logger="smc"):
        result = _result(
            _run(microscope, tmp_path, wells="A1", calibration=other, **SMALL)
        )

    assert result.objective is None
    assert result.matrix_source == "camera-calibration"
    assert result.calibration_from == other.as_posix()
    # No objective is "None" in a line an operator reads.
    infos = [
        r.getMessage() for r in records_of(caplog, "smc") if r.levelno == logging.INFO
    ]
    assert (
        f"camera calibration of an unknown objective from {other.as_posix()}, "
        f"measured {SEEDED_AT}" in infos
    )


def test_pixel_size_and_calibration_together_are_refused() -> None:
    with pytest.raises(ValidationError) as raised:
        ScanPlanParams(wells="A1", pixel_size_um=0.3, calibration=Path("cal.json"))

    (error,) = raised.value.errors()
    assert error["type"] == "value_error"
    assert error["msg"] == "Value error, give pixel_size_um or calibration, not both"
    # Either one alone is a plan.
    assert (
        ScanPlanParams(wells="A1", calibration=Path("cal.json")).pixel_size_um is None
    )
    assert ScanPlanParams(wells="A1", pixel_size_um=0.3).calibration is None


def _refused_calibration(
    microscope: Microscope, tmp_path: Path, other: Path
) -> PluginRunError:
    """The refusal of a plan that was given ``other``, with what every refusal of one must hold."""
    with pytest.raises(PluginRunError) as raised:
        _run(microscope, tmp_path, wells="A1", calibration=other, **SMALL)
    # The stage that refuses is this one, not camera-calibration, whose helper read the document.
    assert raised.value.plugin == "scan-plan"
    # FM-98: raised outside the handler of the error it stands for.
    assert raised.value.__context__ is None
    assert raised.value.__cause__ is None
    stored = _stored(tmp_path)
    assert stored.status is StageStatus.failed
    assert stored.result is None
    return raised.value


@pytest.mark.parametrize(
    "seeded",
    [{"objective": FORTY}, {"objective": None}],
    ids=["another-objective", "unknown-objective"],
)
def test_a_calibration_document_of_another_objective_is_refused_naming_both(
    seeded: dict[str, object],
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
) -> None:
    """Never set aside for the profile's size: the operator named this document (m3 §23, decided)."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    # The document's own is of the plan's objective: a refusal must not fall back to it.
    _write_calibration(tmp_path / "run.json")
    other = tmp_path / "cal-other.json"
    _write_calibration(other, **seeded)  # type: ignore[arg-type]

    refused = _refused_calibration(microscope, tmp_path, other)

    was = seeded["objective"]
    assert refused.reason == CALIBRATION_OF_ANOTHER_OBJECTIVE.format(
        where=other.as_posix(),
        was=was if was is not None else "an unknown objective",
        now=IN_PLACE,
    )


def test_a_calibration_document_for_a_plan_of_an_unknown_objective_is_refused(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a turret the plan's objective is unknown, and a calibration of one is another."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    _write_plate(tmp_path / "run.json", objective=None)
    other = tmp_path / "cal-other.json"
    _write_calibration(other, objective=FORTY)
    _without(microscope, monkeypatch, ObjectiveTurret)

    refused = _refused_calibration(microscope, tmp_path, other)

    assert refused.reason == CALIBRATION_OF_ANOTHER_OBJECTIVE.format(
        where=other.as_posix(), was=FORTY, now="an unknown objective"
    )


def test_a_calibration_document_of_another_frame_is_refused(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    other = tmp_path / "cal-other.json"
    _write_calibration(other, shape=(512, 300))

    refused = _refused_calibration(microscope, tmp_path, other)

    assert refused.reason == CALIBRATION_OF_ANOTHER_FRAME.format(
        where=other.as_posix(), was=(512, 300), now=SHAPE
    )


def test_a_calibration_document_without_a_calibration_is_refused_with_its_path(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    other = tmp_path / "plate-only.json"
    _write_plate(other)

    refused = _refused_calibration(microscope, tmp_path, other)

    assert refused.reason == (
        f"in {other.as_posix()}: the run document has no camera-calibration; "
        "smc run --list shows which plugin provides it"
    )


def test_a_calibration_document_that_is_not_there_is_refused_with_its_path(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    missing = tmp_path / "nowhere" / "cal.json"

    refused = _refused_calibration(microscope, tmp_path, missing)

    assert refused.reason.startswith(f"{missing.as_posix()}: ")


def test_a_dry_run_calibration_document_is_refused_for_a_real_plan(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    other = tmp_path / "cal-dry.json"
    _write_calibration(other, dry_run=True)

    refused = _refused_calibration(microscope, tmp_path, other)

    assert refused.reason == (
        f"in {other.as_posix()}: camera-calibration was a dry run; "
        "run it without --dry-run"
    )


def test_a_dry_run_plan_reads_a_dry_run_calibration_document(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    """A rehearsal made only of dry runs: a dry run may read a dry run, as it may read a real one."""
    _write_plate(tmp_path / "run.json", dry_run=True)
    other = tmp_path / "cal-dry.json"
    given = _write_calibration(other, pixel_size_um=0.2, rotation_deg=0.0, dry_run=True)
    demo_microscope_dry.override(
        Camera,
        SampleCamera(
            demo_microscope_dry, PlateSample(), pixel_size_um=PIXEL_UM, shape=SHAPE
        ),
    )
    assert demo_microscope_dry.dry_run

    result = _result(
        _run(demo_microscope_dry, tmp_path, wells="A1", calibration=other, **SMALL)
    )

    assert result.matrix_um_per_px == given.matrix_um_per_px
    assert result.calibration_from == other.as_posix()
    assert _stored(tmp_path).dry_run is True


def test_the_plans_overlap_is_the_one_the_gap_line_of_a_given_calibration_names(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """FM-124: the plan's own overlap, not the default 0.1, is what a turned camera's gaps are measured at."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    other = tmp_path / "cal-other.json"
    _write_calibration(other, pixel_size_um=0.2, rotation_deg=20.0)

    result = _result(
        _run(microscope, tmp_path, wells="A1", calibration=other, overlap=0.3, **SMALL)
    )

    assert result.overlap == 0.3
    assert result.assumed == (
        "the camera is turned 20.0° from the stage axes: at overlap 0.3 the grid "
        "leaves gaps between fields; use overlap=0.69",
    )


def test_a_calibration_document_is_recorded_as_typed_and_not_resolved(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FM-50: an absolute path names a user's folder in a document that is shared and moved."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    (tmp_path / "docs").mkdir()
    _write_calibration(tmp_path / "docs" / "cal.json", pixel_size_um=0.2)
    monkeypatch.chdir(tmp_path)
    typed = Path("docs") / "cal.json"

    result = _result(_run(microscope, tmp_path, wells="A1", calibration=typed, **SMALL))

    assert result.calibration_from == "docs/cal.json"
    assert result.pixel_size_um == 0.2


def test_a_calibration_of_another_objective_and_frame_is_refused_for_the_objective(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """Two things are wrong and the first to fix is the objective: m3 §23.3 fixes the order of the refusals."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    other = tmp_path / "cal-other.json"
    _write_calibration(other, objective=FORTY, shape=(512, 300))

    refused = _refused_calibration(microscope, tmp_path, other)

    assert refused.reason == CALIBRATION_OF_ANOTHER_OBJECTIVE.format(
        where=other.as_posix(), was=FORTY, now=IN_PLACE
    )


# ------------------------------------------------------- refusing to plan


def test_no_pixel_size_refuses_to_plan(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """Objective-2's profile size is 0.0 (measured): not measured, so no plan (FM-104)."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    with pytest.raises(PluginRunError) as raised:
        _run(microscope, tmp_path, wells="A1", objective="Objective-2", **SMALL)

    assert raised.value.reason == NO_PIXEL_SIZE.format(objective="Objective-2")
    stored = _stored(tmp_path)
    assert stored.status is StageStatus.failed
    assert stored.result is None


@pytest.mark.parametrize("bad", [0.0, -1.5, float("nan"), float("inf")])
def test_a_pixel_size_that_is_not_finite_and_positive_refuses_to_plan(
    bad: float,
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FM-104: infinity is above 0, and 0 means "not measured"; neither is a size."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    monkeypatch.setattr(microscope.require(Camera), "pixel_size_um", lambda: bad)
    with pytest.raises(PluginRunError) as from_camera:
        _run(microscope, tmp_path, wells="A1", **SMALL)
    assert from_camera.value.reason == NO_PIXEL_SIZE.format(objective=IN_PLACE)
    monkeypatch.undo()

    turret = microscope.require(ObjectiveTurret)
    monkeypatch.setattr(turret, "pixel_size_um", lambda label=None: bad)
    with pytest.raises(PluginRunError) as from_turret:
        _run(microscope, tmp_path, wells="A1", objective=FORTY, **SMALL)
    assert from_turret.value.reason == NO_PIXEL_SIZE.format(objective=FORTY)

    assert _stored(tmp_path).result is None


def test_an_objective_not_on_the_turret_or_without_a_turret_is_refused(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    with pytest.raises(PluginRunError) as unknown:
        _run(microscope, tmp_path, wells="A1", objective="Nikon 60X", **SMALL)
    assert (
        unknown.value.reason == f"objective 'Nikon 60X' is not on the turret: {LABELS}"
    )

    # An empty position has the label "", which is no objective that can be asked for.
    with pytest.raises(PluginRunError, match="objective '' is not on the turret"):
        _run(microscope, tmp_path, wells="A1", objective="", **SMALL)

    _without(microscope, monkeypatch, ObjectiveTurret)
    with pytest.raises(PluginRunError) as no_turret:
        _run(microscope, tmp_path, wells="A1", objective=IN_PLACE, **SMALL)
    assert no_turret.value.reason == (
        "the stand has no turret, so objective cannot be checked; leave it unset"
    )
    assert _stored(tmp_path).result is None


def test_without_a_turret_the_objective_is_none_and_the_cameras_size_is_used(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    # A plate registered on a stand with no turret records no objective either.
    _write_plate(tmp_path / "run.json", objective=None)
    _without(microscope, monkeypatch, ObjectiveTurret)

    result = _result(_run(microscope, tmp_path, wells="A1", **SMALL))

    assert result.objective is None  # no turret: unknown, not guessed
    assert result.pixel_size_um == PIXEL_UM
    assert result.assumed == (NO_CALIBRATION.format(objective="this stand"),)


def test_a_calibration_of_an_unknown_objective_is_used_on_a_stand_without_a_turret(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    _write_calibration(tmp_path / "run.json", objective=None, rotation_deg=0.0)
    _without(microscope, monkeypatch, ObjectiveTurret)

    result = _result(_run(microscope, tmp_path, wells="A1", **SMALL))

    assert result.objective is None
    assert result.matrix_source == "camera-calibration"
    assert result.pixel_size_um == 0.4


def test_the_camera_must_report_a_frame(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    monkeypatch.setattr(microscope.require(Camera), "image_shape", lambda: (0, 512))

    with pytest.raises(PluginRunError) as raised:
        _run(microscope, tmp_path, wells="A1", **SMALL)

    assert raised.value.reason == (
        "the camera reports a frame of (0, 512) pixels: check the camera's region of interest"
    )


# ------------------------------------------------------------ the grid


def test_the_grid_is_derived_from_the_cameras_field_and_the_well(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """A 96-well well is 6400 µm: 256 x 150 µm fields take 28 columns (widths) and 48 rows (heights)."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    result = _result(_run(microscope, tmp_path, wells="A1"))

    assert (result.rows, result.columns) == (48, 28)
    assert result.overlap == 0.1
    # Clipping to the round well drops the corners of the 48 x 28 grid.
    assert 0 < len(result.fields) < 48 * 28
    assert result.fields[0].index == 0

    half = _result(_run(microscope, tmp_path, wells="A1", coverage=0.5))
    assert (half.rows, half.columns) == (24, 14)


def test_given_rows_and_columns_win_over_the_coverage(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    result = _result(
        _run(microscope, tmp_path, wells="A1", rows=3, columns=2, coverage=0.2)
    )

    assert (result.rows, result.columns) == (3, 2)
    assert (
        len(result.fields) == 6
    )  # a 3 x 2 grid of 256 x 150 µm lies inside a 6400 µm well


def test_clip_to_well_false_keeps_every_field(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    clipped = _result(_run(microscope, tmp_path, wells="A1"))
    whole = _result(_run(microscope, tmp_path, wells="A1", clip_to_well=False))

    assert len(whole.fields) == 48 * 28
    assert len(clipped.fields) < len(whole.fields)
    assert {f.name for f in clipped.fields} < {f.name for f in whole.fields}


@pytest.mark.parametrize(
    ("plate", "radius_um", "b3", "d6"),
    [
        ("greiner-24-well", 7800.0, (39900.0, -19950.0), (98250.0, -58850.0)),
        # The maker's (m3 §22, #541): 19.5 mm between wells, a well 15.66 mm across.
        ("greiner-662892-24-well", 7830.0, (40000.0, -20000.0), (98500.0, -59000.0)),
    ],
    ids=["greiner-24-well", "greiner-662892-24-well"],
)
def test_a_lab_plate_lays_its_fields_inside_its_wells(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    plate: str,
    radius_um: float,
    b3: tuple[float, float],
    d6: tuple[float, float],
) -> None:
    """A lab plate (m3 §22): its wells sit at its own pitch (19.45 or 19.5 mm), not ``24-well``'s 19.0.

    The default grid is refused on a 15.6 mm well (15.66 for the maker's plate)
    with the demo's 0.5 µm pixel (116 x 68 fields), so 99 x 99, under the cap of
    100, clipped to the well. Under ``24-well``'s pitch D6 would be at
    (96 000, -57 500). The farthest field centre lies beyond the well's radius
    (a kept field's frame meets the well) and within a half field of it: a well
    smaller or larger than ``radius_um`` fails one end or the other.
    """
    _write_plate(tmp_path / "run.json", plate=plate)
    microscope = demo_microscope_with_sample(shape=SHAPE, pixel_size_um=PIXEL_UM)

    result = _result(_run(microscope, tmp_path, wells="B3,D6", rows=99, columns=99))

    assert result.plate_plan.plate.name == plate
    # A kept field's frame meets the well; its centre may lie just outside it.
    reach = radius_um + math.hypot(*result.fov_um) / 2.0
    for well, centre in (("B3", b3), ("D6", d6)):
        fields = [f for f in result.fields if f.well == well]
        assert 0 < len(fields) < 99 * 99  # measured 5903 at 15.6 mm: clipped
        mean_x = sum(f.x_um for f in fields) / len(fields)
        mean_y = sum(f.y_um for f in fields) / len(fields)
        assert (mean_x, mean_y) == pytest.approx(centre, abs=1.0)
        farthest = max(math.dist((f.x_um, f.y_um), centre) for f in fields)
        assert radius_um < farthest < reach


def test_a_derived_grid_over_100_per_axis_is_refused(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """FM-121: the default is derived from the very value that may be wrong (here a size 500 times too small)."""
    microscope = _stand(demo_microscope_with_sample, tmp_path, pixel_size_um=0.001)

    with pytest.raises(PluginRunError) as raised:
        _run(microscope, tmp_path, wells="A1")

    found = re.fullmatch(
        r"the grid would be (\d+) × (\d+) fields per well at 0\.001 µm per pixel: "  # noqa: RUF001
        r"check the pixel size, or give rows and columns",
        raised.value.reason,
    )
    assert found is not None, raised.value.reason
    # 0.3 µm high fields at 90 % step: 6400 / 0.27; 0.512 µm wide: 6400 / 0.4608.
    assert int(found.group(1)) == pytest.approx(23704, abs=2)
    assert int(found.group(2)) == pytest.approx(13890, abs=2)
    assert _stored(tmp_path).result is None

    # What the message offers: a grid that is given is not derived from the pixel size.
    assert _result(_run(microscope, tmp_path, wells="A1", rows=3, columns=3)).rows == 3


def test_a_derived_grid_over_100_on_one_axis_only_is_refused(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """A flat 30 x 512 frame: 474 rows of 15 µm fields, but only 28 columns of 256 µm."""
    microscope = _stand(demo_microscope_with_sample, tmp_path, shape=(30, 512))

    with pytest.raises(PluginRunError) as raised:
        _run(microscope, tmp_path, wells="A1")

    assert raised.value.reason == (
        "the grid would be 474 × 28 fields per well at 0.5 µm per pixel: "  # noqa: RUF001
        "check the pixel size, or give rows and columns"
    )


# ------------------------------------------------------------------ the wells


def test_wells_that_cannot_be_read_fail_the_stage_and_name_them(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    with pytest.raises(PluginRunError) as raised:
        _run(microscope, tmp_path, wells="A1, Q99", **SMALL)

    assert raised.value.reason == (
        "wells not understood on a 96-well plate: 'Q99'; "
        "give wells as A1, B2-B5, A1:D6, C*, *3 or all"
    )
    assert _stored(tmp_path).status is StageStatus.failed

    with pytest.raises(PluginRunError) as nothing:
        _run(microscope, tmp_path, wells=" , ", **SMALL)
    assert nothing.value.reason == (
        "no wells selected; give wells as A1, B2-B5, A1:D6, C*, *3 or all"
    )


def test_the_typing_order_never_reaches_the_plan_but_the_serpentine_does(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    serpentine = _result(_run(microscope, tmp_path, wells="B2, B1, A2, A1", **SMALL))
    raster = _result(
        _run(microscope, tmp_path, wells="B2 B1 A2 A1", serpentine=False, **SMALL)
    )

    assert serpentine.wells == ("A1", "A2", "B2", "B1")
    assert raster.wells == ("A1", "A2", "B1", "B2")
    assert [f.well for f in serpentine.fields] == (
        ["A1"] * 4 + ["A2"] * 4 + ["B2"] * 4 + ["B1"] * 4
    )
    assert [f.well for f in raster.fields] == (
        ["A1"] * 4 + ["A2"] * 4 + ["B1"] * 4 + ["B2"] * 4
    )


def test_rows_and_columns_are_given_together_or_not_at_all() -> None:
    with pytest.raises(ValidationError, match="rows and columns are given together"):
        ScanPlanParams(wells="A1", rows=3)  # type: ignore[call-arg]
    with pytest.raises(ValidationError, match="rows and columns are given together"):
        ScanPlanParams(wells="A1", columns=3)  # type: ignore[call-arg]

    assert ScanPlanParams(wells="A1", rows=3, columns=3).rows == 3
    assert ScanPlanParams(wells="A1").rows is None


@pytest.mark.parametrize(
    "bad",
    [
        {"overlap": 0.9},
        {"overlap": -0.1},
        {"coverage": 0.0},
        {"coverage": 1.6},
        {"rows": 0, "columns": 1},
        {"rows": 101, "columns": 1},
        {"pixel_size_um": 0.0},
        {"pixel_size_um": 100.5},
        {"pixel_size_um": float("nan")},
    ],
)
def test_the_parameters_are_bounded(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ScanPlanParams(wells="A1", **bad)  # type: ignore[arg-type]


def test_a_plan_the_grid_cannot_make_fails_the_stage_with_its_reason(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The grid refuses a well that no field touches: the stage fails, it does not drop the well."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise ValueError("no field of the grid touches well A1: made up for the test")

    monkeypatch.setattr("smc.plugins.scan_plan.plugin.plan_fields", refuse)
    with pytest.raises(PluginRunError) as raised:
        _run(microscope, tmp_path, wells="A1", **SMALL)

    assert (
        raised.value.reason
        == "no field of the grid touches well A1: made up for the test"
    )
    assert _stored(tmp_path).status is StageStatus.failed


# --------------------------------------------------------------- the estimate


def test_the_estimate_is_none_without_timings(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    result = _result(_run(microscope, tmp_path, wells="A1", **SMALL))

    assert result.estimate_s is None  # unknown, not guessed


def test_the_estimate_carries_what_the_timings_assumed(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """An estimate whose refocus was assumed must not read as measured (m3 §12)."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    lines = (
        "the stage reports no soft limits: the probe moves were not checked",
        "refocus 400 ms is assumed: the autofocus was off",
        "no switch was timed: the one channel given is the one the stand was on",
    )

    without = _result(_run(microscope, tmp_path, wells="A1", **SMALL))
    assert not any(a.startswith("timings:") for a in without.assumed)

    _write_timings(tmp_path / "run.json", assumed=lines)
    result = _result(_run(microscope, tmp_path, wells="A1", **SMALL))

    assert result.estimate_s is not None
    # Every line, in the timings' order, after the plan's own, then the estimate's.
    assert result.assumed == (
        *without.assumed,
        *(f"timings: {line}" for line in lines),
        *ONE_LOCK_LINES,
    )


def test_the_estimate_counts_one_lock_per_well_on_a_stand_with_autofocus(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    timings = _write_timings(tmp_path / "run.json")
    assert microscope.get(Autofocus) is not None

    two = _result(_run(microscope, tmp_path, wells="A1:A2", **SMALL))
    assert {field.well for field in two.fields} == {"A1", "A2"}
    # A lock in each of the two wells, and not at each of the fields (#549).
    assert two.estimate_s == pytest.approx(estimate_s(two.fields, timings, refocuses=2))
    assert two.estimate_without_autofocus_s == pytest.approx(
        estimate_s(two.fields, timings, refocuses=0)
    )
    assert two.estimate_without_autofocus_s != pytest.approx(two.estimate_s)
    assert two.estimate_s != pytest.approx(
        estimate_s(two.fields, timings, refocuses=len(two.fields))
    )

    # One field, so no move: a lock (400 ms) and a snap (20 ms), or the snap alone.
    one = _result(_run(microscope, tmp_path, wells="A1", rows=1, columns=1))
    assert one.estimate_s == pytest.approx(0.42)
    assert one.estimate_without_autofocus_s == pytest.approx(0.02)

    _without(microscope, monkeypatch, Autofocus)
    without = _result(_run(microscope, tmp_path, wells="A1", rows=1, columns=1))
    assert without.estimate_s == pytest.approx(0.02)
    assert without.estimate_without_autofocus_s == pytest.approx(0.02)
    # No autofocus: nothing is said about a lock.
    assert without.assumed[-1:] == (LEFT_OUT_WITHOUT_LOCKS,)
    assert not any("lock" in line for line in without.assumed)


def test_the_estimate_says_the_locks_it_counted_and_what_it_leaves_out(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    # No timings: no estimate, so no line about one, and both figures unknown.
    unknown = _result(_run(microscope, tmp_path, wells="A1:A2", **SMALL))
    assert (unknown.estimate_s, unknown.estimate_without_autofocus_s) == (None, None)
    assert not any(line.startswith("estimate:") for line in unknown.assumed)

    _write_timings(tmp_path / "run.json")
    counted = _result(_run(microscope, tmp_path, wells="A1:A2", **SMALL))
    assert counted.assumed == (*unknown.assumed, *TWO_LOCK_LINES)

    # Timings that do not know a lock's cost: none is charged, and none is named.
    _write_timings(tmp_path / "run.json", refocus_ms=None)
    unpriced = _result(_run(microscope, tmp_path, wells="A1:A2", **SMALL))
    assert unpriced.estimate_s is not None
    assert unpriced.estimate_without_autofocus_s == unpriced.estimate_s
    assert unpriced.assumed == (*unknown.assumed, LEFT_OUT_WITHOUT_LOCKS)

    # A stand without an autofocus charges no lock either.
    _write_timings(tmp_path / "run.json")
    _without(microscope, monkeypatch, Autofocus)
    bare = _result(_run(microscope, tmp_path, wells="A1:A2", **SMALL))
    assert bare.estimate_without_autofocus_s == bare.estimate_s
    assert bare.assumed == (*unknown.assumed, LEFT_OUT_WITHOUT_LOCKS)


def test_a_scan_plan_charges_no_lock_on_a_one_shot_autofocus_whatever_the_timings_say(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """A ``timings`` stage with a lock's cost (written before ``timing`` knew DF2) still charges none on an autofocus that cannot engage (m4 §11.9 D3, #583)."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    _write_timings(tmp_path / "run.json", refocus_ms=400.0)

    # The control: the demo's PFS engages, so the two wells are charged two locks.
    assert microscope.require(Autofocus).can_engage()
    locked = _result(_run(microscope, tmp_path, wells="A1:A2", **SMALL))
    assert locked.estimate_s is not None
    assert locked.estimate_s != pytest.approx(locked.estimate_without_autofocus_s)
    assert locked.assumed[-2:] == TWO_LOCK_LINES

    microscope.override(Autofocus, RecordingAutofocus(engaged=False, can_engage=False))
    one_shot = _result(_run(microscope, tmp_path, wells="A1:A2", **SMALL))

    assert one_shot.estimate_s == pytest.approx(one_shot.estimate_without_autofocus_s)
    # Neither ``estimate:`` line speaks of a lock: the plan's second text (M3 §7.4 D5).
    assert one_shot.assumed[-1:] == (LEFT_OUT_WITHOUT_LOCKS,)
    assert not any("lock" in line for line in one_shot.assumed)


# ------------------------------------------------------------ dry run, reading back


def test_a_dry_run_plans_like_a_real_run(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    """Nothing moves, so a dry run is not a rehearsal of the plan: it is the plan."""
    _write_plate(tmp_path / "run.json")
    demo_microscope_dry.override(
        Camera,
        SampleCamera(
            demo_microscope_dry, PlateSample(), pixel_size_um=PIXEL_UM, shape=SHAPE
        ),
    )
    assert demo_microscope_dry.dry_run

    result = _result(_run(demo_microscope_dry, tmp_path, wells="A1", **SMALL))

    assert result.pixel_size_um == PIXEL_UM
    assert result.assumed == (NO_CALIBRATION.format(objective=IN_PLACE),)
    assert [f.name for f in result.fields] == [f"A1_{i:04d}" for i in range(4)]
    assert _stored(tmp_path).dry_run is True


def test_the_result_reads_back_from_the_run_document(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    record = _run(microscope, tmp_path, wells="A1:B2", **SMALL)

    result = _result(record)
    stored = RunDocument.load(tmp_path / "run.json").stages["scan-plan"]
    assert stored.result is not None
    assert ScanPlanResult.model_validate(stored.result) == result
    assert [str(name) for name in result.plate_plan.selected_well_names] == [
        "A1",
        "A2",
        "B2",
        "B1",
    ]
    assert result.wells == ("A1", "A2", "B2", "B1")
    # The fields are in visiting order, a well at a time.
    assert [f.well for f in result.fields] == ["A1"] * 4 + ["A2"] * 4 + ["B2"] * 4 + [
        "B1"
    ] * 4


# ----------------------------------------- found by the adversarial review of #21
#
# The unit tests build their own arguments for `plan_fields`, so none of them sees
# the plugin pass the wrong ones: the frame transposed, the matrix of another
# camera, the field's width where its height goes, rows for columns, an overlap
# that is not the one asked for. These tests read the plan back from the result.


def _grid_of(result: ScanPlanResult) -> useq.GridRowsColumns:
    grid = result.plate_plan.well_points_plan
    assert isinstance(grid, useq.GridRowsColumns)
    return grid


def _names_whose_frame_meets_the_well(result: ScanPlanResult) -> set[str]:
    """The fields of a round well whose frame comes within the well's radius, seen from the pixel side.

    The well's centre is turned into a pixel of each field's frame by the inverse
    of the matrix the result reports, where the frame is an axis-aligned
    rectangle, and its distance to that rectangle, scaled back by the reported
    pixel size, is compared with the radius. It shares nothing with the plugin's
    polygon arithmetic and uses the result's own shape and matrix, so a plugin
    that clipped with another frame than it reports is found. It is exact for a
    round well and for a matrix that is a rotation, a mirror and one scale, which
    the matrices here are.
    """
    height, width = result.image_shape_px
    geometries = {}
    kept: set[str] = set()
    for position in result.plate_plan.image_positions:
        assert position.x is not None
        assert position.y is not None
        name = str(position.name)
        well = name.rsplit("_", 1)[0]
        if well not in geometries:
            geometries[well] = well_geometry(result.plate_plan, well)
        geometry = geometries[well]
        col, row = pixel_of_stage(
            position.x,
            position.y,
            *geometry.center_um,
            matrix=result.matrix_um_per_px,
            image_shape_px=result.image_shape_px,
        )
        beyond_col = max(-0.5 - col, 0.0, col - (width - 0.5))
        beyond_row = max(-0.5 - row, 0.0, row - (height - 0.5))
        distance_um = math.hypot(beyond_col, beyond_row) * result.pixel_size_um
        if distance_um < geometry.size_um[0] / 2.0:
            kept.add(name)
    return kept


def test_the_plan_carries_the_grid_the_result_reports_and_the_camera_gives(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """256 x 150 µm fields: 28 columns from the widths and 48 rows from the heights, at 10 %."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    result = _result(_run(microscope, tmp_path, wells="A1"))

    grid = _grid_of(result)
    assert (grid.rows, grid.columns) == (48, 28)
    assert (result.rows, result.columns) == (48, 28)
    assert (grid.fov_width, grid.fov_height) == (256.0, 150.0)
    assert result.fov_um == (256.0, 150.0)
    assert grid.overlap == pytest.approx((10.0, 10.0))


def test_the_fields_kept_are_those_whose_frame_meets_the_well(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """On a 300 x 512 frame: a transposed frame in the clipping keeps another set (FM-73)."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    result = _result(_run(microscope, tmp_path, wells="A1"))

    assert {field.name for field in result.fields} == _names_whose_frame_meets_the_well(
        result
    )
    assert len(result.fields) == 1112  # of 48 x 28 = 1344, measured


def test_a_calibrations_rotation_and_mirror_reach_the_clipping(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """A plan that clipped with the profile's upright camera would keep 914 fields, not these."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    _write_calibration(tmp_path / "run.json", rotation_deg=30.0, mirrored=True)

    result = _result(_run(microscope, tmp_path, wells="A1"))

    assert result.matrix_source == "camera-calibration"
    assert {field.name for field in result.fields} == _names_whose_frame_meets_the_well(
        result
    )
    assert len(result.fields) == 854  # of 35 x 30 = 1050, measured


def test_the_overlap_asked_for_reaches_the_grid_the_spacing_and_the_result(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """At 30 % the step is 70 % of the field: 179.2 µm across and 105 µm down, and a bigger grid."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    derived = _result(_run(microscope, tmp_path, wells="A1", overlap=0.3))
    assert derived.overlap == 0.3
    # (6400 - 150) / 105 = 59.5 -> 61 rows; (6400 - 256) / 179.2 = 34.3 -> 36 columns.
    assert (derived.rows, derived.columns) == (61, 36)
    assert _grid_of(derived).overlap == pytest.approx((30.0, 30.0))

    flat = _result(
        _run(
            microscope,
            tmp_path,
            wells="A1",
            overlap=0.3,
            rows=2,
            columns=3,
            clip_to_well=False,
        )
    )
    # useq's snake: the first row runs left to right, and the next field is below the last.
    first, second, third, below = flat.fields[:4]
    assert first.y_um == second.y_um == third.y_um
    assert abs(second.x_um - first.x_um) == pytest.approx(0.7 * 256.0)
    assert abs(third.x_um - second.x_um) == pytest.approx(0.7 * 256.0)
    assert abs(below.y_um - third.y_um) == pytest.approx(0.7 * 150.0)


def test_the_objective_in_place_given_by_name_is_still_the_one_in_place(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """Asked for by label, the objective in place is not 'another objective' (FM-103)."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)

    named = _result(_run(microscope, tmp_path, wells="A1", objective=IN_PLACE, **SMALL))

    assert named.objective == IN_PLACE
    assert named.pixel_size_um == PIXEL_UM  # the camera's, not the profile's 0.65
    assert named.assumed == (NO_CALIBRATION.format(objective=IN_PLACE),)

    _write_calibration(tmp_path / "run.json", rotation_deg=0.0)
    calibrated = _result(
        _run(microscope, tmp_path, wells="A1", objective=IN_PLACE, **SMALL)
    )
    assert calibrated.matrix_source == "camera-calibration"
    assert calibrated.pixel_size_um == 0.4


def test_a_columns_only_overrun_and_the_edge_of_the_cap(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """FM-121: either axis over 100 is refused, 100 is not, and a wide short frame has the columns."""
    microscope = _stand(demo_microscope_with_sample, tmp_path, shape=(512, 30))
    with pytest.raises(PluginRunError) as wide:
        _run(microscope, tmp_path, wells="A1")
    assert wide.value.reason == (
        "the grid would be 28 × 474 fields per well at 0.5 µm per pixel: "  # noqa: RUF001
        "check the pixel size, or give rows and columns"
    )

    # Square frames, whose field is 71.4 µm and 70.9 µm: exactly 100 and 101 per axis.
    assert grid_size((71.4, 71.4), (6400.0, 6400.0), coverage=1.0, overlap=0.1) == (
        100,
        100,
    )
    assert grid_size((70.9, 70.9), (6400.0, 6400.0), coverage=1.0, overlap=0.1) == (
        101,
        101,
    )
    at_the_cap = _stand(
        demo_microscope_with_sample,
        tmp_path,
        shape=(512, 512),
        pixel_size_um=71.4 / 512,
    )
    accepted = _result(_run(at_the_cap, tmp_path, wells="A1"))
    assert (accepted.rows, accepted.columns) == (100, 100)

    over = _stand(
        demo_microscope_with_sample,
        tmp_path,
        shape=(512, 512),
        pixel_size_um=70.9 / 512,
    )
    with pytest.raises(PluginRunError) as beyond:
        _run(over, tmp_path, wells="A1")
    assert beyond.value.reason == (
        f"the grid would be 101 × 101 fields per well at {70.9 / 512:g} µm per pixel: "  # noqa: RUF001
        "check the pixel size, or give rows and columns"
    )


def test_the_parameters_accept_their_limits() -> None:
    """The bounds are inclusive where the design says so: a `>` for a `>=` would refuse these."""
    limits = ScanPlanParams(
        wells="A1",
        overlap=0.0,
        coverage=1.5,
        rows=100,
        columns=100,
        pixel_size_um=100.0,
    )

    assert (limits.overlap, limits.coverage) == (0.0, 1.5)
    assert (limits.rows, limits.columns, limits.pixel_size_um) == (100, 100, 100.0)
    assert ScanPlanParams(wells="A1", overlap=0.89).overlap == 0.89


def test_a_calibration_whose_matrix_cannot_be_inverted_is_refused(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    """It validates as a calibration, and the cells and the route could not use the plan it gives."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    _write_calibration(tmp_path / "run.json", matrix=((1.0, 1.0), (1.0, 1.0)))

    with pytest.raises(PluginRunError) as raised:
        _run(microscope, tmp_path, wells="A1", **SMALL)

    assert raised.value.reason == (
        "the camera matrix cannot be inverted (determinant 0.0); "
        "run camera-calibration, or give a pixel size"
    )
    assert _stored(tmp_path).status is StageStatus.failed
    assert _stored(tmp_path).result is None


def test_a_turret_at_an_empty_position_has_no_objective_in_place(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The protocol lists empty positions, whose label is ``""``: that is no objective, not one called nothing."""
    microscope = _stand(demo_microscope_with_sample, tmp_path)
    monkeypatch.setattr(microscope.require(ObjectiveTurret), "current", lambda: "")

    with pytest.raises(PluginRunError) as raised:
        _run(microscope, tmp_path, wells="A1", **SMALL)

    assert raised.value.reason == (
        "no objective is in place: the turret is at an empty position; "
        "turn it to an objective, or give objective to plan for one"
    )
    assert _stored(tmp_path).result is None

    # A plan for a named objective needs none in place: it takes that one's size.
    named = _result(_run(microscope, tmp_path, wells="A1", objective=FORTY, **SMALL))
    assert named.objective == FORTY
    assert named.pixel_size_um == 0.1625


# ------------------------------------- the plate in the plan's objective's frame (#340)
#
# The plan is for an objective that is not the one the plate was registered with: its
# fields are moved by the profile's offset between the two, before they are laid.
# Expected values come from a plan for a plate registered with the plan's own
# objective (no shift, rule 1) plus the shift written from the profile's numbers,
# never from ``plate_for_objective`` (FM-124).


@pytest.fixture
def offsets_stand(mm_available: bool) -> Iterator[Microscope]:
    """The demo devices on a profile that measures the 10x and the 40x, with the sample stand's 300 x 512 camera."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    with opened(profile_with_offsets()) as microscope:
        microscope.override(
            Camera,
            SampleCamera(
                microscope, PlateSample(), pixel_size_um=PIXEL_UM, shape=SHAPE
            ),
        )
        yield microscope


def _plan_for(
    microscope: Microscope,
    folder: Path,
    *,
    plate_objective: str | None,
    **params: object,
) -> ScanPlanResult:
    """A plan on a run document of its own, whose plate was registered with ``plate_objective``."""
    folder.mkdir()
    _write_plate(folder / "run.json", objective=plate_objective)
    return _result(_run(microscope, folder, **params))


def test_a_plate_registered_at_10x_planned_for_40x_shifts_every_field(
    offsets_stand: Microscope, tmp_path: Path
) -> None:
    # The 40x is asked for, not turned in: the plan is for it (m3 §18.3).
    assert offsets_stand.require(ObjectiveTurret).current() == TEN
    plan = {"wells": "A1,B2", "objective": FORTY, **SMALL}
    unshifted = _plan_for(
        offsets_stand, tmp_path / "plain", plate_objective=FORTY, **plan
    )
    shifted = _plan_for(offsets_stand, tmp_path / "moved", plate_objective=TEN, **plan)

    assert unshifted.objective_shift_um == (0.0, 0.0)
    assert (shifted.objective, shifted.plate_objective) == (FORTY, TEN)
    assert shifted.objective_shift_um == SHIFT_TEN_TO_FORTY
    # The same grid on the same 300 x 512 frame, field for field, and each field
    # is the unshifted one plus (-37.5, +12.25): X and Y by different amounts.
    assert len(shifted.fields) == len(unshifted.fields) == 8
    for moved, plain in zip(shifted.fields, unshifted.fields, strict=True):
        assert (moved.well, moved.index, moved.name) == (
            plain.well,
            plain.index,
            plain.name,
        )
        assert (moved.x_um, moved.y_um) == pytest.approx(
            (plain.x_um - 37.5, plain.y_um + 12.25), abs=1e-6
        )
    # Every well of the plan is where the 40x sees it, not only the fields.
    assert shifted.plate_plan.a1_center_xy == pytest.approx(
        (1000.0 - 37.5, -500.0 + 12.25), abs=1e-6
    )
    for well in shifted.wells:
        x_um, y_um = well_geometry(unshifted.plate_plan, well).center_um
        assert well_geometry(shifted.plate_plan, well).center_um == pytest.approx(
            (x_um - 37.5, y_um + 12.25), abs=1e-6
        )
    # The camera, the grid and the estimate are the unshifted plan's.
    assert shifted.fov_um == unshifted.fov_um
    assert (shifted.rows, shifted.columns) == (2, 2)
    # Measured offsets: no line about the frame, only what the camera assumed.
    assert shifted.assumed == unshifted.assumed


def test_a_plate_registered_with_the_plans_objective_is_not_shifted(
    offsets_stand: Microscope, tmp_path: Path
) -> None:
    result = _plan_for(
        offsets_stand, tmp_path / "same", plate_objective=TEN, wells="A1", **SMALL
    )

    assert (result.objective, result.plate_objective) == (TEN, TEN)
    assert result.objective_shift_um == (0.0, 0.0)
    assert result.plate_plan.a1_center_xy == (1000.0, -500.0)
    assert result.assumed == (NO_CALIBRATION.format(objective=TEN),)


def test_a_plate_without_objective_is_planned_unshifted_and_says_so(
    offsets_stand: Microscope, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    line = (
        "the plate does not record the objective it was registered with: no offset "
        f"between objectives is applied for {TEN}"
    )
    unshifted = _plan_for(
        offsets_stand, tmp_path / "plain", plate_objective=TEN, wells="A1", **SMALL
    )
    with caplog.at_level(logging.INFO, logger="smc"):
        result = _plan_for(
            offsets_stand,
            tmp_path / "unknown",
            plate_objective=None,
            wells="A1",
            **SMALL,
        )

    assert (result.plate_objective, result.objective_shift_um) == (None, None)
    assert result.plate_plan.a1_center_xy == (1000.0, -500.0)
    assert result.fields == unshifted.fields
    # The frame's line comes before the camera's, and is a WARNING too.
    assert result.assumed == (line, NO_CALIBRATION.format(objective=TEN))
    warnings = [
        r.getMessage()
        for r in records_of(caplog, "smc")
        if r.levelno == logging.WARNING
    ]
    assert line in warnings


def test_an_unmeasured_offset_is_planned_unshifted_and_says_so_before_the_timings(
    mm_available: bool, tmp_path: Path
) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    line = NOT_MEASURED.format(origin=TEN, target=FORTY)
    with opened(profile_with_offsets(forty=False)) as microscope:
        microscope.override(
            Camera,
            SampleCamera(
                microscope, PlateSample(), pixel_size_um=PIXEL_UM, shape=SHAPE
            ),
        )
        _write_plate(tmp_path / "run.json", objective=TEN)
        _write_timings(tmp_path / "run.json", assumed=("refocus assumed",))

        result = _result(
            _run(microscope, tmp_path, wells="A1", objective=FORTY, **SMALL)
        )

    assert (result.plate_objective, result.objective_shift_um) == (TEN, None)
    assert result.plate_plan.a1_center_xy == (1000.0, -500.0)
    # Frame, then camera, then timings, then the estimate's own: the positions
    # are what the rest rests on.
    assert result.assumed == (
        line,
        f"pixel size of {FORTY} from the profile, for binning 1: "
        "the camera's binning is not applied",
        NO_CALIBRATION.format(objective=FORTY),
        "timings: refocus assumed",
        *ONE_LOCK_LINES,
    )
