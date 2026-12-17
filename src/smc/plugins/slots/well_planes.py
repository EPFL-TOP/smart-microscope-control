"""The wells' planes' slot: each well's autofocus offset and Z at its cells, and the checkpoint of a question (m5 §30.13.3).

``well-planes`` measures, in each well clicked but the first, the plane of the cells at the map
objective, and takes it as an autofocus offset the lock has seen; the first well's is the
operator's own lock (the reference). The map's scan then engages each well at its own offset
(``ScanParams.well_offsets``). A well whose plane the operator must confirm or focus by hand
ends the run asking, and its checkpoint says which well and why.
"""

from __future__ import annotations

from typing import Any, Final, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    SerializationInfo,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from smc.plugins.api import PluginResult
from smc.plugins.cell_focus.algorithm import ScoreName
from smc.plugins.slots.base import SlotValue
from smc.plugins.slots.cell_focus import FocusSweep

__all__ = [
    "EDGE_WORDS",
    "WHY_WORDS",
    "Z_MOVED_UNLOCKED",
    "AskedWhy",
    "EdgeSide",
    "PlaneSource",
    "SweepSoFar",
    "WellPlane",
    "WellPlanesCheckpoint",
    "WellPlanesResult",
    "signed_um",
    "why_words",
]

#: Where a well's plane comes from: the operator's lock in the first well, the sweep's peak
#: confirmed as it was, or the operator's focus (a knob turned, or a focus by hand).
PlaneSource = Literal["reference", "sweep", "operator"]
#: Why the operator was asked in a well: ``confirm`` the sweep's plane, or focus by hand for
#: the sweep's outcome (``flat``, ``at-edge``, ``two-peaks``), a lock that did not come
#: (``no-lock``), or one that did not reach the plane the sweep found (``off-target``).
AskedWhy = Literal["confirm", "flat", "at-edge", "two-peaks", "no-lock", "off-target"]
#: The side of a sweep an ``at-edge`` peak lies beyond (m5 §30.13.8 D96): ``up`` past its
#: highest Z, ``down`` past its lowest.
EdgeSide = Literal["up", "down"]

#: Why a well is focused by hand, in the question's words (D63): ``{range}`` the half-range
#: in µm, ``{first}`` the first well. They live with the slot, not the tool, because the
#: recipe that asks the question may import no tool (its import test).
WHY_WORDS: Final[dict[str, str]] = {
    "flat": "no peak within {range} µm of {first}'s plane",
    "at-edge": "the sharpest plane at the sweep's edge",
    "two-peaks": "two planes of cells",
    "no-lock": "the autofocus did not lock there",
    "off-target": "the lock did not reach the plane it found",
}
#: An ``at-edge`` with its side, in the operator's words (D96): up is higher Z, where the
#: stands that run ``well-planes`` (a lock that follows the plate's bottom: the Ti2-E) put a
#: plane of cells above the sweep. The issue's case: the cells 56 µm above a wrong first focus.
EDGE_WORDS: Final[dict[str, str]] = {
    "up": "the cells are likely higher up",
    "down": "the cells are likely lower down",
}
#: The refusal of an answer given with Z moved and the autofocus off (D64, FM-118): a lock now
#: would drive Z to the offset's plane, not to where the operator focused.
Z_MOVED_UNLOCKED: Final = (
    "Z was moved in {well} with the autofocus off, and a lock would leave that plane: lock "
    "the autofocus there, focus with the focus knob, then press Try again"
)


def signed_um(dz_um: float) -> str:
    """``+15.0``: a difference with its sign and one decimal, never ``-0.0``.

    A well at the first one's plane is read a few nm below it as often as above, and the
    operator asked to check a ``-0.0 µm`` would look for a difference that is not there.
    """
    return f"{round(dz_um, 1) + 0.0:+.1f}"


def why_words(
    asked: AskedWhy, *, range_um: float, first: str, edge: EdgeSide | None = None
) -> str:
    """The words of a focus by hand, for ``asked``; ``confirm`` has none and is refused.

    An ``at-edge`` with a side says where to turn the knob (D96); without one (a checkpoint
    written before the side was read) it keeps the old words.
    """
    if asked == "confirm":
        raise ValueError("a confirmation is not a focus by hand: it has no why")
    if asked == "at-edge" and edge is not None:
        return EDGE_WORDS[edge]
    return WHY_WORDS[asked].format(range=f"{range_um:g}", first=first)


