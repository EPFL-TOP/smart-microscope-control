"""The scan slot: what was imaged, where, and what could not be (m3 §3.4).

The frames live in files under the run folder and the result names them; the
cells stage reads them back with ``load_frame``, which will not follow a path
out of the folder.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Literal

import numpy.typing as npt
import tifffile
from pydantic import (
    Field,
    SerializationInfo,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from smc.plugins.api import PluginResult
from smc.plugins.geometry import Matrix2
from smc.plugins.slots.base import SlotValue
from smc.plugins.slots.cell_focus import FieldFocus, FocusMapUse
from smc.plugins.slots.plate_check import PlateCheck
from smc.run.files import resolve_in_run, retry_on_permission_error

__all__ = [
    "FailedField",
    "FieldTiming",
    "FocusState",
    "ScanFrame",
    "ScanResult",
    "WellTiming",
    "load_frame",
]

#: ``locked``: the autofocus was used and locked when the frame was taken;
#: ``unlocked``: used, not locked; ``off``: the stand has one and the scan did
#: not use it; ``none``: the stand has no autofocus that holds a lock (none at
#: all, or one that holds focus one shot at a time, m4 §11.9).
FocusState = Literal["locked", "unlocked", "off", "none"]

#: Past this many seconds ``ScanResult.timing_line`` says minutes: a baseline of
#: a whole well reads in minutes, a handful of fields in seconds (m3 §31.3).
_MINUTES_FROM_S = 120.0


class FieldTiming(SlotValue):
    """One field's own time, in seconds, in four parts that partition it (m3 §31.2 D1).

    ``move_s`` runs from the field's start to the end of the landing check (the
    stage's move and the comparison of its readback). ``focus_s`` holds the
    autofocus's lock read and engage, the focus on the cells' step and the
    frame's focus score, which is read after the snap and counted here, so that
    each part is the time of one kind of work. ``snap_s`` is the Z and offset
    reads and ``camera.snap()``; ``write_s`` the frame's record, the shape check,
    the TIFF's encoding and its atomic write. A part that did not happen (no
    focus step) is ``0.0``: it is measured, the field simply had none.

    What the four leave out is the field's tail (the frame handed to the page),
    a well's own work, the plate check and the time of a field that failed
    (m3 §31.2 D2).
    """

    move_s: float = Field(ge=0.0)
    focus_s: float = Field(ge=0.0)
    snap_s: float = Field(ge=0.0)
    write_s: float = Field(ge=0.0)

    @property
    def total_s(self) -> float:
        """The four parts added: the field's own time."""
        return self.move_s + self.focus_s + self.snap_s + self.write_s


class WellTiming(SlotValue):
    """The four parts of ``FieldTiming`` added over a well's timed frames (m3 §31.3).

    ``fields`` is the number of frames added: a frame with no ``timing`` (written
    before it existed, then resumed) is not added and is not counted, so the
    mean a field costs is ``total_s / fields`` and never the well's frames.
    """

    well: str
    fields: int = Field(ge=1)
    move_s: float = Field(ge=0.0)
    focus_s: float = Field(ge=0.0)
    snap_s: float = Field(ge=0.0)
    write_s: float = Field(ge=0.0)

    @property
    def total_s(self) -> float:
        """The four sums added."""
        return self.move_s + self.focus_s + self.snap_s + self.write_s


