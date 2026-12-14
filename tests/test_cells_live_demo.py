"""Cells found while the scan goes, on the ``demo-sample`` stand through ``run_plugin`` (inference.md §10, #635).

The stand is ``plate_check_stand``'s: the registration is made once per module through
``run_plugin`` (the seam, FM-124) and copied into each test's folder. Every test then plans
B2 and B3 at 5 x 5 fields (50 frames, §10.1), scans them with ``LiveCells.put`` as
``on_frame``, ends the worker with ``finish()`` and runs ``cells`` over the scan. What a
test expects is what the same stage computes with no store (the folder's ``cells/live``
removed), or what it reads off the store's own lines, never what the code under test says
of itself.

The model is the blob detector (the demo plate's spots), or a wrapper of it through
``plugin_mod.load_model`` where a test needs one call to fail or to wait: both the
worker and the stage resolve through that one name.
"""

from __future__ import annotations

import dataclasses
import logging
import shutil
import statistics
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy.typing as npt
import pytest

from plate_check_stand import build_documents, opened, profile
from smc.inference.blobs import BlobDetector
from smc.inference.cards import ModelCard
from smc.inference.detector import Detection
from smc.inference.errors import ModelError
from smc.inference.models import ResolvedModel
from smc.inference.preprocessing import ModelPreprocessing
from smc.plugins import Progress, run_plugin
from smc.plugins.cells import plugin as plugin_mod
from smc.plugins.cells.live import LiveCells, LiveSnapshot
from smc.plugins.cells.plugin import CellsParams, CellsPlugin
from smc.plugins.cells.store import LIVE_FOLDER, LiveRecord
from smc.plugins.scan.plugin import ScanParams, ScanPlugin
from smc.plugins.scan_plan.plugin import ScanPlanParams, ScanPlanPlugin
from smc.plugins.slots import (
    Cell,
    CellsResult,
    ScanPlanResult,
    ScanResult,
    load_cells,
)
from smc.run import StageRecord, StageStatus
from smc.testing import stub_model

pytestmark = pytest.mark.demo

LOGGER = "smc.plugins.cells"
#: The bound of every ``finish`` that waits for a backlog that is not blocked (FM-44).
PATIENCE_S = 30.0
#: B2 and B3 at 5 x 5 fields: 50 frames, as the design measured (§10.1).
FIELDS = 50


@dataclass(frozen=True)
class Registered:
    """The registration the tests start from: ``run.json`` of ``build_documents``."""

    run: Path


@pytest.fixture(scope="module")
def registered(
    mm_available: bool, tmp_path_factory: pytest.TempPathFactory
) -> Registered:
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    folder = tmp_path_factory.mktemp("cells-live")
    return Registered(build_documents(folder).run)


@dataclass
class Rig:
    """A test's folder with the registration copied in, and its planned fields."""

    folder: Path
    run: Path
    plan: ScanPlanResult


def _rig(registered: Registered, folder: Path) -> Rig:
    """The registration copied into ``folder``, and ``scan-plan`` run there for B2 and B3."""
    folder.mkdir(parents=True, exist_ok=True)
    run = folder / "run.json"
    shutil.copyfile(registered.run, run)
    with opened(profile()) as stand:
        record = run_plugin(
            ScanPlanPlugin(),
            stand,
            ScanPlanParams(wells="B2,B3", rows=5, columns=5),
            run,
        )
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    plan = ScanPlanResult.model_validate(record.result)
    assert len(plan.fields) == FIELDS
    return Rig(folder, run, plan)


@pytest.fixture
def rig(registered: Registered, tmp_path: Path) -> Rig:
    return _rig(registered, tmp_path)


def _blobs(**params: Any) -> CellsParams:
    return CellsParams(detector="blobs", model_path=None, **params)


def _scan(
    rig: Rig,
    live: LiveCells | None = None,
    *,
    resume: bool = False,
    stop: threading.Event | None = None,
    on_progress: Callable[[Progress], None] | None = None,
) -> StageRecord:
    """``scan`` of the rig's plan on the demo stand, handing its frames to ``live`` when it is given."""
    with opened(profile()) as stand:
        return run_plugin(
            ScanPlugin(),
            stand,
            ScanParams(check_plate=False),
            rig.run,
            resume=resume,
            stop=stop,
            on_progress=on_progress,
            on_frame=live.put if live is not None else None,
        )


