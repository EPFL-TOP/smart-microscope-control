"""The scanned well's mosaic, built frame by frame as the 10x scan goes (m5 §30.11, #927).

``smc.data.draw`` already places a frame on a well's canvas by the camera's matrix, rotation
and mirror included, but offline, from a finished scan's files. The operator wants the whole
well on the tool's right half when the 10x scan ends, so ``WellMosaics`` is the second
listener of the scan's frames (``_FrameListeners``, §27.2 D6): each frame is reduced by block
means and placed at the stage's readback as it arrives (2.4 ms a frame measured), and the
picture is ready when the last one lands. Nothing here imports Panel, the stand or the page:
the session builds it and the tool draws it.

Four rules it keeps, each from a failure the plan names:

* **The canvas is the registered well's, never the frames'** (FM-136): ``canvas_of`` cuts it
  to ``well_geometry(plan.plate_plan, well)``, so a frame read back at a wrong position
  (a unit slip) places nothing and grows nothing.
* **A hole says so** (D41): a field that never arrived is a red box over the unplaced grey,
  never a neighbour stretched over it. Frames are placed at their stage positions only.
* **Everything is written at the end** (D42), by ``finish``, on the activity's thread: ``put``
  runs on the scan's thread for every frame and writes nothing. A write that fails is one
  sentence for the step's outcome and never fails the step: the frames are the data, the
  mosaic is a view of them.
* **Memory is the well being imaged** (D40): one ``float32`` canvas (16 MB at 2000 px); a
  finished well is kept as its 8-bit picture (4 MB).
"""

from __future__ import annotations

import io
import itertools
import logging
import math
import re
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Final, Literal

import numpy as np
import numpy.typing as npt
import tifffile
from PIL import Image

from smc.data.draw import Canvas, Mosaic, scrub_run_folder, stretch_to_uint8
from smc.plugins.api import ShownFrame
from smc.plugins.geometry import Matrix2, footprint, pixel_of_stage
from smc.plugins.slots import PlannedField, ScanPlanResult, well_geometry
from smc.run import (
    MosaicField,
    RunDocumentError,
    WellMosaicRecord,
    write_mosaic,
)
from smc.run.files import (
    AtomicWriteError,
    resolve_in_run,
    retry_on_permission_error,
    write_atomically,
)
from smc.ui.frames import Box
from smc.ui.plate_drawing import MapFlips

__all__ = [
    "MISSING_COLOUR",
    "MOSAIC_MAX_PX",
    "WellMosaics",
    "WellPicture",
    "drawn_grey",
    "drawn_point",
    "field_of",
    "frame_tilt_deg",
    "missing_boxes",
    "picture_point",
    "read_field",
    "words_of",
]

log = logging.getLogger(__name__)

#: The longer side of a well's canvas, in pixels: the idea's "about 2000 px" (§30.11 D39). The
#: reduction follows from it (about 7 for the Prime 95B at the 10x, 3 or 4 on the demo's
#: 512 px frames), so it is never written as a number.
MOSAIC_MAX_PX: Final = 2000

#: The outline of a field that is missing (D41), and the text of its box is its number.
MISSING_COLOUR: Final = "#ff4040"

#: What a well's name may hold to be a file's name: a name from a record never goes up a
#: folder or into another one (as ``smc.data.draw``'s).
_FILE_NAME = re.compile(r"[A-Za-z0-9_-]+")

#: A number for each builder, so that a view can tell the run it has dealt with (D46).
_RUN_IDS = itertools.count(1)


@dataclass(frozen=True, slots=True)
class WellPicture:
    """One well as it is now: the canvas as 8 bits, unflipped, and what is not on it (§30.11.3).

    ``grey`` follows ``Canvas``'s rule (+X to the right, +Y up, row 0 on top): the view flips
    it as the maps are (``drawn_grey``). ``placed`` of ``planned`` fields are on it. ``missing``
    holds the plan's positions of the fields that never arrived, and only once the well is
    finished: while it is imaged a field not there yet is not missing. A well restored from a
    run document without its plan knows how many fields are missing and not where, so
    ``len(missing)`` may be below ``planned - placed``. ``matrix_um_per_px`` and
    ``image_shape_px`` are the camera's, which draw a missing field's footprint.
    """

    well: str
    grey: npt.NDArray[np.uint8]
    canvas: Canvas
    placed: int
    planned: int
    missing: tuple[MosaicField, ...]
    imaging: bool
    matrix_um_per_px: Matrix2
    image_shape_px: tuple[int, int]