class WellPlane(SlotValue):
    """One well's plane: its source, and the Z and the offset read under the lock there.

    ``dz_um`` is the sweep's peak minus its centre (the reference's plane in that well),
    ``None`` without a peak; ``sweep`` the sweep made there, ``None`` for the reference;
    ``asked`` why the operator was asked, ``None`` for the reference.
    """

    well: str
    source: PlaneSource
    #: Read under the lock, after the plane was taken.
    z_um: float
    #: Read back, in the autofocus's own units.
    pfs_offset: float
    dz_um: float | None = None
    sweep: FocusSweep | None = None
    asked: AskedWhy | None = None


class WellPlanesResult(PluginResult):
    """Every well's plane, in the order of the wells given; the first is the reference.

    ``replaced`` holds the planes taken from an earlier first focus that the operator
    focused again (m5 §30.13.8 D92), the old reference first, in the order they were
    replaced: none of them is used, and they stay in the record.
    """

    objective: str | None
    reference: str
    planes: tuple[WellPlane, ...]
    replaced: tuple[WellPlane, ...] = ()

    @model_serializer(mode="wrap")
    def _leave_out_nothing_replaced(
        self, handler: SerializerFunctionWrapHandler, info: SerializationInfo
    ) -> dict[str, Any]:
        # A result with nothing replaced is written exactly as before #1046, so an older smc
        # still reads it: its model refuses a key it does not know (FM-107).
        data: dict[str, Any] = handler(self)
        if not self.replaced:
            data.pop("replaced", None)
        return data


class SweepSoFar(SlotValue):
    """The curve a well's sweep had read when something ended it (m5 §30.13.7 D83, #1044).

    Kept in the checkpoint of a failed or stopped run, so that a sweep that found its peak
    and then failed is not lost to the log. ``z_um`` and ``scores`` are the readbacks and
    scores of the planes that landed (none is allowed: a drive that never lands);
    ``left_out_um`` the planned targets of the planes that did not; ``best_z_um`` the
    refined peak when ``find_peak`` had found one before the end; ``error`` what ended it,
    one line (``<Type>: <first line>`` for an exception, the tool's own reason otherwise).
    """

    well: str
    score: ScoreName
    centre_um: float
    #: The readbacks of the planes that landed, increasing.
    z_um: tuple[float, ...]
    #: As long as ``z_um``.
    scores: tuple[float, ...]
    left_out_um: tuple[float, ...]
    best_z_um: float | None
    error: str

    @model_validator(mode="after")
    def _a_curve_holds_together(self) -> SweepSoFar:
        if len(self.z_um) != len(self.scores):
            raise ValueError(
                f"z_um and scores must have the same length, got {len(self.z_um)} "
                f"and {len(self.scores)}"
            )
        return self


class WellPlanesCheckpoint(BaseModel):
    """What a resume needs: the planes taken so far, and the question that waits, if any.

    ``asked_well`` and ``asked`` name the well the run ended asking in and why; both are
    ``None`` when no question waits (a STOP between two wells, after the reference was read):
    the resume then goes on with the next well (#926's Plan deviation). ``sweep_offset`` is
    the offset the corrections left, ``None`` when the operator was asked to focus by hand;
    ``left_z_um`` the Z the run left, read under the lock, against which a Z moved with the
    autofocus off is refused on resume (FM-118). ``failed_sweep`` is the curve of a sweep
    that something ended (D83); the next save replaces the checkpoint whole (FM-70), so a
    resume that measures the well again keeps none.

    ``refocus`` marks the question in the first well after the operator asked to focus it
    again (m5 §30.13.8 D91): ``asked_well`` is the first well, ``asked`` is ``None``, and the
    answer takes a new reference (D92). ``replaced`` holds the planes taken from an earlier
    first focus, carried on by every save (FM-70); ``edge`` the side of an ``at-edge``
    question (D96).
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    planes: tuple[WellPlane, ...]
    asked_well: str | None = None
    asked: AskedWhy | None = None
    sweep: FocusSweep | None = None
    dz_um: float | None = None
    sweep_offset: float | None = None
    left_z_um: float
    range_um: float
    failed_sweep: SweepSoFar | None = None
    refocus: bool = False
    replaced: tuple[WellPlane, ...] = ()
    edge: EdgeSide | None = None

    @model_serializer(mode="wrap")
    def _leave_out_no_failed_sweep(
        self, handler: SerializerFunctionWrapHandler, info: SerializationInfo
    ) -> dict[str, Any]:
        # A checkpoint with no failed sweep, no focus again, nothing replaced and no side is
        # written exactly as before #1044 and #1046, so an older smc still reads it: its
        # model refuses a key it does not know (FM-107).
        data: dict[str, Any] = handler(self)
        if self.failed_sweep is None:
            data.pop("failed_sweep", None)
        if not self.refocus:
            data.pop("refocus", None)
        if not self.replaced:
            data.pop("replaced", None)
        if self.edge is None:
            data.pop("edge", None)
        return data
