"""``well-planes``' pure part: what a sweep asks, the next correction, and whose a plane is (m5 §30.13.3, ADR-0004).

The tool sweeps each next well around the plane the first well's offset names there, and turns
the sweep's peak into an autofocus offset by locked ``focus_by_um`` corrections: a factor of the
10x at the Ti2-E was measured between 5.9 and 10.8 units/µm, so one move can fall short by up to
45 % (m5 §30.13.1), hence a loop and not one move. Every decision here is tested on numbers; the
loop is ``plugin.py``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Final

from smc.plugins.cell_focus.algorithm import MIN_PLANES, Peak
from smc.plugins.slots.well_planes import AskedWhy, EdgeSide, PlaneSource

__all__ = [
    "LEFT_OUT_NEAR_PEAK",
    "MAX_CORRECTIONS",
    "PLANE_TOLERANCE_UM",
    "SAME_OFFSET_NATIVE",
    "asked_for_peak",
    "correction_steps",
    "edge_side",
    "left_out_near_peak",
    "next_correction",
    "source_of",
    "too_few_landed",
]

#: How close to the sweep's peak the lock must hold Z for the plane to be the sweep's (D60).
#: Chosen: about a sixth of the 10x's depth of field (NA 0.3: about 6 µm).
PLANE_TOLERANCE_UM: Final = 1.0
#: The corrections made before a lock that misses the plane is asked by hand (D60). Chosen:
#: three moves of a factor that errs by 45 % at worst leave under 10 % of the distance.
MAX_CORRECTIONS: Final = 3
#: Two offsets closer than this are one (D64): the Ti2-E's offset holds whole units (FM-119),
#: so a confirmation read back as the corrections left it differs by less than half a unit.
SAME_OFFSET_NATIVE: Final = 0.5
#: How many planes may be left out where a peak is made before the well ends (m5 §30.13.7
#: D82). Measured on the rig's curve (a Gaussian of 6 µm, ±30 µm at 2 µm): one left out
#: among the five planes the peak is made from moves it by at most half a step; two moved
#: it 2 µm, beyond ``PLANE_TOLERANCE_UM``.
LEFT_OUT_NEAR_PEAK: Final = 1


def too_few_landed(landed: int, planned: int) -> str | None:
    """Why a sweep with planes left out ends before its peak is sought; ``None`` with enough (D82).

    ``find_peak`` reads its noise between neighbouring planes and needs ``MIN_PLANES`` of
    them: fewer would let a peak's own curvature pass for noise.
    """
    if landed < MIN_PLANES:
        return (
            f"only {landed} of {planned} planes of the sweep landed on their target, "
            f"fewer than {MIN_PLANES}"
        )
    return None


def left_out_near_peak(
    landed_z_um: Sequence[float], left_out_um: Sequence[float], best_index: int
) -> tuple[float, ...]:
    """The targets left out where the peak is made, in their order (D82).

    The refined peak is the vertex through the smoothed best and its two smoothed
    neighbours, each a mean of three planes: the landed planes ``best_index - 2`` to
    ``best_index + 2``. A target strictly between the outer two would have been one of them.
    Called for a ``peak`` only, where both indices exist.

    Raises:
        ValueError: ``best_index - 2`` or ``best_index + 2`` is outside ``landed_z_um``
            (never wrapped around: a negative index would read the other end).
    """
    low_index, high_index = best_index - 2, best_index + 2
    if low_index < 0 or high_index >= len(landed_z_um):
        raise ValueError(
            f"best_index={best_index} has no two landed planes on each side among "
            f"{len(landed_z_um)}"
        )
    low, high = landed_z_um[low_index], landed_z_um[high_index]
    return tuple(t for t in left_out_um if low < t < high)


def edge_side(scores: Sequence[float]) -> EdgeSide | None:
    """The side of the sweep an ``at-edge`` peak lies beyond, read as ``find_peak`` reads it (m5 §30.13.8 D96).

    ``scores`` are those of the planes that landed, in increasing Z. ``find_peak`` smooths them
    over three neighbouring planes and says ``at-edge`` when the run of the smoothed maximum
    reaches the first or the last smoothed plane; ``Peak`` keeps neither index, so the side is
    read again here the same way: ``up`` (past the highest Z) when the run reaches the last
    smoothed plane and not the first, ``down`` when it reaches the first and not the last.
    ``None`` when it reaches neither or both (a curve ``find_peak`` calls ``flat``), or with
    fewer than three scores (no smoothed plane).
    """
    s = [float(v) for v in scores]
    if len(s) < 3 or not all(math.isfinite(v) for v in s):
        return None
    m = [(s[k] + s[k + 1] + s[k + 2]) / 3.0 for k in range(len(s) - 2)]
    top = max(m)
    first = m.index(top)
    last = first
    while last + 1 < len(m) and m[last + 1] == top:
        last += 1
    at_first, at_last = first == 0, last == len(m) - 1
    if at_last and not at_first:
        return "up"
    if at_first and not at_last:
        return "down"
    return None


def asked_for_peak(peak: Peak) -> AskedWhy:
    """Why the operator is asked after a sweep: ``confirm`` a peak, else focus by hand for its outcome."""
    if peak.outcome == "peak":
        return "confirm"
    return peak.outcome


def next_correction(best_z_um: float, z_now_um: float) -> float | None:
    """The signed move from ``z_now_um`` to the sweep's peak; ``None`` within ``PLANE_TOLERANCE_UM``.

    A Z that is not finite has no distance to the peak: its correction is ``None``, and the
    caller then finds the plane not reached (a NaN is never a move, FM-104).
    """
    if not (math.isfinite(best_z_um) and math.isfinite(z_now_um)):
        return None
    dz_um = best_z_um - z_now_um
    if abs(dz_um) <= PLANE_TOLERANCE_UM:
        return None
    return dz_um


def correction_steps(dz_um: float, max_step_um: float | None) -> tuple[float, ...]:
    """One correction as the locked moves the stand's offset jog guard lets through, in order.

    ``max_step_um`` is the profile's ``[safety] max_autofocus_offset_jog`` over the objective's
    factor, the farthest one ``focus_by_um`` may go unforced (the Ti2-E's 50 units at 5.9
    units/µm: 8.5 µm). ``None`` (no jog limit, or no factor): one move, which the layer then
    judges in its own words. The moves are equal, so none is a sliver, and each is guarded.
    """
    if max_step_um is None or not (math.isfinite(max_step_um) and max_step_um > 0.0):
        return (dz_um,)
    count = max(1, math.ceil(abs(dz_um) / max_step_um - 1e-9))
    return (dz_um / count,) * count


def source_of(
    asked: AskedWhy, offset: float, sweep_offset: float | None
) -> PlaneSource:
    """Whose the plane taken on the answer is: the sweep's when a confirmation left its offset, else the operator's (D64).

    ``sweep`` when the question was ``confirm`` and the offset read on the answer lies within
    ``SAME_OFFSET_NATIVE`` of the one the corrections left; a knob turned before the answer,
    and every focus by hand, are the operator's.
    """
    if (
        asked == "confirm"
        and sweep_offset is not None
        and abs(offset - sweep_offset) <= SAME_OFFSET_NATIVE
    ):
        return "sweep"
    return "operator"