class ScanFrame(SlotValue):
    """One frame taken: the field it belongs to, its file and where the stage was.

    ``x_um``, ``y_um`` are the stage's **readback** after the move, not the
    target (the demo rounds a command, M1 §8): the point imaged at the frame
    centre. ``z_um`` is the focus stage's reading, ``None`` without one;
    ``pfs_offset`` the autofocus offset in its native unit, ``None`` when the
    autofocus was not used. ``t_s`` counts from the end of the plate check when
    the attempt that took the frame made one, and from the start of its loop
    otherwise (the check's own time is ``PlateCheck.elapsed_s``), and ``file``
    is relative to the run folder, POSIX.

    ``well_dx_um``, ``well_dy_um`` say where the frame is in its well: the
    readback minus the well's centre, **in stage axes** and µm (m3 §8, *Refined
    while planning #430*). ``(0, 0)`` is the well's centre and a positive
    ``well_dx_um`` the stage's +X side of it. They are not turned into the
    plate's axes: on a plate turned by θ a frame one pitch along a row reads
    ``(p cos θ, p sin θ)``, which is what the stage did. ``None`` means *not
    recorded* (a scan written before they existed), never zero.

    ``timing`` says where this field's own time went: move, focus, snap and
    write (m3 §31). It is attached **after** the file is written, since the
    write's own time cannot be in the file it measures: the TIFF's metadata is
    this record without it, and the run document's record has it. ``None``
    means *not recorded* (a scan written before it existed), never zero.
    """

    well: str
    index: int = Field(ge=0)
    name: str
    file: str
    x_um: float
    y_um: float
    z_um: float | None
    focus: FocusState
    pfs_offset: float | None
    t_s: float = Field(ge=0.0)
    #: The focus on the cells' step for this field (m3 §21.6); ``None`` when
    #: the scan ran without it, or the field got no step.
    cell_focus: FieldFocus | None = None
    #: The frame's place in its well (m3 §8, #430); both or neither.
    well_dx_um: float | None = None
    well_dy_um: float | None = None
    #: Where the field's own time went (m3 §31); ``None`` when not recorded.
    timing: FieldTiming | None = None

    @model_validator(mode="after")
    def _a_frame_has_both_offsets_or_neither(self) -> ScanFrame:
        if (self.well_dx_um is None) != (self.well_dy_um is None):
            raise ValueError(
                "well_dx_um and well_dy_um go together: a frame's place in its "
                "well has both or neither"
            )
        return self

    @model_serializer(mode="wrap")
    def _leave_out_what_is_missing(
        self, handler: SerializerFunctionWrapHandler, info: SerializationInfo
    ) -> dict[str, Any]:
        # A frame without the step, or without its place in its well, is
        # written exactly as before the fields existed, so an older smc still
        # reads the scan: its model refuses a key it does not know (FM-107),
        # and SCHEMA_VERSION stays 1. The two offsets go together, and
        # ``cell_focus`` and ``timing`` each by their own rule.
        data: dict[str, Any] = handler(self)
        if self.cell_focus is None:
            data.pop("cell_focus", None)
        if self.well_dx_um is None:
            data.pop("well_dx_um", None)
            data.pop("well_dy_um", None)
        if self.timing is None:
            data.pop("timing", None)
        return data


class FailedField(SlotValue):
    """A field the scan could not image; ``x_um``, ``y_um`` are the target."""

    well: str
    index: int = Field(ge=0)
    name: str
    x_um: float
    y_um: float
    error: str