class _Well:
    """One well's state, guarded by its builder's lock.

    ``mosaic`` is the float canvas while the well is imaged and ``None`` once it is finished,
    when ``grey`` is its picture (read-only). ``complete`` is set when the well was finished
    by the arrival of another well's frame or by a run that ended ``done``: only such a well is
    written (D42), the interrupted one of a stopped run is scanned again by the resume.
    ``recorded`` is the record a seeded well came from, which is never written again.
    """

    __slots__ = (
        "canvas",
        "complete",
        "grey",
        "image_shape_px",
        "matrix",
        "mosaic",
        "name",
        "placed",
        "planned_names",
        "recorded",
        "reduction",
    )

    def __init__(
        self,
        name: str,
        canvas: Canvas,
        reduction: int,
        matrix: Matrix2,
        image_shape_px: tuple[int, int],
        planned_names: tuple[str, ...],
    ) -> None:
        self.name = name
        self.canvas = canvas
        self.reduction = reduction
        self.matrix = matrix
        self.image_shape_px = image_shape_px
        self.planned_names = planned_names
        self.mosaic: Mosaic | None = None
        self.grey: npt.NDArray[np.uint8] | None = None
        self.complete = False
        self.recorded: WellMosaicRecord | None = None
        # In the order they were placed: a later field covers an earlier one.
        self.placed: dict[str, MosaicField] = {}

    def finish(self, *, complete: bool) -> None:
        """Keep the picture as 8 bits and drop the float canvas (D40)."""
        if self.mosaic is not None:
            grey = self.mosaic.grey()
            grey.flags.writeable = False
            self.grey = grey
            self.mosaic = None
        self.complete = self.complete or complete


