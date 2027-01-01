"""``timelapse`` through ``run_plugin`` on ``demo-sample`` (timelapse §2.10, §2.11, §5).

The demo stage moves at 10 mm/s; each stand is hurried, as the contract tests do. The
schedule and the drift run on the test's clock: the plugin's ``_monotonic`` is replaced,
``RunContext.wait_s`` advances it, and the camera's ``clock`` reads it (measured, §1), so a
time point 60 s later costs no time. Every expected value is written here, never read from
the result's own fields (FM-124), and each differs from its tolerance (FM-242).
"""

from __future__ import annotations

import errno
import json
import shutil
import threading
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
import tifffile

from channel_stand import channel_stand
from recording_autofocus import RecordingAutofocus
from smc.hardware import Microscope
from smc.hardware.capabilities import (
    XY,
    Autofocus,
    Camera,
    Channels,
    Shutter,
    XYStage,
)
from smc.hardware.errors import MicroscopeHaltedError, SafetyRefusedError
from smc.hardware.profile import Profile
from smc.inference.tracker import RoiPx, TrackStep
from smc.plugins import PluginRunError, run_plugin
from smc.plugins.api import RunContext, ShownFrame
from smc.plugins.camera_calibration.plugin import (
    CameraCalibrationParams,
    CameraCalibrationPlugin,
)
from smc.plugins.slots.timelapse import TimelapseCheckpoint, TimelapseResult, Visit
from smc.plugins.timelapse import plugin as timelapse_module
from smc.plugins.timelapse.plan import TimelapseParams
from smc.plugins.timelapse.plugin import TimelapsePlugin
from smc.plugins.timelapse.writer import LiLiTToolLayout
from smc.recipes.plate_to_timelapse import tracker_line
from smc.run import RunDocument, StageRecord, StageStatus, write_stage
from smc.testing.sample_stand import StandSampleCamera

pytestmark = pytest.mark.demo

DEMO_SAMPLE = Path(__file__).resolve().parents[1] / "profiles" / "demo-sample.toml"
#: Two places inside wells B2 and B3 of the centred 96-well plate, on the sample's cells.
P1 = {"name": "p1", "x_um": -40_500.0, "y_um": 22_500.0, "z_um": 0.0}
P2 = {"name": "p2", "x_um": -31_400.0, "y_um": 22_600.0, "z_um": 0.0}

Opener = Callable[..., AbstractContextManager[Microscope]]


@contextmanager
def _open(*, dry_run: bool = False, **sample: object) -> Iterator[Microscope]:
    profile = Profile.load(DEMO_SAMPLE)
    assert profile.sample is not None
    if sample:
        profile = profile.model_copy(
            update={"sample": profile.sample.model_copy(update=sample)}
        )
    microscope = Microscope.open(profile, dry_run=dry_run)
    try:
        microscope.core.setProperty("XY", "Velocity", "100000")
        yield microscope
    finally:
        microscope.close()


@pytest.fixture
def opened(mm_available: bool) -> Opener:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    return _open


@pytest.fixture(scope="module")
def calibrated_doc(mm_available: bool, tmp_path_factory: pytest.TempPathFactory) -> str:
    """A run document holding ``camera-calibration`` at the 10x, measured once for the module."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    run_doc = tmp_path_factory.mktemp("calibrated") / "run.json"
    with _open() as microscope:
        record = run_plugin(
            CameraCalibrationPlugin(), microscope, CameraCalibrationParams(), run_doc
        )
    assert record.status is StageStatus.done, record.error
    return run_doc.read_text(encoding="utf-8")


class Clock:
    """The test's clock: the plugin, its waits and the camera's drift all read it."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake = Clock()

    def wait_s(self: RunContext, seconds: float) -> None:
        self.raise_if_stopped()
        fake.now += seconds

    monkeypatch.setattr(timelapse_module, "_monotonic", fake)
    monkeypatch.setattr(RunContext, "wait_s", wait_s)
    return fake


def _params(**values: Any) -> TimelapseParams:
    values.setdefault("positions", [P1, P2])
    return TimelapseParams.model_validate(values)


def _run(
    microscope: Microscope,
    run_doc: Path,
    params: TimelapseParams,
    *,
    stop: threading.Event | None = None,
    on_frame: Callable[[ShownFrame], None] | None = None,
    resume: bool = False,
) -> StageRecord:
    return run_plugin(
        TimelapsePlugin(),
        microscope,
        params,
        run_doc,
        stop=stop,
        on_frame=on_frame,
        resume=resume,
    )


def _result(record: StageRecord) -> TimelapseResult:
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    return TimelapseResult.model_validate(record.result)