def _cells(rig: Rig, params: CellsParams | None = None) -> StageRecord:
    """The ``cells`` stage over the rig's scan, on the stand it does not use."""
    with opened(profile()) as stand:
        return run_plugin(
            CellsPlugin(), stand, params or _blobs(), rig.run, resume=False
        )


def _result(record: StageRecord) -> CellsResult:
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    return CellsResult.model_validate(record.result)


def _store_lines(folder: Path) -> list[LiveRecord]:
    lines: list[LiveRecord] = []
    for path in sorted((folder / LIVE_FOLDER).glob("*.jsonl")):
        text = path.read_bytes().decode("ascii")
        lines += [LiveRecord.model_validate_json(x) for x in text.splitlines()]
    return lines


class _Counting:
    """The blob detector behind a counter, which may fail on a call or wait on one.

    A wrapper and not a mock: the detections are ``BlobDetector``'s own, so a store and a
    stage that agree on them agree on the real thing. ``fail_on`` is the call, counted
    from 1, that raises a ``ModelError``; ``gate`` makes every call wait on an event
    (bounded, so a test that fails before it lets go leaves no thread behind, FM-44).
    """

    def __init__(
        self,
        *,
        fail_on: int | None = None,
        gate: threading.Event | None = None,
        entered: threading.Event | None = None,
    ) -> None:
        self._inner = BlobDetector()
        self.classes = self._inner.classes
        self.device = self._inner.device
        self.calls = 0
        self.fail_on = fail_on
        self.gate = gate
        self.entered = entered
        self._lock = threading.Lock()

    def detect(self, frame: npt.NDArray[Any]) -> list[Detection]:
        with self._lock:
            self.calls += 1
            call = self.calls
        if self.entered is not None:
            self.entered.set()
        if self.gate is not None:
            self.gate.wait(30.0)
        if call == self.fail_on:
            raise ModelError(f"the model fell over on its call {call}")
        return self._inner.detect(frame)


def _install(monkeypatch: pytest.MonkeyPatch, detector: _Counting) -> None:
    """Make the model ``detector``, for the worker and for the stage: one name, one identity."""

    def load(
        card: ModelCard,
        *,
        preprocessing: ModelPreprocessing,
        frame_shape_px: tuple[int, int],
        frame_um_per_px: float,
        device: str,
        score_threshold: float,
        weights: Path | None = None,
    ) -> ResolvedModel:
        return stub_model(detector, name=card.name, preprocessing=preprocessing)

    monkeypatch.setattr(plugin_mod, "load_model", load)


def _model_params(**params: Any) -> CellsParams:
    return CellsParams(model_path=None, device="cpu", **params)


def _live(rig: Rig, params: CellsParams) -> LiveCells:
    return LiveCells(rig.folder, rig.plan, params).start()


def _names(snapshot: LiveSnapshot, kind: str) -> list[str]:
    return [m.frame for m in snapshot.missed if m.kind == kind]


def _same_cells(a: tuple[Cell, ...], b: tuple[Cell, ...]) -> None:
    assert len(a) == len(b) > 0
    assert [c.model_dump() for c in a] == [c.model_dump() for c in b]


# ----------------------------------------------------- the same cells as scan then cells


