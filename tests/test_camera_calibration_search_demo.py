"""The camera calibration finds a field it can calibrate on, on the demo stand (m3 §32.3, §32.5).

``search_well`` turns the search on: the stage's start is taken as the well's centre
and fields are tried around it, nearest first, until one passes the calibration's own
test. The stand is the demo's with a ``PlateSample`` whose texture is off and whose
cells are placed by each test, in stage coordinates: A1 of the 96-well plate is
centred on the demo stage's origin, the frame is 384 x 512 at 1 µm a pixel, so the
reach is 1880 µm and the first ring lies 940 µm from the start, at 0, 180 and 60
degrees (the fourth field is at (470, 814.06)). Every position is asserted to 0.05 µm
(FM-85), and a bound is asserted either side of the limit it is compared with
(20 and 30 against 25 s, never 25 against 25).
"""

from __future__ import annotations

import itertools
import logging
import pickle
import re
import threading
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from pydantic import ValidationError

from smc.hardware import Microscope
from smc.hardware.capabilities import XY, Camera, Limits, XYStage
from smc.hardware.errors import HardwareError
from smc.plugins import Progress, run_plugin
from smc.plugins.camera_calibration import plugin as calibration_plugin
from smc.plugins.camera_calibration.plugin import (
    CameraCalibrationParams,
    CameraCalibrationPlugin,
    FieldRefused,
)
from smc.plugins.errors import ParamsError, PluginRunError
from smc.plugins.kept import read_kept
from smc.plugins.params import parse_params
from smc.plugins.slots import CameraCalibration
from smc.run import RunDocument, StageRecord, StageStatus
from smc.testing.fixtures import SampleMicroscopeFactory
from smc.testing.synthetic import Blob, PlateSample, SampleCamera

SHAPE = (384, 512)  # (height, width): not square, on purpose (FM-73)
LOGGER = "smc.plugins.camera-calibration"
KIND = "camera-calibration"
pytestmark = pytest.mark.demo

#: The fields of a 96-well search at 1 µm a pixel, from the stage's origin, as
#: the design's table gives them (§32.2): the start, then the inner ring's first three.
START = (0.0, 0.0)
SECOND = (940.0, 0.0)
THIRD = (-940.0, 0.0)
FOURTH = (470.0, 814.06)
WHY_NONE = "no usable shift"
SEARCH = {"search_well": "A1", "search_plate": "96-well"}


class _Stage:
    """The demo's stage, counting and recording the moves it is asked for; it fails, ignores or refuses the numbered one.

    It implements the seven methods of ``XYStage``: ``Microscope.override`` refuses
    an implementation that lacks one.
    """

    def __init__(
        self,
        real: XYStage,
        *,
        fail_on_move: int | None = None,
        ignore_move: int | None = None,
        miss_move: int | None = None,
        miss_um: float = 0.0,
        stop_after_move: tuple[int, threading.Event] | None = None,
        dead: bool = False,
    ) -> None:
        self._real = real
        self._fail_on_move = fail_on_move
        self._ignore_move = ignore_move
        # The numbered move lands ``miss_um`` further along X than it was sent.
        self._miss_move = miss_move
        self._miss_um = miss_um
        # The event is set once the numbered move has been made and has returned.
        self._stop_after_move = stop_after_move
        self._dead = dead
        self.targets: list[tuple[float, float]] = []

    @property
    def moves(self) -> int:
        return len(self.targets)

    def position_um(self) -> XY:
        return self._real.position_um()

    def move_to_um(self, x_um: float, y_um: float) -> XY:
        self.targets.append((x_um, y_um))
        if self.moves == self._fail_on_move:
            raise HardwareError("the stage did not answer")
        if self._dead or self.moves == self._ignore_move:
            return self._real.position_um()
        if self.moves == self._miss_move:
            landed = self._real.move_to_um(x_um + self._miss_um, y_um)
        else:
            landed = self._real.move_to_um(x_um, y_um)
        if self._stop_after_move is not None and self.moves == self._stop_after_move[0]:
            self._stop_after_move[1].set()
        return landed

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


class _NoPixelSize(SampleCamera):
    """The sample camera, reporting no pixel size (0 means "not measured")."""

    def pixel_size_um(self) -> float:
        return 0.0


