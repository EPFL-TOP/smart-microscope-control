"""``LiveCells`` detects a scan's frames as the scan hands them, beside it, and stores what it finds (inference.md §10.5).

Today ``cells`` runs after the scan, over every frame: 15 to 25 minutes for a well at
the 40x. Here a worker thread beside the scan detects each frame once it is written,
so that the stage that follows has most of its work done. The worker is a callable for
``run_plugin(..., on_frame=)`` (m3 §25): the scan does not change, and a scan run
without it is the scan of today. The decisions that keep it from costing the scan
anything or from faking a result:

* **The scan never waits.** ``put`` runs on the scan's thread and does O(1) work under
  one lock: no digest, no copy, no file, no model (FM-70). Frames wait in a backlog held
  in memory and bounded in bytes; a frame past the bound is named missed, not held.
* **A failure is a finding and never ends the scan** (ADR-0011). A frame whose call
  fails is named missed with its kind and the next one is tried; after a few failures
  in a row the worker stops calling, so that a server that does not answer is not paid
  a timeout on every frame. ``cells`` detects, after the scan, every frame that has no
  line in the store.
* **No line is written after ``finish()``.** ``finish`` and the worker's commits meet
  on ``_write_lock``: a call that comes back late finds the worker closed and drops
  its answer, so that a snapshot a page has shown never changes under it and a stage
  that has read the store is never contradicted by a line that arrives later.
* **What is kept of a failure is its text** (FM-98): a miss holds the kind and the
  message, never the exception, whose traceback would keep a frame's pixels alive.

The store and the digest that key it are ``store.py``'s; the model is ``resolve_model``'s,
so a worker and the stage that reads its lines resolve it by one rule.

Two locks, always taken in this order. ``_lock`` guards the backlog and the counts and
is the only one ``put`` takes: it is held for appends and reads, never across a call, a
digest, a file write or a log line. ``_write_lock`` guards the store and the ``_closed``
flag, is held across a file write, and is taken by the worker's commits and by
``finish`` only.
"""

from __future__ import annotations

import contextlib
import logging
import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Literal

import numpy as np

from smc.inference.detector import Detection, Detector
from smc.inference.errors import ModelError
from smc.inference.served import ServedDetector, ServedError
from smc.plugins.api import ShownFrame
from smc.plugins.cells.algorithm import suppress_in_frame, to_cells
from smc.plugins.cells.plugin import CellsParams, resolve_model
from smc.plugins.cells.store import (
    LIVE_FOLDER,
    LiveMissKind,
    LiveRecord,
    encode_record,
    frame_digest,
)
from smc.plugins.errors import PluginRunError
from smc.plugins.slots import Cell, PlannedField, ScanFrame, ScanPlanResult
from smc.run.files import new_token, relative_to_run, retry_on_permission_error

__all__ = [
    "LIVE_MAX_BACKLOG_BYTES",
    "LIVE_MAX_FAILED_IN_ROW",
    "LiveCells",
    "LiveMiss",
    "LiveSnapshot",
]

#: Assumed: 256 MiB of frames waiting is 64 Prime 95B frames, minutes of a 40x scan. A
#: module attribute, read at each ``put``, so that a test sets a bound of its own.
LIVE_MAX_BACKLOG_BYTES = 256 * 1024 * 1024
#: ADR-0011's "a few failures in a row": chosen, not measured. Read when a failure is
#: counted, so that a test can set it.
LIVE_MAX_FAILED_IN_ROW = 3

#: The plugin's own logger, so that a line of the worker sits with the stage's.
log = logging.getLogger("smc.plugins.cells")

#: The kinds of a call that failed: each counts toward the stop after failures in a row.
_CALL_FAILURES = frozenset(
    {"unreachable", "timeout", "error", "identity", "malformed", "failed", "label"}
)
_MIB = 1024 * 1024
#: ``finish()`` looks at its timeout and at ``stop`` at least this often, in seconds.
_SLICE_S = 0.1