class WellMosaics:
    """The mosaic of each well of a scan, built from its frames as they arrive (m5 §30.11 D37 to D44, D48).

    ``put`` is the ``on_frame`` listener, on the scan's thread; the tick of a view reads
    ``wells``, ``imaging``, ``ended``, ``picture`` and ``field_at`` from another, so one lock
    guards the state. ``picture`` copies the well being imaged under the lock and stretches
    the copy outside it, so the scan is never held for the 17 ms of a stretch. ``finish``
    writes, from the activity's thread, after the run returned.

    A frame is **dropped and counted** (``dropped``, its field then missing) when its label is
    not a field of the plan, it is not a 2-D array of the plan's shape (FM-125: a frame is
    data) or its well is finished (the scan visits each well once). A well is **finished**
    when a frame of another well has arrived or the run ended ``done``.

    ``run_id`` is new for each builder, so that a view deals with the end of each run once.

    Raises:
        ValueError: From ``put``, the camera's pixel size or matrix cannot place a frame (the
            scan's, not a frame's: ``smc.data.draw.Mosaic``); the runner's listener guard
            drops the listener and the scan goes on.
    """

    run_id: int

    def __init__(
        self,
        run_dir: Path,
        plan: ScanPlanResult | None,
        *,
        max_px: int = MOSAIC_MAX_PX,
    ) -> None:
        """Build the empty builder of ``plan``'s wells; ``plan`` is ``None`` for one made of records (``from_records``)."""
        self.run_id = next(_RUN_IDS)
        self._run_dir = run_dir
        self._plan = plan
        self._max_px = max_px
        self._lock = threading.Lock()
        self._fields: dict[str, PlannedField] = (
            {} if plan is None else {f.name: f for f in plan.fields}
        )
        self._by_well: dict[str, tuple[str, ...]] = {}
        if plan is not None:
            names: dict[str, list[str]] = {}
            for planned in plan.fields:
                names.setdefault(planned.well, []).append(planned.name)
            self._by_well = {well: tuple(each) for well, each in names.items()}
        self._states: dict[str, _Well] = {}
        self._current: str | None = None
        self._ended: Literal["running", "done", "stopped", "failed"] = "running"
        self._dropped = 0
        self._first_drop = ""
        # By well: a record whose PNG could not be read is tried again (``read_again``) and
        # takes its sentence away when it reads.
        self._seed_problems: dict[str, str] = {}
        self._unread: dict[str, WellMosaicRecord] = {}

    @classmethod
    def from_records(
        cls, run_dir: Path, records: Sequence[WellMosaicRecord]
    ) -> WellMosaics:
        """The mosaics a run document recorded, read back from their PNGs, with no plan and no frame to come (D48).

        What a service restarted after the map's scan shows: ``ended`` is ``done`` and nothing
        is imaged. A record whose PNG cannot be read is left out and logged, never raised. Only
        the server's loop calls it, so each PNG is tried **once, with no wait** (a file that is
        locked costs 0.224 s a try, measured, and 96 wells would freeze every tab for seconds):
        the ones refused are read again, at each tick, by ``read_again``.
        """
        built = cls(run_dir, None)
        built.seed(records, wait=False)
        built._ended = "done"
        return built

    @property
    def dropped(self) -> int:
        """How many frames ``put`` dropped, for a test and a log line."""
        with self._lock:
            return self._dropped

    def seed(self, records: Sequence[WellMosaicRecord], *, wait: bool = True) -> None:
        """Take the wells a stopped run recorded as pictures from the start, their PNGs read back (D48).

        A resumed scan images the wells the checkpoint did not finish, so these are never put
        again; a frame that comes for one is dropped as a finished well's. A PNG that is
        missing, unreadable or not the size its record says leaves the well out, and one
        sentence of the next ``finish`` says so: the wells it did not seed are a gap the
        operator should hear of. The record is kept (``unread``): a file an indexer or a copy
        holds for a moment is read again by ``read_again``, and the well takes its sentence
        away when it reads. ``wait`` is the patience of the scan's thread (a resume); the
        server's loop passes ``False``.
        """
        for record in records:
            try:
                grey = _read_png(self._run_dir, record, wait=wait)
            except Exception as exc:
                # The text only: a kept exception keeps its traceback's frames (FM-98).
                problem = (
                    f"the recorded mosaic of {record.well} could not be read back: "
                    f"{words_of(exc, self._run_dir)}"
                )
                with self._lock:
                    self._seed_problems[record.well] = problem
                    self._unread[record.well] = record
                log.warning("%s", problem)
                continue
            self._take(record, grey, keep_existing=False)

    def unread(self) -> tuple[str, ...]:
        """The wells whose recorded PNG could not be read back yet, in the records' order."""
        with self._lock:
            return tuple(self._unread)

    def read_again(self) -> tuple[str, ...]:
        """Read once more the recorded PNGs that were refused; the wells that read now (FM-24).

        What a view's tick calls through ``StandSession.mosaics``: a PNG that antivirus, an
        indexer or a copy in progress held at the restart's first read is a gap until the
        document changes otherwise. One attempt each, **no wait** (``retry_on_permission_error``
        sleeps 0.224 s on a file that stays locked, measured, and this runs on the server's
        loop), and **no log line**: the first failure was said once (FM-178). A well that
        reads joins ``wells()`` at the end and takes its sentence out of ``finish``'s; a well
        that has a state by now (a frame opened it) is only dropped from the list.
        """
        with self._lock:
            pending = tuple(self._unread.values())
        got: list[str] = []
        for record in pending:
            try:
                grey = _read_png(self._run_dir, record, wait=False)
            except Exception:
                # A record is data (FM-125): any failure leaves it for the next tick.
                continue
            if self._take(record, grey, keep_existing=True):
                got.append(record.well)
        return tuple(got)

    def _take(
        self,
        record: WellMosaicRecord,
        grey: npt.NDArray[np.uint8],
        *,
        keep_existing: bool,
    ) -> bool:
        """The recorded well as a finished picture; whether it was added (a state that already exists is kept when ``keep_existing``)."""
        state = _Well(
            record.well,
            Canvas(
                x_min_um=record.x_min_um,
                y_max_um=record.y_max_um,
                um_per_px=record.um_per_px,
                width_px=record.width_px,
                height_px=record.height_px,
            ),
            record.reduction,
            record.matrix_um_per_px,
            record.image_shape_px,
            (*(f.name for f in record.fields), *record.missing),
        )
        state.grey = grey
        state.complete = True
        state.recorded = record
        state.placed = {f.name: f for f in record.fields}
        with self._lock:
            self._unread.pop(record.well, None)
            self._seed_problems.pop(record.well, None)
            if keep_existing and record.well in self._states:
                return False
            self._states[record.well] = state
            return True

    def put(self, shown: ShownFrame) -> None:
        """Reduce a frame and place it at its readback in its well's canvas; the ``on_frame`` listener, on the scan's thread (D37).

        The position is the stage's readback, the plan's when the scan did not say. The first
        frame of another well finishes the last (D40).
        """
        field = self._fields.get(shown.label)
        if field is None:
            self._drop(f"{shown.label!r} is not a field of the scan plan")
            return
        plan = self._plan
        assert plan is not None  # a builder with no plan has no field
        image = shown.image
        if not (
            isinstance(image, np.ndarray)
            and image.ndim == 2
            and image.shape == tuple(plan.image_shape_px)
            and image.dtype.kind in "uif"
            and (image.dtype.kind != "f" or bool(np.isfinite(image).all()))
        ):
            self._drop(
                f"{shown.label} is not a frame of the plan: "
                f"{getattr(image, 'dtype', type(image).__name__)} "
                f"{getattr(image, 'shape', '')}, the plan's is {plan.image_shape_px}"
            )
            return
        x_um, y_um = (field.x_um, field.y_um) if shown.xy_um is None else shown.xy_um
        if not (math.isfinite(x_um) and math.isfinite(y_um)):
            self._drop(
                f"{shown.label} was read back at a position that is not a number"
            )
            return
        with self._lock:
            if self._ended != "running":
                self._drop_locked(f"{shown.label}: the run is over")
                return
            state = self._states.get(field.well)
            if state is not None and state.mosaic is None:
                self._drop_locked(f"{shown.label}: its well is already finished")
                return
            opened = state is None
            if state is None:
                state = self._open(field.well)
            mosaic = state.mosaic
            assert mosaic is not None  # a well just opened, or the one being imaged
            # Placed before anything else changes: a camera that cannot place a frame
            # raises here and leaves the wells as they were.
            mosaic.add(image, x_um, y_um)
            if opened:
                previous = self._states.get(self._current) if self._current else None
                if previous is not None and previous.mosaic is not None:
                    previous.finish(complete=True)
                self._states[field.well] = state
            self._current = field.well
            # Placed again, not replaced in place: the later frame covers the earlier.
            state.placed.pop(field.name, None)
            state.placed[field.name] = MosaicField(
                name=field.name, x_um=x_um, y_um=y_um, file=shown.file
            )

    def wells(self) -> tuple[str, ...]:
        """The wells that have a picture, the recorded ones first, then in the order their first frame came (D45)."""
        with self._lock:
            return tuple(self._states)

    def imaging(self) -> str | None:
        """The well whose frames are coming, ``None`` once the run ended or before its first frame."""
        with self._lock:
            if self._ended != "running" or self._current is None:
                return None
            state = self._states.get(self._current)
            return None if state is None or state.mosaic is None else state.name

    def ended(self) -> Literal["running", "done", "stopped", "failed"]:
        """How the run ended; ``running`` until ``finish``, and ``done`` for a builder made of records."""
        with self._lock:
            return self._ended

    def count(self, well: str) -> tuple[int, bool] | None:
        """How many fields are on ``well`` and whether it is being imaged, ``None`` when it has no picture: no copy, no stretch (D45).

        What a view asks at each tick to know whether the picture changed, so that the
        17 ms of a stretch and the copy of a 16 MB canvas are paid when it did (FM-145), and
        not once a second for a well that is still.
        """
        with self._lock:
            state = self._states.get(well)
            if state is None:
                return None
            return len(state.placed), state.mosaic is not None

    def picture(self, well: str) -> WellPicture | None:
        """The well's picture now, ``None`` when it has none: a copy taken under the lock and stretched outside it."""
        with self._lock:
            state = self._states.get(well)
            if state is None:
                return None
            pixels = None if state.mosaic is None else state.mosaic.pixels()
            grey = state.grey
            imaging = state.mosaic is not None
            placed = len(state.placed)
            planned = len(state.planned_names)
            missing = () if imaging else self._missing_of(state)
            canvas = state.canvas
            matrix = state.matrix
            shape = state.image_shape_px
        if pixels is not None:
            grey = stretch_to_uint8(pixels)
        assert grey is not None  # a well is imaged (float canvas) or finished (8 bits)
        return WellPicture(
            well=well,
            grey=grey,
            canvas=canvas,
            placed=placed,
            planned=planned,
            missing=missing,
            imaging=imaging,
            matrix_um_per_px=matrix,
            image_shape_px=shape,
        )

    def field_at(self, well: str, x_um: float, y_um: float) -> MosaicField | None:
        """The last placed field of ``well`` whose frame holds the stage point, ``None`` off every field (D43).

        The last placed, as the picture shows a later frame over an earlier one. The frame's
        pixel is found by the camera's matrix, and the half-pixel bounds are the frame's
        edges (``footprint``'s). A matrix that cannot be inverted finds nothing.
        """
        with self._lock:
            state = self._states.get(well)
            if state is None:
                return None
            fields = tuple(state.placed.values())
            matrix = state.matrix
            shape = state.image_shape_px
        return _field_holding(fields, matrix, shape, x_um, y_um)

    def mark_checkpointed(self, wells: Iterable[str]) -> None:
        """Take the wells the scan's checkpoint lists as finished, whatever their placed count (D42, D48).

        The scan saves its checkpoint at the end of each well, **failed fields included**, and
        a resume never scans a listed well again: a well whose last field failed is whole for
        the scan and has fewer fields than planned for this builder, and a STOP or a failure
        before the next well's first frame would leave it a float canvas that ``finish`` does
        not write, its picture and its record lost for good. Called after the scan returned,
        before ``finish``, with the wells of the document's checkpoint (the session reads it).
        A name with no state is ignored: a well none of whose fields arrived has nothing to
        draw. Does nothing once the run has ended.
        """
        named = set(wells)
        with self._lock:
            if self._ended != "running":
                return
            for name, state in self._states.items():
                if name in named:
                    state.finish(complete=True)

    def finish(
        self, ended: Literal["done", "stopped", "failed"], doc_path: Path
    ) -> tuple[str, ...]:
        """End the run, then write the wells' PNGs and their records; the sentences of what could not be written or drawn (D42).

        The state is final before anything is written, so a view finds the run ended at its next
        tick and the writes are not waited for (D46). A run that ended ``done`` writes every
        well that received a frame; one stopped or failed writes the finished wells only, the
        interrupted one being scanned again by the resume (the interrupted well is kept as a
        picture for a view, and not written). A well whose every planned field is on it counts
        as finished even when no frame of another well followed (the scan's checkpoint says so
        too: ``mark_checkpointed`` is what finishes a well that lacks a field). A well already
        recorded (seeded) is not written again. Each failure is one sentence of the system's
        words, scrubbed of the run folder (FM-50), and the others are still written: nothing
        here raises, and nothing fails the step (a note about a scan's end never costs it its
        outcome). The frames ``put`` dropped are one more sentence, with their count and the
        first reason: with every frame dropped no well opens, and the operator would otherwise
        find no picture and no word.
        """
        with self._lock:
            if self._ended != "running":
                return ()
            self._ended = ended
            for state in self._states.values():
                if state.mosaic is not None:
                    whole = bool(state.planned_names) and all(
                        name in state.placed for name in state.planned_names
                    )
                    state.finish(complete=ended == "done" or whole)
            to_write = [
                state
                for state in self._states.values()
                if state.complete and state.recorded is None
            ]
            said = list(self._seed_problems.values())
            dropped, first_drop = self._dropped, self._first_drop
        if dropped:
            frames = "1 frame" if dropped == 1 else f"{dropped} frames"
            said.append(
                f"the well mosaic left out {frames} of the scan (the first: "
                f"{first_drop}); its pictures lack those fields, the frames themselves "
                "are saved"
            )
        for state in to_write:
            sentence = self._write(state, doc_path)
            if sentence is not None:
                said.append(sentence)
        return tuple(said)

    def _open(self, well: str) -> _Well:
        """The state of a well at its first frame: its registered geometry, its canvas and its float canvas (D39)."""
        plan = self._plan
        assert plan is not None
        mosaic = Mosaic(
            well_geometry(plan.plate_plan, well),
            max_px=self._max_px,
            pixel_size_um=plan.pixel_size_um,
            matrix_um_per_px=plan.matrix_um_per_px,
            image_shape_px=plan.image_shape_px,
        )
        state = _Well(
            well,
            mosaic.canvas,
            mosaic.reduction,
            plan.matrix_um_per_px,
            plan.image_shape_px,
            self._by_well.get(well, ()),
        )
        state.mosaic = mosaic
        return state

    def _missing_of(self, state: _Well) -> tuple[MosaicField, ...]:
        """The plan's fields of a finished well that are not on it, where the plan puts them (D41); under the lock."""
        found: list[MosaicField] = []
        for name in state.planned_names:
            planned = self._fields.get(name)
            if name not in state.placed and planned is not None:
                found.append(
                    MosaicField(
                        name=name, x_um=planned.x_um, y_um=planned.y_um, file=""
                    )
                )
        return tuple(found)

    def _drop(self, reason: str) -> None:
        with self._lock:
            self._drop_locked(reason)

    def _drop_locked(self, reason: str) -> None:
        """Count a dropped frame, and say the first one: nothing per frame is logged (FM-62, FM-178)."""
        self._dropped += 1
        if self._dropped == 1:
            self._first_drop = " ".join(reason.split())
            log.warning(
                "the well mosaic dropped a frame (%s); the others of this run are "
                "counted, not logged",
                reason,
            )

    def _write(self, state: _Well, doc_path: Path) -> str | None:
        """One finished well's PNG, then its record: ``None`` when both are written, else the sentence (D42)."""
        well = state.name
        grey = state.grey
        assert grey is not None
        if not _FILE_NAME.fullmatch(well):
            return (
                f"the mosaic of {well!r} was not written: its name is not a file name"
            )
        relative = _png_relative(well, tuple(state.placed.values()))
        try:
            data = _png_bytes(grey)
            write_atomically(resolve_in_run(self._run_dir, relative), data)
        except Exception as exc:
            return (
                f"the mosaic of {well} was not written: {words_of(exc, self._run_dir)}"
            )
        plan = self._plan
        try:
            record = WellMosaicRecord(
                well=well,
                objective=None if plan is None else plan.objective,
                file=relative,
                x_min_um=state.canvas.x_min_um,
                y_max_um=state.canvas.y_max_um,
                um_per_px=state.canvas.um_per_px,
                width_px=state.canvas.width_px,
                height_px=state.canvas.height_px,
                reduction=state.reduction,
                matrix_um_per_px=state.matrix,
                image_shape_px=state.image_shape_px,
                fields=tuple(state.placed.values()),
                missing=tuple(n for n in state.planned_names if n not in state.placed),
                made_utc=datetime.now(timezone.utc),
            )
            write_mosaic(doc_path, record)
        except Exception as exc:
            return (
                f"the mosaic of {well} was written but not recorded in the run "
                f"document: {words_of(exc, self._run_dir)}"
            )
        return None


