"""The cells stage with ``detector=dark-objects``, on painted 10x frames, without a stand (#931).

The frames are painted here with dark discs at known stage points, on a camera turned by
178.3 degrees and not square (FM-73), as ``tests/unit/test_selector_low_mag_survey.py``
paints them; the run folder is ``select_fields_seed.seed_run``'s, with two wells of 2 x 2
fields. The stage runs through ``run_plugin`` on ``Microscope.offline(Profile.demo())``:
the plugin never drives the stand, so no Micro-Manager is opened and no test here is a
``demo`` test. The flow to ``route`` goes through the command line, as the operator's
tool will call it (``smc run cells --offline``, then ``route``). Every expected position
is a disc's stage point written here, never read back from the stage's own result
(FM-124); the values that differ from a default are compared with it on purpose.
"""

from __future__ import annotations

import html
import logging
import math
import re
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from typer.testing import CliRunner

import smc.hardware.core as core_mod
import smc.hardware.microscope as microscope_mod
import smc.selection.dark_objects as dark_mod
from select_fields_seed import (
    CENTRES,
    READBACK_OFFSET_UM,
    Seed,
    cell_at,
    matrix_of,
    seed_run,
)
from smc.cli import app
from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.plugins import Progress, run_plugin
from smc.plugins.cells import plugin as plugin_mod
from smc.plugins.cells.plugin import _DARK_OBJECTS_ASSUMED, CellsParams, CellsPlugin
from smc.plugins.density import plugin as density_mod
from smc.plugins.density.plugin import (
    _DARK_OBJECTS_DENSITY,
    DensityParams,
    DensityPlugin,
)
from smc.plugins.errors import PluginRunError, ResumeError
from smc.plugins.geometry import pixel_of_stage
from smc.plugins.report.plugin import ReportParams, ReportPlugin
from smc.plugins.route import plugin as route_mod
from smc.plugins.route.plugin import _DARK_OBJECTS_COUNTS, RouteParams, RoutePlugin
from smc.plugins.slots import (
    Cell,
    CellsResult,
    DensityResult,
    RouteResult,
    ScanFrame,
    load_cells,
)
from smc.run import RunDocument, StageRecord, StageStatus
from smc.selection.dark_objects import (
    DETECTOR,
    OBJECT_LABEL,
    DarkObjectParams,
    detect_dark_objects,
    detector_sha256,
)

PIXEL_UM = 1.124
SCAN_MATRIX = matrix_of(PIXEL_UM, 178.3, False)
SHAPE = (300, 400)
LEVEL = 20000.0
DISC_UM = 13.0
FORTY = "Nikon 40X Plan Fluor ELWD"
REPO = Path(__file__).resolve().parents[1]
A1 = CENTRES["A1"]
A2 = CENTRES["A2"]
#: Three discs a well. The first is the well's centre, which the four fields of a 2 x 2 plan
#: with 10 % overlap all image (so it is sighted four times and kept once); the others are
#: 300 um and 200 um off it each way, imaged by one field only.
OFFSETS = ((0.0, 0.0), (300.0, 200.0), (-300.0, -200.0))
DISCS: tuple[tuple[float, float, float], ...] = tuple(
    (centre[0] + dx, centre[1] + dy, DISC_UM)
    for centre in (A1, A2)
    for dx, dy in OFFSETS
)

runner = CliRunner(env={"COLUMNS": "200", "SMC_PROFILE": None, "SMC_PROFILES": None})
#: The colour codes and the box lines a command's output may carry (FM-37, FM-72).
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_PANEL = re.compile(r"[│╭╮╰╯─]")


# --- the painted scan ------------------------------------------------------------------


def _painter(
    discs: Sequence[tuple[float, float, float]], seed: int = 0
) -> Callable[[ScanFrame], npt.NDArray[np.uint16]]:
    """A ``frame_pixels`` that paints dark discs ``(x_um, y_um, diameter_um)`` at their stage points."""
    rows, cols = np.mgrid[0 : SHAPE[0], 0 : SHAPE[1]].astype(np.float64)

    def paint(frame: ScanFrame) -> npt.NDArray[np.uint16]:
        rng = np.random.default_rng(seed + frame.index)
        image = LEVEL * (1.0 + 0.01 * rng.standard_normal(SHAPE))
        for x_um, y_um, diameter_um in discs:
            col, row = pixel_of_stage(
                frame.x_um,
                frame.y_um,
                x_um,
                y_um,
                matrix=SCAN_MATRIX,
                image_shape_px=SHAPE,
            )
            inside = np.hypot(rows - row, cols - col) <= diameter_um / PIXEL_UM / 2.0
            image[inside] *= 0.8
        return np.clip(image, 0, 65535).astype(np.uint16)

    return paint


