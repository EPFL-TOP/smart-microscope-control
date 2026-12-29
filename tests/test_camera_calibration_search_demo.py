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

from log_lines import records_of
from smc.hardware import Microscope
from smc.hardware.capabilities import XY, Camera, Limits, XYStage
from smc.hardware.errors import HardwareError
from smc.plugins import Progress, run_plugin
from smc.plugins.api import RunContext
from smc.plugins.camera_calibration import plugin as calibration_plugin
from smc.plugins.camera_calibration.algorithm import (
    MIN_RESPONSE,
    measure_shift,
    measure_shift_away_from_zero,
)
from smc.plugins.camera_calibration.plugin import (
    CameraCalibrationParams,
    CameraCalibrationPlugin,
    FieldRefused,
)
from smc.plugins.camera_calibration.search import (
    PROBE_CAP_LINE,
    dark_start_reason,
    probe_too_long,
    scale_gap_pct,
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
pytestmark = [
    pytest.mark.demo,
    # The demo's XY travels at 100 000 mm/s, not its 10: no test sleeps on it (#1206).
    pytest.mark.usefixtures("fast_demo_xy"),
]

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
        short_move: tuple[int, float] | None = None,
    ) -> None:
        self._real = real
        self._fail_on_move = fail_on_move
        self._ignore_move = ignore_move
        # The numbered move lands ``miss_um`` further along X than it was sent.
        self._miss_move = miss_move
        self._miss_um = miss_um
        # The numbered move goes only that share of the way from where the stage stands,
        # on both its axes. The +Y probe starts one probe to the side of the start, so it
        # is short along X as well as along Y, and its readback is offset along X too: a
        # stage whose Y scale is not its X scale, and a little more (m3 §32.10).
        self._short_move = short_move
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
        elif self._short_move is not None and self.moves == self._short_move[0]:
            here = self._real.position_um()
            share = self._short_move[1]
            landed = self._real.move_to_um(
                here.x_um + share * (x_um - here.x_um),
                here.y_um + share * (y_um - here.y_um),
            )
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
    reference or a probe frame can be refused for before the fit is asked. A ``noise``
    frame is uncorrelated with every other: the return check reads nothing in it.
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
        if kind == "noise":
            return np.random.default_rng(7).integers(
                0, 4000, size=SHAPE, dtype=np.uint16
            )
        return super().snap()


