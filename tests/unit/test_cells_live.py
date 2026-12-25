"""``LiveCells``: a worker beside the scan, fed ``ShownFrame``s by hand (inference.md §10.5).

No stand and no torch. The model is a ``StubDetector`` through ``plugin_mod.load_model``
replaced, or the real ``served`` client on ``FakeModelServer``. The worker is a thread,
so every test meets it on a ``threading.Event`` and ends with ``release.set()`` and
``assert live.wait_ended(5.0)`` (FM-44): no test waits on a sleep, and none asserts a
time shorter than half a second. Expected values are written out here (FM-124).
"""

from __future__ import annotations

import gc
import logging
import threading
import weakref
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from smc.inference.cards import DEFAULT_MODEL_NAME, ModelCard, model_card
from smc.inference.detector import Detection
from smc.inference.errors import ModelError
from smc.inference.models import ResolvedModel
from smc.inference.preprocessing import ModelPreprocessing
from smc.inference.served import ServedError
from smc.plugins.api import ShownFrame
from smc.plugins.cells import live as live_mod
from smc.plugins.cells import plugin as plugin_mod
from smc.plugins.cells.live import LiveCells, LiveMiss, LiveSnapshot
from smc.plugins.cells.plugin import CellsParams
from smc.plugins.cells.store import LIVE_FOLDER, LiveRecord, frame_digest, read_live
from smc.plugins.geometry import Matrix2, footprint
from smc.plugins.scan_plan.algorithm import plan_fields
from smc.plugins.slots import PlannedField, PlateResult, ScanPlanResult
from smc.testing import FakeModelServer, ServedCall, StubDetector, stub_model

SHAPE = (60, 80)
MATRIX: Matrix2 = ((0.5, 0.0), (0.0, -0.5))
LOGGER = "smc.plugins.cells"
#: How long a test lets ``finish`` wait for a backlog that is not blocked: ample for a few
#: stub calls, and a bound, so that a worker that never ends fails the test with the
#: frames it did not reach named, instead of hanging the suite (FM-44).
PATIENCE_S = 10.0
SINGLE = Detection(25.0, 65.0, 35.0, 75.0, "single", 0.9)
DOUBLET = Detection(25.0, 15.0, 35.0, 25.0, "doublet", 0.8)
#: Used where a test says nothing of the model's answer: one box a frame.
SCRIPT = {0: [SINGLE], 1: [DOUBLET], 2: [SINGLE, DOUBLET], 3: []}


def _plan(
    *, fields_per_well: int = 2, wells: tuple[str, ...] = ("A1", "A2")
) -> ScanPlanResult:
    """The plan of two wells with ``fields_per_well`` fields each, as the scan plan's tests build one."""
    plate = PlateResult(
        plate="96-well",
        a1_center_xy_um=(1000.0, -500.0),
        rotation_deg=0.0,
        method="seed",
        residual_um=None,
        scale_error=None,
        n_refs=0,
    )
    fov = (40.0, 30.0)
    plate_plan, _ = plan_fields(
        plate,
        list(wells),
        fov_um=fov,
        footprint_of=lambda x, y: footprint(x, y, matrix=MATRIX, image_shape_px=SHAPE),
        rows=1,
        columns=1,
        overlap=0.0,
        clip_to_well=False,
    )
    fields = tuple(
        PlannedField(
            well=well,
            index=k,
            name=f"{well}_{k:04d}",
            x_um=1000.0 + 9000.0 * w + 30.0 * k,
            y_um=-500.0,
        )
        for w, well in enumerate(wells)
        for k in range(fields_per_well)
    )
    return ScanPlanResult(
        plate_plan=plate_plan,
        wells=wells,
        objective=None,
        pixel_size_um=0.5,
        matrix_um_per_px=MATRIX,
        matrix_source="parameter",
        image_shape_px=SHAPE,
        fov_um=fov,
        overlap=0.0,
        rows=1,
        columns=1,
        fields=fields,
        estimate_s=None,
    )


def _shown(
    plan: ScanPlanResult, position: int, *, image: Any = None, **overrides: Any
) -> ShownFrame:
    """Frame ``position`` of the plan, whose pixels are all ``position`` (what a ``StubDetector`` reads)."""
    field = plan.fields[position]
    given: dict[str, Any] = {
        "plugin": "scan",
        "image": np.full(SHAPE, position, dtype=np.uint16) if image is None else image,
        "xy_um": (field.x_um, field.y_um),
        "label": field.name,
        "taken_utc": datetime(2026, 11, 27, 9, 30, tzinfo=timezone.utc),
    }
    return ShownFrame(**{**given, **overrides})


def _install(monkeypatch: pytest.MonkeyPatch, stub: Any) -> list[dict[str, Any]]:
    """Make ``load_model`` give ``stub``: what ``cells`` and the worker both resolve through.

    The calls it received are returned, so that a test sees what the worker asked the
    model for (the identity of the stand-in does not depend on the frame's shape or
    pixel size, so nothing else would show a worker that gave another).
    """
    calls: list[dict[str, Any]] = []

    def fake(
        card: ModelCard,
        *,
        preprocessing: ModelPreprocessing,
        frame_shape_px: tuple[int, int],
        frame_um_per_px: float,
        device: str,
        score_threshold: float,
        weights: Path | None = None,
    ) -> ResolvedModel:
        calls.append(
            {
                "frame_shape_px": frame_shape_px,
                "frame_um_per_px": frame_um_per_px,
                "device": device,
                "threshold": score_threshold,
            }
        )
        return stub_model(stub, name=card.name, preprocessing=preprocessing)

    monkeypatch.setattr(plugin_mod, "load_model", fake)
    return calls


class _Said(logging.Handler):
    """Sets an event when the worker's logger says a phrase: a sync point on what follows a state.

    The worker sets its state and then logs, so a test that has seen the line can read
    the state without sleeping or polling (FM-44).
    """

    def __init__(self, phrase: str) -> None:
        super().__init__(level=logging.INFO)
        self.phrase = phrase
        self.said = threading.Event()

    def emit(self, record: logging.LogRecord) -> None:
        if self.phrase in record.getMessage():
            self.said.set()


@contextmanager
def _watching(phrase: str) -> Iterator[threading.Event]:
    handler = _Said(phrase)
    logger = logging.getLogger(LOGGER)
    logger.addHandler(handler)
    try:
        yield handler.said
    finally:
        logger.removeHandler(handler)