class ScanResult(PluginResult):
    """A finished scan: its frames, the fields that failed, and the camera it used.

    ``matrix_um_per_px`` and ``pixel_size_um`` are the scan plan's, copied so
    that the cells stage needs only ``scan``. ``folder`` is the frames' folder,
    relative to the run folder.

    ``plate_check`` is the check of the plate against its registration made
    before this attempt's first field (m3 §27.5): when the registration the
    frames are placed against was last confirmed. ``None`` when the check was
    skipped (its line in ``assumed`` says why) and in every scan written before
    it existed.

    ``focus_map`` is the map the frames' Z came from with ``cell_focus=map`` (m3
    §21.12.4): the run document, the operator's anchor and each well's. ``None``
    in every other scan, which is written as before it existed.

    ``well_timing`` is each frame's ``timing`` added per well, in the order of
    the well's first timed frame, from the frames this result holds (a resumed
    scan adds every attempt's). It is empty for a scan with no timed frame (a
    dry run, a document written before it existed) and then left out of the dump,
    so an older smc still reads that scan; a scan that has it is **refused** by
    an smc before it (m3 §31.2 D5). A failed field has no timing, so the sums
    are shorter than the scan step's time by those fields, each well's own work
    and the frames handed to the page.
    """

    folder: str
    objective: str | None
    pixel_size_um: float = Field(gt=0.0)
    matrix_um_per_px: Matrix2
    image_shape_px: tuple[int, int]
    exposure_ms: float = Field(ge=0.0)
    frames: tuple[ScanFrame, ...]
    failed: tuple[FailedField, ...]
    plate_check: PlateCheck | None = None
    focus_map: FocusMapUse | None = None
    well_timing: tuple[WellTiming, ...] = ()

    @model_serializer(mode="wrap")
    def _leave_out_a_check_not_made(
        self, handler: SerializerFunctionWrapHandler, info: SerializationInfo
    ) -> dict[str, Any]:
        # A scan whose plate was not checked is written exactly as before the
        # field existed, so an older smc still reads it: its model refuses a key
        # it does not know (FM-107), as ``ScanFrame``'s fields do.
        data: dict[str, Any] = handler(self)
        if self.plate_check is None:
            data.pop("plate_check", None)
        if self.focus_map is None:
            data.pop("focus_map", None)
        if not self.well_timing:
            data.pop("well_timing", None)
        return data

    def timing_line(self) -> str | None:
        """The sums of ``well_timing`` as one sentence, ``None`` when there are none.

        One text for three readers (m3 §31.2 D7): the report's note, the scan's
        INFO line and the recipe's timeline say the same words. The means are
        over the fields that were timed, and the shares are of the four parts'
        own total: the time between the first field and the last is longer by
        what the four leave out (m3 §31.2 D2), which is why the sentence says
        "the fields' own time".
        """
        if not self.well_timing:
            return None
        fields = sum(row.fields for row in self.well_timing)
        wells = len(self.well_timing)
        sums = {
            "move": math.fsum(row.move_s for row in self.well_timing),
            "focus": math.fsum(row.focus_s for row in self.well_timing),
            "snap": math.fsum(row.snap_s for row in self.well_timing),
            "write": math.fsum(row.write_s for row in self.well_timing),
        }
        total_s = math.fsum(sums.values())
        if total_s < _MINUTES_FROM_S:
            spent = f"{total_s:.1f} s"
        else:
            spent = f"{total_s / 60.0:.1f} min"
        # A scan whose every part read zero (a clock that ran backwards) has no
        # share to give: 0 %, not a division by zero in the middle of a report.
        parts = ", ".join(
            f"{name} {part * 1000.0 / fields:.0f} ms "
            f"({100.0 * part / total_s if total_s > 0.0 else 0.0:.0f} %)"
            for name, part in sums.items()
        )
        return (
            f"the fields' own time: {spent} over "
            f"{fields} {'field' if fields == 1 else 'fields'} in "
            f"{wells} {'well' if wells == 1 else 'wells'}, "
            f"{total_s * 1000.0 / fields:.0f} ms a field: {parts}"
        )

    def frame_index(self) -> dict[str, list[int]]:
        """Each well mapped to the positions of its frames in ``frames``.

        Wells come in the order of their first frame and the positions ascend;
        a well that has no frame (every field failed) is absent, not empty.
        """
        index: dict[str, list[int]] = {}
        for position, frame in enumerate(self.frames):
            index.setdefault(frame.well, []).append(position)
        return index


def load_frame(run_dir: Path, frame: ScanFrame) -> npt.NDArray[Any]:
    """Read a frame back from the run folder, with the dtype and shape it was written with.

    The read is retried on ``PermissionError``: the scan wrote the file a
    moment ago, and antivirus may hold it (FM-24).

    Raises:
        ValueError: ``frame.file`` leads outside the run folder (a run
            document copied from elsewhere must not make a stage read any
            file on the PC).
        FileNotFoundError: The file is not in the run folder; the message
            names it. A corrupt file raises ``tifffile``'s own error.
    """
    path = resolve_in_run(run_dir, frame.file)
    if not path.is_file():
        raise FileNotFoundError(
            f"frame file {frame.file} is missing from the run folder {run_dir}"
        )
    return retry_on_permission_error(lambda: tifffile.imread(path))
