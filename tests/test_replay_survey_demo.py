"""The replay stand on a survey: a probe's grid of frames, served at the positions it was taken at (#865).

The survey is the ``survey_set`` fixture: 16 frames of 30 rows by 44 columns of a scene, 60 um apart,
imaged by a camera of 3.7 um per pixel turned 33.3 degrees and mirrored, written as a probe writes
them (one TIFF per field and an ``index.json`` list), so that what a replay must give back is known
to the byte (a position as recorded) or to the scene (a position between two frames). The stand is
opened from a profile as a tool opens it (``smc ui plate -p replay-zeiss-2026-12-10`` is the same
code on the Zeiss's own recording), and a survey has no run document: the camera is typed in the
profile, and the replay says so (m1 §8, "A survey as a source of frames").
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import tifffile
from typer.testing import CliRunner

import smc.hardware.microscope as microscope_module
from smc.cli import app
from smc.data import load_scan
from smc.hardware.capabilities import Camera, ObjectiveTurret, XYStage
from smc.hardware.core import open_core
from smc.hardware.errors import HardwareError, ProfileError
from smc.hardware.microscope import Microscope
from smc.hardware.profile import Profile
from smc.plugins import Progress, run_plugin
from smc.plugins.camera_calibration.plugin import (
    CameraCalibrationParams,
    CameraCalibrationPlugin,
)
from smc.plugins.scan.plugin import ScanCheckpoint, ScanParams, ScanPlugin
from smc.plugins.slots import CameraCalibration, ScanPlanResult, ScanResult
from smc.run import RunDocument, StageStatus
from smc.testing.fixtures import (
    SURVEY_B4_UM,
    SURVEY_MIRRORED,
    SURVEY_OBJECTIVE,
    SURVEY_PIXEL_SIZE_UM,
    SURVEY_REFS,
    SURVEY_ROTATION_DEG,
    SURVEY_SHAPE_PX,
    render_survey_frame,
    survey_profile_text,
    write_survey,
)
from smc.testing.replay_stand import (
    ReplayCamera,
    ReplayGap,
    compose,
    load_replay_set,
    survey_matrix,
)
from smc.testing.replay_survey import load_survey

pytestmark = pytest.mark.demo

runner = CliRunner(env={"COLUMNS": "200", "SMC_PROFILE": None, "SMC_PROFILES": None})

#: The plan of the chain tests: 3 x 3 fields of B4 at an overlap that makes the plan's pitch 60 um
#: in X (162.8 um of field * (1 - 0.6314)) and 40.9 um in Y (111.0 um of field), laid on the
#: fixture's grid as ``survey_set`` says.
PLAN = ["wells=B4", "rows=3", "columns=3", "overlap=0.6314"]
#: What the grid and that plan give: three fields on a recorded position, four cut from the
#: recorded frames, two that the recording does not cover (the survey's left column).
RECORDED, COMPOSED, REFUSED = 3, 4, 2


@pytest.fixture(autouse=True)
def _needs_micro_manager(mm_available: bool) -> None:
    # Every test here opens a stand on the demo devices, several with no fixture that does:
    # without the adapters they skip, as every demo test does, and fail under
    # SMC_REQUIRE_MM=1 through `mm_available` (FM-40).
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")


@pytest.fixture(autouse=True)
def _restore_smc_logging() -> Iterator[None]:
    # The root callback of the CLI replaces the smc logger's handler and level.
    logger = logging.getLogger("smc")
    saved = (logger.level, list(logger.handlers), logger.propagate)
    yield
    logger.setLevel(saved[0])
    logger.handlers[:] = saved[1]
    logger.propagate = saved[2]


def _opened(profile: Path) -> Iterator[Microscope]:
    microscope = Microscope.open(profile)
    try:
        yield microscope
    finally:
        microscope.close()


def _at(microscope: Microscope, x_um: float, y_um: float) -> None:
    microscope.require(XYStage).move_to_um(x_um, y_um)


def _chain(profile: Path, document: Path, *stages: tuple[str, list[str]]) -> None:
    """``smc run`` each stage on ``profile`` into ``document``: what a tool and the page do."""
    for stage, params in stages:
        args = ["run", stage, "-p", str(profile), "--run-doc", str(document)]
        for param in params:
            args += ["--param", param]
        result = runner.invoke(app, args)
        assert result.exit_code == 0, f"{stage}: {result.output}"


def _registered(profile: Path, document: Path) -> None:
    _chain(
        profile,
        document,
        ("plate-registration", [f"refs={SURVEY_REFS}"]),
        ("scan-plan", PLAN),
    )


def _copy_of_the_survey(survey_set: Path, tmp_path: Path, name: str) -> Path:
    """A copy of the survey's folder; the session-scoped one is never written into."""
    target = tmp_path / name
    shutil.copytree(survey_set.parent, target)
    return target / "index.json"