LiveState = Literal["starting", "running", "stopped", "failed", "finished"]


@dataclass(frozen=True, slots=True)
class LiveMiss:
    """A frame the worker did not detect: its name, why (a kind), and the diagnosis."""

    frame: str
    kind: LiveMissKind
    message: str


@dataclass(frozen=True, slots=True)
class LiveSnapshot:
    """What the worker has done so far, for a page's counts and a test.

    ``handed`` counts the frames of the plan that were handed to it; ``detected`` those
    that have a line with detections, ``cells`` the cells of those after the
    suppression within a frame (not merged across fields), and ``waiting`` the backlog
    plus the frame being detected. ``seconds_per_frame`` is the mean of the detected
    frames' times, ``None`` until one is. ``model``, ``runs_on`` and ``device`` are
    ``None`` until the model is resolved.
    """

    state: LiveState
    message: str
    handed: int
    detected: int
    cells: int
    waiting: int
    missed: tuple[LiveMiss, ...]
    seconds_per_frame: float | None
    model: str | None
    runs_on: str | None
    device: str | None


@dataclass(frozen=True, slots=True)
class _Item:
    """A frame waiting: what the scan handed, the planned field it is, where it was taken and its size."""

    shown: ShownFrame
    field: PlannedField
    xy_um: tuple[float, float]
    nbytes: int


@dataclass(frozen=True, slots=True)
class _Hit:
    """What a call found, ready to be written and counted."""

    detections: tuple[Detection, ...]
    digest: str
    seconds: float
    cells: tuple[Cell, ...]


@dataclass(frozen=True, slots=True)
class _Miss:
    """Why a frame has no detections: a kind, a text, and the digest when it was computed."""

    kind: LiveMissKind
    message: str
    digest: str | None = None