class _ReportingCamera(_ScriptedCamera):
    """The scripted camera, reporting a pixel size other than the one its frames are rendered at (1 µm a pixel)."""

    def __init__(self, *args: Any, reported_um: float, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._reported_um = reported_um

    def pixel_size_um(self) -> float:
        return self._reported_um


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
    # The search ends where it began, whichever field calibrated (m3 §32.11 D8).
    _close(_here(microscope), START)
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
    assert not [r for r in records_of(caplog, "smc") if r.levelno >= logging.WARNING]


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
    warnings = [
        r.getMessage()
        for r in records_of(caplog, "smc")
        if r.levelno >= logging.WARNING
    ]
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
    # #1048: the search's line and the well are the measurement's, and the reuse says so.
    on = kept.measured_utc.date().isoformat()
    assert measured.assumed[0].startswith("field search in A1")
    assert reused.assumed[0] == f"measured {on}: {measured.assumed[0]}"
    assert (
        f"measured {on}: well A1 and fields_tried are of that measurement; "
        "this run searched no field"
    ) in reused.assumed


def test_the_search_gives_the_calibration_a_plain_run_gives_on_that_field(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    # No noise, so the two measurements are the same to the digit; the start holds one
    # cell that leaves on the +Y probe, as a first field with no light would end the
    # search (m3 §32.11 D10).
    leaving_at_the_start = ((START[0], START[1] - 175.0),)
    microscope = _stand(
        demo_microscope_with_sample,
        leaving_at_the_start + _dense_around(THIRD),
        noise_std=0.0,
    )
    searched = _result(_run(microscope, tmp_path / "searched.json", **SEARCH))
    found = searched.fields_tried[-1]
    # The search came back to its start (m3 §32.11 D8): the plain run is made on the
    # field it calibrated on, which the test goes to.
    _close(_here(microscope), START)
    _put_stage_at(microscope, (found.x_um, found.y_um))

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
    # Where the stage was put, not the origin and not the field that calibrated.
    _close(_here(microscope), AWAY)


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
    warnings = [
        r.getMessage()
        for r in records_of(caplog, "smc")
        if r.levelno >= logging.WARNING
    ]
    assert any("not returned to (1234.5, -678.9) µm" in line for line in warnings)
    assert any("is left at (2270.5, -678.9) µm" in line for line in warnings)


@pytest.mark.parametrize(
    ("replace", "why", "sparse_start"),
    [
        # A first field with no light ends the search (m3 §32.11 D10): the dark word is
        # the second field's, behind a sparse start that costs three snaps, so that
        # snap 4 is the second field's reference.
        ({4: "flat"}, "dark or flat", True),
        ({1: "full"}, "saturated", False),
        ({2: "flat"}, "left the sample", False),
    ],
    ids=["a reference with no light", "a saturated reference", "a probe that left"],
)
def test_each_refusal_that_is_the_fields_is_passed_over_with_its_own_word(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    replace: dict[int, str],
    why: str,
    sparse_start: bool,
) -> None:
    # Dense cells at the start and at the second field: the first is refused for the
    # scripted frame, the second calibrates. Snap 1 is the reference of the first field
    # and snap 2 its +X probe. With a sparse start the first field is passed over for
    # its own refusal after three snaps, the scripted field is the second, and the
    # third (dense) calibrates.
    cells = (
        _dense_around(THIRD)
        if sparse_start
        else _dense_around(START) + _dense_around(SECOND)
    )
    microscope = _stand(demo_microscope_with_sample)
    microscope.override(
        Camera,
        _ScriptedCamera(
            microscope,
            PlateSample(
                texture_std=0.0, blobs=[Blob(x, y, 5.0, 3000.0) for x, y in cells]
            ),
            pixel_size_um=1.0,
            shape=SHAPE,
            replace=replace,
        ),
    )

    result = _result(_run(microscope, tmp_path / "run.json", **SEARCH))

    expected = [WHY_NONE, why, None] if sparse_start else [why, None]
    assert [field.why for field in result.fields_tried] == expected
    _close(_here(microscope), START)
    assert result.assumed[0].endswith(
        f"field {len(expected)} calibrated, {len(expected) - 1} passed over"
    )


def test_a_field_with_no_light_at_all_is_dark_or_flat_not_no_usable_shift(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    # No noise and no texture: an empty field is flat, which is the light's word. The
    # start is a field of one cell that leaves on the +Y probe (a first field with no
    # light ends the search, m3 §32.11 D10); the second field is empty and flat.
    leaving_at_the_start = ((START[0], START[1] - 175.0),)
    microscope = _stand(
        demo_microscope_with_sample,
        leaving_at_the_start + _dense_around(THIRD),
        noise_std=0.0,
    )

    result = _result(_run(microscope, tmp_path / "run.json", **SEARCH))

    assert [field.why for field in result.fields_tried] == [
        "left the sample",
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
    warnings = [
        r.getMessage()
        for r in records_of(caplog, "smc")
        if r.levelno >= logging.WARNING
    ]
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
    assert not [r for r in records_of(caplog, "smc") if r.levelno >= logging.WARNING]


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


# ----------------------------------- a field the measurement read weakly (m3 §32.10)

#: The Ti2-E's 40x of session 8 (2026-12-07), read by the second look: the result a
#: search kept at its first field, with a response of 0.445 and the X and Y scales
#: 1.06 % apart. From the stand's run document; no path, no name.
SPARSE_40X: dict[str, Any] = {
    "assumed": [
        "sparse field: the camera's own pattern won at zero shift, so both shifts are "
        "the strongest peaks away from it (2.1 and 2.5 times the next, 1.5 asked)",
        "the return could not be checked: on this field the camera's own pattern wins "
        "the correlation at zero shift",
    ],
    "objective": "3-Plan Apo LmbdD0.25 40x",
    "image_shape_px": [1412, 1412],
    "matrix_um_per_px": [
        [-0.2795478318165135, 0.01216116527379203],
        [0.01263807371590152, 0.276606896423505],
    ],
    "pixel_size_um": 0.27834969348624616,
    "rotation_deg": 177.41147852582176,
    "mirrored": False,
    "residual_um": 1.0464020442882715,
    "response": 0.44513140040491506,
    "return_error_um": None,
    "step_um": 97.476008,
    "reused_from": None,
}
#: The 40x of session 6 (2026-11-24), read by the first look: what a search wants.
CLEAN_40X: dict[str, Any] = {
    "assumed": [],
    "objective": "3-Plan Apo LmbdD0.25 40x",
    "image_shape_px": [1412, 1412],
    "matrix_um_per_px": [
        [-0.27684652017447264, 0.00790312646801235],
        [0.008140220262052722, 0.2780319891446745],
    ],
    "pixel_size_um": 0.2775545385723288,
    "rotation_deg": 178.31579633123346,
    "mirrored": False,
    "residual_um": 0.42173181113898284,
    "response": 0.6929938073622754,
    "return_error_um": 0.02781442906042002,
    "step_um": 97.476008,
    "reused_from": None,
}
SPARSE_REASON = (
    "the camera's own pattern won at zero shift on this field, so only the second "
    "look read it: a search passes over a field that sparse"
)


def _script_measurements(
    monkeypatch: pytest.MonkeyPatch, results: list[dict[str, Any] | FieldRefused]
) -> list[tuple[float, float]]:
    """Put ``results`` in place of the measurement on a field, one per call, and say where the stage stood at each.

    A ``FieldRefused`` in the list is raised, as the measurement refuses a field.
    ``attempt`` reads the module's ``_measure_here`` when it is called, so the
    replacement is seen by the search; it moves nothing and snaps nothing, so the
    stage's moves are the search's own.
    """
    seen: list[tuple[float, float]] = []

    def measure(
        xy: XYStage, camera: Camera, ctx: RunContext, **kwargs: Any
    ) -> CameraCalibration:
        place = xy.position_um()
        seen.append((place.x_um, place.y_um))
        scripted = results[len(seen) - 1]
        if isinstance(scripted, FieldRefused):
            raise scripted
        kwargs["progress"](3, "return")
        return CameraCalibration.model_validate(scripted)

    monkeypatch.setattr(calibration_plugin, "_measure_here", measure)
    return seen


class _BeadsOverAStillBackground(SampleCamera):
    """Two beads that follow the stage over a background that does not: a field only the second look can read.

    A copy of ``_BeadCamera`` and ``_StillBackgroundCamera`` of
    ``test_camera_calibration_demo.py`` (a test module imports none of another's
    private names). ``beads_px`` are the beads' pixels at the stage's first position,
    3000 counts and 2.5 px wide over 100 counts and noise of 2.3; the content moves
    against the stage at 1 µm a pixel. Over them a gradient of 600 counts and a fixed
    pattern of 30, which win the correlation at zero shift: the first look reads a stage
    that did not move. Away from the beads' start only that pattern is left. ``taken``
    keeps every frame snapped.
    """

    def __init__(
        self, *args: Any, beads_px: tuple[tuple[int, int], ...], **kwargs: Any
    ) -> None:
        super().__init__(*args, **kwargs)
        self._beads_px = beads_px
        self._noise = np.random.default_rng(7)
        self._origin: XY | None = None
        rows, cols = np.mgrid[0 : SHAPE[0], 0 : SHAPE[1]]
        self._still = (
            400.0 * cols / SHAPE[1]
            + 200.0 * rows / SHAPE[0]
            + np.random.default_rng(12).normal(0.0, 30.0, SHAPE)
        )
        self.taken: list[np.ndarray] = []

    def snap(self) -> np.ndarray:
        microscope = self._microscope()
        assert microscope is not None
        here = microscope.require(XYStage).position_um()
        if self._origin is None:
            self._origin = here
        rows, cols = np.mgrid[0 : SHAPE[0], 0 : SHAPE[1]]
        beads = 100.0 + self._noise.normal(0.0, 2.3, SHAPE)
        for row, col in self._beads_px:
            d_col = col - (here.x_um - self._origin.x_um)
            d_row = row + (here.y_um - self._origin.y_um)
            squared = (rows - d_row) ** 2 + (cols - d_col) ** 2
            beads += 3000.0 * np.exp(-squared / (2.0 * 2.5**2))
        lit = np.rint(beads).astype(np.uint16)
        frame = np.rint(lit + self._still).astype(np.uint16)
        self.taken.append(frame)
        return frame


def test_the_sparse_40x_of_session_8_is_passed_over_and_the_next_field_is_used(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The recorded second line is the one the search reads a second-look read by: if the
    # measurement rewords it, this says so before the search's judgement is blamed.
    assert SPARSE_40X["assumed"][1] == calibration_plugin._BLIND_RETURN_LINE
    microscope = _stand(demo_microscope_with_sample)
    seen = _script_measurements(monkeypatch, [SPARSE_40X, CLEAN_40X])
    caplog.set_level(logging.INFO, logger=LOGGER)

    result = _result(_run(microscope, tmp_path / "run.json", **SEARCH))

    assert [field.why for field in result.fields_tried] == ["sparse field", None]
    assert len(seen) == 2
    _close(seen[0], START)
    _close(seen[1], SECOND)
    # The search came back to its start (m3 §32.11 D8).
    _close(_here(microscope), START)
    # The result is the second measurement's, with the search's line first.
    assert result.matrix_um_per_px == tuple(
        tuple(row) for row in CLEAN_40X["matrix_um_per_px"]
    )
    assert result.response == CLEAN_40X["response"]
    assert result.assumed[0].endswith("field 2 calibrated, 1 passed over")
    assert len(result.assumed) == 1
    # The store keeps the second, and not the sparse read of the first field.
    kept = read_kept(KIND, profile="demo", objective=CLEAN_40X["objective"])
    assert kept is not None
    assert (
        CameraCalibration.model_validate(kept.result).response
        == (CLEAN_40X["response"])
    )
    # Routine, not a warning: one INFO line with the refusal's own words.
    passed = [r for r in caplog.records if "passed over" in r.getMessage()]
    assert [(r.levelno, r.getMessage()) for r in passed] == [
        (logging.INFO, f"field 1 of 13 passed over: {SPARSE_REASON}")
    ]
    # The one warning is the scripted result's, a 40x of 0.28 µm a pixel under the demo
    # camera's 1 µm, said once and from the field kept (m3 §32.11 D12); no other.
    assert len(_warnings(caplog)) == 1
    assert "measured 0.277555" in _warnings(caplog)[0]


def test_a_weak_read_on_a_field_the_stage_moved_to_is_passed_over_too(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The judgement is not the start's alone: field 1 is refused by the measurement,
    # field 2 comes back weak (the stage stands at its readback, not at the origin),
    # field 3 is the one the search keeps (adversarial review of #841).
    microscope = _stand(demo_microscope_with_sample)
    refused = FieldRefused(KIND, "no shift on this field", why=WHY_NONE)
    seen = _script_measurements(monkeypatch, [refused, SPARSE_40X, CLEAN_40X])

    result = _result(_run(microscope, tmp_path / "run.json", **SEARCH))

    assert [field.why for field in result.fields_tried] == [
        WHY_NONE,
        "sparse field",
        None,
    ]
    for place, expected in zip(seen, (START, SECOND, THIRD), strict=True):
        _close(place, expected)
    # The search came back to its start (m3 §32.11 D8).
    _close(_here(microscope), START)
    assert result.assumed[0].endswith("field 3 calibrated, 2 passed over")


def test_a_search_that_passed_a_moved_field_over_as_weak_brings_the_stage_back(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    microscope = _stand(demo_microscope_with_sample)
    stage = _stage(microscope)
    _script_measurements(monkeypatch, [SPARSE_40X, SPARSE_40X])

    reason = _failure(microscope, tmp_path / "run.json", search_max_fields=2, **SEARCH)

    assert reason.splitlines()[1].endswith("+0,+0 sparse field; +940,+0 sparse field")
    # The move to field 2 and the return, and nothing else: the measurement is scripted.
    assert stage.targets == [pytest.approx(SECOND), pytest.approx(START)]
    _close(_here(microscope), START)
    assert read_kept(KIND, profile="demo", objective=SPARSE_40X["objective"]) is None


def test_a_start_only_the_second_look_reads_is_passed_over_by_a_real_search_and_nothing_is_kept(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    # The seam between the measurement and the loop is a line the measurement writes
    # only for a second-look read (FM-124): here a real second look writes it.
    microscope = _stand(demo_microscope_with_sample)
    camera = _BeadsOverAStillBackground(
        microscope,
        PlateSample(texture_std=0.0),
        pixel_size_um=1.0,
        shape=SHAPE,
        beads_px=((120, 180), (250, 330)),
    )
    microscope.override(Camera, camera)
    stage = _stage(microscope)

    reason = _failure(microscope, tmp_path / "run.json", search_max_s=600.0, **SEARCH)

    # The premise: at the start the first look reads a stage that did not move, and the
    # second look, away from zero shift, reads the beads (4.8 and 4.9 times the next,
    # measured; over 3 as the second look's own tests ask).
    reference, probe_x, probe_y = camera.taken[:3]
    for probe in (probe_x, probe_y):
        first = measure_shift(reference, probe)
        assert (first.d_col_px, first.d_row_px) == (0.0, 0.0)
        assert first.response >= MIN_RESPONSE
        assert measure_shift_away_from_zero(reference, probe).peak_ratio > 3.0
    # Without the pass-over this start calibrated, and the search ended on it. The
    # beads are out of every other frame: the pattern alone is no shift.
    assert reason.splitlines()[1].startswith(
        "Every field the search keeps in the well was tried; from the start, in µm: "
        "+0,+0 sparse field; +940,+0 no usable shift"
    )
    assert read_kept(KIND, profile="demo", objective=_objective(microscope)) is None
    assert stage.targets[-1] == pytest.approx(START, abs=0.05)
    _close(_here(microscope), START)


def test_a_return_that_could_not_be_checked_is_passed_over_with_its_own_word(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Dense cells at the start and at the second field. Snap 4 is the frame after
    # field 1's return: noise, which correlates with nothing.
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
            replace={4: "noise"},
        ),
    )
    caplog.set_level(logging.INFO, logger=LOGGER)

    result = _result(_run(microscope, tmp_path / "run.json", **SEARCH))

    assert [field.why for field in result.fields_tried] == ["no return check", None]
    # The search came back to its start (m3 §32.11 D8).
    _close(_here(microscope), START)
    # The field that was kept had its return checked.
    assert result.return_error_um is not None
    passed = [r.getMessage() for r in caplog.records if "passed over" in r.getMessage()]
    assert len(passed) == 1
    assert passed[0].startswith("field 1 of 13 passed over: the return could not be ")


def test_a_field_whose_scales_differ_is_passed_over_with_its_own_word(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The +Y probe is the second move and goes 97 % of the way on both axes, so the
    # stage's Y scale is not its X scale: a gap of 3.2 % (measured; 98 % gives 2.1 and
    # 99 % gives 1.05, too near the bound of 1 % to assert).
    microscope = _stand(demo_microscope_with_sample, texture_std=40.0)
    _stage(microscope, short_move=(2, 0.97))
    caplog.set_level(logging.INFO, logger=LOGGER)

    result = _result(_run(microscope, tmp_path / "run.json", **SEARCH))

    assert [field.why for field in result.fields_tried] == ["scales differ", None]
    passed = [r.getMessage() for r in caplog.records if "passed over" in r.getMessage()]
    assert len(passed) == 1
    said = re.search(
        r"scales are (\d+\.\d+) % apart, more than the 1 % a search", passed[0]
    )
    assert said is not None, passed[0]
    assert 2.0 < float(said.group(1)) < 5.0
    # The field that was kept is a good one.
    assert scale_gap_pct(result.matrix_um_per_px) < 0.5


def test_a_stop_after_a_field_passed_over_as_weak_sends_no_move(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The new raise sits in the loop that moves the stage: a stop set where the INFO line
    # is logged must end the run before the move to the next field (FM-88).
    microscope = _stand(demo_microscope_with_sample)
    stage = _stage(microscope)
    seen = _script_measurements(monkeypatch, [SPARSE_40X, CLEAN_40X])
    stop = threading.Event()
    caplog.set_level(logging.INFO, logger=LOGGER)
    handler = _stop_when_logged("field 1 of 13 passed over", stop)
    try:
        record = _run(microscope, tmp_path / "run.json", stop=stop, **SEARCH)
    finally:
        logging.getLogger(LOGGER).removeHandler(handler)

    assert record.status is StageStatus.stopped
    assert len(seen) == 1
    assert stage.moves == 0
    _close(_here(microscope), START)
    assert not [r for r in records_of(caplog, "smc") if r.levelno >= logging.WARNING]


# --------------------- where a search ends, a probe in the reach, a dark start (m3 §32.11)


def _scripted(
    microscope: Microscope,
    cells_um: tuple[tuple[float, float], ...] = (),
    *,
    replace: dict[int, str],
    reported_um: float | None = None,
) -> None:
    """Put a camera whose numbered snaps are replaced over the plate: a flat reference, a noisy return.

    ``reported_um`` is the pixel size it reports, the frames staying at 1 µm a pixel.
    """
    sample = PlateSample(
        texture_std=0.0, blobs=[Blob(x, y, 5.0, 3000.0) for x, y in cells_um]
    )
    camera: SampleCamera
    if reported_um is None:
        camera = _ScriptedCamera(
            microscope, sample, pixel_size_um=1.0, shape=SHAPE, replace=replace
        )
    else:
        camera = _ReportingCamera(
            microscope,
            sample,
            pixel_size_um=1.0,
            shape=SHAPE,
            replace=replace,
            reported_um=reported_um,
        )
    microscope.override(Camera, camera)


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage()
        for r in records_of(caplog, "smc")
        if r.levelno >= logging.WARNING
    ]


def test_a_second_search_starts_where_the_first_one_started(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    # D8: the cells are in the fourth field, the search calibrates there and goes back.
    # A second search from where the first ended would take that field for the well's
    # centre, and its walk would cross the wall (FM-223): it begins where the caller
    # put the stage, as the first did.
    cells = LEAVING_CELL + _dense_around(FOURTH)
    microscope = _stand(demo_microscope_with_sample, cells)
    stage = _stage(microscope)

    first = _result(_run(microscope, tmp_path / "first.json", **SEARCH))

    _close(_here(microscope), START)
    _close(stage.targets[-1], START)
    # Field 1 (3 moves) and three fields of a move and three: 15, then the return.
    assert stage.moves == 16
    second = _result(_run(microscope, tmp_path / "second.json", **SEARCH))

    _close(_here(microscope), START)
    assert [field.why for field in first.fields_tried] == [WHY_NONE] * 3 + [None]
    assert [field.why for field in second.fields_tried] == [
        field.why for field in first.fields_tried
    ]
    for found, expected in zip(
        second.fields_tried, (START, SECOND, THIRD, FOURTH), strict=True
    ):
        _close((found.x_um, found.y_um), expected)


def test_a_stop_before_the_return_of_a_search_that_calibrated_sends_no_return_and_keeps_nothing(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # D8, FM-88: a stop wins over the return, and over the measurement it would have
    # brought back. No log line is written between the last measurement and the
    # check, so the stop is set where the last step is reported.
    cells = LEAVING_CELL + _dense_around(FOURTH)
    microscope = _stand(demo_microscope_with_sample, cells)
    stage = _stage(microscope)
    stop = threading.Event()
    caplog.set_level(logging.WARNING, logger=LOGGER)

    def stop_at_the_return_of_field_4(event: Progress) -> None:
        if event.message == "field 4 of 13: return":
            stop.set()

    record = _run(
        microscope,
        tmp_path / "run.json",
        stop=stop,
        on_progress=stop_at_the_return_of_field_4,
        **SEARCH,
    )

    assert record.status is StageStatus.stopped
    # Field 1 (3 moves), then three fields of a move and three: the return is the 16th.
    assert stage.moves == 15
    _close(_here(microscope), FOURTH)
    assert read_kept(KIND, profile="demo", objective=_objective(microscope)) is None
    assert any(
        "left at (470.0, 814.1) µm, not returned to (0.0, 0.0) µm" in line
        for line in _warnings(caplog)
    )


def test_a_return_that_did_not_arrive_keeps_the_calibration_and_warns(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # D8, FM-34: the measurement was made; a stage that ignored the move home says
    # where it is and does not take the calibration away. Moves: 3, 4, 4, 4, then the
    # return, the 16th.
    cells = LEAVING_CELL + _dense_around(FOURTH)
    microscope = _stand(demo_microscope_with_sample, cells)
    stage = _stage(microscope, ignore_move=16)
    caplog.set_level(logging.WARNING, logger=LOGGER)

    result = _result(_run(microscope, tmp_path / "run.json", **SEARCH))

    assert stage.moves == 16
    _close(_here(microscope), FOURTH)
    assert result.fields_tried[-1].why is None
    assert read_kept(KIND, profile="demo", objective=result.objective) is not None
    assert any(
        "left at (470.0, 814.1) µm, not returned to (0.0, 0.0) µm" in line
        for line in _warnings(caplog)
    )


def test_a_search_that_calibrates_on_its_first_field_sends_no_return_move(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    # The start is the origin: there is nowhere to return to (the moves are the two
    # probes and their return, as in test_a_start_that_calibrates_is_the_only_field_tried).
    microscope = _stand(demo_microscope_with_sample, texture_std=40.0)
    stage = _stage(microscope)

    _result(_run(microscope, tmp_path / "run.json", **SEARCH))

    assert stage.moves == 3
    _close(stage.targets[-1], START)


def test_an_explicit_step_over_the_probe_bound_is_refused_before_any_move(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    microscope = _stand(demo_microscope_with_sample, texture_std=40.0)
    stage = _stage(microscope)

    reason = _failure(microscope, tmp_path / "run.json", step_um=600.0, **SEARCH)

    assert reason == probe_too_long(600.0)
    assert stage.moves == 0
    assert "\n" not in reason
    assert read_kept(KIND, profile="demo", objective=_objective(microscope)) is None


def test_an_explicit_step_at_the_probe_bound_is_sent_and_a_plain_run_is_not_bounded(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    # The bound is asserted on its other side too: 500 µm is sent as typed. Whether a
    # fit holds at that probe in a 384 x 512 frame is not this test's concern.
    microscope = _stand(demo_microscope_with_sample, texture_std=40.0)
    stage = _stage(microscope)

    reason = _failure(
        microscope, tmp_path / "run.json", step_um=500.0, search_max_fields=1, **SEARCH
    )

    assert "may cross the wall" not in reason
    assert "(1 tried in " in reason
    assert stage.targets[:2] == [
        pytest.approx((500.0, 0.0), abs=0.05),
        pytest.approx((0.0, 500.0), abs=0.05),
    ]
    # No search: the probe is the one typed, whatever its length (a plain run keeps
    # its own bound, the largest probe).
    plain = _stage(microscope)
    with pytest.raises(PluginRunError) as raised:
        _run(microscope, tmp_path / "plain.json", step_um=1500.0)
    assert "may cross the wall" not in raised.value.reason
    assert plain.targets[:2] == [
        pytest.approx((1500.0, 0.0), abs=0.05),
        pytest.approx((0.0, 1500.0), abs=0.05),
    ]


def test_a_derived_step_over_the_probe_bound_is_sent_capped(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    # A camera that reports 6 µm a pixel on a 384 x 512 frame: a quarter of the
    # smaller side is 576 µm, over the bound.
    microscope = _stand(demo_microscope_with_sample)
    _scripted(microscope, replace={}, reported_um=6.0)
    stage = _stage(microscope)

    _failure(microscope, tmp_path / "run.json", search_max_fields=1, **SEARCH)

    assert stage.targets[:2] == [
        pytest.approx((500.0, 0.0), abs=0.05),
        pytest.approx((0.0, 500.0), abs=0.05),
    ]


def test_a_capped_probe_is_labelled_assumed_in_the_calibration_it_kept(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    # FM-267: the cap is an assumed bound and the record says so, in place of the plain
    # run's line for the largest probe, never with it. A 24-well plate, whose reach holds
    # the 4x's frame, with a textured sample at 6 µm a pixel (a quarter of the smaller
    # side is 576 µm).
    microscope = _stand(
        demo_microscope_with_sample, texture_std=40.0, pixel_size_um=6.0
    )
    stage = _stage(microscope)

    result = _result(
        _run(
            microscope,
            tmp_path / "run.json",
            search_well="A1",
            search_plate="greiner-24-well",
        )
    )

    assert stage.targets[:2] == [
        pytest.approx((500.0, 0.0), abs=0.05),
        pytest.approx((0.0, 500.0), abs=0.05),
    ]
    assert result.assumed.count(PROBE_CAP_LINE) == 1
    assert not [line for line in result.assumed if "2000" in line]


def test_a_first_field_with_no_light_ends_the_search_before_any_move_and_says_the_light(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # D10: every snap is flat, as with the light off. The reference is refused before
    # any probe, and the twelve fields after it would say the same.
    microscope = _stand(demo_microscope_with_sample)
    _scripted(microscope, replace={n: "flat" for n in range(1, 200)})
    stage = _stage(microscope)
    caplog.set_level(logging.INFO, logger=LOGGER)

    reason = _failure(microscope, tmp_path / "run.json", **SEARCH)

    assert reason == dark_start_reason("A1")
    assert stage.moves == 0
    _close(_here(microscope), START)
    assert read_kept(KIND, profile="demo", objective=_objective(microscope)) is None
    assert not [r for r in caplog.records if "passed over" in r.getMessage()]
    assert not _warnings(caplog)
    # A plain error, no field's: the record keeps the layer's name for it.
    error = RunDocument.load(tmp_path / "run.json").stages[KIND].error
    assert error is not None
    assert error.startswith("PluginRunError: camera-calibration: ")


def test_a_dark_field_after_the_first_is_still_passed_over(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    # D10, the boundary: field 1 is a sparse start (three snaps), so snap 4 is field
    # 2's reference; a dark second field may be the plastic and is passed over.
    microscope = _stand(demo_microscope_with_sample)
    _scripted(microscope, _dense_around(THIRD), replace={4: "flat"})

    result = _result(_run(microscope, tmp_path / "run.json", **SEARCH))

    assert [field.why for field in result.fields_tried] == [
        WHY_NONE,
        "dark or flat",
        None,
    ]
    _close(_here(microscope), START)


def test_a_saturated_first_field_is_still_passed_over(
    demo_microscope_with_sample: SampleMicroscopeFactory, tmp_path: Path
) -> None:
    # D10, the boundary: only a first field with no light ends the search; the remedy
    # for a saturated one is the exposure, which another field may not need.
    microscope = _stand(demo_microscope_with_sample)
    _scripted(microscope, _dense_around(SECOND), replace={1: "full"})
    stage = _stage(microscope)

    result = _result(_run(microscope, tmp_path / "run.json", **SEARCH))

    assert [field.why for field in result.fields_tried] == ["saturated", None]
    assert stage.moves > 0


def test_the_pixel_size_warning_is_logged_from_the_field_kept_only(
    demo_microscope_with_sample: SampleMicroscopeFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # D12: the camera reports 0.5 µm a pixel for frames at 1 µm. Field 1's frame after
    # its return is noise, so the field is passed over as `no return check`: its
    # measurement read 1.00209, the one kept 0.99896. One WARNING, from the kept one.
    microscope = _stand(demo_microscope_with_sample)
    second = (1020.0, 0.0)  # half the reach at 0.5 µm a pixel
    _scripted(
        microscope,
        _dense_around(START) + _dense_around(second),
        replace={4: "noise"},
        reported_um=0.5,
    )
    caplog.set_level(logging.INFO, logger=LOGGER)

    result = _result(_run(microscope, tmp_path / "run.json", **SEARCH))

    assert [field.why for field in result.fields_tried] == ["no return check", None]
    warned = [line for line in _warnings(caplog) if "pixel size" in line]
    assert len(warned) == 1
    assert f"measured {result.pixel_size_um:g}" in warned[0]
    assert "the camera reports 0.5 µm per pixel" in warned[0]
    passed = [r for r in caplog.records if "passed over" in r.getMessage()]
    assert [r.levelno for r in passed] == [logging.INFO]