def field_of(record: WellMosaicRecord, x_um: float, y_um: float) -> MosaicField | None:
    """The last field of a recorded mosaic whose frame holds the stage point, ``None`` off every field (timelapse D24).

    ``WellMosaics.field_at``'s rule over a record the run document holds: after a restart the
    page may have the record and not the builder's state, and a mark must lie on the same
    field whichever of the two it was placed with.
    """
    return _field_holding(
        record.fields,
        record.matrix_um_per_px,
        record.image_shape_px,
        x_um,
        y_um,
    )


def _field_holding(
    fields: Sequence[MosaicField],
    matrix: Matrix2,
    shape: tuple[int, int],
    x_um: float,
    y_um: float,
) -> MosaicField | None:
    """The last of ``fields`` whose frame holds the stage point (D43): the last, as a later frame covers an earlier.

    The frame's pixel is found by the camera's matrix, and the half-pixel bounds are the
    frame's edges (``footprint``'s). A matrix that cannot be inverted finds nothing.
    """
    height, width = shape
    for field in reversed(fields):
        try:
            col, row = pixel_of_stage(
                field.x_um,
                field.y_um,
                x_um,
                y_um,
                matrix=matrix,
                image_shape_px=shape,
            )
        except ValueError:
            return None
        if -0.5 <= col < width - 0.5 and -0.5 <= row < height - 0.5:
            return field
    return None