class LiveCells:
    """Detects a scan's frames as the scan hands them, beside it, and stores what it finds.

    Built by whoever runs the scan (the page, a test, a script) from the scan plan and
    the ``CellsParams`` the ``cells`` stage will run with, so that the identity and the
    threshold a line carries are the ones the stage compares. ``put`` is the ``on_frame``
    of ``run_plugin``; when the scan's stage has ended its caller runs ``finish()``, then
    ``cells``. Nothing is written until the worker has a line to write, and the store is
    ``cells/live/<token>.jsonl`` of the run folder.

    ``finish()`` is what closes the store, so its caller runs it on every path, in a
    ``finally`` around the scan: a scan that raised or was stopped included. A store left
    open keeps its file held for the life of the process, and Windows will not delete or
    move a run folder that holds one.
    """

    def __init__(
        self, run_dir: Path, plan: ScanPlanResult, params: CellsParams
    ) -> None:
        self._run_dir = run_dir
        self._fields = {field.name: field for field in plan.fields}
        self._matrix = plan.matrix_um_per_px
        self._shape = plan.image_shape_px
        self._pixel_um = plan.pixel_size_um
        self._params = params
        self._store_path = run_dir / LIVE_FOLDER / f"{new_token()}.jsonl"

        self._lock = threading.Lock()
        self._wake = threading.Condition(self._lock)
        self._write_lock = threading.Lock()
        self._finish_lock = threading.Lock()

        # Guarded by ``_lock``.
        self._backlog: deque[_Item] = deque()
        self._backlog_bytes = 0
        self._in_flight: _Item | None = None
        self._pending: list[
            LiveRecord
        ] = []  # lines of the frames ``put`` missed (full)
        self._state: LiveState = "starting"
        self._message = ""
        self._handed = 0
        self._detected = 0
        self._cells: list[tuple[Cell, ...]] = []  # one entry a detected frame, in order
        self._seconds_sum = 0.0
        self._missed: list[LiveMiss] = []
        self._model: str | None = None
        self._runs_on: str | None = None
        self._device: str | None = None
        self._failed_in_row = 0
        self._refusal: tuple[LiveMissKind, str] | None = None  # no-model, or stopped
        self._store_error: str | None = None
        self._closing = False
        self._warned_put = False
        self._warned_late = False
        self._thread: threading.Thread | None = None
        # Written with both locks held, so that it may be read under either.
        self._closed = False

        # Set once by the worker's thread before its first frame, then only read.
        self._detector: Detector | None = None
        self._identity = ""
        # Guarded by ``_write_lock``.
        self._store: IO[str] | None = None
        # Guarded by ``_finish_lock``.
        self._final: LiveSnapshot | None = None

    # ------------------------------------------------------------------ the scan's side

    def start(self) -> LiveCells:
        """Start the worker thread, ``smc-live-cells``, and return ``self``.

        Raises:
            RuntimeError: It was started already.
        """
        with self._lock:
            if self._thread is not None:
                raise RuntimeError("LiveCells was started already")
            thread = threading.Thread(
                target=self._work, name="smc-live-cells", daemon=True
            )
            self._thread = thread
        thread.start()
        return self

    def put(self, shown: ShownFrame) -> None:
        """Hand a frame the scan has written to the worker: the scan's ``on_frame``. Never raises, never waits.

        A frame that is not the scan's, is not a field of the plan or has no position is
        ignored and counted nowhere; so is every frame after ``finish()``. A frame that
        would pass the backlog's bound is named missed (``full``) and not held. The
        body is in a ``try``: a raise would drop this listener for the rest of the run
        (m3 §25 D3), and a frame it cannot take is the worker's finding, not the scan's.
        """
        try:
            self._put(shown)
        except Exception as exc:
            if not self._warned_put:
                self._warned_put = True
                # Text, never the error (FM-98).
                log.warning(
                    "cells during the scan: a frame could not be taken (%s); the "
                    "frames that follow are still tried",
                    _why(exc),
                )

    def _put(self, shown: ShownFrame) -> None:
        xy = shown.xy_um
        if shown.plugin != "scan" or xy is None:
            return
        field = self._fields.get(shown.label)
        if field is None:
            return
        nbytes = int(shown.image.nbytes)
        late = False
        with self._lock:
            if self._closing:
                late = not self._warned_late
                self._warned_late = True
            else:
                self._handed += 1
                if self._backlog_bytes + nbytes > LIVE_MAX_BACKLOG_BYTES:
                    message = (
                        f"the backlog held {len(self._backlog)} frames "
                        f"({self._backlog_bytes / _MIB:.1f} MiB) waiting for the detector"
                    )
                    self._missed.append(LiveMiss(field.name, "full", message))
                    self._pending.append(
                        LiveRecord(frame=field.name, missed="full", message=message)
                    )
                else:
                    self._backlog.append(_Item(shown, field, xy, nbytes))
                    self._backlog_bytes += nbytes
                self._wake.notify_all()
        if late:
            log.warning(
                "cells during the scan: a frame (%s) was handed after the detection "
                "was finished: it is ignored, and so are the next",
                field.name,
            )

    # -------------------------------------------------------------------- what it did

    def snapshot(self) -> LiveSnapshot:
        """The counts, the misses and the state now."""
        with self._lock:
            return self._snapshot()

    def cells_since(self, index: int) -> tuple[tuple[Cell, ...], int]:
        """The cells of the frames detected from the ``index``-th on, and the index to ask from next time.

        In stage µm, suppressed within their frame and **not merged across fields**: a
        cell two fields saw is there twice until ``cells`` merges it. ``Cell.frame`` is
        the worker's own order of detection, not a position in ``ScanResult.frames``.
        """
        with self._lock:
            new = self._cells[max(index, 0) :]
            return tuple(cell for frame in new for cell in frame), len(self._cells)

    def wait_ended(self, timeout_s: float) -> bool:
        """Wait at most ``timeout_s`` for the thread to end, and say whether it has (a test's check, FM-44)."""
        with self._lock:
            thread = self._thread
        if thread is None:
            return True
        thread.join(timeout_s)
        return not thread.is_alive()

    def finish(
        self,
        *,
        timeout_s: float | None = None,
        stop: threading.Event | None = None,
    ) -> LiveSnapshot:
        """Stop taking frames, wait for the backlog, and name what was not detected; a second call returns the same snapshot.

        Waits in slices of at most 0.1 s until nothing is waiting or in flight, or
        ``timeout_s`` has passed, or ``stop`` is set (the page's STOP). The frames it
        did not reach are missed ``unfinished`` and written to the store when there is
        one; nothing is written afterwards, even when a call in flight comes back, and
        that thread is left to end on its own. It logs one line: INFO when nothing was
        missed, WARNING otherwise.

        Raises:
            ValueError: ``timeout_s`` is negative or not finite.
        """
        if timeout_s is not None and not (
            math.isfinite(timeout_s) and timeout_s >= 0.0
        ):
            raise ValueError(
                f"timeout_s must be finite and 0 or more, got {timeout_s!r}"
            )
        done = self._final_snapshot()
        if done is not None:
            return done
        # Each caller waits on its own timeout and stop: a second caller whose STOP is
        # set must not be queued behind a first whose wait has no end.
        reason = self._wait_for_the_backlog(timeout_s, stop)
        with self._finish_lock:
            done = self._final_snapshot()
            if done is not None:
                return done
            snapshot = self._close(reason)
            self._final = snapshot
        self._log_the_end(snapshot)
        return snapshot

    def _final_snapshot(self) -> LiveSnapshot | None:
        """The snapshot ``finish`` fixed, or ``None`` before it has (a method so that a second read is a read)."""
        return self._final

    def _wait_for_the_backlog(
        self, timeout_s: float | None, stop: threading.Event | None
    ) -> str:
        """Close the door to frames and wait; the words that end the miss of each frame it did not reach."""
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        with self._lock:
            self._closing = True
            while self._backlog or self._in_flight is not None:
                if self._thread is None or not self._thread.is_alive():
                    break  # nobody will detect them
                if stop is not None and stop.is_set():
                    return ": stopped"
                slice_s = _SLICE_S
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0.0:
                        return f", {timeout_s:g} s after the scan"
                    slice_s = min(slice_s, remaining)
                self._wake.wait(slice_s)
        return ""

    def _close(self, reason: str) -> LiveSnapshot:
        """Name what is left, write it, close the store, and fix the state: nothing changes after it."""
        with self._write_lock:
            with self._lock:
                left = [*self._backlog]
                if self._in_flight is not None:
                    left.append(self._in_flight)
                self._backlog.clear()
                self._backlog_bytes = 0
                self._in_flight = None
                message = f"not detected when the detection was finished{reason}"
                lines = [*self._pending]
                self._pending.clear()
                for item in left:
                    name = item.field.name
                    self._missed.append(LiveMiss(name, "unfinished", message))
                    lines.append(
                        LiveRecord(frame=name, missed="unfinished", message=message)
                    )
                self._closed = True
                self._state = "finished"
                self._wake.notify_all()
            # Still under ``_write_lock``: a worker whose call comes back finds the
            # worker closed and drops its answer.
            for record in lines:
                if self._write_line(record) is not None:
                    break
            self._close_store()
        return self.snapshot()

    def _log_the_end(self, snapshot: LiveSnapshot) -> None:
        text = (
            f"cells during the scan: {snapshot.detected} of {snapshot.handed} frames "
            f"detected, {snapshot.cells} cells"
        )
        if not snapshot.missed:
            log.info("%s", text)
            return
        kinds: dict[str, int] = {}
        for miss in snapshot.missed:
            kinds[miss.kind] = kinds.get(miss.kind, 0) + 1
        first = snapshot.missed[0]
        log.warning(
            "%s; missed %d: %s (the first %s: %s)",
            text,
            len(snapshot.missed),
            ", ".join(f"{kind} {count}" for kind, count in kinds.items()),
            first.frame,
            first.message,
        )

    def _snapshot(self) -> LiveSnapshot:
        """The snapshot; the caller holds ``_lock``."""
        return LiveSnapshot(
            state=self._state,
            message=self._message,
            handed=self._handed,
            detected=self._detected,
            cells=sum(len(frame) for frame in self._cells),
            waiting=len(self._backlog) + (1 if self._in_flight is not None else 0),
            missed=tuple(self._missed),
            seconds_per_frame=(
                self._seconds_sum / self._detected if self._detected else None
            ),
            model=self._model,
            runs_on=self._runs_on,
            device=self._device,
        )

    # ---------------------------------------------------------------- the worker's side

    def _work(self) -> None:
        """The thread: resolve the model, then detect the backlog's frames, oldest first, until closed.

        The detector is let go when the thread ends: a page keeps the finished
        ``LiveCells`` for its snapshot, and a local model's weights (a GPU's memory)
        must not stay reserved while ``cells`` loads its own copy.
        """
        try:
            self._detect_until_closed()
        except BaseException as exc:
            # Not an `Exception` (a `SystemExit` of a library, a Ctrl-C): the thread
            # ends, and the snapshot must not go on saying `running` for it.
            self._ended_on(exc)
            raise
        finally:
            self._detector = None

    def _ended_on(self, exc: BaseException) -> None:
        text = (
            f"the detection ended on {type(exc).__name__}: cells detects the frames "
            f"after the scan"
        )
        with self._lock:
            if self._closed or self._state in ("failed", "stopped"):
                return
            self._state = "failed"
            self._message = text
        log.warning("cells during the scan: %s", text)

    def _detect_until_closed(self) -> None:
        self._resolve()
        while True:
            with self._lock:
                while not (self._backlog or self._pending or self._closed):
                    self._wake.wait()
                if self._closed:
                    return
                lines = [*self._pending]
                self._pending.clear()
                item = self._backlog.popleft() if self._backlog else None
                if item is not None:
                    self._backlog_bytes -= item.nbytes
                    self._in_flight = item
            for record in lines:
                self._commit_line(record)
            if item is not None:
                try:
                    self._handle(item)
                except Exception as exc:
                    # A bug of the worker's own, after the call: the frame is `cells`'
                    # to detect and the next one is tried. The text only (FM-98).
                    self._abandon(item, _why(exc))

    def _resolve(self) -> None:
        """Resolve the model off the scan's thread; a model that cannot be is every frame missed ``no-model``."""
        try:
            resolved = resolve_model(
                self._params,
                frame_shape_px=self._shape,
                frame_um_per_px=self._pixel_um,
            )
        except Exception as exc:
            # The stage's own refusal, in its words, or a bug: either way the text, and
            # the frames are `cells`' to detect after the scan.
            reason = exc.reason if isinstance(exc, PluginRunError) else _why(exc)
            with self._lock:
                if self._closed:
                    return
                self._state = "failed"
                self._message = reason
                self._refusal = ("no-model", reason)
            log.warning(
                "cells during the scan: the model cannot be used (%s); cells detects "
                "the frames after the scan",
                reason,
            )
            return
        detector = resolved.detector
        check = detector.check if isinstance(detector, ServedDetector) else None
        self._detector = detector
        self._identity = resolved.identity
        with self._lock:
            if self._closed:
                return
            self._model = resolved.name
            self._runs_on = resolved.runs_on
            self._device = detector.device
            self._state = "running"
            self._message = check.message if check is not None else ""
        if check is not None:
            (log.info if check.ok else log.warning)("%s", check.message)

    def _handle(self, item: _Item) -> None:
        """Detect one frame, outside every lock, and commit what came of it."""
        refusal: tuple[LiveMissKind, str] | None
        with self._lock:
            if self._store_error is not None:
                refusal = ("store", self._store_error)
            else:
                refusal = self._refusal
        if refusal is not None:
            self._commit_frame(item, _Miss(*refusal))
            return
        # The store first: a worker that cannot keep what it finds does not look.
        error = self._open_store()
        if error is not None:
            self._commit_frame(item, _Miss("store", error))
            return
        self._commit_frame(item, self._detect(item))

    def _detect(self, item: _Item) -> _Hit | _Miss:
        """The call on a read-only view of the frame, timed: a hit, or a miss with its kind."""
        detector = self._detector
        if detector is None:
            return _Miss("no-model", "the model was not resolved")
        # A read-only view: the scan's array may be drawn by the page, and a detector
        # that writes into it fails this frame and changes no other reader's (D7).
        view = np.asarray(item.shown.image).view()
        view.flags.writeable = False
        digest: str | None = None
        try:
            digest = frame_digest(view)
            started = time.perf_counter()
            detections = detector.detect(view)
            seconds = time.perf_counter() - started
        except ServedError as exc:
            return _Miss(exc.kind, str(exc), digest)
        except ModelError as exc:
            return _Miss("error", str(exc), digest)
        except Exception as exc:
            return _Miss("failed", _why(exc), digest)
        unknown = {d.label for d in detections} - set(detector.classes)
        if unknown:
            return _Miss(
                "label",
                f"the detector returned the label {sorted(unknown)[0]!r}, which is "
                f"not one of its classes {list(detector.classes)}",
                digest,
            )
        planned = item.field
        frame = ScanFrame(
            well=planned.well,
            index=planned.index,
            name=planned.name,
            file="",
            x_um=item.xy_um[0],
            y_um=item.xy_um[1],
            z_um=None,
            focus="none",
            pfs_offset=None,
            t_s=0.0,
        )
        # The worker's own order of detection: only this thread appends to ``_cells``.
        cells = to_cells(
            suppress_in_frame(detections, max_overlap=self._params.max_overlap),
            frame,
            len(self._cells),
            matrix=self._matrix,
            image_shape_px=self._shape,
        )
        return _Hit(tuple(detections), digest, seconds, tuple(cells))

    def _abandon(self, item: _Item, text: str) -> None:
        """A frame the worker could not finish handling: missed ``failed``, and never left in flight."""
        try:
            self._commit_frame(item, _Miss("failed", text))
        except Exception:
            pass
        finally:
            with self._lock:
                if self._in_flight is item:
                    self._in_flight = None
                self._wake.notify_all()

    def _commit_frame(self, item: _Item, outcome: _Hit | _Miss) -> None:
        """Write a frame's line and count it, unless ``finish`` closed the worker meanwhile.

        Under ``_write_lock``, which ``finish`` takes too, so that no line and no count
        follow it. A line that cannot be written makes the frame missed ``store``: the
        detection cannot be kept, and the stage will detect it. The WARNING of a stop
        is logged after the locks are released (FM-70).
        """
        said = ""
        name = item.field.name
        with self._write_lock:
            if self._closed:
                return
            error = self._write_line(self._record_of(name, outcome))
            if error is not None:
                outcome = _Miss("store", error)
            with self._lock:
                self._in_flight = None
                if isinstance(outcome, _Hit):
                    self._detected += 1
                    self._seconds_sum += outcome.seconds
                    self._cells.append(outcome.cells)
                    self._failed_in_row = 0
                    if self._detector is not None:
                        self._device = self._detector.device
                else:
                    self._missed.append(LiveMiss(name, outcome.kind, outcome.message))
                    said = self._count_a_failure(name, outcome)
                self._wake.notify_all()
        if said:
            log.warning("cells during the scan: %s", said)

    def _count_a_failure(self, name: str, miss: _Miss) -> str:
        """Count a failed call; at the limit the worker stops, and the text says so (``_lock`` is held)."""
        if miss.kind not in _CALL_FAILURES:
            return ""
        self._failed_in_row += 1
        if self._refusal is not None or self._failed_in_row < LIVE_MAX_FAILED_IN_ROW:
            return ""
        text = (
            f"the detection stopped after {self._failed_in_row} failures in a row, "
            f"the last on {name}: {miss.message}; cells detects the frames it missed "
            f"after the scan"
        )
        self._refusal = ("stopped", text)
        if self._state != "failed":
            self._state = "stopped"
            self._message = text
        return text

    def _commit_line(self, record: LiveRecord) -> None:
        """Write a line of a frame ``put`` missed, unless the worker was closed."""
        with self._write_lock:
            if not self._closed:
                self._write_line(record)

    def _record_of(self, name: str, outcome: _Hit | _Miss) -> LiveRecord:
        """The line of a frame: a hit with everything a reader compares, or a miss with its kind."""
        if isinstance(outcome, _Miss):
            return LiveRecord(
                frame=name,
                digest=outcome.digest,
                missed=outcome.kind,
                message=outcome.message,
            )
        detector = self._detector
        return LiveRecord(
            frame=name,
            digest=outcome.digest,
            model=self._model,
            identity=self._identity,
            runs_on=self._runs_on,
            device=detector.device if detector is not None else None,
            score_threshold=self._params.score_threshold,
            seconds=outcome.seconds,
            detections=tuple(
                (d.row0_px, d.col0_px, d.row1_px, d.col1_px, d.label, d.score)
                for d in outcome.detections
            ),
        )

    # ------------------------------------------------------------------------ the store

    def _open_store(self) -> str | None:
        """Open the store before the first call; the text of the failure, or ``None``."""
        with self._write_lock:
            return None if self._closed else self._ensure_store()

    def _ensure_store(self) -> str | None:
        """The store, opened on first need: the text of the failure, or ``None``. ``_write_lock`` is held."""
        if self._store is not None:
            return None
        if self._store_error is not None:
            return self._store_error
        try:
            self._store_path.parent.mkdir(parents=True, exist_ok=True)
            # ASCII with "\n": one line is one write on every OS, and the reader splits
            # on "\n" (a Windows "\r\n" would be a character of the line).
            # A file that an antivirus or a sync agent holds for a moment is refused on
            # Windows to an open as to a read (FM-24): the first line is not lost to it,
            # and a failure that stays is permanent for the rest of the scan.
            self._store = retry_on_permission_error(
                lambda: self._store_path.open("a", encoding="ascii", newline="\n")
            )
        except OSError as exc:
            return self._cannot_write(exc)
        return None

    def _write_line(self, record: LiveRecord) -> str | None:
        """Append and flush one line: the text of the failure, or ``None``. ``_write_lock`` is held."""
        error = self._ensure_store()
        if error is not None:
            return error
        handle = self._store
        if handle is None:
            return self._store_error
        try:
            handle.write(encode_record(record))
            handle.flush()
        except OSError as exc:
            return self._cannot_write(exc)
        return None

    def _cannot_write(self, exc: OSError) -> str:
        """Keep the text of a store that cannot be written, and say so once: nothing more is written.

        The state is ``failed`` unless the worker already is or has finished; the
        frames from now on are missed ``store``. ``_write_lock`` is held, ``_lock``
        is not, so the log line waits on nobody that ``put`` waits on.
        """
        self._close_store()
        try:
            where = relative_to_run(self._run_dir, self._store_path)
        except ValueError:
            where = f"{LIVE_FOLDER}/{self._store_path.name}"
        text = (
            f"cannot write {where} ({exc.strerror or type(exc).__name__}): "
            f"cells detects the frames after the scan"
        )
        with self._lock:
            self._store_error = text
            if self._state not in ("failed", "finished"):
                self._state = "failed"
                self._message = text
        log.warning("cells during the scan: %s", text)
        return text

    def _close_store(self) -> None:
        if self._store is not None:
            with contextlib.suppress(OSError):
                self._store.close()
            self._store = None


def _first_line(exc: BaseException) -> str:
    """The first line of an exception's text, short enough for a log line and a message."""
    lines = str(exc).strip().splitlines()
    return (lines[0] if lines else "")[:200]


def _why(exc: Exception) -> str:
    """``Type: first line``, which is what a miss keeps of an exception (FM-98)."""
    line = _first_line(exc)
    return f"{type(exc).__name__}: {line}" if line else type(exc).__name__
