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
import time
from collections.abc import Callable, Sequence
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
from smc.plugins.api import ShownFrame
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
    on_frame: Callable[[ShownFrame], None] | None = None,
) -> StageRecord:
    """``scan`` of the rig's plan on the demo stand, handing its frames to ``live`` when it is given.

    ``on_frame`` replaces ``live.put`` as the scan's listener: a test that times the
    ``put`` of its ``live`` hands the scan a wrapper of it.
    """
    with opened(profile()) as stand:
        return run_plugin(
            ScanPlugin(),
            stand,
            ScanParams(check_plate=False),
            rig.run,
            resume=resume,
            stop=stop,
            on_progress=on_progress,
            on_frame=on_frame
            if on_frame is not None
            else (live.put if live is not None else None),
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
LIVE_COST_BOUND = 0.15
#: What the listener's own time in the scan's thread may take of the scan: a third of the
#: design's 15 % (#1110, D2). The rest is left to the contention of the worker with the
#: scan for the GIL and the cores, which is outside ``put`` and which only the stand's
#: model shows (§10.7). Measured 0.03 %, so the margin is about 170.
LIVE_PUT_SHARE_BOUND = LIVE_COST_BOUND / 3


def _put_share(put_s: Sequence[float], scan_s: float) -> float:
    """The listener's own time in the scan's thread, as a share of the scan it was measured in: the median ``put`` times the frames, over the scan's seconds.

    The median and not the sum: a stall only ever adds time, to one ``put`` (a context
    switch inside the timer) or to the whole scan (a slow runner), and one stalled ``put``
    of fifty must not fail a listener whose ``put`` takes microseconds (FM-318). A stalled
    scan only shrinks the share, so it cannot fail it either. A function of its own so
    that the statistic is tested with no clock (as the paired median was): the scan test
    below can only fail on a runner, which is where a statistic is wrong.
    """
    return statistics.median(put_s) * len(put_s) / scan_s


#: ``(put seconds, scan seconds, share, passes)`` of each case, the share and the verdict
#: written out (FM-124). Measured on a quiet macOS arm64 machine, Python 3.13.0,
#: ``demo-sample`` through ``run_plugin``, B2 and B3 at 5 x 5 fields (#1110, planning):
#: the as-built listener put 8 us (median) in a scan of 1.48 s; with the cost the ratio
#: was written for put into ``LiveCells._put`` by hand, the scan took 2.09 s with a 10 ms
#: sleep (the median ``put`` 12.449 ms), 1.70 s with a 3 ms sleep (3.774 ms) and 1.68 s
#: with the blob detection run there (4.285 ms), where the ratio of two scans read 1.41,
#: 1.15 and 1.13 against a bound of 1.15. The digest in ``put`` is 179 us and 0.6 % of the
#: scan: this share does not see it, ``test_the_callers_thread_runs_none_of_the_workers_steps``
#: does. The last two cases are written by hand, not measured: a majority of slowed
#: ``put`` calls moves the median (and fails), a minority does not (and passes).
_SHARES = [
    pytest.param([8e-6] * 50, 1.48, 0.0003, True, id="the-listener-as-built"),
    pytest.param([12.449e-3] * 50, 2.09, 0.298, False, id="a-10-ms-sleep-in-put"),
    pytest.param([3.774e-3] * 50, 1.70, 0.111, False, id="a-3-ms-sleep-in-put"),
    pytest.param([4.285e-3] * 50, 1.68, 0.128, False, id="detection-run-in-put"),
    pytest.param([8e-6] * 49 + [0.5], 1.48, 0.0003, True, id="one-stalled-put"),
    pytest.param([8e-6] * 50, 12.0, 0.00003, True, id="a-stalled-scan"),
    pytest.param([179e-6] * 50, 1.49, 0.006, True, id="a-digest-in-put"),
    pytest.param(
        [8e-6] * 10 + [12e-3] * 40, 1.5, 0.4, False, id="most-of-the-puts-slowed"
    ),
    pytest.param(
        [8e-6] * 40 + [12e-3] * 10, 1.5, 0.0003, True, id="a-fifth-of-the-puts-slowed"
    ),
]


@pytest.mark.parametrize(("put_s", "scan_s", "share", "passes"), _SHARES)
def test_the_put_share_reads_work_in_put_and_not_a_stall(
    put_s: list[float], scan_s: float, share: float, passes: bool
) -> None:
    """A sleep or the detection in ``put`` is over the bound; the listener as built, a stalled ``put`` and a stalled scan are under it.

    The digest in ``put`` is under it too: that cost is the unit test's (the thread of
    each step), and a share of 0.6 % is not one this wall clock can tell from the noise.
    """
    got = _put_share(put_s, scan_s)

    assert got == pytest.approx(share, abs=0.001)
    assert (got <= LIVE_PUT_SHARE_BOUND) is passes


@pytest.mark.wallclock
def test_the_listeners_own_time_in_the_scans_thread_is_a_small_share_of_the_scan(
    registered: Registered, tmp_path: Path
) -> None:
    """AC1: the median ``put`` times the 50 frames is at most 5 % of the scan it was timed in (measured: 0.03 %, §10.1's 2 % being the whole cost).

    One scan, and the listener's cost taken from inside it: a timer round each ``put``,
    on the thread that calls it, against the seconds of that same scan. A ratio of two
    scans was here first and could not do this (#1110): on a runner one scan varies by
    more than the 15 % it bounded (2.73 to 3.28 s on ``ubuntu-latest`` py3.13, one at
    4.86 s, the pairs from 0.90 to 1.48), so four statistics failed on it (#889, #974,
    #976 and the nightly of 2026-12-17); and on a quiet machine it could not fail the
    cost it was written for, which put into ``put`` by hand read 1.13 for the blob
    detection (4.3 ms a frame, a bound of 1.15), 1.15 for a 3 ms sleep and 1.41 for a
    10 ms one. The share reads 0.128, 0.111 and 0.298 for the same three, over 0.05, and
    0.0003 for the listener as built (a ``put`` of 8 us): ``_put_share``'s own cases are
    those figures, with no clock. Quiet macOS arm64, Python 3.13.0; the runner's figures
    are not known, and a failure's message gives them. The bound is a median ``put`` of
    1 ms for each second of the scan, so it moves with the machine: a scan of 4 to 5.6 s,
    as the removed ratio's own record gives for 50 frames on ``windows-latest`` py3.14,
    makes it 4 to 5.6 ms, which the 3 ms sleep and the blob detection (3.8 and 4.3 ms) do
    not cross there; the 10 ms sleep does, and the unit test kills the detection on
    every runner.

    What it no longer catches: a cheap step that nobody spies (a copy, a digest: 0.6 %
    of the scan, which the unit test of the thread of each step kills), fewer than half of
    the ``put`` calls slowed while the rest are not (the median), and the worker's
    competition with the scan for the GIL and the cores, which is outside ``put`` (a
    worker that holds the GIL left ``put`` at 17 us) and which only the stand's real model
    shows (§10.7).
    """
    rig = _rig(registered, tmp_path)
    live = _live(rig, _blobs())
    puts_s: list[float] = []

    def timed(shown: ShownFrame) -> None:
        started = time.perf_counter()
        live.put(shown)
        puts_s.append(time.perf_counter() - started)

    record = _scan(rig, live, on_frame=timed)
    assert record.status is StageStatus.done, record.error
    scan_s = (record.finished_utc - record.started_utc).total_seconds()
    assert scan_s > 0.0, (
        f"the scan's two UTC stamps gave {scan_s} s"
    )  # a clock stepped back
    snapshot = live.finish(timeout_s=PATIENCE_S)
    assert snapshot.detected == FIELDS  # the worker did its work beside the scan
    assert live.wait_ended(5.0)

    assert len(puts_s) == FIELDS
    share = _put_share(puts_s, scan_s)
    assert share <= LIVE_PUT_SHARE_BOUND, (
        f"the median put took {statistics.median(puts_s) * 1e6:.0f} us and the largest "
        f"{max(puts_s) * 1e6:.0f} us, in a scan of {scan_s:.2f} s: the listener's own "
        f"time in the scan's thread was {share:.1%} of it, over {LIVE_PUT_SHARE_BOUND:.1%}"
    )