def picture_point(
    canvas: Canvas, flips: MapFlips, x: float, y: float
) -> tuple[float, float]:
    """The stage point under a click on the drawn picture (D43).

    The tool shows the picture with ``pixel_size_um`` set to the canvas's ``um_per_px``, so a
    click's ``(x, y)`` is the drawn picture's pixel ``(x / s, y / s)``, row 0 on top, with
    pixel ``(c, r)`` covering ``[c, c + 1) x [r, r + 1)``. The flips the picture was drawn
    with are undone (``x`` reverses the columns, ``y`` the rows), and the canvas pixel is
    turned into the stage point by ``Canvas``'s rule.
    """
    scale = canvas.um_per_px
    col, row = x / scale, y / scale
    if flips.x:
        col = canvas.width_px - col
    if flips.y:
        row = canvas.height_px - row
    return (canvas.x_min_um + col * scale, canvas.y_max_um - row * scale)


def drawn_point(
    canvas: Canvas, flips: MapFlips, x_um: float, y_um: float
) -> tuple[float, float]:
    """Where a stage point falls on the drawn picture, as ``(row, col)`` in its pixels: ``picture_point``'s inverse (timelapse D27).

    A mark is drawn where a click placed it: the stage point is turned into the canvas's pixel
    by ``Canvas``'s rule, then flipped as ``drawn_grey`` flips the picture.
    """
    scale = canvas.um_per_px
    col = (x_um - canvas.x_min_um) / scale
    row = (canvas.y_max_um - y_um) / scale
    if flips.x:
        col = canvas.width_px - col
    if flips.y:
        row = canvas.height_px - row
    return (row, col)