def _seed(
    tmp_path: Path,
    discs: Sequence[tuple[float, float, float]] = DISCS,
    *,
    wells: tuple[str, ...] = ("A1", "A2"),
    focus_of: dict[tuple[str, int], str] | None = None,
) -> Seed:
    return seed_run(
        tmp_path,
        cells=[],
        wells=wells,
        matrix=SCAN_MATRIX,
        shape=SHAPE,
        rows=2,
        columns=2,
        focus_of=focus_of,  # type: ignore[arg-type]
        frame_pixels=_painter(discs),
    )


def _near(
    cells: Sequence[Cell], x_um: float, y_um: float, within_um: float
) -> list[Cell]:
    return [c for c in cells if math.hypot(c.x_um - x_um, c.y_um - y_um) <= within_um]


def _edge_px(frame: ScanFrame, x_um: float, y_um: float) -> float:
    """How far, in pixels, the stage point is from the nearest edge of the frame (negative: outside)."""
    col, row = pixel_of_stage(
        frame.x_um,
        frame.y_um,
        x_um,
        y_um,
        matrix=SCAN_MATRIX,
        image_shape_px=SHAPE,
    )
    return min(col, row, SHAPE[1] - 1 - col, SHAPE[0] - 1 - row)


# --- running the stage -----------------------------------------------------------------


@pytest.fixture(autouse=True)
def _restore_smc_logging() -> Iterator[None]:
    # The root callback of the command line replaces the smc logger's handler and level.
    logger = logging.getLogger("smc")
    saved = (logger.level, list(logger.handlers), logger.propagate)
    yield
    logger.setLevel(saved[0])
    logger.handlers[:] = saved[1]
    logger.propagate = saved[2]


@pytest.fixture
def offline() -> Microscope:
    """The stand the offline plugins run on: no core, no device, no Micro-Manager."""
    return Microscope.offline(Profile.demo())