def _profile(tmp_path: Path, index: Path, **camera: Any) -> Path:
    path = tmp_path / "replay-survey-demo.toml"
    path.write_text(survey_profile_text(index, **camera), encoding="utf-8")
    return path


# -- the stand ---------------------------------------------------------------------------


def test_the_survey_profile_opens_a_stand_whose_camera_serves_the_files_pixels_at_every_recorded_position(
    survey_set: Path, survey_microscope: Microscope
) -> None:
    survey = load_survey(survey_set)
    camera = survey_microscope.require(Camera)

    assert isinstance(camera, ReplayCamera)
    assert survey_microscope.profile.microscope.name == "replay-survey-demo"
    assert len(survey.frames) == 16
    for frame in survey.frames:
        _at(survey_microscope, frame.x_um, frame.y_um)
        snapped = camera.snap()
        # The file as the probe wrote it, read here without the replay's code.
        written = tifffile.imread(survey_set.parent / frame.file)
        assert snapped.dtype == written.dtype == np.uint16, frame.file
        assert np.array_equal(snapped, written), frame.file


def test_the_camera_has_the_surveys_shape_and_pixel_size_not_the_demos(
    survey_microscope: Microscope,
) -> None:
    camera = survey_microscope.require(Camera)

    # 30 rows by 44 columns at 3.7 um per pixel: the demo camera's are 512 by 512 at 1.0 um.
    assert camera.image_shape() == SURVEY_SHAPE_PX == (30, 44)
    assert camera.pixel_size_um() == SURVEY_PIXEL_SIZE_UM == 3.7
    # The survey's objective is the one in place at open.
    assert survey_microscope.require(ObjectiveTurret).current() == SURVEY_OBJECTIVE


def test_a_snap_off_the_survey_is_a_hardware_error_naming_the_well_and_the_objective(
    survey_microscope: Microscope,
) -> None:
    camera = survey_microscope.require(Camera)
    # The plate's corner, which nobody recorded.
    _at(survey_microscope, -40000.0, 25000.0)

    with pytest.raises(HardwareError) as info:
        camera.snap()

    message = str(info.value)
    assert "B4" in message
    assert f"'{SURVEY_OBJECTIVE}'" in message
    assert "pixels (100 %) were never recorded" in message


def test_a_survey_file_cut_short_is_a_hardware_error_naming_the_frame(
    survey_set: Path, tmp_path: Path
) -> None:
    copy = _copy_of_the_survey(survey_set, tmp_path, "cut")
    victim = load_survey(copy).frames[6]
    # A power cut leaves the start of the file and nothing after it.
    path = copy.parent / victim.file
    path.write_bytes(path.read_bytes()[:64])
    profile = _profile(tmp_path, copy)

    for microscope in _opened(profile):
        _at(microscope, victim.x_um, victim.y_um)
        with pytest.raises(HardwareError) as info:
            microscope.require(Camera).snap()

        # The file, and the index as the profile types it.
        assert victim.file in str(info.value)
        assert copy.as_posix() in str(info.value)


