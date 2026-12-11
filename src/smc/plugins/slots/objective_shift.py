"""The objective-shift slot: the plate's shift between the map's objective and the scan's, from two wall edges (m3 §34).

``objective-shift`` images two edges of each well's wall under the objective the cells are
found with (the **origin**, the map's) and the one they are imaged with (the **target**, the
scan's), at one stage position per edge, fits each well's points as two circles of one
radius, and keeps the difference of the centres. The plate's value lives here, in the run
document, never in the profile (idea #912); ``nis-export`` adds it to the list's positions
(m3 §34 D10).

Every position is a stage position (``XYStage.position_um()``), never an image side
(FM-189). The shift is ``target centre - origin centre``: what to add to a position found
with the origin to have it with the target, the convention of ``objective_shift_um`` (m2
§13.2).
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from smc.plugins.api import PluginResult
from smc.plugins.slots.base import SlotValue
from smc.plugins.slots.plate import WallFrame, WallSide

__all__ = ["ObjectiveShiftResult", "ShiftEdge", "ShiftWell"]


class ShiftEdge(SlotValue):
    """One edge of a well's wall, imaged at both objectives.

    ``first`` is the objective that walked and centred its frame on the wall
    (``measure_side``); the other took one frame where the stage was. ``origin`` and
    ``target`` are the frames whose points were fitted, ``None`` when that objective found
    no wall. ``moved_um`` is the distance between the two frames' readbacks, ``None``
    unless both exist: about 0 when the second frame was taken where the first was, and
    the walk's distance when the second objective had to walk (m3 §34 D2). ``problem`` is
    why the edge was not measured, ``None`` when it was.
    """

    side: WallSide
    first: Literal["origin", "target"]
    origin: WallFrame | None
    target: WallFrame | None
    moved_um: float | None
    problem: str | None


class ShiftWell(SlotValue):
    """One well: its edges in the order taken, the two centres fitted with one radius, and its shift.

    ``shift_xy_um`` is ``target_centre_xy_um - origin_centre_xy_um``; ``problem`` says why
    the well gave none (an edge not found, a fit refused) and is ``None`` when it did.
    """

    well: str
    edges: tuple[ShiftEdge, ...]
    origin_centre_xy_um: tuple[float, float] | None
    target_centre_xy_um: tuple[float, float] | None
    radius_um: float | None
    rms_um: float | None
    shift_xy_um: tuple[float, float] | None
    problem: str | None


class ObjectiveShiftResult(PluginResult):
    """The plate's shift between two objectives, measured on its wells (m3 §34.3).

    ``shift_xy_um`` is the wells' mean when they agree within ``max_spread_um``, the one
    well's when only one was measured, and ``None`` when none was or when they disagree:
    ``problem`` then says why, and the wells are never averaged past the bound (D4).
    ``spread_um`` is the largest distance between two wells' shifts, ``None`` with fewer
    than two. ``profile_xy_um`` is the profile's ``[objectives]`` shift between the two,
    compared only (D8). ``calibration_origin`` and ``calibration_target`` are the
    documents the calibrations came from, as typed, or ``the run document``. ``folder``
    is run-relative (``objective-shift/<token>``), ``None`` when frames are not saved.
    """

    origin: str
    target: str
    wells: tuple[ShiftWell, ...]
    shift_xy_um: tuple[float, float] | None
    spread_um: float | None
    max_spread_um: float = Field(gt=0.0)
    problem: str | None
    profile_xy_um: tuple[float, float] | None
    calibration_origin: str
    calibration_target: str
    frames: int = Field(ge=0)
    folder: str | None
    elapsed_s: float = Field(ge=0.0)