@pytest.fixture
def no_stand(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail a command that opens a stand, whichever way: ``--offline`` never does."""

    def refuse(*args: object, **kwargs: object) -> None:
        pytest.fail("the command opened a stand")

    monkeypatch.setattr(Microscope, "open", classmethod(refuse))
    monkeypatch.setattr(Microscope, "from_core", classmethod(refuse))
    monkeypatch.setattr(core_mod, "open_core", refuse)
    monkeypatch.setattr(microscope_mod, "open_core", refuse)
    monkeypatch.setattr(core_mod, "find_install", lambda: None)


def _cells(
    microscope: Microscope,
    path: Path,
    *,
    stop: threading.Event | None = None,
    resume: bool = False,
    **params: Any,
) -> StageRecord:
    given = {"detector": DETECTOR, **params}
    return run_plugin(
        CellsPlugin(),
        microscope,
        CellsParams(**given),
        path / "run.json",
        stop=stop,
        resume=resume,
    )


def _result(record: StageRecord) -> CellsResult:
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    return CellsResult.model_validate(record.result)


def _stored(path: Path, stage: str = "cells") -> StageRecord:
    return RunDocument.load(path / "run.json").stages[stage]


class _Recorder:
    """A ``detect_dark_objects`` that notes each call, calls the real one, and may do something first."""

    def __init__(self, before: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.before = before

    def __call__(self, image: Any, **kwargs: Any) -> list[Cell]:
        self.calls.append(kwargs)
        if self.before is not None:
            self.before(kwargs)
        return detect_dark_objects(image, **kwargs)

    def wells(self) -> list[str]:
        return [call["well"] for call in self.calls]


def _recorded(monkeypatch: pytest.MonkeyPatch, **kwargs: Any) -> _Recorder:
    recorder = _Recorder(**kwargs)
    monkeypatch.setattr(plugin_mod, "detect_dark_objects", recorder)
    return recorder


# --- what the stage writes ---------------------------------------------------------------


def test_the_stage_writes_the_dark_objects_of_each_frame_on_the_stage_with_their_class(
    offline: Microscope, tmp_path: Path
) -> None:
    seed = _seed(tmp_path)

    started = time.perf_counter()
    result = _result(_cells(offline, tmp_path))
    wall_s = time.perf_counter() - started

    cells = load_cells(tmp_path, result)
    assert len(cells) == len(DISCS)
    for x_um, y_um, _ in DISCS:
        # One cell within 1 um of each disc, whatever the number of fields that saw it.
        found = _near(cells, x_um, y_um, 1.0)
        assert len(found) == 1, (x_um, y_um)
        assert found[0].label == OBJECT_LABEL
        # The box is square and centred on the object: its side is the diameter at half depth.
        row0, col0, row1, col1 = found[0].box_px
        assert row1 - row0 == pytest.approx(col1 - col0)
        assert abs((row1 - row0) * PIXEL_UM - DISC_UM) < 0.2 * DISC_UM
    assert result.counts == {
        "A1": {OBJECT_LABEL: 3},
        "A2": {OBJECT_LABEL: 3},
    }
    # The identity of the detector, and what a result says of every detector.
    defaults = DarkObjectParams()
    assert result.model == DETECTOR
    assert result.model_sha256 == detector_sha256(defaults)
    assert result.model_identity is not None
    assert result.model_identity.startswith(f"{detector_sha256(defaults)}+")
    assert result.classes == (OBJECT_LABEL,)
    assert result.device == "cpu"
    assert result.model_runs_on == "local:cpu"
    assert result.score_threshold == defaults.min_contrast
    assert result.frames == len(seed.scan.frames) == 8
    # Each disc at a well's centre was sighted by four frames: three sightings removed a well.
    assert result.merged == 6
    # The mean of the detector's own time over the frames, so within the stage's whole time:
    # not a clock's reading read as a duration.
    assert result.seconds_per_frame is not None
    assert 0.0 < result.seconds_per_frame <= wall_s
    # The partial file does not outlive the stage.
    assert sorted(p.name for p in (tmp_path / "cells").glob("*.partial.json")) == []


def test_the_detector_receives_the_scans_readback_position_matrix_and_the_frames_place(
    offline: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _seed(tmp_path)
    recorder = _recorded(monkeypatch)

    _cells(offline, tmp_path)

    assert [call["frame_index"] for call in recorder.calls] == list(range(8))
    fields = {(f.well, f.index): f for f in seed.plan.fields}
    for call in recorder.calls:
        frame = seed.scan.frames[call["frame_index"]]
        field = fields[(frame.well, frame.index)]
        assert call["well"] == frame.well
        # The scan's readback, which is what the stage was at, and not the plan's field.
        assert call["frame_x_um"] == frame.x_um
        assert call["frame_y_um"] == frame.y_um
        assert call["frame_x_um"] - field.x_um == pytest.approx(READBACK_OFFSET_UM[0])
        assert call["frame_y_um"] - field.y_um == pytest.approx(READBACK_OFFSET_UM[1])
        assert call["matrix_um_per_px"] == seed.scan.matrix_um_per_px == SCAN_MATRIX
        assert call["params"] == DarkObjectParams()


def test_detector_params_reach_the_detector_and_the_identity_follows_them(
    offline: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(tmp_path)
    recorder = _recorded(monkeypatch)
    # A 13 um disc is 133 um2 on the frame and a little more once the blur has spread it:
    # an object has to be 400 um2, and none is.
    given = {"min_area_um2": 400.0}

    result = _result(_cells(offline, tmp_path, detector_params=given))

    assert {call["params"] for call in recorder.calls} == {
        DarkObjectParams(min_area_um2=400.0)
    }
    assert result.counts == {"A1": {OBJECT_LABEL: 0}, "A2": {OBJECT_LABEL: 0}}
    assert result.model_sha256 == detector_sha256(DarkObjectParams(min_area_um2=400.0))
    assert result.model_sha256 != detector_sha256(DarkObjectParams())
    # The threshold the result records is the parameter's own, not the stage's default.
    assert result.score_threshold == DarkObjectParams().min_contrast
    other = _result(_cells(offline, tmp_path, detector_params={"min_contrast": 0.07}))
    assert other.score_threshold == 0.07


def test_the_identity_does_not_depend_on_the_order_of_the_keys(
    offline: Microscope, tmp_path: Path
) -> None:
    _seed(tmp_path, [(A1[0], A1[1], DISC_UM)], wells=("A1",))
    forward = _result(
        _cells(
            offline, tmp_path, detector_params={"k_noise": 4.0, "min_contrast": 0.07}
        )
    )
    backward = _result(
        _cells(
            offline, tmp_path, detector_params={"min_contrast": 0.07, "k_noise": 4.0}
        )
    )
    assert forward.model_sha256 == backward.model_sha256
    assert forward.model_sha256 == detector_sha256(
        DarkObjectParams(k_noise=4.0, min_contrast=0.07)
    )
    assert forward.model_identity == backward.model_identity


def test_a_disc_two_fields_both_saw_is_counted_once_and_merge_radius_zero_counts_it_twice(
    offline: Microscope, tmp_path: Path
) -> None:
    # On the seam between the two fields of the upper row: x on the centre line, y at the
    # row's centre, where the other row does not reach.
    seam = (A1[0], A1[1] + 152.0, DISC_UM)
    seed = _seed(tmp_path, [seam], wells=("A1",))
    seeing = [f for f in seed.scan.frames if _edge_px(f, seam[0], seam[1]) > 8.0]
    assert len(seeing) == 2

    merged = _result(_cells(offline, tmp_path))
    assert len(load_cells(tmp_path, merged)) == 1
    assert merged.merged == 1

    apart = _result(_cells(offline, tmp_path, merge_radius_um=0.0))
    cells = load_cells(tmp_path, apart)
    assert len(cells) == 2
    assert apart.merged == 0
    assert {c.frame for c in cells} == {seed.scan.frames.index(f) for f in seeing}


def test_an_unlocked_frame_is_not_read_and_does_not_win_the_merge(
    offline: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FM-154: ``low-mag-survey`` drops the record's cells of an unlocked frame, so none may win the merge over a locked one's."""
    seam = (A1[0] + 5.0, A1[1] + 152.0, DISC_UM)
    alone = (A1[0] + 300.0, A1[1] + 200.0, DISC_UM)
    probe = _seed(tmp_path / "probe", [seam, alone], wells=("A1",))
    # Both fields see the disc on the seam; the one that sees it farther from its edge would
    # win the merge, and it is the one that is not locked.
    seeing = [f for f in probe.scan.frames if _edge_px(f, seam[0], seam[1]) > 8.0]
    assert len(seeing) == 2
    winner, neighbour = sorted(
        seeing, key=lambda f: _edge_px(f, seam[0], seam[1]), reverse=True
    )
    assert (
        _edge_px(winner, seam[0], seam[1]) > _edge_px(neighbour, seam[0], seam[1]) + 5
    )
    only = [f for f in probe.scan.frames if _edge_px(f, alone[0], alone[1]) > 8.0]
    assert only == [winner]  # the disc only the unlocked frame sees

    # With every frame locked, the frame that sees the disc farther from its edge wins the
    # merge: the premise of the case below.
    every = load_cells(tmp_path / "probe", _result(_cells(offline, tmp_path / "probe")))
    on_the_seam = _near(every, seam[0], seam[1], 1.0)
    winner_at = probe.scan.frames.index(winner)
    neighbour_at = probe.scan.frames.index(neighbour)
    assert [c.frame for c in on_the_seam] == [winner_at]

    seed = _seed(
        tmp_path / "run",
        [seam, alone],
        wells=("A1",),
        focus_of={(winner.well, winner.index): "unlocked"},
    )
    recorder = _recorded(monkeypatch)
    result = _result(_cells(offline, tmp_path / "run"))

    cells = load_cells(tmp_path / "run", result)
    assert len(cells) == 1  # the disc only the unlocked frame sees is none
    assert seed.scan.frames[winner_at].focus == "unlocked"
    assert cells[0].frame == neighbour_at
    assert math.hypot(cells[0].x_um - seam[0], cells[0].y_um - seam[1]) < 1.0
    # The unlocked frame was not detected (and not read), the others were.
    assert winner_at not in [c["frame_index"] for c in recorder.calls]
    assert len(recorder.calls) == 3
    # The scan's frames are all in the count: density refuses a record whose `frames` is not.
    assert result.frames == len(seed.scan.frames) == 4
    said = [line for line in result.assumed if "not locked" in line]
    assert said == [
        "1 of 4 frames were not read: the autofocus was not locked on them "
        "(FM-154), so the objects only they imaged are not in this record"
    ]


def test_the_cells_say_what_dark_objects_are_not(
    offline: Microscope, tmp_path: Path
) -> None:
    _seed(tmp_path)
    result = _result(_cells(offline, tmp_path))
    assert _DARK_OBJECTS_ASSUMED in result.assumed
    assert "not classified cells" in _DARK_OBJECTS_ASSUMED
    joined = " ".join(result.assumed)
    # The model's "not checked at this pixel size" and the blob sentence are not about it.
    assert "checked_um_per_px" not in joined
    assert "blob detector" not in joined
    assert "not measured on frames of this stand" not in joined
    # The merge is the stage's, said as for every detector, and nothing was unlocked.
    assert any(line.startswith("cells within 5 µm") for line in result.assumed)
    assert not any("not locked" in line for line in result.assumed)


# --- a stop, a resume, a refused frame -------------------------------------------------------


def _stop_in_second_well(stop: threading.Event) -> Callable[[dict[str, Any]], None]:
    def before(call: dict[str, Any]) -> None:
        if call["well"] == "A2":
            stop.set()

    return before


def test_a_stop_in_the_second_well_keeps_the_first_and_a_resume_does_not_redo_it(
    offline: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    straight = _seed(tmp_path / "straight")
    wanted = _result(_cells(offline, tmp_path / "straight"))

    _seed(tmp_path / "run")
    stop = threading.Event()
    stopped = _recorded(monkeypatch, before=_stop_in_second_well(stop))
    record = _cells(offline, tmp_path / "run", stop=stop)

    assert record.status is StageStatus.stopped
    assert record.checkpoint is not None
    assert record.checkpoint["wells_done"] == ["A1"]
    assert record.checkpoint["runs_on"] == "local:cpu"
    # The cells of the first well are in the partial file the checkpoint leads to.
    assert stopped.wells()[-1] == "A2"
    partial = tmp_path / "run" / "cells" / f"{record.checkpoint['token']}.partial.json"
    assert partial.is_file()

    resumed = _recorded(monkeypatch)
    final = _result(_cells(offline, tmp_path / "run", resume=True))

    assert "A1" not in resumed.wells()
    assert set(resumed.wells()) == {"A2"}
    assert final.counts == wanted.counts
    assert final.merged == wanted.merged
    assert load_cells(tmp_path / "run", final) == load_cells(
        tmp_path / "straight", wanted
    )
    assert straight.scan.frames  # the uninterrupted run was on the same scan


def test_progress_counts_every_frame_once_the_unlocked_one_included_and_a_resume_starts_after_the_wells_done(
    offline: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A well takes a minute at the stand: the bar moves for each frame, one that is not read too."""
    seed = _seed(tmp_path, focus_of={("A1", 3): "unlocked"})
    first: list[Progress] = []
    second: list[Progress] = []
    stop = threading.Event()
    _recorded(monkeypatch, before=_stop_in_second_well(stop))

    stopped = run_plugin(
        CellsPlugin(),
        offline,
        CellsParams(detector=DETECTOR),
        tmp_path / "run.json",
        stop=stop,
        on_progress=first.append,
    )
    assert stopped.status is StageStatus.stopped
    _recorded(monkeypatch)
    run_plugin(
        CellsPlugin(),
        offline,
        CellsParams(detector=DETECTOR),
        tmp_path / "run.json",
        resume=True,
        on_progress=second.append,
    )

    # A1's four frames, the unlocked one among them, then the first frame of A2, in which the
    # stop was asked for and which is finished before it is looked at.
    assert [p.done for p in first] == [1, 2, 3, 4, 5]
    assert [p.done for p in second] == [5, 6, 7, 8]  # A1's four were done already
    assert {p.total for p in first + second} == {len(seed.scan.frames)} == {8}
    assert first[2].message == f"A1 {seed.scan.frames[2].name}"
    assert second[0].message == f"A2 {seed.scan.frames[4].name}"


def test_a_resume_with_other_detection_parameters_is_refused_naming_them(
    offline: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(tmp_path)
    stop = threading.Event()
    _recorded(monkeypatch, before=_stop_in_second_well(stop))
    assert _cells(offline, tmp_path, stop=stop).status is StageStatus.stopped

    with pytest.raises(ResumeError) as caught:
        _cells(offline, tmp_path, resume=True, detector_params={"k_noise": 4.0})

    assert "detector_params" in caught.value.reason
    # The wells done are kept for the resume that is the stopped run's own.
    assert _stored(tmp_path).checkpoint is not None


def test_a_resume_after_the_detectors_version_changed_is_refused(
    offline: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(tmp_path)
    stop = threading.Event()
    _recorded(monkeypatch, before=_stop_in_second_well(stop))
    assert _cells(offline, tmp_path, stop=stop).status is StageStatus.stopped
    # `detector_sha256` reads the version when it is called: a change of the rules.
    monkeypatch.setattr(dark_mod, "_IDENTITY_VERSION", dark_mod._IDENTITY_VERSION + 1)

    with pytest.raises(PluginRunError) as caught:
        _cells(offline, tmp_path, resume=True)

    assert caught.value.reason == (
        "the detector's rules changed since the run being resumed; run cells "
        "without --resume"
    )
    assert _stored(tmp_path).status is StageStatus.failed


def test_a_frame_the_detector_refuses_ends_the_stage_failed_naming_the_frame_and_keeps_the_wells_done(
    offline: Microscope, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _seed(tmp_path)

    def refuse(image: Any, **kwargs: Any) -> list[Cell]:
        if kwargs["well"] == "A2" and kwargs["frame_index"] == 5:
            raise ValueError("the scan's camera matrix cannot place a pixel")
        return detect_dark_objects(image, **kwargs)

    monkeypatch.setattr(plugin_mod, "detect_dark_objects", refuse)

    with pytest.raises(PluginRunError) as caught:
        _cells(offline, tmp_path)

    refused = seed.scan.frames[5]
    assert caught.value.reason == (
        f"frame file {refused.file}: the scan's camera matrix cannot place a pixel"
    )
    # Raised outside the handler (FM-98): the detector's error, and the frame it holds, are
    # not kept by the stage's.
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    record = _stored(tmp_path)
    assert record.status is StageStatus.failed
    assert record.checkpoint is not None
    assert record.checkpoint["wells_done"] == ["A1"]


# --- the flow to route, density and report ---------------------------------------------


def _command(path: Path, *args: str) -> Any:
    return runner.invoke(
        app, ["run", *args, "--offline", "--run-doc", str(path / "run.json")]
    )


def test_cells_then_route_with_low_mag_survey_counts_the_dark_objects_of_each_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_stand: None
) -> None:
    monkeypatch.chdir(REPO)  # the recorded profile is looked up by name from ./profiles
    seed = _seed(tmp_path)

    made = _command(tmp_path, "cells", "--param", f"detector={DETECTOR}")
    assert made.exit_code == 0, made.output
    routed = _command(
        tmp_path,
        "route",
        "--param",
        "selector=low-mag-survey",
        "--param",
        f'labels=["{OBJECT_LABEL}"]',
        "--param",
        f"objective={FORTY}",
    )
    assert routed.exit_code == 0, routed.output

    cells = CellsResult.model_validate(_stored(tmp_path).result)
    route = RouteResult.model_validate(_stored(tmp_path, "route").result)
    assert route.labels == (OBJECT_LABEL,)
    assert route.positions
    for well in ("A1", "A2"):
        stops = [p for p in route.positions if p.well == well]
        assert stops, well
        # Every object of the record is under a stop or is said uncovered: the record is
        # read whole, and nothing is counted twice.
        assert (
            sum(p.counts[OBJECT_LABEL] for p in stops) + route.uncovered[well]
            == cells.counts[well][OBJECT_LABEL]
        )
    # The selector read the record, not the frames: the measure that proves it.
    assert {p.measures["objects_from_cells_record"] for p in route.positions} == {1.0}
    assert _DARK_OBJECTS_COUNTS in route.assumed
    assert seed.scan.frames


def test_route_without_labels_names_the_records_class(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_stand: None
) -> None:
    monkeypatch.chdir(REPO)
    _seed(tmp_path)
    assert _command(tmp_path, "cells", "--param", f"detector={DETECTOR}").exit_code == 0

    routed = _command(
        tmp_path,
        "route",
        "--param",
        "selector=low-mag-survey",
        "--param",
        f"objective={FORTY}",
    )

    # The default `single` is not a class of the dark objects: the page fills `labels`, route
    # does not read the record to guess it.
    assert routed.exit_code != 0
    text = " ".join(_PANEL.sub(" ", _ANSI.sub("", routed.output)).split())
    assert "label 'single' is not one of the cells' classes ['dark-object']" in text


def test_density_and_report_read_a_dark_objects_record_as_objects(
    offline: Microscope, tmp_path: Path
) -> None:
    seed = _seed(
        tmp_path,
        focus_of={("A1", 3): "unlocked"},
    )
    cells = _result(_cells(offline, tmp_path))
    unlocked = seed.scan.frames[3].focus
    assert unlocked == "unlocked"

    density = run_plugin(
        DensityPlugin(), offline, DensityParams(), tmp_path / "run.json"
    )
    assert density.status is StageStatus.done, density.error
    assert density.result is not None
    counted = DensityResult.model_validate(density.result)
    assert counted.labels == (OBJECT_LABEL,)
    # The line, and then the count of the frames the stage did not read: their area is
    # still in the imaged area, so the density of that well is a lower bound.
    lines = [line for line in counted.assumed if line.startswith(_DARK_OBJECTS_DENSITY)]
    assert len(lines) == 1
    assert lines[0] == (
        f"{_DARK_OBJECTS_DENSITY}; 1 of 8 frames were not read because the autofocus "
        "was not locked on them, but their area is in the imaged area, so the "
        "density of a well with one is a lower bound"
    )
    assert cells.frames == 8

    report = run_plugin(ReportPlugin(), offline, ReportParams(), tmp_path / "run.json")
    assert report.status is StageStatus.done, report.error
    assert report.result is not None
    page = html.unescape((tmp_path / report.result["file"]).read_text(encoding="utf-8"))
    assert OBJECT_LABEL in page
    # The cells' own sentence under *What was assumed*, with the stage's name, and the fact.
    assert f"cells: {_DARK_OBJECTS_ASSUMED}" in page
    assert (
        f"{DETECTOR} (sha256 {detector_sha256(DarkObjectParams())[:12]}), "
        f"score ≥ {DarkObjectParams().min_contrast:g}, merge radius 5 µm, cpu"
    ) in page


def test_density_of_a_record_whose_every_frame_was_read_says_only_what_the_objects_are(
    offline: Microscope, tmp_path: Path
) -> None:
    _seed(tmp_path)
    _result(_cells(offline, tmp_path))

    density = run_plugin(
        DensityPlugin(), offline, DensityParams(), tmp_path / "run.json"
    )

    assert density.result is not None
    said = [
        line
        for line in DensityResult.model_validate(density.result).assumed
        if "dark objects" in line
    ]
    assert said == [_DARK_OBJECTS_DENSITY]


def test_the_name_density_and_route_hold_for_the_detector_is_the_detectors_own() -> (
    None
):
    """They hold a copy, so as not to load the detector's imports to read a string: this pins it."""
    assert density_mod._DARK_OBJECTS_DETECTOR == DETECTOR
    assert route_mod._DARK_OBJECTS_DETECTOR == DETECTOR


def test_density_says_nothing_about_dark_objects_for_another_detector(
    offline: Microscope, tmp_path: Path
) -> None:
    """The line is the dark-objects record's: a record of the blob detector reads as before."""
    _seed(tmp_path)
    _cells(offline, tmp_path, detector="blobs")
    density = run_plugin(
        DensityPlugin(), offline, DensityParams(), tmp_path / "run.json"
    )
    assert density.result is not None
    assert not any(
        "dark objects" in line
        for line in DensityResult.model_validate(density.result).assumed
    )


def test_route_says_nothing_about_dark_objects_for_a_record_of_another_detector(
    offline: Microscope, tmp_path: Path
) -> None:
    """The counts' line is the dark-objects record's: a record of any other model reads as before."""
    seed_run(tmp_path, cells=[cell_at("A1", 10.0, 10.0)])

    route = run_plugin(RoutePlugin(), offline, RouteParams(), tmp_path / "run.json")

    assert route.status is StageStatus.done, route.error
    assert route.result is not None
    assert RouteResult.model_validate(route.result).assumed
    assert not any(
        "dark objects" in line
        for line in RouteResult.model_validate(route.result).assumed
    )