class _Gate:
    """A detector hook that stops each call until the test lets it go.

    ``entered`` is set when a call is in progress, so a test knows the worker is inside
    ``detect`` and every earlier frame is committed. The wait is bounded, so that a test
    that fails before it releases leaves no thread for the rest of the run (FM-44).
    """

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.keys: list[int] = []

    def __call__(self, key: int) -> None:
        self.keys.append(key)
        self.entered.set()
        self.release.wait(10.0)


def _live(tmp_path: Path, plan: ScanPlanResult, **params: Any) -> LiveCells:
    given: dict[str, Any] = {"model_path": None, "device": "cpu", **params}
    return LiveCells(tmp_path, plan, CellsParams(**given))


def _records(run_dir: Path) -> list[LiveRecord]:
    """Every line of every store of ``run_dir``, in file then line order."""
    records: list[LiveRecord] = []
    for path in sorted((run_dir / LIVE_FOLDER).glob("*.jsonl")):
        text = path.read_bytes().decode("ascii")
        records += [LiveRecord.model_validate_json(x) for x in text.splitlines()]
    return records


def _end(live: LiveCells, *releases: threading.Event) -> None:
    """Let every blocked call go and see the thread end (FM-44)."""
    for release in releases:
        release.set()
    assert live.wait_ended(5.0)


def _put_all(live: LiveCells, plan: ScanPlanResult, count: int | None = None) -> None:
    for position in range(len(plan.fields) if count is None else count):
        live.put(_shown(plan, position))


def _names(snapshot: LiveSnapshot, kind: str) -> list[str]:
    return [m.frame for m in snapshot.missed if m.kind == kind]


# ------------------------------------------------------------- the scan never waits


def test_put_returns_at_once_while_the_detector_is_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The 19 puts run on a thread of their own that the test gives a deadline, not a duration (FM-44).

    A ``put`` that waited for the detector would wait for the gate, which only the test
    opens: the thread is still alive at the deadline, and the test says so after it has
    let the gate go, so that nothing is left behind. A ``put`` that returns does so in
    microseconds, far inside five seconds on any runner: no stall can fail this.
    """
    plan = _plan(fields_per_well=10)
    gate = _Gate()
    _install(monkeypatch, StubDetector(SCRIPT, on_frame=gate))
    live = _live(tmp_path, plan).start()
    live.put(_shown(plan, 0))
    assert gate.entered.wait(5.0)  # the worker is inside the call, and stays there

    def put_the_other_frames() -> None:
        for position in range(1, 20):
            live.put(_shown(plan, position))

    scan = threading.Thread(target=put_the_other_frames, name="the-scan", daemon=True)
    scan.start()
    scan.join(5.0)
    if scan.is_alive():
        gate.release.set()
        scan.join(5.0)
        live.finish(timeout_s=0.0)
        pytest.fail("a put waited for the blocked detector")

    snapshot = live.snapshot()
    assert (snapshot.handed, snapshot.waiting, snapshot.detected) == (20, 20, 0)
    live.finish(timeout_s=0.0)
    _end(live, gate.release)


def _spy(
    monkeypatch: pytest.MonkeyPatch, name: str, ran_on: dict[str, list[str]]
) -> None:
    """Replace ``live_mod.<name>`` by a wrapper that notes the thread it ran on and calls the real one."""
    real = getattr(live_mod, name)

    def spied(*args: Any, **kwargs: Any) -> Any:
        ran_on.setdefault(name, []).append(threading.current_thread().name)
        return real(*args, **kwargs)

    monkeypatch.setattr(live_mod, name, spied)


def test_the_callers_thread_runs_none_of_the_workers_steps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The model's resolution, the digest, the detection, the suppression, the cells and the line's encoding run on the worker (§10.5).

    This is what the scan-time ratio of the demo test was written to protect, held with
    no clock: a step moved into ``put`` runs on the thread that called it, on every
    runner. The steps are the names ``live.py`` imports, so a rename there fails the
    ``setattr`` and not the assertion. The first frame is put alone and the test waits
    for the detector to be called (the model is resolved and the detector set), because
    before that a ``put`` that detects inline finds no detector and returns at once: the
    mutant would survive (measured).
    """
    plan = _plan(fields_per_well=3)
    worker = "smc-live-cells"
    ran_on: dict[str, list[str]] = {}
    entered = threading.Event()

    def detected_on(key: int) -> None:
        ran_on.setdefault("detect", []).append(threading.current_thread().name)
        entered.set()

    for step in (
        "resolve_model",
        "frame_digest",
        "suppress_in_frame",
        "to_cells",
        "encode_record",
    ):
        _spy(monkeypatch, step, ran_on)
    _install(monkeypatch, StubDetector(SCRIPT, on_frame=detected_on))
    live = _live(tmp_path, plan).start()

    live.put(_shown(plan, 0))
    assert entered.wait(5.0)  # the worker has its detector: later frames meet it
    for position in range(1, 6):
        live.put(_shown(plan, position))
    snapshot = live.finish(timeout_s=PATIENCE_S)

    assert snapshot.detected == 6
    assert ran_on == {
        "resolve_model": [worker],
        "frame_digest": [worker] * 6,
        "detect": [worker] * 6,
        "suppress_in_frame": [worker] * 6,
        "to_cells": [worker] * 6,
        "encode_record": [worker] * 6,
    }, f"each step of the worker, and the threads it ran on: {ran_on}"
    assert live.wait_ended(5.0)


def test_frames_are_detected_in_the_order_they_were_handed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan()
    stub = StubDetector(SCRIPT)
    _install(monkeypatch, stub)
    live = _live(tmp_path, plan).start()

    _put_all(live, plan)
    snapshot = live.finish(timeout_s=PATIENCE_S)

    assert stub.seen == [0, 1, 2, 3]
    assert [r.frame for r in _records(tmp_path)] == [f.name for f in plan.fields]
    assert (snapshot.handed, snapshot.detected, snapshot.waiting) == (4, 4, 0)
    assert snapshot.missed == ()
    assert snapshot.state == "finished"
    assert live.wait_ended(5.0)


def test_a_frame_of_another_plugin_an_unplanned_name_or_no_position_is_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan()
    stub = StubDetector(SCRIPT)
    _install(monkeypatch, stub)
    live = _live(tmp_path, plan).start()

    live.put(_shown(plan, 0, plugin="snap"))  # not the scan's
    live.put(_shown(plan, 0, label="Z9_0000"))  # not a field of the plan
    live.put(_shown(plan, 0, xy_um=None))  # not placeable
    live.put(_shown(plan, 1))  # the one frame that counts
    snapshot = live.finish(timeout_s=PATIENCE_S)

    assert stub.seen == [1]
    assert (snapshot.handed, snapshot.detected, snapshot.missed) == (1, 1, ())
    assert live.wait_ended(5.0)