class _ScriptedCamera(SampleCamera):
    """The sample camera whose numbered snaps (from 1, over the whole run) are a flat or a full-scale frame.

    A flat frame carries no light and a full-scale one is saturated: the two things a
    reference or a probe frame can be refused for before the fit is asked.
    """

    def __init__(self, *args: Any, replace: dict[int, str], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._replace = replace
        self._snaps = 0

    def snap(self) -> np.ndarray:
        self._snaps += 1
        kind = self._replace.get(self._snaps)
        if kind == "flat":
            return np.full(SHAPE, 1000, dtype=np.uint16)
        if kind == "full":
            return np.full(SHAPE, 2 ** self.bit_depth() - 1, dtype=np.uint16)
        return super().snap()


class _StopOnLog(logging.Handler):
    """Sets the stop event on the first record whose message holds ``needle``: a stop that lands between two moves."""

    def __init__(self, needle: str, event: threading.Event) -> None:
        super().__init__(level=logging.INFO)
        self._needle = needle
        self._event = event

    def emit(self, record: logging.LogRecord) -> None:
        if self._needle in record.getMessage():
            self._event.set()


class _Clock:
    """A clock that reads 0, 10, 20, ... and counts its reads: a search's reads are scripted (FM-157)."""

    def __init__(self, step_s: float = 10.0) -> None:
        self._reads = itertools.count()
        self._step_s = step_s

    def __call__(self) -> float:
        return next(self._reads) * self._step_s

    def next_read(self) -> float:
        return self()


def _here(microscope: Microscope) -> tuple[float, float]:
    position = microscope.require(XYStage).position_um()
    return position.x_um, position.y_um


def _stage(microscope: Microscope, **kwargs: object) -> _Stage:
    stage = _Stage(microscope.require(XYStage), **kwargs)  # type: ignore[arg-type]
    microscope.override(XYStage, stage)
    return stage


def _stand(
    factory: SampleMicroscopeFactory,
    cells_um: tuple[tuple[float, float], ...] = (),
    *,
    pixel_size_um: float = 1.0,
    noise_std: float = 20.0,
    texture_std: float = 0.0,
    a1_um: tuple[float, float] = (0.0, 0.0),
) -> Microscope:
    """The demo stand over a plate with no texture and ``cells_um`` of 5 µm and 3000 counts, in stage coordinates; A1 is centred on ``a1_um``."""
    sample = PlateSample(
        a1_center_xy_um=a1_um,
        texture_std=texture_std,
        noise_std=noise_std,
        blobs=[Blob(x, y, 5.0, 3000.0) for x, y in cells_um],
    )
    return factory(sample, pixel_size_um=pixel_size_um, shape=SHAPE)


def _dense_around(
    centre: tuple[float, float], n: int = 40
) -> tuple[tuple[float, float], ...]:
    """``n`` cells in 300 x 200 µm around ``centre``, the same ones every time."""
    rng = np.random.default_rng(3)
    xs = centre[0] + rng.uniform(-150.0, 150.0, n)
    ys = centre[1] + rng.uniform(-100.0, 100.0, n)
    return tuple((float(x), float(y)) for x, y in zip(xs, ys, strict=True))


#: One cell in the second field, low in its frame: it is in the reference and the +X
#: probe, and leaves on the +Y probe (the frame spans 384 µm in Y, the probe is 96 µm).
LEAVING_CELL = ((SECOND[0], SECOND[1] - 175.0),)


def _run(
    microscope: Microscope,
    run_doc: Path,
    *,
    progress: list[Progress] | None = None,
    stop: threading.Event | None = None,
    on_progress: object = None,
    **params: object,
) -> StageRecord:
    callback = progress.append if progress is not None else on_progress
    return run_plugin(
        CameraCalibrationPlugin(),
        microscope,
        CameraCalibrationParams(**params),  # type: ignore[arg-type]
        run_doc,
        on_progress=callback,  # type: ignore[arg-type]
        stop=stop,
    )


def _result(record: StageRecord) -> CameraCalibration:
    assert record.status is StageStatus.done, record
    assert record.result is not None
    return CameraCalibration.model_validate(record.result)


def _failure(microscope: Microscope, run_doc: Path, **params: object) -> str:
    """The reason a run refuses with, the stage ``failed`` and nothing in its slot."""
    with pytest.raises(PluginRunError) as raised:
        _run(microscope, run_doc, **params)
    stage = RunDocument.load(run_doc).stages[KIND]
    assert stage.status is StageStatus.failed
    assert stage.result is None
    return raised.value.reason


def _close(found: tuple[float, float], expected: tuple[float, float]) -> None:
    assert found == pytest.approx(expected, abs=0.05)


def _objective(microscope: Microscope) -> str:
    from smc.hardware.capabilities import ObjectiveTurret

    return microscope.require(ObjectiveTurret).current()


# ----------------------------------------------------------------- the issue's test


def test_a_sparse_start_is_passed_over_and_a_dense_field_is_used(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    cells = LEAVING_CELL + _dense_around(FOURTH)
    microscope = _stand(demo_microscope_with_sample, cells)
    caplog.set_level(logging.INFO, logger=LOGGER)

    result = _result(_run(microscope, tmp_path / "run.json", **SEARCH))

    assert result.well == "A1"
    assert [field.why for field in result.fields_tried] == [
        WHY_NONE,
        WHY_NONE,
        WHY_NONE,
        None,
    ]
    for field, expected in zip(
        result.fields_tried, (START, SECOND, THIRD, FOURTH), strict=True
    ):
        _close((field.x_um, field.y_um), expected)
    assert result.assumed[0].startswith(
        "field search in A1 took the stage's start as the well's centre"
    )
    assert result.assumed[0].endswith("field 4 calibrated, 3 passed over")
    # The stage stays on the field that calibrated, where the cells were last seen.
    _close(_here(microscope), FOURTH)
    assert result.pixel_size_um == pytest.approx(1.0, rel=0.02)
    kept = read_kept(KIND, profile="demo", objective=result.objective)
    assert kept is not None
    assert CameraCalibration.model_validate(kept.result).fields_tried == (
        result.fields_tried
    )
    # A field passed over is routine: an INFO line each, never a WARNING.
    passed = [r for r in caplog.records if "passed over" in r.getMessage()]
    assert len(passed) == 3
    assert {r.levelno for r in passed} == {logging.INFO}
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_a_start_that_calibrates_is_the_only_field_tried(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, texture_std=40.0)
    stage = _stage(microscope)

    result = _result(_run(microscope, tmp_path / "run.json", **SEARCH))

    assert len(result.fields_tried) == 1
    assert result.fields_tried[0].why is None
    _close((result.fields_tried[0].x_um, result.fields_tried[0].y_um), START)
    # The two probes and the return: nothing moved between fields.
    assert stage.moves == 3
    _close(_here(microscope), START)
    assert result.assumed[0].endswith("field 1 calibrated, 0 passed over")


def test_the_progress_counts_three_steps_a_field_and_names_the_field(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(
        demo_microscope_with_sample, LEAVING_CELL + _dense_around(THIRD)
    )
    events: list[Progress] = []

    _result(_run(microscope, tmp_path / "run.json", progress=events, **SEARCH))

    # Thirteen fields' worth of steps for the whole search, the field named in each.
    assert {event.total for event in events} == {39}
    assert (events[0].done, events[0].message) == (1, "field 1 of 13: +X probe")
    # A field passed over stops at its second probe: its return is reported only once
    # the fit holds, so the next field's first step follows the three of this one.
    assert Progress(KIND, 2, 39, "field 1 of 13: +Y probe") in events
    assert Progress(KIND, 3, 39, "field 2 of 13: moving") in events
    assert Progress(KIND, 4, 39, "field 2 of 13: +X probe") in events
    assert events[-1].message == "field 3 of 13: return"
    assert events[-1].done == 9


# ------------------------------------------------------ nothing calibrates (AC3)


def test_every_field_sparse_ends_with_one_line_naming_the_expert_and_the_stage_comes_back(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample)
    stage = _stage(microscope)

    # The longest time the parameter allows: the thirteen fields are tried on any runner.
    reason = _failure(microscope, tmp_path / "run.json", search_max_s=600.0, **SEARCH)

    first, second = reason.splitlines()
    assert re.fullmatch(
        r"no field of A1 calibrates \(13 tried in \d+ s\): an expert redoes the "
        r"calibration on the bench\.",
        first,
    )
    assert second.startswith(
        "Every field the search keeps in the well was tried; from the start, in µm: "
        "+0,+0 no usable shift"
    )
    assert len(first) < 160
    assert len(reason) < 600
    assert "<" not in reason
    assert ">" not in reason
    # The last move goes back to the origin, and the stage is there; nothing is kept.
    assert stage.targets[-1] == pytest.approx(START, abs=0.05)
    _close(_here(microscope), START)
    assert read_kept(KIND, profile="demo", objective=_objective(microscope)) is None


def test_a_time_bound_ends_the_search_after_the_field_in_progress(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    microscope = _stand(demo_microscope_with_sample)
    clock = _Clock()
    monkeypatch.setattr(calibration_plugin, "_SEARCH_CLOCK", clock)

    reason = _failure(microscope, tmp_path / "run.json", search_max_s=25.0, **SEARCH)

    # The reads are the start (0), the top of fields 2, 3 and 4 (10, 20, 30: the last
    # is past the 25 s bound) and the end (40): three fields were tried, and no read
    # was left over or missing (FM-157): the next one is 50.
    assert "3 tried in 40 s" in reason
    assert "The time bound of 25 s was reached" in reason
    assert clock.next_read() == 50.0


def test_the_first_field_is_tried_whatever_the_time_bound(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    microscope = _stand(demo_microscope_with_sample)
    stage = _stage(microscope)
    monkeypatch.setattr(calibration_plugin, "_SEARCH_CLOCK", _Clock())

    reason = _failure(microscope, tmp_path / "run.json", search_max_s=0.001, **SEARCH)

    assert "(1 tried in " in reason
    assert "The time bound of 0.001 s was reached" in reason
    # The probes and the return of the one field; the stage never left its start.
    assert stage.moves == 3


def test_a_fields_bound_ends_the_search(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample)

    reason = _failure(microscope, tmp_path / "run.json", search_max_fields=3, **SEARCH)

    assert "(3 tried in " in reason
    assert "The bound of 3 fields was reached" in reason
    assert reason.splitlines()[1].count("no usable shift") == 3


def test_a_frame_that_leaves_no_room_tries_the_start_alone_and_says_so(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    # 10 µm a pixel: the frame's half diagonal is 3200 µm, the 96-well's radius.
    microscope = _stand(demo_microscope_with_sample, pixel_size_um=10.0)
    stage = _stage(microscope)

    reason = _failure(microscope, tmp_path / "run.json", **SEARCH)

    assert "(1 tried in " in reason
    assert "No other field keeps clear of the wall at this objective" in reason
    assert stage.moves == 3


# ---------------------------------------------------- a stop, a fault, a stage


def test_a_stop_during_the_search_leaves_the_stage_where_it_is_and_says_where_it_began(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    microscope = _stand(demo_microscope_with_sample)
    stage = _stage(microscope)
    stop = threading.Event()

    def stop_at_the_first_probe_of_field_2(event: Progress) -> None:
        if event.message == "field 2 of 13: +X probe":
            stop.set()

    caplog.set_level(logging.WARNING, logger=LOGGER)
    record = _run(
        microscope,
        tmp_path / "run.json",
        stop=stop,
        on_progress=stop_at_the_first_probe_of_field_2,
        **SEARCH,
    )

    assert record.status is StageStatus.stopped
    # Field 2's +X probe is where it stopped: no move followed.
    probe = (SECOND[0] + 96.0, SECOND[1])
    _close(_here(microscope), probe)
    assert stage.targets[-1] == pytest.approx(probe, abs=0.05)
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    # The attempt's own, from its field's start, then the search's, from the origin.
    assert any("not returned to (940.0, 0.0) µm" in line for line in warnings)
    assert any("not returned to (0.0, 0.0) µm" in line for line in warnings)
    assert any("is left at (1036.0, 0.0) µm" in line for line in warnings)


def test_a_fault_on_a_move_between_fields_propagates_and_is_not_a_refused_field(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    microscope = _stand(demo_microscope_with_sample)
    # Moves 1 to 3 are field 1's probes and return; the fourth goes to field 2.
    stage = _stage(microscope, fail_on_move=4)
    caplog.set_level(logging.WARNING, logger=LOGGER)

    with pytest.raises(HardwareError, match="did not answer"):
        _run(microscope, tmp_path / "run.json", **SEARCH)

    assert stage.moves == 4  # no return, no other field
    assert RunDocument.load(tmp_path / "run.json").stages[KIND].status is (
        StageStatus.failed
    )
    assert any(
        "not returned to (0.0, 0.0) µm" in r.getMessage() for r in caplog.records
    )


def test_a_stage_that_ignores_a_move_between_fields_is_the_stages_fault(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample)
    stage = _stage(microscope, ignore_move=4)

    with pytest.raises(PluginRunError) as raised:
        _run(microscope, tmp_path / "run.json", **SEARCH)

    # A plain error and not the field's: no other field is tried.
    assert type(raised.value) is PluginRunError
    assert not isinstance(raised.value, FieldRefused)
    assert "did not arrive, so the field is not the cause" in raised.value.reason
    assert "field 2 of 13 at (940, 0) µm" in raised.value.reason
    assert "the stage read (0, 0) µm" in raised.value.reason
    # One next action, on a second line so that the first fits the strip (FM-205).
    first, second = raised.value.reason.splitlines()
    assert len(first) < 160
    assert second.startswith("Check the stage")
    assert stage.moves == 4


def test_a_stage_that_goes_nowhere_ends_the_search_at_the_first_field(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, texture_std=40.0)
    stage = _stage(microscope, dead=True)

    with pytest.raises(PluginRunError) as raised:
        _run(microscope, tmp_path / "run.json", **SEARCH)

    assert type(raised.value) is PluginRunError
    assert "the stage read its start" in raised.value.reason
    # The two probes and the return; no move between fields.
    assert stage.moves == 3


@pytest.mark.parametrize(
    ("plate", "error_um", "arrives", "listed_as"),
    [
        # A move of 940 µm: 2 % of it is 18.8 µm, over the floor of 10.
        ("96-well", 15.0, True, "+955,+0"),
        ("96-well", 22.0, False, ""),
        # A ring of 190 µm in a 384-well: 2 % is 3.8 µm, so the floor of 10 holds.
        ("384-well", 6.0, True, "+196,+0"),
        ("384-well", 13.0, False, ""),
    ],
    ids=["long and within", "long and over", "short and within", "short and over"],
)
def test_a_move_between_fields_arrived_within_the_larger_of_10_um_and_2_percent(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    plate: str,
    error_um: float,
    arrives: bool,
    listed_as: str,
) -> None:
    microscope = _stand(demo_microscope_with_sample)
    _stage(microscope, miss_move=4, miss_um=error_um)

    reason = _failure(
        microscope,
        tmp_path / "run.json",
        search_well="A1",
        search_plate=plate,
        search_max_fields=2,
    )

    if arrives:
        # Field 2 was tried from where the stage read it was; the bound ended the search.
        assert "(2 tried in " in reason
        assert "did not arrive" not in reason
        # The field is listed where the stage read it was, not where it was sent.
        assert f"+0,+0 no usable shift; {listed_as} no usable shift" in reason
    else:
        assert "did not arrive, so the field is not the cause" in reason


def test_a_search_stops_when_the_time_read_equals_the_bound(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The scripted clock reads whole numbers, so the equality is exact: "at least the
    # bound" stops at the read of 20, which a ">" would let through to a third field.
    microscope = _stand(demo_microscope_with_sample)
    monkeypatch.setattr(calibration_plugin, "_SEARCH_CLOCK", _Clock())

    reason = _failure(microscope, tmp_path / "run.json", search_max_s=20.0, **SEARCH)

    assert "(2 tried in 30 s)" in reason
    assert "The time bound of 20 s was reached" in reason


def test_a_plain_run_refuses_with_the_plain_error_and_the_record_says_so(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    # No search: a field with nothing on it is refused as before, and the run document
    # keeps ``PluginRunError: camera-calibration: ...``, which the plate page prints
    # (the type of a ``FieldRefused`` would show there).
    microscope = _stand(demo_microscope_with_sample)

    with pytest.raises(PluginRunError) as raised:
        _run(microscope, tmp_path / "run.json")

    assert type(raised.value) is PluginRunError
    error = RunDocument.load(tmp_path / "run.json").stages[KIND].error
    assert error is not None
    assert error.startswith("PluginRunError: camera-calibration: ")


def test_a_field_refused_survives_a_pickle() -> None:
    refused = FieldRefused(KIND, "the field is dark", why="dark or flat")

    again = pickle.loads(pickle.dumps(refused))

    assert type(again) is FieldRefused
    assert (again.plugin, again.reason, again.why) == (
        KIND,
        "the field is dark",
        "dark or flat",
    )
    assert str(again) == str(refused)


# ----------------------------------------------------------- refusals before a move


def test_a_dry_run_refuses_to_search_before_any_move(
    demo_microscope_dry: Microscope, tmp_path: Path
) -> None:
    stage = _stage(demo_microscope_dry)

    with pytest.raises(PluginRunError, match="a dry run cannot measure the camera"):
        _run(demo_microscope_dry, tmp_path / "run.json", **SEARCH)

    assert stage.moves == 0


@pytest.mark.parametrize(
    ("params", "says"),
    [
        (
            {"search_well": "A1", "search_plate": "96-well"},
            "the search sizes its fields from the camera's pixel size, which this "
            "camera does not report: measure on one field first (leave search_well out)",
        ),
        (
            {"search_well": "A1", "search_plate": "not-a-plate"},
            "give a useq plate name (96-well, greiner-24-well)",
        ),
        (
            {"search_well": "Z99", "search_plate": "96-well"},
            "give a well of the 96-well plate",
        ),
    ],
    ids=["no pixel size", "unknown plate", "unknown well"],
)
def test_the_search_refuses_before_any_move(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    params: dict[str, str],
    says: str,
) -> None:
    microscope = _stand(demo_microscope_with_sample)
    if "pixel size" in says:
        microscope.override(
            Camera,
            _NoPixelSize(
                microscope,
                PlateSample(texture_std=0.0),
                pixel_size_um=1.0,
                shape=SHAPE,
            ),
        )
    stage = _stage(microscope)

    reason = _failure(microscope, tmp_path / "run.json", **params)

    assert says in reason
    assert stage.moves == 0
    assert len(reason.splitlines()[0]) < 160
    assert "<" not in reason
    assert ">" not in reason


def test_an_unknown_plate_typed_at_length_keeps_the_first_line_short(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample)

    reason = _failure(
        microscope,
        tmp_path / "run.json",
        search_well="A1",
        search_plate="a-plate-whose-name-is-typed-at-great-length-" * 3,
    )

    assert len(reason.splitlines()[0]) < 160
    assert "give a useq plate name" in reason


@pytest.mark.parametrize(
    ("extra", "says"),
    [
        ({"from_kept": True}, "not both"),
        ({"from_run_doc": "earlier.json"}, "not both"),
    ],
    ids=["with from_kept", "with from_run_doc"],
)
def test_a_search_beside_a_reuse_is_refused_before_anything_is_written(
    tmp_path: Path, extra: dict[str, object], says: str
) -> None:
    with pytest.raises(ValidationError, match="give search_well to measure"):
        CameraCalibrationParams(**SEARCH, **extra)  # type: ignore[arg-type]
    with pytest.raises(ParamsError, match=says):
        parse_params(
            CameraCalibrationParams,
            ["search_well=A1", "search_plate=96-well"]
            + [f"{key}={value}" for key, value in extra.items()],
        )
    assert not any(tmp_path.iterdir())


@pytest.mark.parametrize(
    "given",
    [{"search_well": "A1"}, {"search_plate": "96-well"}],
    ids=["well without plate", "plate without well"],
)
def test_a_search_without_its_plate_is_refused_before_anything_is_written(
    tmp_path: Path, given: dict[str, str]
) -> None:
    with pytest.raises(ParamsError, match="give search_well and search_plate together"):
        parse_params(
            CameraCalibrationParams, [f"{key}={value}" for key, value in given.items()]
        )
    assert not any(tmp_path.iterdir())


def test_the_bounds_of_a_search_are_refused_outside_their_range() -> None:
    for bad in ({"search_max_fields": 0}, {"search_max_fields": 14}):
        with pytest.raises(ValidationError):
            CameraCalibrationParams(**SEARCH, **bad)  # type: ignore[arg-type]
    for bad_s in (0.0, -1.0, 600.1, float("nan")):
        with pytest.raises(ValidationError):
            CameraCalibrationParams(**SEARCH, search_max_s=bad_s)  # type: ignore[arg-type]
    plain = CameraCalibrationParams()
    assert (plain.search_well, plain.search_plate) == (None, None)
    assert (plain.search_max_fields, plain.search_max_s) == (13, 60.0)


# --------------------------------------------------------------- the result's lines


def test_the_precision_line_is_in_the_result_once_after_fields_passed_over(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, _dense_around(THIRD))

    result = _result(_run(microscope, tmp_path / "run.json", step_um=20.0, **SEARCH))

    assert [field.why for field in result.fields_tried] == [WHY_NONE, WHY_NONE, None]
    precision = [line for line in result.assumed if line.startswith("step of 20 µm")]
    assert len(precision) == 1
    assert result.assumed[0].startswith("field search in A1")
    assert result.assumed.index(precision[0]) == 1


def test_a_field_found_by_the_search_is_kept_and_a_reuse_keeps_its_fields(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, _dense_around(THIRD))
    measured = _result(_run(microscope, tmp_path / "measured.json", **SEARCH))

    kept = read_kept(KIND, profile="demo", objective=measured.objective)
    assert kept is not None
    assert CameraCalibration.model_validate(kept.result).fields_tried == (
        measured.fields_tried
    )
    reused = _result(
        _run(
            microscope,
            tmp_path / "copy.json",
            from_run_doc=tmp_path / "measured.json",
        )
    )

    assert reused.reused_from is not None
    assert reused.well == "A1"
    assert reused.fields_tried == measured.fields_tried


def test_the_search_gives_the_calibration_a_plain_run_gives_on_that_field(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(
        demo_microscope_with_sample, _dense_around(THIRD), noise_std=0.0
    )
    searched = _result(_run(microscope, tmp_path / "searched.json", **SEARCH))
    found = searched.fields_tried[-1]
    _close(_here(microscope), (found.x_um, found.y_um))

    plain = _result(_run(microscope, tmp_path / "plain.json"))

    assert plain.well is None
    assert np.asarray(searched.matrix_um_per_px) == pytest.approx(
        np.asarray(plain.matrix_um_per_px), abs=1e-6
    )
    assert searched.pixel_size_um == pytest.approx(plain.pixel_size_um, abs=1e-6)
    assert searched.rotation_deg == pytest.approx(plain.rotation_deg, abs=1e-6)


def test_a_plain_run_is_written_with_no_trace_of_a_search(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, texture_std=40.0)

    record = _run(microscope, tmp_path / "run.json")

    assert record.result is not None
    assert "well" not in record.result
    assert "fields_tried" not in record.result
    assert not any("field search" in line for line in _result(record).assumed)


def test_no_text_the_search_adds_has_an_angle_bracket_or_a_path(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    texts: list[str] = []
    sparse = _stand(demo_microscope_with_sample)
    texts.append(
        _failure(sparse, tmp_path / "failed.json", search_max_s=600.0, **SEARCH)
    )
    texts.append(
        _failure(
            sparse,
            tmp_path / "unknown-well.json",
            search_well="Z99",
            search_plate="96-well",
        )
    )
    texts.append(
        _failure(
            sparse,
            tmp_path / "unknown-plate.json",
            search_well="A1",
            search_plate="nowhere",
        )
    )
    stage = _stage(sparse, ignore_move=4)
    texts.append(_failure(sparse, tmp_path / "ignored.json", **SEARCH))
    assert stage.moves == 4
    dense = _stand(demo_microscope_with_sample, _dense_around(THIRD))
    texts.extend(_result(_run(dense, tmp_path / "found.json", **SEARCH)).assumed)

    # Four refusals and the one line a search puts first: none was skipped.
    assert len(texts) == 5
    for text in texts:
        assert "<" not in text, text
        assert ">" not in text, text
        assert "\\" not in text, text
        assert str(tmp_path) not in text, text


# ------------------------------------------- what the adversarial review asked for

#: Where the stage is put before a search: not the origin, so that a search that took
#: the world's origin for its centre, or printed absolute positions where the text says
#: "from the start", is a failure (FM-124: the seam between the pure fields and the loop).
AWAY = (1234.5, -678.9)


def _put_stage_at(microscope: Microscope, place: tuple[float, float]) -> None:
    microscope.require(XYStage).move_to_um(*place)
    _close(_here(microscope), place)


def _beside(
    place: tuple[float, float], offset: tuple[float, float]
) -> tuple[float, float]:
    return (place[0] + offset[0], place[1] + offset[1])


def test_the_fields_are_laid_out_around_where_the_stage_stands_not_the_origin(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    fourth = _beside(AWAY, FOURTH)
    cells = (_beside(AWAY, (SECOND[0], SECOND[1] - 175.0)), *_dense_around(fourth))
    microscope = _stand(demo_microscope_with_sample, cells, a1_um=AWAY)
    _put_stage_at(microscope, AWAY)

    result = _result(_run(microscope, tmp_path / "run.json", **SEARCH))

    for field, offset in zip(
        result.fields_tried, (START, SECOND, THIRD, FOURTH), strict=True
    ):
        _close((field.x_um, field.y_um), _beside(AWAY, offset))
    assert result.fields_tried[-1].why is None
    _close(_here(microscope), fourth)


def test_a_failure_counts_its_fields_from_the_start_and_the_stage_comes_back_to_it(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, a1_um=AWAY)
    _put_stage_at(microscope, AWAY)
    stage = _stage(microscope)

    reason = _failure(microscope, tmp_path / "run.json", search_max_s=600.0, **SEARCH)

    # Offsets from the start, never the stage's own coordinates.
    assert reason.splitlines()[1].startswith(
        "Every field the search keeps in the well was tried; from the start, in µm: "
        "+0,+0 no usable shift; +940,+0 no usable shift; -940,+0 no usable shift; "
        "+470,+814 no usable shift"
    )
    assert stage.targets[-1] == pytest.approx(AWAY, abs=0.05)
    _close(_here(microscope), AWAY)


def test_a_stop_names_the_start_the_search_began_at_and_not_the_origin(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    microscope = _stand(demo_microscope_with_sample, a1_um=AWAY)
    _put_stage_at(microscope, AWAY)
    stop = threading.Event()
    caplog.set_level(logging.WARNING, logger=LOGGER)

    def stop_at_the_first_probe_of_field_2(event: Progress) -> None:
        if event.message == "field 2 of 13: +X probe":
            stop.set()

    record = _run(
        microscope,
        tmp_path / "run.json",
        stop=stop,
        on_progress=stop_at_the_first_probe_of_field_2,
        **SEARCH,
    )

    assert record.status is StageStatus.stopped
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("not returned to (1234.5, -678.9) µm" in line for line in warnings)
    assert any("is left at (2270.5, -678.9) µm" in line for line in warnings)


@pytest.mark.parametrize(
    ("replace", "why"),
    [
        ({1: "flat"}, "dark or flat"),
        ({1: "full"}, "saturated"),
        ({2: "flat"}, "left the sample"),
    ],
    ids=["a reference with no light", "a saturated reference", "a probe that left"],
)
def test_each_refusal_that_is_the_fields_is_passed_over_with_its_own_word(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    replace: dict[int, str],
    why: str,
) -> None:
    # Dense cells at the start and at the second field: the first is refused for the
    # scripted frame, the second calibrates. Snap 1 is the reference of the first field
    # and snap 2 its +X probe.
    microscope = _stand(demo_microscope_with_sample)
    microscope.override(
        Camera,
        _ScriptedCamera(
            microscope,
            PlateSample(
                texture_std=0.0,
                blobs=[
                    Blob(x, y, 5.0, 3000.0)
                    for x, y in _dense_around(START) + _dense_around(SECOND)
                ],
            ),
            pixel_size_um=1.0,
            shape=SHAPE,
            replace=replace,
        ),
    )

    result = _result(_run(microscope, tmp_path / "run.json", **SEARCH))

    assert [field.why for field in result.fields_tried] == [why, None]
    _close(_here(microscope), SECOND)
    assert result.assumed[0].endswith("field 2 calibrated, 1 passed over")


def test_a_field_with_no_light_at_all_is_dark_or_flat_not_no_usable_shift(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    # No noise and no texture: an empty field is flat, which is the light's word.
    microscope = _stand(
        demo_microscope_with_sample, _dense_around(THIRD), noise_std=0.0
    )

    result = _result(_run(microscope, tmp_path / "run.json", **SEARCH))

    assert [field.why for field in result.fields_tried] == [
        "dark or flat",
        "dark or flat",
        None,
    ]


def _stop_when_logged(needle: str, stop: threading.Event) -> logging.Handler:
    handler = _StopOnLog(needle, stop)
    logging.getLogger(LOGGER).addHandler(handler)
    return handler


def test_a_stop_that_lands_between_two_fields_sends_no_move(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The log line of a field passed over is where a handler can hold the thread: a
    # stop set there must not be followed by the move to the next field.
    microscope = _stand(demo_microscope_with_sample)
    stage = _stage(microscope)
    stop = threading.Event()
    caplog.set_level(logging.INFO, logger=LOGGER)
    handler = _stop_when_logged("field 1 of 13 passed over", stop)
    try:
        record = _run(microscope, tmp_path / "run.json", stop=stop, **SEARCH)
    finally:
        logging.getLogger(LOGGER).removeHandler(handler)

    assert record.status is StageStatus.stopped
    assert stage.moves == 3  # field 1's probes and return, and nothing after
    _close(_here(microscope), START)


def test_a_stop_that_lands_before_the_return_sends_no_return(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    microscope = _stand(demo_microscope_with_sample)
    stage = _stage(microscope)
    stop = threading.Event()
    caplog.set_level(logging.INFO, logger=LOGGER)
    handler = _stop_when_logged("field 2 of 2 passed over", stop)
    try:
        record = _run(
            microscope,
            tmp_path / "run.json",
            stop=stop,
            search_max_fields=2,
            **SEARCH,
        )
    finally:
        logging.getLogger(LOGGER).removeHandler(handler)

    assert record.status is StageStatus.stopped
    # Field 1 (3 moves), the move to field 2, field 2 (3 moves): the return is the 8th.
    assert stage.moves == 7
    _close(_here(microscope), SECOND)


def test_a_return_that_the_stage_did_not_make_is_said_in_a_warning(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    microscope = _stand(demo_microscope_with_sample)
    # Two fields: 3 moves, the move to field 2, 3 moves, and the return is the 8th.
    stage = _stage(microscope, ignore_move=8)
    caplog.set_level(logging.WARNING, logger=LOGGER)

    reason = _failure(microscope, tmp_path / "run.json", search_max_fields=2, **SEARCH)

    assert stage.moves == 8
    # The failure is the search's, as ever; the stage is where it stopped, and says so.
    assert "(2 tried in " in reason
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any(
        "left at (940.0, 0.0) µm, not returned to (0.0, 0.0) µm" in line
        for line in warnings
    )


def test_a_stop_in_the_settle_after_the_return_leaves_no_false_warning(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    microscope = _stand(demo_microscope_with_sample)
    stop = threading.Event()
    _stage(microscope, stop_after_move=(8, stop))
    caplog.set_level(logging.WARNING, logger=LOGGER)

    record = _run(
        microscope,
        tmp_path / "run.json",
        stop=stop,
        search_max_fields=2,
        **SEARCH,
    )

    # The return arrived, then the settle saw the stop: the stage is at the origin and
    # no line says it was not returned there.
    assert record.status is StageStatus.stopped
    _close(_here(microscope), START)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_the_progress_of_a_bounded_search_counts_the_fields_it_will_try(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample)
    events: list[Progress] = []

    _failure(
        microscope,
        tmp_path / "bounded.json",
        search_max_fields=3,
        progress=events,
        **SEARCH,
    )

    assert {event.total for event in events} == {9}
    assert events[0].message == "field 1 of 3: +X probe"
    assert events[-1].message.startswith("field 3 of 3: ")

    alone = _stand(demo_microscope_with_sample, pixel_size_um=10.0)
    events_alone: list[Progress] = []
    _failure(alone, tmp_path / "alone.json", progress=events_alone, **SEARCH)
    assert {event.total for event in events_alone} == {3}
    assert events_alone[0].message == "field 1 of 1: +X probe"