def frame_tilt_deg(matrix: Matrix2) -> float:
    """How far a frame's edges lie from the stage's axes on the picture, in ``(-45, 45]`` degrees; ``nan`` when the matrix cannot say.

    The mosaic turns each frame back into place by the camera's matrix, so a camera that
    sits off the stage's axes gives tiles with tilted edges (a Ti2-E's 2.47 degrees, #1048):
    the picture is right, and the tilt is only the camera's. The direction of the frame's
    columns on the stage is ``atan2(m10, m00)``; an edge is as square to the axes at 180 or
    -90 degrees as at 0, so the angle is taken from the nearest axis. A mirror does not move
    the columns, and a matrix that is not finite, or whose columns are zero, says nothing:
    unknown beats guessed.
    """
    (m00, m01), (m10, m11) = matrix
    if not all(math.isfinite(value) for value in (m00, m01, m10, m11)):
        return math.nan
    if m00 == 0.0 and m10 == 0.0:
        return math.nan
    angle = math.degrees(math.atan2(m10, m00))
    return 45.0 - ((45.0 - angle) % 90.0)


def drawn_grey(picture: WellPicture, flips: MapFlips) -> npt.NDArray[np.uint8]:
    """The picture as the tool draws it: the canvas flipped as the maps are, so the well is as the operator faces the plate (D39).

    ``x`` reverses the columns and ``y`` the rows, as ``MapFlips`` says of the axes. A
    contiguous copy: the browser's image takes a buffer, not a view with negative strides.
    """
    grey = picture.grey
    if flips.x:
        grey = grey[:, ::-1]
    if flips.y:
        grey = grey[::-1, :]
    return np.ascontiguousarray(grey)