def test_put_never_raises(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    plan = _plan()
    _install(monkeypatch, StubDetector(SCRIPT))
    live = _live(tmp_path, plan).start()

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        live.put(_shown(plan, 0, image="not an array"))
        live.put(_shown(plan, 1, image=object()))  # nor is an object
        live.put(_shown(plan, 2))
    snapshot = live.finish(timeout_s=PATIENCE_S)

    warned = [r for r in caplog.records if "could not be taken" in r.getMessage()]
    assert len(warned) == 1  # once, by its text
    assert "AttributeError" in warned[0].getMessage()
    assert snapshot.detected == 1  # the frame after them was still tried
    assert live.wait_ended(5.0)


# ------------------------------------------------------------------- the failures


def test_a_model_error_on_one_frame_is_a_miss_and_the_next_frame_is_detected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan()

    def fall_over(key: int) -> None:
        if key == 1:
            raise ModelError("the model fell over on this frame")

    _install(monkeypatch, StubDetector(SCRIPT, on_frame=fall_over))
    live = _live(tmp_path, plan).start()

    _put_all(live, plan)
    snapshot = live.finish(timeout_s=PATIENCE_S)

    assert snapshot.missed == (
        LiveMiss("A1_0001", "error", "the model fell over on this frame"),
    )
    assert snapshot.detected == 3
    lines = _records(tmp_path)
    assert [(r.frame, r.missed) for r in lines] == [
        ("A1_0000", None),
        ("A1_0001", "error"),
        ("A2_0000", None),
        ("A2_0001", None),
    ]
    # The line of a call that failed carries the digest of the frame it failed on.
    assert lines[1].digest == frame_digest(np.full(SHAPE, 1, dtype=np.uint16))
    assert live.wait_ended(5.0)


def test_a_served_error_is_missed_with_its_kind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan()

    def no_answer(key: int) -> None:
        if key == 0:
            raise ServedError("timeout", "the model server did not answer in 60 s")

    _install(monkeypatch, StubDetector(SCRIPT, on_frame=no_answer))
    live = _live(tmp_path, plan).start()

    _put_all(live, plan, 2)
    snapshot = live.finish(timeout_s=PATIENCE_S)

    assert snapshot.missed == (
        LiveMiss("A1_0000", "timeout", "the model server did not answer in 60 s"),
    )
    assert snapshot.detected == 1
    assert live.wait_ended(5.0)


def test_three_failures_in_a_row_stop_the_detection_and_name_every_later_frame(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    plan = _plan(fields_per_well=3)

    def refuse(key: int) -> None:
        raise ServedError("unreachable", "the model server does not answer (refused)")

    stub = StubDetector(SCRIPT, on_frame=refuse)
    _install(monkeypatch, stub)
    live = _live(tmp_path, plan).start()

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        _put_all(live, plan)
        snapshot = live.finish(timeout_s=PATIENCE_S)

    assert stub.seen == [0, 1, 2]  # the detector was called exactly three times
    assert _names(snapshot, "unreachable") == ["A1_0000", "A1_0001", "A1_0002"]
    assert _names(snapshot, "stopped") == ["A2_0000", "A2_0001", "A2_0002"]
    assert "stopped after 3 failures in a row, the last on A1_0002" in snapshot.message
    assert "cells detects the frames it missed after the scan" in snapshot.message
    assert snapshot.state == "finished"
    said = [r for r in caplog.records if "stopped after 3" in r.getMessage()]
    assert len(said) == 1
    assert said[0].levelno == logging.WARNING
    assert live.wait_ended(5.0)


def test_a_failure_between_successes_does_not_count_toward_the_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan(fields_per_well=3)

    def fail_twice_then_work(key: int) -> None:
        if key in (0, 1, 3, 4):
            raise ModelError("no")

    stub = StubDetector(SCRIPT, on_frame=fail_twice_then_work)
    _install(monkeypatch, stub)
    live = _live(tmp_path, plan).start()

    _put_all(live, plan)
    snapshot = live.finish(timeout_s=PATIENCE_S)

    assert stub.seen == [0, 1, 2, 3, 4, 5]  # never stopped
    assert _names(snapshot, "stopped") == []
    assert _names(snapshot, "error") == ["A1_0000", "A1_0001", "A2_0000", "A2_0001"]
    assert snapshot.detected == 2
    assert "stopped" not in snapshot.message
    assert live.wait_ended(5.0)


def test_a_detector_that_raises_something_else_is_a_miss_failed_with_its_type(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan()

    def bug(key: int) -> None:
        if key == 0:
            raise RuntimeError("a bug\nwith a second line")

    _install(monkeypatch, StubDetector(SCRIPT, on_frame=bug))
    live = _live(tmp_path, plan).start()

    _put_all(live, plan, 2)
    snapshot = live.finish(timeout_s=PATIENCE_S)

    (miss,) = snapshot.missed
    assert (miss.frame, miss.kind) == ("A1_0000", "failed")
    assert miss.message == "RuntimeError: a bug"  # the type and the first line only
    assert live.wait_ended(5.0)


def test_a_model_that_cannot_be_resolved_names_every_frame_no_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    plan = _plan()
    asked: list[int] = []

    def refuse(*args: object, **kwargs: object) -> ResolvedModel:
        asked.append(1)
        raise ModelError("no model at the weights folder; put the file there")

    monkeypatch.setattr(plugin_mod, "load_model", refuse)
    live = _live(tmp_path, plan)
    live.put(_shown(plan, 0))  # handed before the worker is even started
    live.start()
    live.put(_shown(plan, 1))

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        live.put(_shown(plan, 2))
        snapshot = live.finish(timeout_s=PATIENCE_S)

    assert asked == [1]  # resolved once
    assert _names(snapshot, "no-model") + _names(snapshot, "unfinished") == [
        "A1_0000",
        "A1_0001",
        "A2_0000",
    ]
    assert snapshot.detected == 0
    assert snapshot.message == "no model at the weights folder; put the file there"
    assert any("the model cannot be used" in r.getMessage() for r in caplog.records)
    assert live.wait_ended(5.0)


def test_every_frame_of_a_model_that_cannot_be_resolved_is_missed_no_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The frames wait for the model, then each is missed ``no-model``: none is left ``unfinished``."""
    plan = _plan()
    resolving = threading.Event()
    release = threading.Event()

    def slow_refusal(*args: object, **kwargs: object) -> ResolvedModel:
        resolving.set()
        release.wait(10.0)
        raise ModelError("torch is not installed")

    monkeypatch.setattr(plugin_mod, "load_model", slow_refusal)
    live = _live(tmp_path, plan).start()
    assert resolving.wait(5.0)
    _put_all(live, plan)
    assert live.snapshot().state == "starting"
    release.set()

    snapshot = live.finish(timeout_s=PATIENCE_S)

    assert _names(snapshot, "no-model") == [f.name for f in plan.fields]
    assert snapshot.state == "finished"
    assert snapshot.message == "torch is not installed"
    assert [r.missed for r in _records(tmp_path)] == ["no-model"] * 4
    assert live.wait_ended(5.0)


def test_an_undeclared_label_is_a_miss_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan()
    alien = Detection(1.0, 2.0, 3.0, 4.0, "alien", 0.9)
    _install(monkeypatch, StubDetector({0: [alien]}))
    live = _live(tmp_path, plan).start()

    _put_all(live, plan, 1)
    snapshot = live.finish(timeout_s=PATIENCE_S)

    (miss,) = snapshot.missed
    assert (miss.frame, miss.kind) == ("A1_0000", "label")
    assert "'alien'" in miss.message
    assert snapshot.detected == 0
    assert live.wait_ended(5.0)


def test_the_detector_is_given_a_read_only_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan()

    class Writer:
        classes = ("single", "doublet", "debris")
        device = "cpu"

        def detect(self, frame: Any) -> list[Detection]:
            frame[0, 0] = 99
            return []

    _install(monkeypatch, Writer())
    live = _live(tmp_path, plan).start()
    pixels = np.full(SHAPE, 7, dtype=np.uint16)

    live.put(_shown(plan, 0, image=pixels))
    snapshot = live.finish(timeout_s=PATIENCE_S)

    (miss,) = snapshot.missed
    assert (miss.frame, miss.kind) == ("A1_0000", "failed")
    assert miss.message.startswith("ValueError: assignment destination is read-only")
    assert int(pixels[0, 0]) == 7  # the scan's array is as it was handed
    assert pixels.flags.writeable
    assert live.wait_ended(5.0)


def test_a_store_that_cannot_be_written_fails_the_detection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    plan = _plan()
    (tmp_path / "cells").mkdir()
    (tmp_path / "cells" / "live").write_text("a file where the folder should be")
    stub = StubDetector(SCRIPT)
    _install(monkeypatch, stub)
    live = _live(tmp_path, plan).start()

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        _put_all(live, plan)
        snapshot = live.finish(timeout_s=PATIENCE_S)

    assert stub.seen == []  # a worker that cannot keep what it finds does not look
    assert _names(snapshot, "store") == [f.name for f in plan.fields]
    assert snapshot.message.startswith("cannot write cells/live/")
    assert snapshot.message.endswith(": cells detects the frames after the scan")
    assert str(tmp_path) not in snapshot.message
    said = [
        r
        for r in caplog.records
        if r.getMessage().startswith("cells during the scan: cannot write")
    ]
    assert len(said) == 1
    assert snapshot.detected == 0
    assert live.wait_ended(5.0)


def test_a_store_that_fails_while_writing_misses_that_frame_and_the_later_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The disk fills up in the middle of the scan: the frames before it are kept, the rest are `cells`'."""
    plan = _plan()
    stub = StubDetector(SCRIPT)
    _install(monkeypatch, stub)
    real = live_mod.encode_record
    written: list[str] = []

    def disk_full_on_the_third(record: LiveRecord) -> str:
        if len(written) == 2:
            raise OSError(28, "No space left on device")
        written.append(record.frame)
        return real(record)

    monkeypatch.setattr(live_mod, "encode_record", disk_full_on_the_third)
    live = _live(tmp_path, plan).start()

    _put_all(live, plan)
    snapshot = live.finish(timeout_s=PATIENCE_S)

    assert snapshot.detected == 2
    assert _names(snapshot, "store") == ["A2_0000", "A2_0001"]
    assert "No space left on device" in snapshot.message
    assert [r.frame for r in _records(tmp_path)] == ["A1_0000", "A1_0001"]
    assert live.wait_ended(5.0)


# ---------------------------------------------------------------------- the backlog


def test_a_frame_past_the_backlog_bound_is_missed_full_without_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow model makes ``full`` the branch most of a long scan's ``put`` calls take (FM-318).

    The real model is 0.5 to 0.8 s a frame against a frame every 30 ms, so the backlog
    is at its bound for most of a long scan, and no other test of the thread of a step
    gets there. The puts past the bound run on a thread of their own with a deadline, not
    a measured duration (FM-44): 21 of them at 0.5 s each are 10 s, so a sleep in the
    branch is still running at the deadline; a step of the worker's moved into it runs on
    that thread, which the spies name. The spies are read before ``finish()``, which
    encodes the lines on its caller's thread.
    """
    plan = _plan(fields_per_well=12)
    gate = _Gate()
    ran_on: dict[str, list[str]] = {}
    for step in ("frame_digest", "encode_record"):
        _spy(monkeypatch, step, ran_on)
    _install(monkeypatch, StubDetector(SCRIPT, on_frame=gate))
    one_frame = int(np.zeros(SHAPE, dtype=np.uint16).nbytes)
    monkeypatch.setattr(live_mod, "LIVE_MAX_BACKLOG_BYTES", 2 * one_frame)
    live = _live(tmp_path, plan).start()
    live.put(_shown(plan, 0))
    assert gate.entered.wait(5.0)  # frame 0 is in flight, the backlog is empty
    # A wait for room of one slice would fit in the deadline below, so the condition's
    # own wait is counted: the worker is held in the gate and finish() is not called
    # yet, so only a put can call it.
    waited: list[float | None] = []
    real_wait = live._wake.wait

    def counted_wait(timeout: float | None = None) -> bool:
        waited.append(timeout)
        return real_wait(timeout)

    monkeypatch.setattr(live._wake, "wait", counted_wait)

    def put_the_other_frames() -> None:
        for position in range(1, len(plan.fields)):
            live.put(_shown(plan, position))

    scan = threading.Thread(target=put_the_other_frames, name="the-scan", daemon=True)
    scan.start()
    scan.join(5.0)
    if scan.is_alive():
        gate.release.set()
        scan.join(5.0)
        live.finish(timeout_s=0.0)
        pytest.fail("a put past the backlog's bound waited")
    snapshot = live.snapshot()

    # Frames 1 and 2 fit in the bound; every one after them is past it.
    past = [field.name for field in plan.fields[3:]]
    assert _names(snapshot, "full") == past
    assert (snapshot.handed, snapshot.waiting) == (24, 3)
    assert snapshot.missed[0].message.startswith("the backlog held 2 frames (")
    assert snapshot.missed[0].message.endswith(" MiB) waiting for the detector")
    assert waited == []
    # The worker's digest of the frame in flight and nothing else: no hash and no
    # encoding on the scan's thread.
    assert ran_on == {"frame_digest": ["smc-live-cells"]}
    live.finish(timeout_s=0.0)
    # The worker never got to the lines of the frames `put` missed: `finish` wrote them.
    assert [r.frame for r in _records(tmp_path) if r.missed == "full"] == past
    _end(live, gate.release)


def test_the_frames_held_are_detected_and_the_full_ones_get_their_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan(fields_per_well=3)
    gate = _Gate()
    stub = StubDetector(SCRIPT, on_frame=gate)
    _install(monkeypatch, stub)
    one_frame = int(np.zeros(SHAPE, dtype=np.uint16).nbytes)
    monkeypatch.setattr(live_mod, "LIVE_MAX_BACKLOG_BYTES", 2 * one_frame)
    live = _live(tmp_path, plan).start()
    live.put(_shown(plan, 0))
    assert gate.entered.wait(5.0)
    for position in range(1, 5):
        live.put(_shown(plan, position))
    gate.release.set()

    snapshot = live.finish(timeout_s=PATIENCE_S)

    assert stub.seen == [0, 1, 2]
    assert snapshot.detected == 3
    assert _names(snapshot, "full") == ["A2_0000", "A2_0001"]
    by_frame = {r.frame: r for r in _records(tmp_path)}
    assert by_frame["A2_0000"].missed == "full"
    assert by_frame["A2_0000"].digest is None  # the scan's thread hashed nothing
    assert live.wait_ended(5.0)


# ---------------------------------------------------------------------- finish()


def test_finish_waits_for_the_backlog_and_returns_the_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan()
    gate = _Gate()
    _install(monkeypatch, StubDetector(SCRIPT, on_frame=gate))
    live = _live(tmp_path, plan).start()
    _put_all(live, plan)
    assert gate.entered.wait(5.0)
    releaser = threading.Timer(0.3, gate.release.set)
    releaser.start()

    snapshot = live.finish(timeout_s=PATIENCE_S)  # it waits for the backlog

    releaser.join()
    assert (snapshot.detected, snapshot.waiting, snapshot.missed) == (4, 0, ())
    assert snapshot.cells == 4  # one, one, two and none: no two boxes overlap
    times = [r.seconds for r in _records(tmp_path) if r.seconds is not None]
    assert len(times) == 4
    assert snapshot.seconds_per_frame == pytest.approx(sum(times) / 4)
    assert snapshot.seconds_per_frame > 0.0  # the call waited for the gate
    assert live.wait_ended(5.0)


def test_finish_at_its_timeout_names_the_frames_not_done_unfinished(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    plan = _plan()
    gate = _Gate()
    _install(monkeypatch, StubDetector(SCRIPT, on_frame=gate))
    live = _live(tmp_path, plan).start()
    _put_all(live, plan)
    assert gate.entered.wait(5.0)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        snapshot = live.finish(timeout_s=0.3)

    assert [(m.frame, m.kind) for m in snapshot.missed] == [
        ("A1_0001", "unfinished"),
        ("A2_0000", "unfinished"),
        ("A2_0001", "unfinished"),
        ("A1_0000", "unfinished"),  # the one in flight comes last
    ]
    assert all(
        m.message
        == "not detected when the detection was finished, 0.3 s after the scan"
        for m in snapshot.missed
    )
    assert (snapshot.state, snapshot.waiting, snapshot.detected) == ("finished", 0, 0)
    assert [r.missed for r in _records(tmp_path)] == ["unfinished"] * 4
    (line,) = [r for r in caplog.records if r.getMessage().startswith("cells during")]
    assert line.levelno == logging.WARNING
    assert line.getMessage() == (
        "cells during the scan: 0 of 4 frames detected, 0 cells; missed 4: "
        "unfinished 4 (the first A1_0001: not detected when the detection was "
        "finished, 0.3 s after the scan)"
    )
    _end(live, gate.release)


def test_finish_at_a_stop_names_the_frames_not_done(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan()
    gate = _Gate()
    _install(monkeypatch, StubDetector(SCRIPT, on_frame=gate))
    live = _live(tmp_path, plan).start()
    _put_all(live, plan)
    assert gate.entered.wait(5.0)
    stop = threading.Event()
    stop.set()

    snapshot = live.finish(stop=stop)

    assert len(snapshot.missed) == 4
    assert {m.message for m in snapshot.missed} == {
        "not detected when the detection was finished: stopped"
    }
    _end(live, gate.release)


def test_finish_says_in_one_info_line_when_nothing_was_missed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    plan = _plan()
    _install(monkeypatch, StubDetector(SCRIPT))
    live = _live(tmp_path, plan).start()
    _put_all(live, plan)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        live.finish(timeout_s=PATIENCE_S)

    (line,) = [r for r in caplog.records if r.getMessage().startswith("cells during")]
    assert line.levelno == logging.INFO
    assert line.getMessage() == "cells during the scan: 4 of 4 frames detected, 4 cells"
    assert live.wait_ended(5.0)


def test_nothing_is_written_to_the_store_after_finish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan()
    gate = _Gate()
    _install(monkeypatch, StubDetector(SCRIPT, on_frame=gate))
    live = _live(tmp_path, plan).start()
    _put_all(live, plan, 2)
    assert gate.entered.wait(5.0)
    snapshot = live.finish(timeout_s=0.2)
    before = [p.read_bytes() for p in sorted((tmp_path / LIVE_FOLDER).glob("*.jsonl"))]

    gate.release.set()  # the blocked call comes back after finish()
    assert live.wait_ended(5.0)

    after = [p.read_bytes() for p in sorted((tmp_path / LIVE_FOLDER).glob("*.jsonl"))]
    assert after == before
    assert live.snapshot() == snapshot
    assert snapshot.detected == 0
    assert [r.missed for r in _records(tmp_path)] == ["unfinished", "unfinished"]


def test_a_second_finish_returns_the_same_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan()
    _install(monkeypatch, StubDetector(SCRIPT))
    live = _live(tmp_path, plan).start()
    _put_all(live, plan)

    first = live.finish(timeout_s=PATIENCE_S)
    second = live.finish(timeout_s=0.0)

    assert second is first
    assert live.wait_ended(5.0)


def test_a_frame_handed_after_finish_is_ignored_and_warned_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    plan = _plan()
    stub = StubDetector(SCRIPT)
    _install(monkeypatch, stub)
    live = _live(tmp_path, plan).start()
    live.put(_shown(plan, 0))
    finished = live.finish(timeout_s=PATIENCE_S)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        live.put(_shown(plan, 1))
        live.put(_shown(plan, 2))

    assert live.snapshot() == finished
    assert stub.seen == [0]
    late = [
        r
        for r in caplog.records
        if "after the detection was finished" in r.getMessage()
    ]
    assert len(late) == 1
    assert "A1_0001" in late[0].getMessage()
    assert live.wait_ended(5.0)


def test_finish_without_a_worker_names_every_frame_and_does_not_hang(
    tmp_path: Path,
) -> None:
    plan = _plan()
    live = _live(tmp_path, plan)  # never started
    _put_all(live, plan, 2)

    snapshot = live.finish(timeout_s=PATIENCE_S)

    assert _names(snapshot, "unfinished") == ["A1_0000", "A1_0001"]
    # It ended because nobody was there to wait for, not because the bound ran out.
    assert {m.message for m in snapshot.missed} == {
        "not detected when the detection was finished"
    }
    assert live.wait_ended(0.0)


@pytest.mark.parametrize("bad", [-1.0, float("nan"), float("inf")])
def test_finish_refuses_a_timeout_that_is_negative_or_not_finite(
    tmp_path: Path, bad: float
) -> None:
    live = _live(tmp_path, _plan())

    with pytest.raises(ValueError, match="timeout_s"):
        live.finish(timeout_s=bad)


def test_start_twice_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(monkeypatch, StubDetector(SCRIPT))
    live = _live(tmp_path, _plan()).start()

    with pytest.raises(RuntimeError, match="started already"):
        live.start()

    live.finish(timeout_s=PATIENCE_S)
    assert live.wait_ended(5.0)


# ---------------------------------------------------------------------- the cells


def test_cells_since_gives_the_new_cells_in_stage_um(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan()
    gate = _Gate()

    def second_frame_waits(key: int) -> None:
        if key == 1:
            gate(key)

    _install(monkeypatch, StubDetector(SCRIPT, on_frame=second_frame_waits))
    live = _live(tmp_path, plan).start()
    _put_all(live, plan, 3)
    assert gate.entered.wait(
        5.0
    )  # frame 0 is detected and committed; frame 1 is in flight

    # The line of frame 0 is on disk already, with the store still open: it was flushed.
    assert [r.frame for r in _records(tmp_path)] == ["A1_0000"]
    first, index = live.cells_since(0)

    # SINGLE: box centre (row 30, col 70) of a 60 x 80 frame at 0.5 um, taken at
    # (1000, -500): x = 1000 + 0.5 * (70 - 39.5), y = -500 - 0.5 * (30 - 29.5).
    assert index == 1
    (cell,) = first
    assert (cell.well, cell.label, cell.frame) == ("A1", "single", 0)
    assert (cell.x_um, cell.y_um) == pytest.approx((1015.25, -500.25))
    assert cell.box_px == (25.0, 65.0, 35.0, 75.0)
    gate.release.set()
    live.finish(timeout_s=PATIENCE_S)
    rest, end = live.cells_since(index)
    assert end == 3
    # DOUBLET of frame 1 (x 1030), then SINGLE and DOUBLET of frame 2 (x 10000, A2).
    assert [(c.well, c.label, c.frame) for c in rest] == [
        ("A1", "doublet", 1),
        ("A2", "single", 2),
        ("A2", "doublet", 2),
    ]
    assert live.cells_since(end) == ((), 3)
    assert live.wait_ended(5.0)


def test_the_cells_of_a_frame_are_suppressed_within_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The model's per-class NMS can return one object as a single and a doublet: one cell stays."""
    plan = _plan()
    single = Detection(25.0, 15.0, 35.0, 25.0, "single", 0.6)
    doublet = Detection(25.0, 16.0, 35.0, 26.0, "doublet", 0.9)
    _install(monkeypatch, StubDetector({0: [single, doublet]}))
    live = _live(tmp_path, plan).start()

    _put_all(live, plan, 1)
    snapshot = live.finish(timeout_s=PATIENCE_S)

    assert snapshot.cells == 1
    (cell,), _ = live.cells_since(0)
    assert cell.label == "doublet"
    # The line holds the detector's output as it came, nothing suppressed.
    (record,) = _records(tmp_path)
    assert record.detections is not None
    assert len(record.detections) == 2
    assert live.wait_ended(5.0)


def test_the_line_of_a_hit_is_what_cells_reads_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan()
    stub = StubDetector(SCRIPT, device="cuda")
    _install(monkeypatch, stub)
    live = _live(tmp_path, plan, score_threshold=0.6).start()

    _put_all(live, plan)
    snapshot = live.finish(timeout_s=PATIENCE_S)

    card = model_card(DEFAULT_MODEL_NAME)
    resolved = stub_model(
        stub,
        name=card.name,
        preprocessing=ModelPreprocessing(percentiles=(0.5, 99.5), model_um_per_px=None),
    )
    index = read_live(
        tmp_path,
        identity=resolved.identity,
        score_threshold=0.6,
        classes=("single", "doublet", "debris"),
    )
    digest = frame_digest(np.full(SHAPE, 2, dtype=np.uint16))
    assert set(index.hits) == {
        frame_digest(np.full(SHAPE, k, dtype=np.uint16)) for k in range(4)
    }
    hit = index.hits[digest]
    assert hit.frame == "A2_0000"
    assert hit.detections == (SINGLE, DOUBLET)
    assert (hit.runs_on, hit.device) == ("local:cuda", "cuda")
    assert hit.seconds >= 0.0
    assert (snapshot.model, snapshot.runs_on, snapshot.device) == (
        "cell-classes-v2",
        "local:cuda",
        "cuda",
    )
    # Another threshold is another answer: nothing of it is read.
    other = read_live(
        tmp_path,
        identity=resolved.identity,
        score_threshold=0.5,
        classes=("single", "doublet", "debris"),
    )
    assert dict(other.hits) == {}
    assert live.wait_ended(5.0)


# ------------------------------------------------------------------ a served model

CARD = model_card(DEFAULT_MODEL_NAME)
HOST = "gpu-box.lab.test"
PORT = "48151"
CHECK_OK = "model server: cell-classes-v2 is served on cuda, identity b1160edae7dd+2df8feb4070d"


def _server(
    stub: StubDetector | None = None,
) -> FakeModelServer:
    model = stub_model(
        stub or StubDetector(SCRIPT, device="cuda"),
        name=CARD.name,
        weights_sha256=CARD.weights_sha256,
        preprocessing=CARD.preprocessing,
    )
    return FakeModelServer({CARD.name: model}, address=f"http://{HOST}:{PORT}")


def _served(tmp_path: Path, plan: ScanPlanResult) -> LiveCells:
    return _live(tmp_path, plan, device="auto")


def test_a_served_models_check_is_the_message(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    plan = _plan()
    fake = _server()
    fake.install(monkeypatch)
    entered, release = threading.Event(), threading.Event()

    def hold_the_first_call(call: ServedCall) -> None:
        if call.path == "/detect/process":
            entered.set()
            release.wait(10.0)

    fake.on_call = hold_the_first_call
    live = _served(tmp_path, plan)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        live.start()
        live.put(_shown(plan, 0))
        assert entered.wait(5.0)
        running = live.snapshot()
        release.set()
        snapshot = live.finish(timeout_s=PATIENCE_S)

    assert running.state == "running"
    assert running.message == CHECK_OK
    assert (running.model, running.runs_on, running.device) == (
        "cell-classes-v2",
        "served",
        "cuda",
    )
    checks = [
        r for r in caplog.records if r.name == LOGGER and r.getMessage() == CHECK_OK
    ]
    assert [r.levelno for r in checks] == [logging.INFO]
    assert snapshot.detected == 1
    assert live.wait_ended(5.0)


def test_a_server_that_does_not_answer_is_missed_unreachable_and_stopped_after_three(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    plan = _plan(fields_per_well=3)
    fake = _server()
    fake.absent = True
    fake.install(monkeypatch)
    live = _served(tmp_path, plan)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        live.start()
        _put_all(live, plan)
        snapshot = live.finish(timeout_s=PATIENCE_S)

    assert _names(snapshot, "unreachable") == ["A1_0000", "A1_0001", "A1_0002"]
    assert _names(snapshot, "stopped") == ["A2_0000", "A2_0001", "A2_0002"]
    assert fake.calls == []  # the server never saw a call
    # The worker's own line of the check, said as `cells` says it: a WARNING when it is not ok
    # (the served client logs the same text on its own logger).
    check = [
        r
        for r in caplog.records
        if r.name == LOGGER and r.getMessage().startswith("model server: ")
    ]
    assert [r.levelno for r in check] == [logging.WARNING]
    assert "does not answer" in check[0].getMessage()
    assert "does not answer" in snapshot.missed[0].message
    assert live.wait_ended(5.0)


def test_the_check_of_a_server_that_does_not_answer_is_the_running_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two frames: no stop, so that the message after ``finish`` is still the check's."""
    plan = _plan()
    fake = _server()
    fake.absent = True
    fake.install(monkeypatch)
    live = _served(tmp_path, plan).start()

    _put_all(live, plan, 2)
    snapshot = live.finish(timeout_s=PATIENCE_S)

    assert "does not answer" in snapshot.message
    assert _names(snapshot, "unreachable") == ["A1_0000", "A1_0001"]
    assert snapshot.state == "finished"
    assert live.wait_ended(5.0)


def test_a_line_holds_no_server_address(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The store and the snapshot are kept in a run folder that is attached to issues (FM-50)."""
    plan = _plan(fields_per_well=3)
    fake = _server()
    fake.absent = True
    fake.install(monkeypatch)
    live = _served(tmp_path, plan).start()

    _put_all(live, plan)
    snapshot = live.finish(timeout_s=PATIENCE_S)

    stores = sorted((tmp_path / LIVE_FOLDER).glob("*.jsonl"))
    assert stores
    for path in stores:
        data = path.read_bytes()
        assert data
        assert HOST.encode() not in data
        assert PORT.encode() not in data
    text = " ".join([snapshot.message, *(m.message for m in snapshot.missed)])
    assert HOST not in text
    assert PORT not in text
    assert live.wait_ended(5.0)


def test_a_served_run_gives_the_hits_the_server_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan()
    fake = _server()
    fake.install(monkeypatch)
    live = _served(tmp_path, plan).start()

    _put_all(live, plan)
    snapshot = live.finish(timeout_s=PATIENCE_S)

    assert snapshot.detected == 4
    assert {r.runs_on for r in _records(tmp_path)} == {"served"}
    assert len([c for c in fake.calls if c.path == "/detect/process"]) == 4
    assert live.wait_ended(5.0)


# ----------------------------------- found by the adversarial review of #635


ALIEN = Detection(1.0, 2.0, 3.0, 4.0, "alien", 0.9)


def _raising(error: BaseException) -> Callable[[int], None]:
    def raise_it(key: int) -> None:
        raise error

    return raise_it


@pytest.mark.parametrize(
    "kind",
    [
        "unreachable",
        "timeout",
        "error",
        "identity",
        "malformed",
        "failed",
        "label",
    ],
)
def test_every_kind_of_failed_call_counts_toward_the_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """A model that raises on every frame, or a server that times out on each, is called three times."""
    plan = _plan(fields_per_well=3)
    stub: StubDetector
    if kind == "error":
        stub = StubDetector(SCRIPT, on_frame=_raising(ModelError("no")))
    elif kind == "failed":
        stub = StubDetector(SCRIPT, on_frame=_raising(RuntimeError("no")))
    elif kind == "label":
        stub = StubDetector(default=[ALIEN])
    else:
        stub = StubDetector(SCRIPT, on_frame=_raising(ServedError(kind, "no")))  # type: ignore[arg-type]
    _install(monkeypatch, stub)
    live = _live(tmp_path, plan).start()

    _put_all(live, plan)
    snapshot = live.finish(timeout_s=PATIENCE_S)

    assert len(stub.seen) == 3, kind  # the stop kept the other three frames from it
    assert [m.kind for m in snapshot.missed] == [kind] * 3 + ["stopped"] * 3
    assert live.wait_ended(5.0)


def test_the_state_is_stopped_after_the_failures_in_a_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan(fields_per_well=3)
    _install(monkeypatch, StubDetector(SCRIPT, on_frame=_raising(ModelError("no"))))
    live = _live(tmp_path, plan).start()

    with _watching("stopped after 3 failures") as said:
        _put_all(live, plan, 3)
        assert said.wait(5.0)
    running = live.snapshot()
    live.finish(timeout_s=PATIENCE_S)

    assert running.state == "stopped"
    assert running.message.startswith("the detection stopped after 3 failures in a row")
    assert live.wait_ended(5.0)


def test_the_state_is_failed_when_the_model_cannot_be_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*args: object, **kwargs: object) -> ResolvedModel:
        raise ModelError("torch is not installed")

    monkeypatch.setattr(plugin_mod, "load_model", refuse)
    live = _live(tmp_path, _plan())

    with _watching("the model cannot be used") as said:
        live.start()
        assert said.wait(5.0)
    failed = live.snapshot()
    live.finish(timeout_s=PATIENCE_S)

    assert (failed.state, failed.message) == ("failed", "torch is not installed")
    assert live.wait_ended(5.0)


def test_the_state_is_failed_when_the_store_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan()
    (tmp_path / "cells").mkdir()
    (tmp_path / "cells" / "live").write_text("a file where the folder should be")
    _install(monkeypatch, StubDetector(SCRIPT))
    live = _live(tmp_path, plan).start()

    with _watching("cannot write") as said:
        _put_all(live, plan, 1)
        assert said.wait(5.0)
    failed = live.snapshot()
    live.finish(timeout_s=PATIENCE_S)

    assert failed.state == "failed"
    assert failed.message.startswith("cannot write cells/live/")
    assert live.wait_ended(5.0)


def test_the_worker_resolves_the_model_for_the_plans_frames_and_the_params(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The identity of a model does not say what size of frame it was made for: the call does."""
    plan = _plan()
    calls = _install(monkeypatch, StubDetector(SCRIPT))
    live = _live(tmp_path, plan, score_threshold=0.8).start()
    _put_all(live, plan, 1)  # `finish` waits for it, so the model is resolved by then

    live.finish(timeout_s=PATIENCE_S)

    assert calls == [
        {
            "frame_shape_px": SHAPE,
            "frame_um_per_px": 0.5,
            "device": "cpu",
            "threshold": 0.8,
        }
    ]
    assert live.wait_ended(5.0)


def test_the_worker_suppresses_with_the_stages_max_overlap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two boxes sharing 0.8 of the smaller one are one object at the default 0.7, two at 0.9."""
    plan = _plan()
    single = Detection(25.0, 15.0, 35.0, 25.0, "single", 0.6)
    doublet = Detection(25.0, 17.0, 35.0, 27.0, "doublet", 0.9)
    _install(monkeypatch, StubDetector({0: [single, doublet]}))
    default = _live(tmp_path / "default", plan).start()
    default.put(_shown(plan, 0))
    default_snapshot = default.finish(timeout_s=PATIENCE_S)
    _install(monkeypatch, StubDetector({0: [single, doublet]}))
    lax = _live(tmp_path / "lax", plan, max_overlap=0.9).start()
    lax.put(_shown(plan, 0))

    lax_snapshot = lax.finish(timeout_s=PATIENCE_S)

    assert default_snapshot.cells == 1
    assert lax_snapshot.cells == 2
    assert default.wait_ended(5.0)
    assert lax.wait_ended(5.0)


def test_a_second_finish_with_a_stop_is_not_queued_behind_a_first_that_waits_for_ever(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A STOP pressed while ``finish()`` waits without a limit must be heard (the page's, #716)."""
    plan = _plan()
    gate = _Gate()
    _install(monkeypatch, StubDetector(SCRIPT, on_frame=gate))
    live = _live(tmp_path, plan).start()
    _put_all(live, plan)
    assert gate.entered.wait(5.0)
    first: list[LiveSnapshot] = []
    waiting = threading.Thread(target=lambda: first.append(live.finish()), daemon=True)
    waiting.start()
    stop = threading.Event()
    stop.set()

    second = live.finish(stop=stop)

    assert {m.message for m in second.missed} == {
        "not detected when the detection was finished: stopped"
    }
    gate.release.set()
    waiting.join(5.0)
    assert not waiting.is_alive()
    assert first == [second]  # the first caller gets the snapshot that was fixed
    assert live.wait_ended(5.0)


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_detector_that_ends_the_thread_is_not_left_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``SystemExit`` of a library is no ``Exception``: the thread ends, and the state says so."""
    plan = _plan()
    _install(monkeypatch, StubDetector(SCRIPT, on_frame=_raising(SystemExit(3))))
    live = _live(tmp_path, plan).start()

    _put_all(live, plan)
    assert live.wait_ended(5.0)  # the thread is gone
    ended = live.snapshot()
    final = live.finish(timeout_s=PATIENCE_S)

    assert ended.state == "failed"
    assert ended.message == (
        "the detection ended on SystemExit: cells detects the frames after the scan"
    )
    assert sorted(_names(final, "unfinished")) == [f.name for f in plan.fields]


def test_a_finished_worker_lets_go_of_its_detector(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A page keeps the finished ``LiveCells`` for its snapshot: a model's weights must not stay with it."""
    plan = _plan()
    made: list[weakref.ref[StubDetector]] = []

    def fake(card: ModelCard, **kwargs: Any) -> ResolvedModel:
        detector = StubDetector(SCRIPT)
        made.append(weakref.ref(detector))
        return stub_model(
            detector, name=card.name, preprocessing=kwargs["preprocessing"]
        )

    monkeypatch.setattr(plugin_mod, "load_model", fake)
    live = _live(tmp_path, plan).start()
    _put_all(live, plan)

    live.finish(timeout_s=PATIENCE_S)
    assert live.wait_ended(5.0)
    gc.collect()

    assert len(made) == 1
    assert made[0]() is None


def test_a_store_refused_to_an_open_once_is_still_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Windows an antivirus or a sync agent can hold a new file for a moment (FM-24)."""
    plan = _plan()
    _install(monkeypatch, StubDetector(SCRIPT))
    real = Path.open
    refused: list[str] = []

    def locked_once(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self.suffix == ".jsonl" and not refused:
            refused.append(self.name)
            raise PermissionError(13, "in use")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", locked_once)
    monkeypatch.setattr("smc.run.files._LOCK_WAIT_S", 0.0)
    live = _live(tmp_path, plan).start()

    _put_all(live, plan)
    snapshot = live.finish(timeout_s=PATIENCE_S)

    assert refused
    assert (snapshot.detected, snapshot.missed) == (4, ())
    assert [r.frame for r in _records(tmp_path)] == [f.name for f in plan.fields]
    assert live.wait_ended(5.0)