def test_a_missing_index_is_refused_at_open_naming_it_as_typed_and_leaves_no_core(
    survey_set: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = "../nowhere/index.json"
    profile = tmp_path / "p.toml"
    profile.write_text(
        survey_profile_text(survey_set).replace(survey_set.as_posix(), missing),
        encoding="utf-8",
    )
    opened: list[Any] = []

    def spy(*args: Any, **kwargs: Any) -> Any:
        core = open_core(*args, **kwargs)
        opened.append(core)
        return core

    monkeypatch.setattr(microscope_module, "open_core", spy)

    with pytest.raises(ProfileError) as info:
        Microscope.open(profile)

    # The survey as the profile types it, and the file the OS was asked for.
    assert f"'{missing}'" in str(info.value)
    assert "nowhere" in str(info.value)
    # One core was opened for it, and it was released: no device is loaded.
    assert len(opened) == 1
    assert set(opened[0].getLoadedDevices()) <= {"Core"}


# -- a survey beside a run of one objective --------------------------------------------


def _a_survey_of_the_demo_cameras_frames(
    folder: Path, objective: str, positions: list[tuple[float, float]]
) -> Path:
    """A survey of 512 by 512 frames (the demo sample's camera) of ``objective``, as a probe writes it."""
    folder.mkdir()
    records = []
    for number, (x_um, y_um) in enumerate(positions):
        name = f"r{number:02d}_c00.tif"
        tifffile.imwrite(
            folder / name, np.full((512, 512), 7000 + number, dtype=np.uint16)
        )
        records.append(
            {
                "file": name,
                "xy_um": [x_um, y_um],
                "z_um": 0.0,
                "objective": objective,
            }
        )
    index = folder / "index.json"
    index.write_text(json.dumps(records), encoding="utf-8")
    return index


def test_a_survey_and_a_run_of_one_objective_are_one_set_when_their_cameras_agree_and_refused_naming_both_when_not(
    replay_set: Path, replay_profile: Path, tmp_path: Path
) -> None:
    run = load_scan(replay_set)
    objective = run.result.objective
    assert objective is not None
    # The survey carries the run's objective, at a place the run did not visit (B2, 25 mm away).
    index = _a_survey_of_the_demo_cameras_frames(
        tmp_path / "other-well",
        objective,
        [(-30000.0, 20000.0), (-29500.0, 20000.0)],
    )

    def with_survey(rotation_deg: float) -> Profile:
        text = replay_profile.read_text(encoding="utf-8")
        both = (
            f"{text}\n[[replay.surveys]]\nindex = '{index.as_posix()}'\n"
            f'well = "B2"\npixel_size_um = {run.pixel_size_um!r}\n'
            f"camera_rotation_deg = {rotation_deg!r}\nmirrored = false\n"
            'measured = "typed for the test"\n'
        )
        path = tmp_path / f"both-{rotation_deg:g}.toml"
        path.write_text(both, encoding="utf-8")
        return Profile.load(path)

    # The run's camera is upright, 1 um per pixel, 512 by 512: a survey typed the same is
    # one camera, and the frames of the run come first.
    loaded = load_replay_set(with_survey(0.0))
    (recorded,) = loaded.objectives.values()
    assert recorded.wells == ("E7", "B2")
    assert [f.well for f in recorded.frames] == ["E7"] * 9 + ["B2"] * 2
    assert loaded.runs == (replay_set.as_posix(), index.as_posix())

    # Turned by 5 degrees it is another camera, and the set says which two are in conflict.
    with pytest.raises(ProfileError) as info:
        load_replay_set(with_survey(5.0))
    message = str(info.value)
    assert replay_set.as_posix() in message
    assert index.as_posix() in message
    assert "different cameras" in message


#: The cell of the noise below, and the pixel size of the camera that images it whole.
_CELL_UM = 3.0


def _noise_scene(x_um: float, y_um: float) -> float:
    """White noise, one grey level per 3 um cell: a texture that the calibration's correlation holds on to.

    The camera calibration whitens its two frames before it correlates them, so that a smooth
    scene (the fixture's) leaves it the frame's edges and the rounding of the grey levels, and
    reads a shift of zero. Real frames have noise and sharp structure at every scale. Here the
    camera is turned a quarter of a turn, the pixel is the cell, and the frame's position, the
    grid's pitch and B4 are all multiples of the cell, so that every frame of the survey samples
    the same lattice: a field cut from two frames is then the exact image of its place, and a
    probe of a whole number of pixels is an exact shift.
    """
    ix, iy = int(x_um // _CELL_UM), int(y_um // _CELL_UM)
    mixed = ((ix * 73856093) ^ (iy * 19349663)) & 0xFFFFFFFF
    mixed = (mixed * 2654435761) & 0xFFFFFFFF
    mixed ^= mixed >> 15
    return 15000.0 + (mixed & 0x3FFF)


# -- the camera calibration reads the declared camera back --------------------------------


@pytest.mark.parametrize(
    ("rotation_deg", "mirrored"),
    [(90.0, False), (-90.0, True)],
    ids=["turned", "mirrored"],
)
def test_camera_calibration_on_a_survey_replay_reads_the_declared_camera(
    tmp_path: Path, rotation_deg: float, mirrored: bool
) -> None:
    # None of the numbers of the other layers (3.7 um, 33.3 degrees, mirrored): a survey of its
    # own, imaged by this camera and typed in the profile as it is, on frames of 32 by 44 pixels
    # (a probe is a quarter of the short side: 8 pixels, 24 um). The calibration moves the stage
    # and the replay answers with the frames cut where the typed camera puts them, so what it
    # reads is that camera: its size, its turn and its mirror.
    index = write_survey(
        tmp_path / "survey",
        pixel_size_um=_CELL_UM,
        rotation_deg=rotation_deg,
        mirrored=mirrored,
        scene=_noise_scene,
        shape_px=(32, 44),
    )
    profile = _profile(
        tmp_path,
        index,
        pixel_size_um=_CELL_UM,
        rotation_deg=rotation_deg,
        mirrored=mirrored,
    )
    centre = load_survey(index).frames[5]  # row 1, column 1: inside the grid

    for microscope in _opened(profile):
        _at(microscope, centre.x_um, centre.y_um)
        record = run_plugin(
            CameraCalibrationPlugin(),
            microscope,
            CameraCalibrationParams(),
            tmp_path / "run.json",
        )

        assert record.status is StageStatus.done, record.error
        assert record.result is not None
        result = CameraCalibration.model_validate(record.result)
        assert result.pixel_size_um == pytest.approx(_CELL_UM, rel=0.005)
        assert result.rotation_deg == pytest.approx(rotation_deg, abs=0.3)
        assert result.mirrored is mirrored
        assert result.objective == SURVEY_OBJECTIVE


# -- a chain on the survey ----------------------------------------------------------------


def _categories(profile: Path, plan: ScanPlanResult) -> dict[str, list[str]]:
    """Which planned fields the survey gives whole, cuts from its frames, or does not cover.

    Worked from the plan and the survey alone: a field within the match distance of a recorded
    frame is *recorded*, and ``compose`` says of the others whether the frames cover them.
    """
    loaded = load_replay_set(Profile.load(profile))
    (objective,) = loaded.objectives.values()
    kinds: dict[str, list[str]] = {"recorded": [], "composed": [], "refused": []}
    for field in plan.fields:
        try:
            _, nearest = compose(
                objective,
                field.x_um,
                field.y_um,
                match_um=loaded.match_um,
                read=lambda frame: frame.image(),
            )
        except ReplayGap:
            kinds["refused"].append(field.name)
            continue
        whole = np.hypot(nearest.x_um - field.x_um, nearest.y_um - field.y_um)
        kinds["recorded" if whole <= loaded.match_um else "composed"].append(field.name)
    return kinds


def test_a_chain_on_the_survey_serves_recorded_fields_whole_and_fails_the_others(
    survey_set: Path, survey_profile: Path, tmp_path: Path
) -> None:
    document = tmp_path / "replayed.json"
    _registered(survey_profile, document)
    plan = ScanPlanResult.model_validate(
        RunDocument.load(document).stages["scan-plan"].result
    )
    survey = load_survey(survey_set)

    # The counts this test rests on, before anything is asserted of the scan: the plan's 9
    # fields, laid on the fixture's grid (see ``survey_set``).
    kinds = _categories(survey_profile, plan)
    assert len(plan.fields) == 9
    assert plan.fov_um == pytest.approx((162.8, 111.0))
    assert (len(kinds["recorded"]), len(kinds["composed"]), len(kinds["refused"])) == (
        RECORDED,
        COMPOSED,
        REFUSED,
    )

    _chain(survey_profile, document, ("scan", []))

    scanned = load_scan(document)
    # The run document says it was a replay, at every stage.
    stages = json.loads(document.read_text(encoding="utf-8"))["stages"]
    assert {record["profile"] for record in stages.values()} == {"replay-survey-demo"}
    result = ScanResult.model_validate(RunDocument.load(document).stages["scan"].result)
    assert [f.name for f in result.frames] == [
        f.name for f in plan.fields if f.name not in kinds["refused"]
    ]
    # Each field the survey does not cover is a failed field of the scan's own record, naming B4.
    assert [f.name for f in result.failed] == kinds["refused"]
    for failed in result.failed:
        assert failed.well == "B4"
        assert failed.error.startswith("HardwareError: the recording does not cover")
        assert "the set holds B4 at that objective" in failed.error
    # A recorded field is the survey's file, pixel by pixel; the others are not any file's.
    files = {f: tifffile.imread(survey_set.parent / f.file) for f in survey.frames}
    for frame in scanned.frames():
        pixels = scanned.image(frame)
        same = [
            name.file for name, image in files.items() if np.array_equal(pixels, image)
        ]
        if frame.name in kinds["recorded"]:
            assert len(same) == 1, frame.name
        else:
            assert frame.name in kinds["composed"]
            assert same == [], frame.name
    # A composed field is the scene as the camera would have imaged it there, to within the
    # whole-pixel placement (the largest of the four is 148 grey levels on a scene of 20 000).
    truth = survey_matrix(SURVEY_PIXEL_SIZE_UM, SURVEY_ROTATION_DEG, SURVEY_MIRRORED)
    for frame in scanned.frames():
        wanted = render_survey_frame(truth, frame.x_um, frame.y_um)
        off = np.abs(scanned.image(frame).astype(np.int64) - wanted.astype(np.int64))
        assert off.max() < 200, frame.name
    # The registration is B4's reference, not the survey's: the plan is laid on B4's centre.
    assert plan.fields[4].x_um == pytest.approx(SURVEY_B4_UM[0], abs=0.01)
    assert plan.fields[4].y_um == pytest.approx(SURVEY_B4_UM[1], abs=0.01)


# -- a stopped scan resumes ---------------------------------------------------------------


def _two_wells(survey_set: Path, tmp_path: Path) -> Path:
    """A replay profile of two surveys, B4 (the fixture's) and B5 (its copy, 9 mm to the right).

    B5 is where a 96-well plate that is not turned has it from B4: its frames are the same
    pixels at positions moved by the plate's pitch, so that a scan of both wells has two wells
    to checkpoint and every recorded field of one has its twin in the other.
    """
    second = _copy_of_the_survey(survey_set, tmp_path, "b5")
    records = json.loads(second.read_text(encoding="utf-8"))
    for record in records:
        for key in ("target_um", "xy_um"):
            record[key][0] += 9000.0
    second.write_text(json.dumps(records), encoding="utf-8")
    text = survey_profile_text(survey_set)
    both = (
        f"{text}\n[[replay.surveys]]\nindex = '{second.as_posix()}'\n"
        f'well = "B5"\npixel_size_um = {SURVEY_PIXEL_SIZE_UM!r}\n'
        f"camera_rotation_deg = {SURVEY_ROTATION_DEG!r}\n"
        f"mirrored = {str(SURVEY_MIRRORED).lower()}\n"
        'measured = "synthetic copy of the first survey, 9 mm to the right"\n'
    )
    path = tmp_path / "replay-survey-two-wells.toml"
    path.write_text(both, encoding="utf-8")
    return path


def test_a_scan_stopped_on_a_survey_replay_resumes_from_its_checkpoint(
    survey_set: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = _two_wells(survey_set, tmp_path)
    document = tmp_path / "run.json"
    _chain(
        profile,
        document,
        ("plate-registration", [f"refs={SURVEY_REFS}"]),
        ("scan-plan", ["wells=B4,B5", "rows=3", "columns=3", "overlap=0.6314"]),
    )
    # The plan visits the plate's rows in serpentine, so the first well is not B4's.
    plan = ScanPlanResult.model_validate(
        RunDocument.load(document).stages["scan-plan"].result
    )
    first_well, second_well = plan.wells
    assert {first_well, second_well} == {"B4", "B5"}
    snaps: list[int] = []
    real_snap = ReplayCamera.snap

    def counting(self: ReplayCamera) -> Any:
        snaps.append(1)
        return real_snap(self)

    monkeypatch.setattr(ReplayCamera, "snap", counting)

    def progress_at(done: int, action: Any) -> Any:
        def callback(progress: Progress) -> None:
            if progress.done == done:
                action()

        return callback

    for microscope in _opened(profile):
        stop = threading.Event()
        # The first well's 9 fields are done at 9: the stop comes after the second field of the next.
        record = run_plugin(
            ScanPlugin(),
            microscope,
            ScanParams(),
            document,
            stop=stop,
            on_progress=progress_at(11, stop.set),
        )

        assert record.status is StageStatus.stopped
        # Nothing after the stop is snapped: 11 fields were tried, and the 12th was not moved to.
        assert len(snaps) == 11
        stored = RunDocument.load(document).stages["scan"]
        assert stored.checkpoint is not None
        checkpoint = ScanCheckpoint.model_validate(stored.checkpoint)
        assert checkpoint.wells_done == (first_well,)
        assert len(checkpoint.frames) == RECORDED + COMPOSED
        assert len(checkpoint.failed) == REFUSED
        # The checkpoint's recorded fields are the survey's pixels, in files the scan wrote.
        survey = load_survey(survey_set)
        recorded_files = [
            tifffile.imread(survey_set.parent / f.file) for f in survey.frames
        ]
        folder = document.parent
        pixels = [tifffile.imread(folder / f.file) for f in checkpoint.frames]
        whole = [
            p
            for p in pixels
            if any(np.array_equal(p, image) for image in recorded_files)
        ]
        assert len(whole) == RECORDED

        snaps.clear()
        resumed = run_plugin(
            ScanPlugin(), microscope, ScanParams(), document, resume=True
        )

    assert resumed.status is StageStatus.done, resumed.error
    assert resumed.result is not None
    result = ScanResult.model_validate(resumed.result)
    # The same token, the first well's frames kept as they were, and only the second's 9 fields snapped.
    assert result.folder == f"scan/{checkpoint.token}"
    assert result.frames[: len(checkpoint.frames)] == checkpoint.frames
    assert len(snaps) == 9
    assert len(result.frames) == 2 * (RECORDED + COMPOSED)
    assert len(result.failed) == 2 * REFUSED
    assert {f.well for f in result.frames} == {"B4", "B5"}


# -- the doctor ---------------------------------------------------------------------------


def test_doctor_says_the_surveys_camera_is_typed_and_not_measured(
    survey_set: Path, survey_profile: Path, tmp_path: Path
) -> None:
    result = runner.invoke(app, ["doctor", "-p", str(survey_profile)])

    assert result.exit_code == 0, result.output
    assert "Profile replay-survey-demo" in result.output
    # The index as typed, the camera's three numbers, and the line that says when they were got.
    assert f"Replay: 16 recorded frames from {survey_set.as_posix()}" in result.output
    assert (
        f"'{SURVEY_OBJECTIVE}': 16 frames of B4, 3.7000 µm per pixel, 44 x 30"
        in result.output
    )
    line = next(
        text
        for text in result.output.splitlines()
        if text.lstrip().startswith("survey ")
    )
    assert f"survey '{survey_set.as_posix()}' (B4)" in line
    assert "the camera is typed in the profile, not measured from the frames" in line
    assert "3.7000 µm per pixel, rotation 33.3 deg, mirrored" in line
    assert "synthetic survey of smc.testing.fixtures: typed, not measured" in line
    assert "Sample:" not in result.output

    # A redirected Windows stream is cp1252 with strict errors: the line reaches a file whole.
    out = tmp_path / "doctor.txt"
    with out.open("wb") as handle:
        done = subprocess.run(
            [sys.executable, "-m", "smc.cli", "doctor", "-p", str(survey_profile)],
            stdout=handle,
            stderr=subprocess.PIPE,
            env={
                **os.environ,
                "PYTHONIOENCODING": "cp1252",
                "PYTHONUTF8": "0",
                "COLUMNS": "300",
            },
            check=False,
            timeout=120,
        )
    assert done.returncode == 0, done.stderr.decode("utf-8", errors="replace")
    assert "the camera is typed in the profile" in out.read_bytes().decode("cp1252")