def _visits(run_dir: Path, folder: str) -> list[Visit]:
    path = run_dir / folder / "visits.jsonl"
    return [
        Visit.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


def _steps(run_dir: Path, folder: str, position: str) -> list[dict[str, Any]]:
    path = run_dir / folder / position / "embryo_tracking" / "steps.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _checkpoint(run_doc: Path) -> TimelapseCheckpoint:
    record = RunDocument.load(run_doc).stages["timelapse"]
    assert record.checkpoint is not None
    return TimelapseCheckpoint.model_validate(record.checkpoint)


def _folder_of(run_doc: Path) -> Path:
    found = sorted((run_doc.parent / "timelapse").iterdir())
    assert len(found) == 1, found
    return found[0]


def test_two_positions_three_time_points_two_channels_write_lilittools_layout(
    opened: Opener, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    with opened() as microscope:
        result = _result(
            _run(
                microscope,
                run_doc,
                _params(channels=["DAPI", "FITC"], time_points=3, z_planes=5),
            )
        )
    assert result.folder.startswith("timelapse/")
    assert result.channels == ("DAPI", "FITC")
    assert (result.time_points_planned, result.time_points_done) == (3, 3)
    folder = tmp_path / result.folder
    stacks = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*.tif"))
    assert stacks == [
        f"{position}/t{t:04d}_{channel}.tif"
        for position in ("p1", "p2")
        for t in range(3)
        for channel in ("DAPI", "FITC")
    ]
    for stack in stacks:
        pixels = tifffile.imread(folder / stack)
        assert pixels.shape == (5, 512, 512)
        assert pixels.dtype == np.uint16
    visits = _visits(tmp_path, result.folder)
    assert [(v.t, v.position) for v in visits] == [
        (t, p) for t in range(3) for p in ("p1", "p2")
    ]
    first = visits[0]
    assert first.files == (
        f"{result.folder}/p1/t0000_DAPI.tif",
        f"{result.folder}/p1/t0000_FITC.tif",
    )
    assert first.problem == ""
    assert first.readback_um[0] == pytest.approx(-40_500.0, abs=0.05)
    assert first.readback_um[1] == pytest.approx(22_500.0, abs=0.05)
    # The middle plane of 5 around z_um 0 is at 0, read back after its move.
    assert first.readback_um[2] == pytest.approx(0.0, abs=0.05)


def test_each_positions_companion_reads_back_as_tczyx(
    opened: Opener, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    with opened() as microscope:
        result = _result(
            _run(
                microscope,
                run_doc,
                _params(channels=["DAPI", "FITC"], time_points=3, z_planes=5),
            )
        )
    folder = tmp_path / result.folder
    for position in ("p1", "p2"):
        xml = (folder / position / "ome-tiff.companion.ome").read_text(encoding="utf-8")
        member = folder / position / "t0000_DAPI.tif"
        with tifffile.TiffFile(member, omexml=xml, is_ome=True) as tiff:
            series = tiff.series[0]
            assert series.axes == "TCZYX"
            assert series.shape == (3, 2, 5, 512, 512)
            pixels = series.asarray()
        # Each frame of the sample draws fresh noise, so every file differs from every
        # other: equality with the file itself places it at its (T, C).
        for t in range(3):
            for c, channel in enumerate(("DAPI", "FITC")):
                alone = tifffile.imread(folder / position / f"t{t:04d}_{channel}.tif")
                assert np.array_equal(pixels[t, c], alone), (position, t, channel)
    assert (folder / "ome-tiff.companion.ome").is_file()


def test_the_drift_is_recovered_within_one_time_point_and_carried_by_the_next_targets(
    opened: Opener, tmp_path: Path, calibrated_doc: str, clock: Clock
) -> None:
    run_doc = tmp_path / "run.json"
    run_doc.write_text(calibrated_doc, encoding="utf-8")
    with opened(drift_um_per_s=(0.2, -0.1)) as microscope:
        camera = microscope.require(Camera)
        assert isinstance(camera, StandSampleCamera)
        camera.clock = clock
        result = _result(
            _run(
                microscope,
                run_doc,
                _params(
                    time_points=3, interval_s=60.0, z_planes=3, tracker="synthetic"
                ),
            )
        )
    assert result.tracker_identity == "synthetic:phase-correlation:v1"
    assert result.calibration_objective == "Nikon 10X S Fluor"
    assert result.overruns == ()
    visits = {(v.t, v.position): v for v in _visits(tmp_path, result.folder)}
    for position in (P1, P2):
        name = str(position["name"])
        # After 60 s at (0.2, -0.1) µm/s the sample moved (12, -6) µm: the step measures it.
        first = visits[1, name]
        assert first.step is not None
        assert first.correction is not None
        assert first.correction.applied_um[:2] == pytest.approx((12.0, -6.0), abs=1.0)
        assert first.correction.clamped is False
        # Time point 2's target is the baseline plus that step, never a readback.
        second = visits[2, name]
        assert second.drift_um[:2] == pytest.approx((12.0, -6.0), abs=1.0)
        assert second.target_um[0] == pytest.approx(
            float(position["x_um"]) + 12.0, abs=1.0
        )
        assert second.target_um[1] == pytest.approx(
            float(position["y_um"]) - 6.0, abs=1.0
        )
        assert result.tracked[name] == "tracking"
        # Two time points of drift at the end: (24, -12) µm.
        assert result.drift_um[name][:2] == pytest.approx((24.0, -12.0), abs=1.5)
        steps = _steps(tmp_path, result.folder, name)
        assert [s["t"] for s in steps] == [1, 2]
        assert [s["epoch"] for s in steps] == [1, 1]


def _stop_at_frame(
    microscope: Microscope, stop: threading.Event, at: int, *, halt: bool = False
) -> Callable[[ShownFrame], None]:
    """A frame callback that opens the shutter and asks a stop (or halts) at the ``at``-th frame."""
    seen = [0]

    def on_frame(_frame: ShownFrame) -> None:
        seen[0] += 1
        if seen[0] == at:
            microscope.require(Shutter).set_open(True)
            if halt:
                microscope.stop()
            else:
                stop.set()

    return on_frame


def test_a_stop_during_a_visit_ends_stopped_with_the_light_off_and_says_where(
    opened: Opener, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    stop = threading.Event()
    with opened() as microscope:
        record = _run(
            microscope,
            run_doc,
            _params(channels=["DAPI", "FITC"], time_points=3),
            stop=stop,
            # The third frame is p2's DAPI at time point 0: its FITC is never taken.
            on_frame=_stop_at_frame(microscope, stop, 3),
        )
        assert microscope.require(Shutter).is_open() is False
    assert record.status is StageStatus.stopped
    checkpoint = _checkpoint(run_doc)
    assert checkpoint.stopped_at == (0, "p2")
    assert checkpoint.time_points_done == 0
    folder = _folder_of(run_doc)
    assert checkpoint.token == folder.name
    # p1's line only: no line follows the stop.
    visits = _visits(tmp_path, f"timelapse/{folder.name}")
    assert [(v.t, v.position) for v in visits] == [(0, "p1")]
    # The cut-short time point is in no companion.
    assert not (folder / "p2" / "ome-tiff.companion.ome").exists()


def test_a_resume_continues_at_the_next_time_point_with_the_checkpoints_drift(
    opened: Opener, tmp_path: Path, calibrated_doc: str, clock: Clock
) -> None:
    run_doc = tmp_path / "run.json"
    run_doc.write_text(calibrated_doc, encoding="utf-8")
    params = _params(
        channels=["DAPI", "FITC"],
        time_points=3,
        interval_s=60.0,
        tracker="synthetic",
    )
    stop = threading.Event()
    with opened(drift_um_per_s=(0.2, -0.1)) as microscope:
        camera = microscope.require(Camera)
        assert isinstance(camera, StandSampleCamera)
        camera.clock = clock
        # The fifth frame is p1's DAPI at time point 1, after its tracker step.
        first = _run(
            microscope,
            run_doc,
            params,
            stop=stop,
            on_frame=_stop_at_frame(microscope, stop, 5),
        )
        assert first.status is StageStatus.stopped
        checkpoint = _checkpoint(run_doc)
        assert checkpoint.stopped_at == (1, "p1")
        assert checkpoint.time_points_done == 1
        assert checkpoint.epochs == {"p1": 1, "p2": 1}
        carried = checkpoint.drift_um["p1"]
        assert carried[:2] == pytest.approx((12.0, -6.0), abs=1.0)
        folder = _folder_of(run_doc)
        earlier = {
            path: (path.read_bytes(), path.stat().st_mtime_ns)
            for path in sorted(folder.rglob("t0000_*.tif"))
        }
        assert len(earlier) == 4

        again = _result(_run(microscope, run_doc, params, resume=True))

    assert again.folder == f"timelapse/{folder.name}"
    assert again.time_points_done == 3
    assert _folder_of(run_doc) == folder
    for path, (data, mtime_ns) in earlier.items():
        assert path.read_bytes() == data, path
        assert path.stat().st_mtime_ns == mtime_ns, path
    visits = _visits(tmp_path, again.folder)
    resumed = [(v.t, v.position) for v in visits][1:]
    # Time point 0's two lines and the stopped p1 had none: the resume starts at time point 1.
    assert [(v.t, v.position) for v in visits][:2] == [(0, "p1"), (0, "p2")]
    assert resumed[1:] == [(1, "p1"), (1, "p2"), (2, "p1"), (2, "p2")]
    line = next(v for v in visits if (v.t, v.position) == (1, "p1"))
    assert line.drift_um == carried
    # The track starts again after the resume: epoch 2, its first step at time point 2.
    steps = _steps(tmp_path, again.folder, "p1")
    assert [(s["t"], s["epoch"]) for s in steps] == [(1, 1), (2, 2)]
    # The companion lists the earlier time point's files too.
    xml = (folder / "p1" / "ome-tiff.companion.ome").read_text(encoding="utf-8")
    with tifffile.TiffFile(
        folder / "p1" / "t0000_DAPI.tif", omexml=xml, is_ome=True
    ) as tiff:
        # tifffile squeezes the single plane: three time points of two channels.
        assert tiff.series[0].shape == (3, 2, 512, 512)


def test_a_halt_with_no_stop_asked_is_a_failure_with_the_light_off(
    opened: Opener, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    stop = threading.Event()
    with opened() as microscope:
        with pytest.raises(MicroscopeHaltedError):
            _run(
                microscope,
                run_doc,
                _params(time_points=2),
                stop=stop,
                on_frame=_stop_at_frame(microscope, stop, 1, halt=True),
            )
        assert microscope.require(Shutter).is_open() is False
    stored = RunDocument.load(run_doc).stages["timelapse"]
    assert stored.status is StageStatus.failed
    checkpoint = _checkpoint(run_doc)
    assert checkpoint.stopped_at == (0, "p2")


def test_a_dry_run_walks_the_first_time_point_and_writes_no_frame(
    opened: Opener, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    moves: list[tuple[float, float]] = []
    with opened(dry_run=True) as microscope:
        stage = microscope.require(XYStage)
        real = stage.move_to_um

        def move(x_um: float, y_um: float) -> XY:
            moves.append((x_um, y_um))
            return real(x_um, y_um)

        stage.move_to_um = move  # type: ignore[method-assign]
        # The operator's shutter, opened by hand at the stand: a dry run lit nothing, so
        # it leaves it as it is (D20).
        microscope.core.setShutterOpen(True)
        result = _result(
            _run(
                microscope,
                run_doc,
                _params(channels=["DAPI", "FITC"], time_points=4, z_planes=3),
            )
        )
        assert microscope.require(Shutter).is_open() is True
    assert moves == [(-40_500.0, 22_500.0), (-31_400.0, 22_600.0)]
    assert result.time_points_done == 0
    assert result.assumed[-1] == (
        "dry run: 2 visits of the first time point walked, no frame taken"
    )
    assert not (tmp_path / "timelapse").exists()


def test_an_engaged_autofocus_is_switched_off_before_the_first_move(
    opened: Opener, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    af = RecordingAutofocus(engaged=True)
    with opened() as microscope:
        microscope.override(Autofocus, af)
        stage = microscope.require(XYStage)
        real = stage.move_to_um

        def move(x_um: float, y_um: float) -> XY:
            af.calls.append("move_to_um")
            return real(x_um, y_um)

        stage.move_to_um = move  # type: ignore[method-assign]
        result = _result(
            _run(microscope, run_doc, _params(positions=[P1], time_points=1))
        )
    assert af.calls[:4] == ["is_engaged", "disengage", "is_engaged", "move_to_um"]
    assert af.engaged is False
    assert result.assumed[0] == (
        "the autofocus was switched off before the first move, so that no lock crossed "
        "from one position to the next: this time-lapse holds Z with the stage (D4)"
    )


def test_an_autofocus_that_stays_on_fails_before_anything_moves(
    opened: Opener, tmp_path: Path
) -> None:
    with opened() as microscope:
        microscope.override(Autofocus, RecordingAutofocus(engaged=True, stays_on=True))
        before = microscope.require(XYStage).position_um()
        with pytest.raises(PluginRunError, match="still reads on"):
            _run(microscope, tmp_path / "run.json", _params(time_points=1))
        assert microscope.require(XYStage).position_um() == before
    assert not (tmp_path / "timelapse").exists()


def test_without_a_calibration_of_the_objective_in_use_nothing_is_tracked_and_it_says_so(
    opened: Opener, tmp_path: Path
) -> None:
    with opened() as microscope:
        result = _result(
            _run(
                microscope,
                tmp_path / "run.json",
                _params(time_points=2, tracker="synthetic"),
            )
        )
    assert result.assumed[0].startswith(
        "nothing was tracked: camera-calibration not read: "
    )
    assert result.assumed[0].endswith("; the frames were taken, uncorrected")
    assert result.tracked == {"p1": "off", "p2": "off"}
    assert result.calibration_objective is None
    # The camera's own pixel size, measured on the demo (§1), not the profile's.
    assert result.pixel_size_um == 1.0
    assert result.time_points_done == 2
    assert all(v.step is None for v in _visits(tmp_path, result.folder))


def test_a_calibration_of_another_objective_tracks_nothing(
    opened: Opener, tmp_path: Path, calibrated_doc: str
) -> None:
    run_doc = tmp_path / "run.json"
    run_doc.write_text(
        calibrated_doc.replace('"Nikon 10X S Fluor"', '"Nikon 40X Plan Fluor ELWD"'),
        encoding="utf-8",
    )
    with opened() as microscope:
        result = _result(
            _run(microscope, run_doc, _params(time_points=1, tracker="synthetic"))
        )
    assert result.assumed[0].startswith(
        "nothing was tracked: the camera calibration is of 'Nikon 40X Plan Fluor ELWD', "
        "and 'Nikon 10X S Fluor' is in place"
    )


class _FailingTrack:
    def __init__(self, fails: bool) -> None:
        self.fails = fails
        self.updates = 0

    def update(self, stack: npt.NDArray[Any], t: int) -> TrackStep:
        self.updates += 1
        if self.fails:
            raise RuntimeError(f"the model did not answer at t{t}")
        return TrackStep(0.0, 0.0, 0.0, "tracking", (), 0.001)


class _FailingTracker:
    """p1's track raises at every update; p2's answers."""

    name = "failing"
    identity = "failing:v1"

    def __init__(self) -> None:
        self.tracks: dict[str, _FailingTrack] = {}

    def start(
        self,
        position: str,
        stack: npt.NDArray[Any],
        rois: Any,
        voxel_um: tuple[float, float],
    ) -> _FailingTrack:
        self.tracks[position] = _FailingTrack(fails=position == "p1")
        return self.tracks[position]


def test_the_progress_names_the_tracker_of_each_position(
    opened: Opener,
    tmp_path: Path,
    calibrated_doc: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # timelapse §4.10 D95: the operator reads the progress line while the night runs, and a
    # position nobody follows must not read as one that is. p1's track raises at each update,
    # so that it is given up at time point 3 (the third failure).
    monkeypatch.setattr(
        timelapse_module, "load_tracker", lambda _name: _FailingTracker()
    )

    def said(folder: str, *, dry_run: bool = False, **params: Any) -> list[str]:
        run_doc = tmp_path / folder / "run.json"
        run_doc.parent.mkdir()
        run_doc.write_text(calibrated_doc, encoding="utf-8")
        messages: list[str] = []
        with opened(dry_run=dry_run) as microscope:
            record = run_plugin(
                TimelapsePlugin(),
                microscope,
                _params(**params),
                run_doc,
                on_progress=lambda progress: messages.append(progress.message),
            )
        assert record.status is StageStatus.done, record.error
        return messages

    followed = "followed by the tracker failing"
    assert said("named", time_points=4, tracker="failing") == [
        f"time point 1 of 4, p1, {followed}",
        f"time point 1 of 4, p2, {followed}",
        f"time point 2 of 4, p1, {followed}",
        f"time point 2 of 4, p2, {followed}",
        f"time point 3 of 4, p1, {followed}",
        f"time point 3 of 4, p2, {followed}",
        "time point 4 of 4, p1, not followed",
        f"time point 4 of 4, p2, {followed}",
    ]
    assert said("unnamed", time_points=1) == [
        "time point 1 of 1, p1, no tracker",
        "time point 1 of 1, p2, no tracker",
    ]
    assert said("dry", dry_run=True, time_points=4, tracker="failing") == [
        "time point 1 of 4, p1",
        "time point 1 of 4, p2",
    ]


class _NeverStartsP2(_FailingTracker):
    """p2's track never starts: its tracker takes no reference."""

    def start(
        self,
        position: str,
        stack: npt.NDArray[Any],
        rois: Any,
        voxel_um: tuple[float, float],
    ) -> _FailingTrack:
        if position == "p2":
            raise ValueError("no reference")
        return _FailingTrack(fails=False)


def test_a_position_whose_track_never_started_is_not_said_followed(
    opened: Opener,
    tmp_path: Path,
    calibrated_doc: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM-350: two time points, so that p2's two failed starts are below the give-up count and
    # its state is still "waiting": nothing corrects its drift, and neither the progress line
    # nor the result may read as if something did.
    monkeypatch.setattr(
        timelapse_module, "load_tracker", lambda _name: _NeverStartsP2()
    )
    run_doc = tmp_path / "run.json"
    run_doc.write_text(calibrated_doc, encoding="utf-8")
    messages: list[str] = []

    with opened() as microscope:
        record = run_plugin(
            TimelapsePlugin(),
            microscope,
            _params(time_points=2, tracker="failing"),
            run_doc,
            on_progress=lambda progress: messages.append(progress.message),
        )

    assert messages[-2:] == [
        "time point 2 of 2, p1, followed by the tracker failing",
        "time point 2 of 2, p2, not followed",
    ]
    result = _result(record)
    assert result.tracked == {"p1": "tracking", "p2": "off"}
    assert tracker_line(result) == (
        "The objects were followed by the tracker failing, except p2"
    )


def test_a_tracker_that_raises_three_times_stops_tracking_that_position_only(
    opened: Opener,
    tmp_path: Path,
    calibrated_doc: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_doc = tmp_path / "run.json"
    run_doc.write_text(calibrated_doc, encoding="utf-8")
    tracker = _FailingTracker()
    monkeypatch.setattr(timelapse_module, "load_tracker", lambda _name: tracker)
    with opened() as microscope:
        result = _result(
            _run(microscope, run_doc, _params(time_points=6, tracker="failing"))
        )
    # Started at t0, raised at t1, t2 and t3, then not asked again.
    assert tracker.tracks["p1"].updates == 3
    assert tracker.tracks["p2"].updates == 5
    assert result.tracked == {"p1": "off", "p2": "tracking"}
    assert result.time_points_done == 6
    assert (
        "the tracker gave up on p1 after 3 failures in a row: its frames were taken "
        "uncorrected from then on"
    ) in result.assumed
    problems = {
        v.t: v.problem for v in _visits(tmp_path, result.folder) if v.position == "p1"
    }
    assert problems[1] == (
        "the tracker failed (RuntimeError: the model did not answer at t1)"
    )
    assert problems[4] == problems[5] == problems[0] == ""
    # Every frame was still taken.
    assert len(list((tmp_path / result.folder / "p1").glob("*.tif"))) == 6


def test_a_failed_move_is_that_visits_problem_and_the_loop_goes_on(
    opened: Opener, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    with opened() as microscope:
        stage = microscope.require(XYStage)
        real = stage.move_to_um
        calls = [0]

        def move(x_um: float, y_um: float) -> XY:
            calls[0] += 1
            if calls[0] == 3:  # p1 at time point 1
                raise SafetyRefusedError("the target is outside the soft limits")
            return real(x_um, y_um)

        stage.move_to_um = move  # type: ignore[method-assign]
        result = _result(_run(microscope, run_doc, _params(time_points=2)))
    visits = _visits(tmp_path, result.folder)
    assert [(v.t, v.position) for v in visits] == [
        (0, "p1"),
        (0, "p2"),
        (1, "p1"),
        (1, "p2"),
    ]
    assert visits[2].problem == (
        "SafetyRefusedError: the target is outside the soft limits"
    )
    assert visits[2].files == ()
    assert visits[3].problem == ""
    assert len(visits[3].files) == 1
    # The time point that lacks p1's file is not in p1's companion.
    xml = (tmp_path / result.folder / "p1" / "ome-tiff.companion.ome").read_text(
        encoding="utf-8"
    )
    assert 'SizeT="1"' in xml


def test_channels_on_a_stand_without_channels_are_refused_before_any_move(
    mm_available: bool, tmp_path: Path
) -> None:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    folder = tmp_path / "stand"
    folder.mkdir()
    # ``demo-zeiss`` without its Channel group.
    with Microscope.open(channel_stand(folder, lines=[])) as stand:
        assert stand.get(Channels) is None
        before = stand.require(XYStage).position_um()
        with pytest.raises(PluginRunError) as info:
            _run(stand, tmp_path / "run.json", _params(channels=["DAPI"]))
        assert str(info.value) == (
            "timelapse: channels DAPI were asked, and this stand has no Channels: run "
            "with channels=[] to take the light as it stands"
        )
        assert stand.require(XYStage).position_um() == before


def test_a_channel_the_stand_lacks_is_refused_with_the_stands_names(
    opened: Opener, tmp_path: Path
) -> None:
    with opened() as microscope, pytest.raises(PluginRunError) as info:
        _run(microscope, tmp_path / "run.json", _params(channels=["DAPI", "GFP"]))
    assert str(info.value) == (
        "timelapse: GFP is not a channel of this stand (its channels: Cy5, DAPI, FITC, "
        "Rhodamine): nothing moved"
    )


def test_an_roi_reaches_the_tracker(
    opened: Opener,
    tmp_path: Path,
    calibrated_doc: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_doc = tmp_path / "run.json"
    run_doc.write_text(calibrated_doc, encoding="utf-8")
    given: list[tuple[str, tuple[RoiPx, ...], tuple[float, float]]] = []
    tracker = _FailingTracker()
    real_start = tracker.start

    def start(
        position: str, stack: npt.NDArray[Any], rois: Any, voxel_um: tuple[float, float]
    ) -> _FailingTrack:
        given.append((position, tuple(rois), voxel_um))
        return real_start(position, stack, rois, voxel_um)

    tracker.start = start  # type: ignore[method-assign]
    monkeypatch.setattr(timelapse_module, "load_tracker", lambda _name: tracker)
    roi = {"col0_px": 10.0, "row0_px": 20.0, "col1_px": 200.0, "row1_px": 220.0}
    with opened() as microscope:
        _result(
            _run(
                microscope,
                run_doc,
                _params(
                    positions=[{**P2, "rois": [roi]}],
                    time_points=1,
                    z_step_um=2.5,
                    tracker="failing",
                ),
            )
        )
    assert len(given) == 1
    position, rois, voxel_um = given[0]
    assert (position, rois) == ("p2", (RoiPx(10.0, 20.0, 200.0, 220.0),))
    assert voxel_um[1] == 2.5
    assert voxel_um[0] == pytest.approx(1.0, abs=0.01)


def test_the_folder_is_never_a_previous_runs(opened: Opener, tmp_path: Path) -> None:
    # Two fresh runs into one run document write two folders: a token each.
    run_doc = tmp_path / "run.json"
    with opened() as microscope:
        one = _result(_run(microscope, run_doc, _params(positions=[P1], time_points=1)))
        two = _result(_run(microscope, run_doc, _params(positions=[P1], time_points=1)))
    assert one.folder != two.folder
    shutil.rmtree(tmp_path / one.folder)
    assert (tmp_path / two.folder / "p1" / "t0000_current.tif").is_file()


def test_a_failed_write_keeps_the_checkpoint_of_the_time_points_taken_and_a_resume_goes_on(
    opened: Opener, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_doc = tmp_path / "run.json"
    real = LiLiTToolLayout.write

    def full_at_t2(
        self: LiLiTToolLayout, position: str, t: int, channel: str, planes: Any
    ) -> str:
        if t == 2:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(self, position, t, channel, planes)

    params = _params(positions=[P1], time_points=4)
    with opened() as microscope:
        monkeypatch.setattr(LiLiTToolLayout, "write", full_at_t2)
        with pytest.raises(PluginRunError, match="No space left on device"):
            _run(microscope, run_doc, params)
        assert RunDocument.load(run_doc).stages["timelapse"].status is (
            StageStatus.failed
        )
        checkpoint = _checkpoint(run_doc)
        assert (checkpoint.time_points_done, checkpoint.stopped_at) == (2, None)
        folder = _folder_of(run_doc)
        monkeypatch.setattr(LiLiTToolLayout, "write", real)
        again = _result(_run(microscope, run_doc, params, resume=True))
    assert again.folder == f"timelapse/{folder.name}"
    stacks = sorted(p.name for p in (folder / "p1").glob("*.tif"))
    assert stacks == [f"t{t:04d}_current.tif" for t in range(4)]


def test_each_channel_is_selected_before_its_planes_in_the_plans_order(
    opened: Opener, tmp_path: Path
) -> None:
    events: list[str] = []
    with opened() as microscope:
        channels = microscope.require(Channels)
        camera = microscope.require(Camera)
        select, snap = channels.select, camera.snap

        def selecting(name: str) -> str | None:
            events.append(f"select {name}")
            return select(name)

        def snapping() -> Any:
            events.append("snap")
            return snap()

        channels.select = selecting  # type: ignore[method-assign]
        camera.snap = snapping  # type: ignore[method-assign]
        _result(
            _run(
                microscope,
                tmp_path / "run.json",
                _params(
                    positions=[P1], channels=["FITC", "DAPI"], time_points=1, z_planes=2
                ),
            )
        )
    assert events == ["select FITC", "snap", "snap", "select DAPI", "snap", "snap"]


@pytest.mark.parametrize(
    ("reads", "words"),
    [("DAPI", "the stand reads DAPI"), (None, "the stand reads no preset")],
)
def test_a_channel_the_stand_reads_otherwise_is_the_visits_problem(
    opened: Opener, tmp_path: Path, reads: str | None, words: str
) -> None:
    # A filter wheel that did not turn, or a slow preset: ``select`` returns what the
    # stand matches (FM-188), and FITC's file holds what was really lit. Said on the
    # visit's line, so that it counts among the visits that had a problem.
    with opened() as microscope:
        channels = microscope.require(Channels)
        select = channels.select

        def lagging(name: str) -> str | None:
            landed = select(name)
            return reads if name == "FITC" else landed

        channels.select = lagging  # type: ignore[method-assign]
        result = _result(
            _run(
                microscope,
                tmp_path / "run.json",
                _params(positions=[P1], channels=["DAPI", "FITC"], time_points=1),
            )
        )
    (visit,) = _visits(tmp_path, result.folder)
    assert visit.problem == (
        f"channel FITC: {words}; its stack was taken and filed as FITC"
    )
    # It names no class, so a page says it whole (D88).
    assert result.first_failure == (0, "p1", visit.problem)
    # The stack is still taken: the frames are kept, and the line says what they hold.
    assert [Path(f).name for f in visit.files] == ["t0000_DAPI.tif", "t0000_FITC.tif"]
    assert (
        f"1 of 1 visits had a problem, the first at t0000 p1: {visit.problem} (each on "
        "its line of visits.jsonl)"
    ) in result.assumed


def test_two_channels_the_stand_reads_otherwise_are_both_on_the_line_in_the_plans_order(
    opened: Opener, tmp_path: Path
) -> None:
    with opened() as microscope:
        channels = microscope.require(Channels)
        select = channels.select

        def lagging(name: str) -> str | None:
            select(name)
            return None

        channels.select = lagging  # type: ignore[method-assign]
        result = _result(
            _run(
                microscope,
                tmp_path / "run.json",
                _params(positions=[P1], channels=["FITC", "DAPI"], time_points=1),
            )
        )
    (visit,) = _visits(tmp_path, result.folder)
    assert visit.problem == (
        "channel FITC: the stand reads no preset; its stack was taken and filed as "
        "FITC; channel DAPI: the stand reads no preset; its stack was taken and filed "
        "as DAPI"
    )


def test_a_tracking_channel_the_stand_reads_otherwise_is_not_given_to_the_tracker(
    opened: Opener, tmp_path: Path, calibrated_doc: str, clock: Clock
) -> None:
    # A step measured on frames of another channel would move the stage on an
    # unattended night: that visit's stack is filed, not tracked, and the drift
    # carried so far is kept as it is.
    run_doc = tmp_path / "run.json"
    run_doc.write_text(calibrated_doc, encoding="utf-8")
    with opened(drift_um_per_s=(0.2, -0.1)) as microscope:
        camera = microscope.require(Camera)
        assert isinstance(camera, StandSampleCamera)
        camera.clock = clock
        channels = microscope.require(Channels)
        select = channels.select
        fitc = [0]

        def lagging(name: str) -> str | None:
            landed = select(name)
            if name != "FITC":
                return landed
            fitc[0] += 1
            # Time point 1 only: the wheel turns again at time point 2.
            return "DAPI" if fitc[0] == 2 else landed

        channels.select = lagging  # type: ignore[method-assign]
        result = _result(
            _run(
                microscope,
                run_doc,
                _params(
                    positions=[P1],
                    channels=["DAPI", "FITC"],
                    tracking_channel="FITC",
                    time_points=3,
                    interval_s=60.0,
                    z_planes=3,
                    tracker="synthetic",
                ),
            )
        )
    visits = _visits(tmp_path, result.folder)
    assert visits[1].problem == (
        "channel FITC: the stand reads DAPI; its stack was taken and filed as FITC, "
        "and not given to the tracker"
    )
    assert (visits[1].step, visits[1].correction) == (None, None)
    assert visits[2].drift_um == (0.0, 0.0, 0.0)
    # Not a tracker failure: the track goes on at the next visit.
    assert visits[2].problem == ""
    assert visits[2].step is not None
    assert [s["t"] for s in _steps(tmp_path, result.folder, "p1")] == [2]
    assert result.tracked["p1"] == "tracking"


def test_a_stop_on_a_visits_last_frame_moves_the_stage_no_more(
    opened: Opener, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    stop = threading.Event()
    moves: list[tuple[float, float]] = []
    with opened() as microscope:
        stage = microscope.require(XYStage)
        real = stage.move_to_um

        def move(x_um: float, y_um: float) -> XY:
            moves.append((x_um, y_um))
            return real(x_um, y_um)

        stage.move_to_um = move  # type: ignore[method-assign]
        # p1's one frame is the last of its visit: no plane is left to check the stop.
        record = _run(
            microscope,
            run_doc,
            _params(time_points=2),
            stop=stop,
            on_frame=_stop_at_frame(microscope, stop, 1),
        )
    assert record.status is StageStatus.stopped
    assert moves == [(-40_500.0, 22_500.0)]
    assert _checkpoint(run_doc).stopped_at == (0, "p2")


def test_a_stop_during_the_wait_says_the_time_point_it_waited_for(
    opened: Opener, tmp_path: Path, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_doc = tmp_path / "run.json"
    stop = threading.Event()

    def wait_s(self: RunContext, seconds: float) -> None:
        clock.now += seconds / 2
        stop.set()
        self.raise_if_stopped()

    monkeypatch.setattr(RunContext, "wait_s", wait_s)
    with opened() as microscope:
        record = _run(
            microscope, run_doc, _params(time_points=3, interval_s=60.0), stop=stop
        )
    assert record.status is StageStatus.stopped
    checkpoint = _checkpoint(run_doc)
    assert (checkpoint.time_points_done, checkpoint.stopped_at) == (1, (1, "p1"))


def test_a_companion_a_viewer_holds_open_costs_a_line_not_the_night(
    opened: Opener, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = LiLiTToolLayout.end_time_point

    def held_at_t0(self: LiLiTToolLayout, t: int) -> None:
        if t == 0:
            raise PermissionError(errno.EACCES, "Permission denied")
        real(self, t)

    monkeypatch.setattr(LiLiTToolLayout, "end_time_point", held_at_t0)
    with opened() as microscope:
        result = _result(
            _run(microscope, tmp_path / "run.json", _params(time_points=3))
        )
    assert result.time_points_done == 3
    assert (
        "the companions could not be written (PermissionError: Permission denied): the "
        "stacks are on disk, and the next resume writes them again"
    ) in result.assumed
    # The next time point wrote them again, with time point 0 in them.
    xml = (tmp_path / result.folder / "p1" / "ome-tiff.companion.ome").read_text(
        encoding="utf-8"
    )
    assert 'SizeT="3"' in xml


def _refusing_moves(
    microscope: Microscope, refused: Callable[[int], bool]
) -> list[tuple[float, float]]:
    """Refuse the XY moves whose 1-based number ``refused`` names; the list of the moves asked."""
    stage = microscope.require(XYStage)
    real = stage.move_to_um
    moves: list[tuple[float, float]] = []

    def move(x_um: float, y_um: float) -> XY:
        moves.append((x_um, y_um))
        if refused(len(moves)):
            raise SafetyRefusedError("the target is outside the soft limits")
        return real(x_um, y_um)

    stage.move_to_um = move  # type: ignore[method-assign]
    return moves


def test_a_night_of_refused_visits_says_so_in_the_result(
    opened: Opener, tmp_path: Path
) -> None:
    # The first time point is taken; every visit after it is refused (the night was under way,
    # so it goes on, D86).
    with opened() as microscope:
        _refusing_moves(microscope, lambda n: n > 2)
        result = _result(
            _run(microscope, tmp_path / "run.json", _params(time_points=3))
        )
    assert result.time_points_done == 3
    (line,) = [a for a in result.assumed if "visits had a problem" in a]
    assert line == (
        "4 of 6 visits had a problem, the first at t0001 p1: SafetyRefusedError: the "
        "target is outside the soft limits (each on its line of visits.jsonl)"
    )
    # D88: the same for a page, with no exception class.
    assert (result.visits, result.visits_failed) == (6, 4)
    assert result.first_failure == (1, "p1", "the target is outside the soft limits")


#: Outside demo-sample's Z soft limits (±1000 µm).
TOO_HIGH_UM = 5000.0


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_run_whose_every_position_is_out_of_reach_is_refused_before_anything_moves(
    opened: Opener, tmp_path: Path, dry_run: bool
) -> None:
    af = RecordingAutofocus(engaged=True)
    high = [{**P1, "z_um": TOO_HIGH_UM}, {**P2, "z_um": TOO_HIGH_UM + 1.0}]
    with opened(dry_run=dry_run) as microscope:
        microscope.override(Autofocus, af)
        moves = _refusing_moves(microscope, lambda _n: False)
        with pytest.raises(PluginRunError) as info:
            _run(microscope, tmp_path / "run.json", _params(positions=high))
    assert str(info.value) == (
        "timelapse: no image was taken: p1: Z target 5000.0 µm is outside the soft "
        "limits [-1000.0, 1000.0] µm; change [safety] in the profile if the limits are "
        "wrong: nothing moved"
    )
    assert moves == []
    assert "disengage" not in af.calls
    assert af.engaged is True
    assert not (tmp_path / "timelapse").exists()


def test_one_position_out_of_reach_does_not_refuse_the_others(
    opened: Opener, tmp_path: Path
) -> None:
    positions = [{**P1, "z_um": TOO_HIGH_UM}, P2]
    with opened() as microscope:
        result = _result(
            _run(
                microscope,
                tmp_path / "run.json",
                _params(positions=positions, time_points=2),
            )
        )
    assert result.time_points_done == 2
    assert (result.visits, result.visits_failed) == (4, 2)
    assert result.first_failure is not None
    assert result.first_failure[:2] == (0, "p1")
    folder = tmp_path / result.folder
    assert [p.parent.name for p in folder.rglob("*.tif")] == ["p2", "p2"]


@pytest.mark.parametrize(("z_um", "plane"), [(990.0, "1010.0"), (-990.0, "-1010.0")])
def test_the_highest_plane_is_judged_not_only_the_middle_one(
    opened: Opener, tmp_path: Path, z_um: float, plane: str
) -> None:
    # The baseline is inside ±1000 µm, and one end of the stack is not: every stack would
    # fail part way.
    with opened() as microscope, pytest.raises(PluginRunError) as info:
        _run(
            microscope,
            tmp_path / "run.json",
            _params(positions=[{**P1, "z_um": z_um}], z_planes=5, z_step_um=10.0),
        )
    assert f"no image was taken: p1: Z target {plane} µm is outside" in str(info.value)


def test_a_resume_is_judged_at_the_checkpoints_drift(
    opened: Opener, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    stop = threading.Event()
    params = _params(positions=[{**P1, "z_um": 200.0}], time_points=3)
    with opened() as microscope:
        _run(
            microscope,
            run_doc,
            params,
            stop=stop,
            on_frame=_stop_at_frame(microscope, stop, 1),
        )
        record = RunDocument.load(run_doc).stages["timelapse"]
        assert record.checkpoint is not None
        drifted = {**record.checkpoint, "drift_um": {"p1": [0.0, 0.0, 900.0]}}
        write_stage(run_doc, record.model_copy(update={"checkpoint": drifted}))
        moves = _refusing_moves(microscope, lambda _n: False)
        with pytest.raises(PluginRunError, match=r"p1: Z target 1100\.0 µm"):
            _run(microscope, run_doc, params, resume=True)
        assert moves == []
        # Refused, and what an earlier attempt did is still there to resume.
        assert _checkpoint(run_doc).time_points_done == 1


def test_a_first_time_point_with_no_image_ends_failed_with_the_light_off_and_is_taken_again(
    opened: Opener, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    with opened() as microscope:
        microscope.require(Shutter).set_open(True)
        moves = _refusing_moves(microscope, lambda n: n <= 2)
        with pytest.raises(PluginRunError) as info:
            _run(microscope, run_doc, _params(time_points=2))
        assert str(info.value) == (
            "timelapse: no image was taken at time point 1: p1: the target is outside "
            "the soft limits"
        )
        # Both positions were tried, and the second time point was not begun.
        assert len(moves) == 2
        assert microscope.require(Shutter).is_open() is False
        failed = RunDocument.load(run_doc).stages["timelapse"]
        assert failed.status is StageStatus.failed
        assert failed.checkpoint is None

        again = _result(_run(microscope, run_doc, _params(time_points=2)))
    assert (again.time_points_done, again.visits_failed) == (2, 0)
    assert len(list((tmp_path / again.folder).rglob("*.tif"))) == 4


def test_a_resume_whose_first_time_point_has_no_image_keeps_the_checkpoint(
    opened: Opener, tmp_path: Path
) -> None:
    run_doc = tmp_path / "run.json"
    stop = threading.Event()
    params = _params(positions=[P1], time_points=3)
    with opened() as microscope:
        _run(
            microscope,
            run_doc,
            params,
            stop=stop,
            on_frame=_stop_at_frame(microscope, stop, 1),
        )
        before = _checkpoint(run_doc)
        assert before.time_points_done == 1
        # The resume's one visit of its first time point is refused, then the stand is well.
        _refusing_moves(microscope, lambda n: n == 1)
        with pytest.raises(
            PluginRunError, match="no image was taken at time point 2: "
        ):
            _run(microscope, run_doc, params, resume=True)
        assert _checkpoint(run_doc) == before

        result = _result(_run(microscope, run_doc, params, resume=True))
    assert result.folder == f"timelapse/{before.token}"
    assert result.time_points_done == 3
    stacks = sorted(p.name for p in (tmp_path / result.folder).rglob("*.tif"))
    assert stacks == [f"t{t:04d}_current.tif" for t in range(3)]


def test_a_first_time_point_with_one_image_goes_on(
    opened: Opener, tmp_path: Path
) -> None:
    with opened() as microscope:
        _refusing_moves(microscope, lambda n: n == 1)
        result = _result(
            _run(microscope, tmp_path / "run.json", _params(time_points=2))
        )
    assert result.time_points_done == 2
    assert (result.visits, result.visits_failed) == (4, 1)


def test_a_stop_in_a_first_time_point_with_no_image_yet_ends_stopped(
    opened: Opener, tmp_path: Path
) -> None:
    # The STOP lands in the last visit, whose move is refused: no visit is left to look at
    # it, and it is the operator's stop, not a night with no image.
    run_doc = tmp_path / "run.json"
    stop = threading.Event()

    def refused(n: int) -> bool:
        if n == 2:
            stop.set()
        return True

    with opened() as microscope:
        _refusing_moves(microscope, refused)
        record = _run(microscope, run_doc, _params(time_points=2), stop=stop)
    assert record.status is StageStatus.stopped
    assert _checkpoint(run_doc).time_points_done == 0


def test_the_first_failure_of_a_tracker_says_no_class_to_the_page(
    opened: Opener,
    tmp_path: Path,
    calibrated_doc: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_doc = tmp_path / "run.json"
    run_doc.write_text(calibrated_doc, encoding="utf-8")
    monkeypatch.setattr(
        timelapse_module, "load_tracker", lambda _name: _FailingTracker()
    )
    with opened() as microscope:
        result = _result(
            _run(microscope, run_doc, _params(time_points=2, tracker="failing"))
        )
    assert result.first_failure == (
        1,
        "p1",
        "the tracker failed (the model did not answer at t1)",
    )


def test_the_light_is_cut_before_the_checkpoint_and_the_companions_on_a_stop(
    opened: Opener, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    close, save = LiLiTToolLayout.close, RunContext.save_checkpoint

    def closing(self: LiLiTToolLayout) -> None:
        events.append("companions")
        close(self)

    def saving(self: RunContext, model: Any) -> None:
        events.append("checkpoint")
        save(self, model)

    monkeypatch.setattr(LiLiTToolLayout, "close", closing)
    monkeypatch.setattr(RunContext, "save_checkpoint", saving)
    stop = threading.Event()
    with opened() as microscope:
        shutter = microscope.require(Shutter)
        set_open = shutter.set_open

        def switching(is_open: bool) -> None:
            events.append(f"shutter {'open' if is_open else 'closed'}")
            set_open(is_open)

        shutter.set_open = switching  # type: ignore[method-assign]
        record = _run(
            microscope,
            tmp_path / "run.json",
            # The stop lands in p1's visit, between its DAPI and its FITC stacks.
            _params(channels=["DAPI", "FITC"], time_points=2),
            stop=stop,
            on_frame=_stop_at_frame(microscope, stop, 1),
        )
    assert record.status is StageStatus.stopped
    assert events == ["shutter open", "shutter closed", "checkpoint", "companions"]


def test_a_torn_last_line_loses_only_itself(tmp_path: Path) -> None:
    lines = tmp_path / "visits.jsonl"
    lines.write_bytes(b'{"t": 0, "position": "p1"}\n{"t": 0, "posi')
    timelapse_module._append_line(lines, '{"t": 1, "position": "p1"}')
    assert lines.read_text(encoding="utf-8").splitlines() == [
        '{"t": 0, "position": "p1"}',
        '{"t": 0, "posi',
        '{"t": 1, "position": "p1"}',
    ]


def test_a_failed_write_keeps_no_exception_in_the_frame_that_raises(
    tmp_path: Path,
) -> None:
    # FM-98: a local that holds the exception keeps the run's frames alive until the
    # cyclic collector, the stand's included.
    def full() -> str:
        raise OSError(errno.ENOSPC, "No space left on device")

    with pytest.raises(PluginRunError) as info:
        timelapse_module._written("a stack", full)
    held = []
    tb = info.value.__traceback__
    while tb is not None:
        if tb.tb_frame.f_code.co_name == "_written":
            held += [
                name
                for name, value in tb.tb_frame.f_locals.items()
                if isinstance(value, BaseException)
            ]
        tb = tb.tb_next
    assert held == []
    assert "(OSError: No space left on device)" in str(info.value)