def missing_boxes(picture: WellPicture, flips: MapFlips) -> tuple[Box, ...]:
    """A red box around each missing field, in the drawn picture's pixels (D41).

    The box is the axis-aligned box of the field's footprint (the camera's rotation turns the
    rectangle), in the canvas's pixels and then flipped as ``drawn_grey`` is, and clipped to
    the picture: a field at the rim reaches past the canvas, and a box left outside would make
    the figure's range grow to it. A box with nothing left on the picture has no area, and the
    image view says it did not draw it. Its text is the field's number.
    """
    canvas = picture.canvas
    width, height = float(canvas.width_px), float(canvas.height_px)
    boxes: list[Box] = []
    for field in picture.missing:
        corners = footprint(
            field.x_um,
            field.y_um,
            matrix=picture.matrix_um_per_px,
            image_shape_px=picture.image_shape_px,
        )
        cols = [(x - canvas.x_min_um) / canvas.um_per_px for x, _ in corners]
        rows = [(canvas.y_max_um - y) / canvas.um_per_px for _, y in corners]
        col0, col1 = min(cols), max(cols)
        row0, row1 = min(rows), max(rows)
        if flips.x:
            col0, col1 = width - col1, width - col0
        if flips.y:
            row0, row1 = height - row1, height - row0
        boxes.append(
            Box(
                row0=_clip(row0, height),
                col0=_clip(col0, width),
                row1=_clip(row1, height),
                col1=_clip(col1, width),
                colour=MISSING_COLOUR,
                text=_number_of(field.name),
            )
        )
    return tuple(boxes)


