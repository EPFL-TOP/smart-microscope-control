"""The rules of the marks the operator places on a well's mosaic (timelapse §3.3, D23, D24, D27).

The operator marks each object to follow (an embryo) by a click on its well's mosaic, and a
click on a mark removes it (D3). What a click means is decided here, with no Panel, no stand
and no file: the session reads the run document and asks these rules, the page converts a
tap into stage micrometres and asks them too, so the tests reach every case with plain
values.

Two rules carry a decision:

* **A name is never given twice in a run** (D23): ``<well>_<n>`` with ``n`` one more than the
  largest the document ever gave in that well, removed marks included. The time-lapse names
  its folders after the marks, so a name that once designated a place never designates
  another.
* **A mark lies on an imaged field and takes its Z** (D24): the stage owns Z in the
  time-lapse's skeleton (D4), so a mark's Z is the one the map's scan read back with the frame
  it lies in. A point off every frame, or on a frame the scan read no Z for, is not marked: a
  Z made up there would send the stage to a plane nobody focused.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Final

from smc.plugins.slots import ScanFrame
from smc.run import Mark, MosaicField
from smc.ui.frames import SPOT_RADIUS_PX
from smc.ui.tool import LABEL_END_LIVE

__all__ = [
    "GOTO_MARK_DURING_LIVE",
    "MARK_RADIUS_PX",
    "MAX_MARKS",
    "NO_FRAME_HERE",
    "TOO_MANY_MARKS",
    "field_z_um",
    "mark_near",
    "new_mark",
    "next_mark_name",
]

#: A click this close to a mark, in screen pixels of the drawn picture, is on it (D27): about
#: a fingertip on a touch screen, and the circle the image view draws around the mark is that one.
MARK_RADIUS_PX: Final = SPOT_RADIUS_PX

#: What the line says of a click that marks nothing (D24).
NO_FRAME_HERE: Final = "No frame of the scan here: mark on an imaged part of the well"

#: The most marks a plate holds: the time-lapse's cap on positions
#: (``TimelapseParams.positions``, which a test pins this to). It is the marks screen's to say:
#: the marks cannot be edited once the step is answered, so a 49th mark would end the recipe on
#: a refusal in the plugin's words that no screen can undo (FM-236's shape).
MAX_MARKS: Final = 48

#: What the line says of a click that would be the next mark past ``MAX_MARKS``.
TOO_MANY_MARKS: Final = (
    "{n} marks are the most a time-lapse takes: click a mark to remove it before "
    "marking another object"
)

#: A click on a mark with Drive on while Live goes: the stand is the operator's until they end
#: it (m5 §5.2), so the drive is refused with what to press, as a click on the map's well is
#: (``GOTO_REFUSED_DURING_LIVE``, m5 §23.2 D6).
GOTO_MARK_DURING_LIVE: Final = (
    f"live is running, so the stage did not move: press {LABEL_END_LIVE}, then click "
    "the mark again"
)


def next_mark_name(well: str, given: Mapping[str, int]) -> str:
    """The name the next mark of ``well`` takes: one more than the largest ``given`` there (D23).

    ``given`` is the run document's ``marks_given``: the numbers of removed marks stay in it.
    """
    return f"{well}_{given.get(well, 0) + 1}"


def mark_near(
    marks: Sequence[Mark], well: str, x_um: float, y_um: float, radius_um: float
) -> Mark | None:
    """The mark of ``well`` nearest the stage point, within ``radius_um``; ``None`` when none is (D27).

    Only ``well``'s marks: two wells' mosaics are never drawn together, so a click on one is
    never meant for another's mark. The nearest of those within the radius, so that two marks
    placed close together are each reachable from their own side; a tie goes to the first
    placed.
    """
    best: Mark | None = None
    best_um = math.inf
    for mark in marks:
        if mark.well != well:
            continue
        distance = math.hypot(mark.x_um - x_um, mark.y_um - y_um)
        if distance <= radius_um and distance < best_um:
            best, best_um = mark, distance
    return best


def field_z_um(frames: Sequence[ScanFrame], field: str) -> float | None:
    """The Z the scan read back with ``field``'s frame; ``None`` when it has none or read none (D24).

    The last frame of that name: a resumed scan that imaged a field again keeps its later
    frame, which is also the one the mosaic draws over the earlier.
    """
    for frame in reversed(frames):
        if frame.name == field:
            z_um = frame.z_um
            return z_um if z_um is not None and math.isfinite(z_um) else None
    return None


def new_mark(
    well: str,
    x_um: float,
    y_um: float,
    *,
    field: MosaicField | None,
    frames: Sequence[ScanFrame],
    given: Mapping[str, int],
) -> Mark | None:
    """The mark a click places at the stage point, ``None`` where nothing may be marked (D23, D24).

    ``field`` is the mosaic's field under the point (``WellMosaics.field_at`` or ``field_of``),
    ``None`` off every field; ``frames`` are the map scan's. ``None`` is returned off every field
    and on a frame with no Z, and the caller says ``NO_FRAME_HERE``.
    """
    if field is None:
        return None
    z_um = field_z_um(frames, field.name)
    if z_um is None:
        return None
    return Mark(
        name=next_mark_name(well, given),
        well=well,
        x_um=x_um,
        y_um=y_um,
        z_um=z_um,
        field=field.name,
    )
