"""The wells' planes' slot: each well's autofocus offset and Z at its cells, and the checkpoint of a question (m5 §30.13.3).

``well-planes`` measures, in each well clicked but the first, the plane of the cells at the map
objective, and takes it as an autofocus offset the lock has seen; the first well's is the
operator's own lock (the reference). The map's scan then engages each well at its own offset
(``ScanParams.well_offsets``). A well whose plane the operator must confirm or focus by hand
ends the run asking, and its checkpoint says which well and why.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from smc.plugins.api import PluginResult
from smc.plugins.slots.base import SlotValue
from smc.plugins.slots.cell_focus import FocusSweep

__all__ = [
    "AskedWhy",
    "PlaneSource",
    "WellPlane",
    "WellPlanesCheckpoint",
    "WellPlanesResult",
]

#: Where a well's plane comes from: the operator's lock in the first well, the sweep's peak
#: confirmed as it was, or the operator's focus (a knob turned, or a focus by hand).
PlaneSource = Literal["reference", "sweep", "operator"]
#: Why the operator was asked in a well: ``confirm`` the sweep's plane, or focus by hand for
#: the sweep's outcome (``flat``, ``at-edge``, ``two-peaks``), a lock that did not come
#: (``no-lock``), or one that did not reach the plane the sweep found (``off-target``).
AskedWhy = Literal["confirm", "flat", "at-edge", "two-peaks", "no-lock", "off-target"]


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
    """Every well's plane, in the order of the wells given; the first is the reference."""

    objective: str | None
    reference: str
    planes: tuple[WellPlane, ...]


class WellPlanesCheckpoint(BaseModel):
    """What a resume needs: the planes taken so far, and the question that waits, if any.

    ``asked_well`` and ``asked`` name the well the run ended asking in and why; both are
    ``None`` when no question waits (a STOP between two wells, after the reference was read):
    the resume then goes on with the next well (#926's Plan deviation). ``sweep_offset`` is
    the offset the corrections left, ``None`` when the operator was asked to focus by hand;
    ``left_z_um`` the Z the run left, read under the lock, against which a Z moved with the
    autofocus off is refused on resume (FM-118).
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