def _clip(value: float, size: float) -> float:
    """``value`` within ``[0, size]``; a ``nan`` stays one, for the view to refuse."""
    return value if math.isnan(value) else max(0.0, min(size, value))


def _number_of(name: str) -> str:
    """The field's number in its well: ``B3_0012`` is ``12``; a name with none is as it is."""
    tail = name.rpartition("_")[2]
    return str(int(tail)) if tail.isdigit() else name


def _png_relative(well: str, fields: Sequence[MosaicField]) -> str:
    """Where a well's PNG is, relative to the run folder: ``scan/<token>/mosaic/<well>.png`` beside its frames (D42).

    The token is the first frame's ``scan/<token>/<well>/<name>.tif``; a well none of whose
    frames named a file is written beside the run document, as ``mosaic/<well>.png``.
    """
    for field in fields:
        parts = PurePosixPath(field.file).parts
        if field.file and len(parts) >= 3 and parts[0] == "scan":
            return f"scan/{parts[1]}/mosaic/{well}.png"
    return f"mosaic/{well}.png"


def _png_bytes(grey: npt.NDArray[np.uint8]) -> bytes:
    """The picture as a PNG; 8-bit grey, so a reader needs no Pillow-specific mode."""
    buffer = io.BytesIO()
    Image.fromarray(grey).save(buffer, format="PNG")
    return buffer.getvalue()


def _read_png(
    run_dir: Path, record: WellMosaicRecord, *, wait: bool = True
) -> npt.NDArray[np.uint8]:
    """A recorded well's PNG as its picture, read-only; a file that is not the record's size is refused (FM-24, FM-125).

    ``wait`` is the scan's own patience with a file that is held for a moment (five tries,
    0.05 s apart); a read that the server's loop makes, or that a tick repeats
    (``read_again``), makes one attempt. The size is read from the header and compared before
    the pixels are decoded: a PNG of another canvas costs 0.1 ms, not its decode (about 10 ms
    at 2000 x 2000), on every tick it is tried again.
    """
    path = resolve_in_run(run_dir, record.file)

    def read() -> npt.NDArray[np.uint8]:
        with Image.open(path) as opened:
            width, height = opened.size
            if (height, width) != (record.height_px, record.width_px):
                raise ValueError(
                    f"it is {width} x {height} pixels and the record says "
                    f"{record.width_px} x {record.height_px}"
                )
            return np.array(opened.convert("L"), dtype=np.uint8)

    grey = retry_on_permission_error(read) if wait else read()
    grey.flags.writeable = False
    return grey


def read_field(run_dir: Path, field: MosaicField) -> npt.NDArray[Any]:
    """The frame of a placed field, read back from the run folder as the scan wrote it, dtype and shape included (D43).

    A click on the picture opens it, so the file is read on the server's loop (the tool's
    handler), under the retry the scan's own readers use (FM-24: an antivirus may hold a file the
    scan wrote a moment ago). The file is the record's: data, so a path that leaves the run
    folder is refused (``resolve_in_run``, FM-125).

    Raises:
        ValueError: The field names no file, or a path that leaves the run folder.
        OSError: The file is missing or cannot be read.
        Exception: Whatever ``tifffile`` says of a file that is not a readable TIFF.
    """
    if not field.file:
        raise ValueError("the scan did not say which file holds this frame")
    path = resolve_in_run(run_dir, field.file)
    return retry_on_permission_error(lambda: tifffile.imread(path))


def words_of(error: BaseException, run_dir: Path) -> str:
    """What the system said, without a path of this PC: a picture's sentence is pasted into reports (FM-50).

    An ``OSError`` says its ``strerror`` and not its text, which quotes the file's absolute
    path; any other message is scrubbed of the run folder.
    """
    reason: str
    if isinstance(error, AtomicWriteError):
        reason = error.cause.strerror or type(error.cause).__name__
    elif isinstance(error, OSError):
        reason = error.strerror or type(error).__name__
    elif isinstance(error, RunDocumentError):
        reason = " ".join(error.reason.split())
    else:
        reason = " ".join(str(error).split()) or type(error).__name__
    return scrub_run_folder(str(reason), run_dir)
