"""``FrameProposer`` gives the cell model the 40x frame the field editor shows, beside it (m5 §41 D1 to D3, #1075).

The editor moves the stage a field at a time and the user looks at each frame; the model takes
a fraction of a second on a laptop and almost a second on the stand's PC. So the model runs
here, on one daemon thread, on **the latest frame only**:

* **Nothing waits for it.** ``put`` takes a lock for an assignment and returns, so the image, the
  keys and the moves never wait for the model.
* **Only the latest frame counts.** A newer frame takes the place of the one waiting, and an
  answer for a frame that is no longer the latest is dropped.
* **A model that does not answer is one line** (D3). A model that cannot be resolved ends the
  proposer; a call that fails is said for that frame and the next frame is tried, until
  ``LIVE_MAX_FAILED_IN_ROW`` failures in a row end it, the same count as the worker of a scan's
  (``live.py``). An ended proposer still says why for each frame it is given.
* **It touches no device**, keeps neither the session nor an exception (FM-98), only the text,
  and lets go of the model when its thread ends. ``close`` never waits for a call in flight.

The model is ``resolve_model``'s, as the ``cells`` stage resolves it, and the boxes of one frame
are suppressed as the stage suppresses them. Unlike ``LiveCells`` it keeps no store and no
backlog: what the user says of a frame is written to the run document, not what the model says.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Final, Literal

import numpy as np
import numpy.typing as npt

from smc.inference.detector import Detection
from smc.inference.errors import ModelError
from smc.inference.models import ResolvedModel
from smc.plugins.cells.algorithm import suppress_in_frame
from smc.plugins.cells.live import LIVE_MAX_FAILED_IN_ROW
from smc.plugins.cells.plugin import CellsParams, resolve_model
from smc.plugins.errors import PluginRunError

__all__ = ["CHECKED_FOLDER", "FrameProposal", "FrameProposer"]

#: Where the frames the user judged are kept, relative to the run folder (m5 §41 D6).
CHECKED_FOLDER: Final = "cells/checked"

#: The plugin's own logger, so that a line of the thread sits with the stage's.
log = logging.getLogger("smc.plugins.cells")


@dataclass(frozen=True, slots=True)
class FrameProposal:
    """What the model said of one frame, or why it said nothing.

    ``number`` is the frame's. ``cells`` are the detections after ``suppress_in_frame``;
    ``seconds`` is the call, ``after_s`` from ``put`` to the answer.
    """

    number: int
    state: Literal["looking", "done", "failed"]
    problem: str = ""
    model: str = ""
    identity: str = ""
    runs_on: str = ""
    device: str = ""
    classes: tuple[str, ...] = ()
    cells: tuple[Detection, ...] = ()
    seconds: float = 0.0
    after_s: float = 0.0


@dataclass(frozen=True, slots=True, eq=False)
class _Waiting:
    """A frame waiting for the thread: its number, its pixels, their size, and when it was put."""

    number: int
    image: npt.NDArray[Any]
    pixel_size_um: float
    put_s: float


class FrameProposer:
    """The model on one frame at a time, the latest one; start it, ``put`` frames, read ``proposal``, ``close``."""

    def __init__(self, params: CellsParams) -> None:
        self._params = params
        # An RLock under the condition: ``close`` is on the path of a Ctrl-C (FM-70).
        self._wake = threading.Condition(threading.RLock())
        self._waiting: _Waiting | None = None
        self._latest: FrameProposal | None = None
        #: Why the proposer ended by itself; ``""`` while it has not.
        self._reason = ""
        self._closed = False
        self._thread: threading.Thread | None = None

    def start(self) -> FrameProposer:
        """Start the thread ``smc-field-cells`` and return ``self``.

        Raises:
            RuntimeError: It was started already.
        """
        with self._wake:
            if self._thread is not None:
                raise RuntimeError("FrameProposer was started already")
            thread = threading.Thread(
                target=self._work, name="smc-field-cells", daemon=True
            )
            self._thread = thread
        thread.start()
        return self

    def put(
        self, number: int, image: npt.NDArray[Any], *, pixel_size_um: float
    ) -> None:
        """Give the frame ``number`` to the thread, in the place of one still waiting; never waits.

        ``image`` is read, never written. A proposer that ended by itself answers at once with
        its reason; a closed one takes nothing.
        """
        with self._wake:
            if self._closed:
                return
            if self._reason:
                self._latest = FrameProposal(number, "failed", problem=self._reason)
                return
            self._waiting = _Waiting(number, image, pixel_size_um, time.perf_counter())
            self._latest = FrameProposal(number, "looking")
            self._wake.notify_all()

    def proposal(self) -> FrameProposal | None:
        """What was said of the latest frame put; ``None`` before the first."""
        with self._wake:
            return self._latest

    @property
    def ended(self) -> bool:
        """It takes no frame any more: it was closed, or it ended by itself (D3)."""
        return self._closed or bool(self._reason)

    def close(self) -> None:
        """Stop taking frames and let the thread end; never waits, not even for a call in flight."""
        with self._wake:
            self._closed = True
            self._waiting = None
            self._wake.notify_all()

    def wait_ended(self, timeout_s: float) -> bool:
        """Wait at most ``timeout_s`` for the thread to end, and say whether it has (a test's check, FM-44)."""
        with self._wake:
            thread = self._thread
        if thread is None:
            return True
        thread.join(timeout_s)
        return not thread.is_alive()

    # ---------------------------------------------------------------- the thread's side

    def _work(self) -> None:
        try:
            self._detect_until_ended()
        except BaseException as exc:
            # A ``SystemExit`` of a library, a bug: the line must not say "looking" for ever.
            self._end(f"the detection ended on {type(exc).__name__}")
            raise

    def _next(self) -> _Waiting | None:
        """The frame waiting, taken; ``None`` when the proposer is closed."""
        with self._wake:
            while self._waiting is None and not self._closed:
                self._wake.wait()
            if self._closed:
                return None
            item, self._waiting = self._waiting, None
            return item

    def _detect_until_ended(self) -> None:
        resolved: ResolvedModel | None = None
        resolved_for: tuple[tuple[int, ...], float] | None = None
        failed_in_row = 0
        while True:
            item = self._next()
            if item is None:
                return
            key = (item.image.shape, item.pixel_size_um)
            if resolved is None or key != resolved_for:
                height, width = item.image.shape
                reason = ""
                try:
                    resolved = resolve_model(
                        self._params,
                        frame_shape_px=(height, width),
                        frame_um_per_px=item.pixel_size_um,
                    )
                except Exception as exc:
                    # The stage's own refusal, in its words, or a bug: the text only (FM-98).
                    reason = (
                        exc.reason if isinstance(exc, PluginRunError) else _why(exc)
                    )
                if reason:
                    self._end(reason)
                    return
                resolved_for = key
            assert resolved is not None
            found = self._detect(resolved, item)
            if found.state == "failed":
                failed_in_row += 1
                if failed_in_row >= LIVE_MAX_FAILED_IN_ROW:
                    self._end(
                        f"{failed_in_row} calls failed in a row, the last: "
                        f"{found.problem}"
                    )
                    return
            else:
                failed_in_row = 0
            self._publish(found)

    def _detect(self, resolved: ResolvedModel, item: _Waiting) -> FrameProposal:
        """One call, on a read-only view of the frame: the boxes, or why there are none."""
        detector = resolved.detector
        view = np.asarray(item.image).view()
        view.flags.writeable = False
        problem = ""
        kept: list[Detection] = []
        seconds = 0.0
        try:
            started = time.perf_counter()
            detections = detector.detect(view)
            seconds = time.perf_counter() - started
            unknown = {d.label for d in detections} - set(detector.classes)
            if unknown:
                problem = (
                    f"the detector returned the label {sorted(unknown)[0]!r}, which is "
                    f"not one of its classes {list(detector.classes)}"
                )
            else:
                kept = suppress_in_frame(
                    detections, max_overlap=self._params.max_overlap
                )
        except ModelError as exc:
            # A served model's ``ServedError`` among them: its message holds no address.
            problem = str(exc)
        except Exception as exc:
            problem = _why(exc)
        if problem:
            return FrameProposal(item.number, "failed", problem=problem)
        return FrameProposal(
            item.number,
            "done",
            model=resolved.name,
            identity=resolved.identity,
            runs_on=resolved.runs_on,
            device=detector.device,
            classes=tuple(detector.classes),
            cells=tuple(kept),
            seconds=seconds,
            after_s=time.perf_counter() - item.put_s,
        )

    def _publish(self, found: FrameProposal) -> None:
        """Keep ``found`` when its frame is still the latest and the proposer is open."""
        with self._wake:
            if (
                not self._closed
                and self._latest is not None
                and self._latest.number == found.number
            ):
                self._latest = found

    def _end(self, reason: str) -> None:
        """Keep why the proposer ended by itself, say it of the latest frame, and log it once."""
        with self._wake:
            if self._closed or self._reason:
                return
            self._reason = reason
            self._waiting = None
            if self._latest is not None:
                self._latest = FrameProposal(
                    self._latest.number, "failed", problem=reason
                )
        log.warning("cell classes beside the editor: %s", reason)


def _why(exc: Exception) -> str:
    """``Type: first line``, which is what is kept of an exception (FM-98)."""
    lines = str(exc).strip().splitlines()
    line = (lines[0] if lines else "")[:200]
    return f"{type(exc).__name__}: {line}" if line else type(exc).__name__