def test_a_scan_with_live_cells_ends_with_the_cells_of_a_scan_followed_by_cells(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1: the cells file, the counts and ``merged`` of a stage that detected nothing are a store-less stage's."""
    real = plugin_mod.blob_model
    counted = _Counting()

    def counting_blobs() -> ResolvedModel:
        return dataclasses.replace(real(), detector=counted)

    monkeypatch.setattr(plugin_mod, "blob_model", counting_blobs)
    live = _live(rig, _blobs())

    scan = _scan(rig, live)
    snapshot = live.finish(timeout_s=PATIENCE_S)
    assert scan.status is StageStatus.done, scan.error
    assert (snapshot.handed, snapshot.detected, snapshot.missed) == (FIELDS, FIELDS, ())
    assert counted.calls == FIELDS  # the worker detected every frame, once
    assert live.wait_ended(5.0)

    first = _cells(rig)

    assert counted.calls == FIELDS  # the stage called the detector for none
    result = _result(first)
    assert any(
        line.startswith(f"{FIELDS} of {FIELDS} frames were detected during the scan")
        and line.endswith("this stage detected none")
        for line in result.assumed
    ), result.assumed
    cells = load_cells(rig.folder, result)
    assert cells  # the demo plate has spots: an empty comparison proves nothing

    shutil.rmtree(rig.folder / LIVE_FOLDER)
    second = _cells(rig)

    assert (
        counted.calls == 2 * FIELDS
    )  # without the store the stage detects every frame
    again = _result(second)
    assert not [line for line in again.assumed if "during the scan" in line]
    assert result.counts == again.counts
    assert result.merged == again.merged
    assert result.frames == again.frames == FIELDS
    _same_cells(cells, load_cells(rig.folder, again))


def test_the_cells_result_gives_the_measured_time_of_the_live_detection(
    rig: Rig,
) -> None:
    """AC3: the time per frame of the detector is in ``assumed``, measured, and counted in ``seconds_per_frame``."""
    live = _live(rig, _blobs())
    _scan(rig, live)
    live.finish(timeout_s=PATIENCE_S)
    seconds = [line.seconds for line in _store_lines(rig.folder) if line.seconds]

    result = _result(_cells(rig))

    mean = sum(seconds) / len(seconds)
    assert len(seconds) == FIELDS
    (line,) = [x for x in result.assumed if "during the scan" in x]
    assert line == (
        f"{FIELDS} of {FIELDS} frames were detected during the scan, as they were "
        f"written (local:cpu: {mean:.2f} s a frame on average, the first "
        f"{seconds[0]:.2f} s); this stage detected none"
    )
    assert result.seconds_per_frame == pytest.approx(mean)
    assert result.seconds_per_frame is not None
    assert result.seconds_per_frame > 0.0
    assert result.model_runs_on == "local:cpu"


# ---------------------------------------------------------------- failures are findings


def test_a_detector_that_raises_on_one_frame_leaves_the_scan_done_and_names_the_frame(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """AC2: one frame's call fails, the scan is ``done``, the frame is named, and ``cells`` detects it."""
    wrapper = _Counting(fail_on=7)
    _install(monkeypatch, wrapper)
    params = _model_params()
    live = _live(rig, params)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        scan = _scan(rig, live)
        snapshot = live.finish(timeout_s=PATIENCE_S)

    seventh = rig.plan.fields[6].name
    assert scan.status is StageStatus.done, scan.error
    assert snapshot.missed[0].frame == seventh
    assert [(m.frame, m.kind) for m in snapshot.missed] == [(seventh, "error")]
    assert snapshot.missed[0].message == "the model fell over on its call 7"
    assert snapshot.detected == FIELDS - 1
    assert live.wait_ended(5.0)
    assert [(r.frame, r.missed) for r in _store_lines(rig.folder) if r.missed] == [
        (seventh, "error")
    ]
    (line,) = [r for r in caplog.records if r.getMessage().startswith("cells during")]
    assert line.levelno == logging.WARNING
    assert f"missed 1: error 1 (the first {seventh}: " in line.getMessage()

    before = wrapper.calls
    result = _result(_cells(rig, params))

    assert (
        wrapper.calls - before == 1
    )  # the stage detected the one frame the worker missed
    assert any(
        line.startswith(
            f"{FIELDS - 1} of {FIELDS} frames were detected during the scan"
        )
        and line.endswith("this stage detected the other 1")
        for line in result.assumed
    ), result.assumed
    assert result.frames == FIELDS


def test_a_detector_that_never_answers_leaves_the_scan_done_and_names_every_frame(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """AC2: a call that never comes back does not hold the scan; ``finish`` names every frame it did not reach."""
    release, entered = threading.Event(), threading.Event()
    wrapper = _Counting(gate=release, entered=entered)
    _install(monkeypatch, wrapper)
    live = _live(rig, _model_params())

    with caplog.at_level(logging.INFO, logger=LOGGER):
        scan = _scan(rig, live)
        assert entered.wait(5.0)  # the worker is in its first call, and stays there
        snapshot = live.finish(timeout_s=0.5)

    assert scan.status is StageStatus.done, scan.error
    assert _names(snapshot, "unfinished") == [f.name for f in rig.plan.fields[1:]] + [
        rig.plan.fields[0].name
    ]
    assert (snapshot.handed, snapshot.detected, snapshot.waiting) == (FIELDS, 0, 0)
    assert snapshot.state == "finished"
    assert {m.message for m in snapshot.missed} == {
        "not detected when the detection was finished, 0.5 s after the scan"
    }
    assert len([r for r in _store_lines(rig.folder) if r.missed == "unfinished"]) == (
        FIELDS
    )
    (line,) = [r for r in caplog.records if r.getMessage().startswith("cells during")]
    assert line.levelno == logging.WARNING
    release.set()
    assert live.wait_ended(5.0)
    assert wrapper.calls == 1  # nothing was asked of it after the first call

    result = _result(_cells(rig, _model_params()))
    assert result.frames == FIELDS  # and `cells` detects them all
    assert wrapper.calls == FIELDS + 1


# ----------------------------------------------------------------------- a resumed scan


def test_a_resumed_scan_resumes_its_detections(rig: Rig) -> None:
    """Stopped five fields into B3 and resumed: B3 is scanned again whole, its new pixels are detected again."""
    stop = threading.Event()

    def stop_five_fields_into_the_second_well(progress: Progress) -> None:
        if progress.done == 30:  # B2's 25 fields and 5 of B3's
            stop.set()

    first = _live(rig, _blobs())
    stopped = _scan(
        rig, first, stop=stop, on_progress=stop_five_fields_into_the_second_well
    )
    first_snapshot = first.finish(timeout_s=PATIENCE_S)
    assert stopped.status is StageStatus.stopped
    assert first_snapshot.handed >= 30
    assert first.wait_ended(5.0)

    second = _live(rig, _blobs())
    resumed = _scan(rig, second, resume=True)
    second_snapshot = second.finish(timeout_s=PATIENCE_S)
    assert resumed.status is StageStatus.done, resumed.error
    assert second.wait_ended(5.0)
    # The second listener saw B3 again, whole, and none of B2 (kept from the first attempt).
    assert second_snapshot.handed == 25
    scan = ScanResult.model_validate(resumed.result)
    assert len(scan.frames) == FIELDS

    with_store = _cells(rig)

    result = _result(with_store)
    assert len(list((rig.folder / LIVE_FOLDER).glob("*.jsonl"))) == 2
    assert any(
        line.startswith(f"{FIELDS} of {FIELDS} frames were detected during the scan")
        and line.endswith("this stage detected none")
        for line in result.assumed
    ), (
        result.assumed
    )  # B3's first five frames were detected twice: only the new pixels' lines are used
    cells = load_cells(rig.folder, result)

    shutil.rmtree(rig.folder / LIVE_FOLDER)
    store_less = _result(_cells(rig))

    assert result.counts == store_less.counts
    assert result.merged == store_less.merged
    _same_cells(cells, load_cells(rig.folder, store_less))


# ------------------------------------------------------------------------ the bound

#: The design's bound (§10.6): the listener may not slow the scan by more than 15 %.
LIVE_SLOWDOWN_BOUND = 1.15


def _paired_median(
    without: list[float], with_live: list[float]
) -> tuple[float, list[float]]:
    """The median of the per-pair ratios (with / without) and the ratios, in the order of the pairs.

    A function of its own so that the statistic is tested with no clock (FM-44): the
    scan test below can only fail on a runner, which is where the statistic is wrong.
    ``strict`` because a pair with a side missing must stop the test, not shift the pairs.
    """
    ratios = [w / wo for w, wo in zip(with_live, without, strict=True)]
    return statistics.median(ratios), ratios


#: Scan seconds of the two runs that broke the statistics before this one (the docstring
#: of the scan test below): ``main`` of 2026-12-10 (the best of five read 1.173) and the
#: nightly of 2026-12-08 (the median of three read 1.16), both Windows py3.14.
_BROKE_THE_BEST = (
    [5.36, 5.60, 5.43, 4.90, 4.04],
    [5.98, 4.93, 5.28, 4.88, 4.74],
    0.996,
)
_BROKE_THE_MEDIAN = ([4.51, 12.18, 4.13], [5.24, 5.50, 4.48], 1.085)


@pytest.mark.parametrize(
    ("without", "with_live", "median"),
    [
        pytest.param(*_BROKE_THE_BEST, id="the-best-of-five-broke-on-a-fast-outlier"),
        pytest.param(*_BROKE_THE_MEDIAN, id="the-median-of-three-broke-on-a-stall"),
    ],
)
def test_the_paired_median_passes_the_runs_that_broke_the_older_statistics(
    without: list[float], with_live: list[float], median: float
) -> None:
    got, _ = _paired_median(without, with_live)
    assert got == pytest.approx(median, abs=0.001)
    assert got <= LIVE_SLOWDOWN_BOUND


def test_the_paired_median_fails_a_listener_that_slows_every_scan() -> None:
    got, _ = _paired_median([5.0] * 5, [6.5] * 5)  # 30 % slower, as a sleep in `put` is
    assert got == pytest.approx(1.3)
    assert got > LIVE_SLOWDOWN_BOUND


def test_a_fast_outlier_does_not_hide_a_slowdown() -> None:
    """The best of the ratios would read 0.45 here and pass a listener 30 % slower in four pairs of five."""
    got, ratios = _paired_median([10.0, 5.0, 5.0, 5.0, 5.0], [4.5, 6.5, 6.5, 6.5, 6.5])
    assert min(ratios) == pytest.approx(0.45)
    assert got > LIVE_SLOWDOWN_BOUND


def test_the_paired_median_cancels_a_drift_of_the_runner_across_the_test() -> None:
    """A runner that slows from 4 to 8 s over the test, the listener changing nothing: every pair reads 1.0."""
    drift = [4.0, 5.0, 6.0, 7.0, 8.0]
    got, ratios = _paired_median(drift, drift)
    assert ratios == [1.0] * 5
    assert got <= LIVE_SLOWDOWN_BOUND


def test_a_pair_with_a_side_missing_is_an_error_and_not_a_shifted_pairing() -> None:
    with pytest.raises(ValueError, match="zip"):
        _paired_median([5.0, 5.0, 5.0], [5.0, 5.0])


@pytest.mark.wallclock
def test_the_scan_takes_no_longer_with_live_cells(
    registered: Registered, tmp_path: Path
) -> None:
    """AC1: five pairs of scans, each without then with the listener; the median of the five ratios (with / without) is at most 1.15 (measured: 2 %, §10.1).

    Pairs, because the same scan varies by about 20 % on a shared Windows runner and one
    sample of one side is not a measure: the two scans of a pair run back to back, so they
    share the runner's state of that moment, and the ratio of a pair cancels a drift of the
    runner across the test. The median of the five ratios ignores up to two pairs that a
    stall (which only adds time) or a fast outlier (which only subtracts it) spoiled, on
    either side. The bound is the design's, unchanged (#889, #976).

    Two statistics failed on a runner before this one. The median of three on each side
    read 1.16 on the nightly of 2026-12-08, Windows py3.14 (without 4.51, 12.18 and
    4.13 s, with 5.24, 5.50 and 4.48 s): one stalled scan moved the median. The best of
    five on each side (#898) read 1.173 on ``main`` of 2026-12-10, Windows py3.14: the
    scan without the listener took 4.04 s once and 4.90 to 5.60 s the four other times,
    the best with it 4.74 s, so one fast outlier broke the best. The ratios of the five
    pairs of that run were 1.116, 0.880, 0.972, 0.996 and 1.173 (median 0.996), and the
    three pairs of the nightly 1.162, 0.452 and 1.085 (median 1.085): both pass this
    statistic, and ``_paired_median``'s own tests run it on those two runs, on a fast
    outlier beside a true slowdown and on a drift, with no clock. Measured on a quiet dev
    machine over ten alternating pairs: 1.62 to 1.66 s without, 1.55 to 1.59 s with (a
    ratio of 0.95).
    """
    without: list[float] = []
    with_live: list[float] = []
    for k in range(5):
        for listened in (False, True):
            rig = _rig(
                registered, tmp_path / f"{'with' if listened else 'without'}-{k}"
            )
            live = _live(rig, _blobs()) if listened else None
            assert (live is not None) is listened  # the with side runs a listener
            record = _scan(rig, live)
            assert record.status is StageStatus.done, record.error
            seconds = (record.finished_utc - record.started_utc).total_seconds()
            if live is not None:
                snapshot = live.finish(timeout_s=PATIENCE_S)
                assert snapshot.detected == FIELDS  # the worker did its work beside it
                assert live.wait_ended(5.0)
            (with_live if listened else without).append(seconds)

    median, ratios = _paired_median(without, with_live)
    assert len(ratios) == 5
    assert median <= LIVE_SLOWDOWN_BOUND, (
        f"scans without the listener took {[f'{s:.2f}' for s in without]} s, with it "
        f"{[f'{s:.2f}' for s in with_live]} s, ratios (with / without) "
        f"{[f'{r:.2f}' for r in ratios]}, median {median:.2f}"
    )
