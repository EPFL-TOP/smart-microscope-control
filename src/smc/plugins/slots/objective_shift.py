"""The objective-shift slot: the plate's shift between the map's objective and the scan's, from the texture two frames of each wall edge share (m3 §34, §34.8).

``objective-shift`` images two edges of each well's wall under the objective the cells are
found with (the **origin**, the map's) and the one they are imaged with (the **target**, the
scan's), at one stage position per edge, and measures what moves the **texture** inside the
well between the two frames of an edge (``smc.plugins.objective_shift.texture``): the walls
place the frames, they do not give the shift (§34.8: the wall is not the same edge in phase
contrast at the 10x and in DIC at the 40x). The plate's value lives here, in the run
document, never in the profile (idea #912); ``nis-export`` adds it to the list's positions
(m3 §34 D10) when it was measured from the texture (D17).

Every position is a stage position (``XYStage.position_um()``), never an image side
(FM-189). The shift is ``target - origin``: what to add to a position found with the origin
to have it with the target, the convention of ``objective_shift_um`` (m2 §13.2).

The fields #1043 added (``ShiftEdge.texture``, ``ShiftWell.walls_shift_xy_um``,
``ObjectiveShiftResult.measured_from``) and the two #1056 added (the matrices each objective
was measured with) are left out of the written record when ``None``,
as ``NisExportResult.offset_um`` is, so that a record without them is written as before and
an older smc reads it (FM-107); a record written before them loads here with ``None``.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer

from smc.plugins.api import PluginResult
from smc.plugins.geometry import Matrix2
from smc.plugins.slots.base import SlotValue
from smc.plugins.slots.plate import WallFrame, WallSide

__all__ = ["EdgeTexture", "ObjectiveShiftResult", "ShiftEdge", "ShiftWell"]


class EdgeTexture(SlotValue):
    """What the texture of an edge's two frames said of the shift (m3 §34.8.3).

    ``shift_xy_um`` is ``target - origin`` in stage µm, ``None`` when the texture did not
    tell, and then ``problem`` says why (too little of the well inside the target's wall, a
    best match that is not ``MIN_TEXTURE_RATIO`` times the next). ``peak`` is the best
    normalised correlation and ``ratio`` the best over the next best, ``None`` when no match
    was tried.
    """

    shift_xy_um: tuple[float, float] | None
    peak: float | None
    ratio: float | None
    problem: str | None


class ShiftEdge(SlotValue):
    """One edge of a well's wall, imaged at both objectives.

    ``first`` is the objective that walked and centred its frame on the wall
    (``measure_side``); the other took one frame where the stage was. ``origin`` and
    ``target`` are the frames the wall was found in, ``None`` when that objective found no
    wall. ``moved_um`` is the distance between the two frames' readbacks, ``None``
    unless both exist: about 0 when the second frame was taken where the first was, and
    the walk's distance when the second objective had to walk (m3 §34 D2). ``problem`` is
    why the edge was not measured, ``None`` when it was. ``texture`` is what the two
    frames' texture said (m3 §34.8 D13), ``None`` when the edge has a ``problem`` and in a
    record from before #1043.
    """

    side: WallSide
    first: Literal["origin", "target"]
    origin: WallFrame | None
    target: WallFrame | None
    moved_um: float | None
    problem: str | None
    texture: EdgeTexture | None = None

    @model_serializer(mode="wrap")
    def _leave_out_a_texture_not_measured(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if self.texture is None:
            data.pop("texture", None)
        return data


class ShiftWell(SlotValue):
    """One well: its edges in the order taken, the walls' two circles, and its shift.

    ``shift_xy_um`` is the well's shift **from the texture of its edges** (m3 §34.8 D14)
    since #1043: their mean when two lie within ``max_spread_um``, one's when only one
    gave a shift; ``problem`` says why the well gave none. A record whose result has no
    ``measured_from`` holds the walls' instead: ``target_centre_xy_um -
    origin_centre_xy_um``. The two centres, the radius and the rms are the fit of the walls'
    points as two circles of one radius, kept as a **record** (D15): their difference is
    ``walls_shift_xy_um`` and is never applied, because the two objectives do not see the
    wall at one place; ``None`` when the fit was refused or past its bounds.
    """

    well: str
    edges: tuple[ShiftEdge, ...]
    origin_centre_xy_um: tuple[float, float] | None
    target_centre_xy_um: tuple[float, float] | None
    radius_um: float | None
    rms_um: float | None
    shift_xy_um: tuple[float, float] | None
    problem: str | None
    walls_shift_xy_um: tuple[float, float] | None = None

    @model_serializer(mode="wrap")
    def _leave_out_walls_not_fitted(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if self.walls_shift_xy_um is None:
            data.pop("walls_shift_xy_um", None)
        return data


class ObjectiveShiftResult(PluginResult):
    """The plate's shift between two objectives, measured on its wells (m3 §34.3, §34.8).

    ``shift_xy_um`` is the wells' mean when they agree within ``max_spread_um``, the one
    well's when only one was measured, and ``None`` when none was or when they disagree:
    ``problem`` then says why, and the wells are never averaged past the bound (D4).
    ``spread_um`` is the largest distance between two wells' shifts, ``None`` with fewer
    than two. ``profile_xy_um`` is the profile's ``[objectives]`` shift between the two,
    compared only (D8). ``calibration_origin`` and ``calibration_target`` are the
    documents the calibrations came from, as typed, or ``the run document``. ``folder``
    is run-relative (``objective-shift/<token>``), ``None`` when frames are not saved.

    ``measured_from`` says how the shift was measured: ``"texture"`` (the texture both
    frames of each edge share, m3 §34.8) for every record this code writes; ``None`` for
    a record of the code before #1043, whose ``shift_xy_um`` is the walls' fit and is wrong
    where the two objectives see the wall apart (the Ti2-E, 2026-12-15): ``nis-export``
    applies none (D17).

    ``origin_matrix_um_per_px`` and ``target_matrix_um_per_px`` are the ``matrix_um_per_px``
    of the calibration of each objective **as the run measured with it** (``(dx, dy) = M @
    (d_col, d_row)``, µm; m3 §34.9 D21), one for each objective and never one for each edge.
    ``calibration_origin`` and ``calibration_target`` only name the documents, and
    ``the run document`` is replaced by any later run of ``camera-calibration`` while a typed
    path lies on the PC that ran the measure: the overlay of the operator's tool draws the
    two frames with these matrices, so that it draws what the measure saw. ``None`` in a
    record written before #1056 (the overlay then says it cannot be drawn); both are left
    out of the written record when ``None``, as ``measured_from`` is (FM-107).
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
    measured_from: Literal["texture"] | None = None
    origin_matrix_um_per_px: Matrix2 | None = None
    target_matrix_um_per_px: Matrix2 | None = None

    @model_serializer(mode="wrap")
    def _leave_out_a_measure_not_named(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if self.measured_from is None:
            data.pop("measured_from", None)
        if self.origin_matrix_um_per_px is None:
            data.pop("origin_matrix_um_per_px", None)
        if self.target_matrix_um_per_px is None:
            data.pop("target_matrix_um_per_px", None)
        return data
