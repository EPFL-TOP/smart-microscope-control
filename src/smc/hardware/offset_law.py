"""The seed of a first lock, from an objective's offset law (m2 §12.14 D21).

On the Ti2-E a first lock from the offset's floor drops Z some 1200 µm under
the cells, and the operator then turns the knob all the way back (#912). With
a law measured for the objective (``[autofocus.offset_law."<label>"]``), the
first lock is seeded instead with the offset whose plane lies ``below_um``
under the Z the operator focused by eye. This module is the pure arithmetic:
no device, no lock, so that every case is tested on numbers alone.

The law's constant moved by -66 to +57 µm from plate to plate (#1047), so a
law with ``probe_below_um`` takes two locks (m2 §12.14.4): the first aimed
that far under, Z read under it gives this place's constant
(``place_constant_um``, from reads that agree, ``agreed_z_um``), and the
second seed is ``seed_offset`` with that constant as its intercept.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Sequence

    from smc.hardware.profile import OffsetLaw

__all__ = ["SeedOutcome", "agreed_z_um", "place_constant_um", "seed_offset"]


@dataclass(frozen=True)
class SeedOutcome:
    """The seed, or why there is none, and the Z its plane was aimed at."""

    #: A whole number of the offset's units; ``None``: no seed, ``why`` says why.
    offset: float | None
    #: Where the seed's plane lies by the law: ``below_um`` from the Z by eye,
    #: away from the sample.
    target_um: float
    why: str = ""


def seed_offset(
    law: OffsetLaw,
    z_eye_um: float,
    *,
    away: Literal["decreasing", "increasing"],
    limits: tuple[float, float],
    below_um: float | None = None,
    intercept_um: float | None = None,
) -> SeedOutcome:
    """The offset that seeds a first lock from Z by eye, or why there is none (m2 §12.14 D21).

    ``below_um`` and ``intercept_um`` replace the law's own for one call
    (§12.14.4): the first of two locks is aimed ``probe_below_um`` under (D29),
    the second from the constant read under the first (D31). An override that
    is not a finite number gives no seed, never a ``ValueError`` from
    ``math.floor``: it comes from a Z read, which a device may answer with nan.

    The target lies ``below_um`` away from the sample: under Z on a
    ``"decreasing"`` stand, above it on an ``"increasing"`` one. The offset is
    rounded down to a whole unit: the Ti2-E holds whole units (FM-119), and
    the profile makes a lower offset name a plane away from the sample (D20),
    so rounding never brings the seed nearer the sample. No seed when Z is
    not a finite number, when it lies outside the range the law was measured
    over (bounds included), when the offset is at or below the floor (the
    floor's own first lock is then taken), or when it lies above the upper
    soft limit.

    Args:
        law: The law of the objective in place.
        z_eye_um: Z as the operator left it, focused by eye with the autofocus off.
        away: ``[safety] z_away_from_sample``.
        limits: ``[safety] autofocus_offset_soft_limits``; the lower bound is the floor.
        below_um: How far under Z by eye to aim; ``None``: the law's.
        intercept_um: The constant to aim from; ``None``: the law's.
    """
    aim = law.below_um if below_um is None else below_um
    intercept = law.intercept_um if intercept_um is None else intercept_um
    below = aim if away == "decreasing" else -aim
    target = z_eye_um - below
    if not math.isfinite(z_eye_um):
        return SeedOutcome(None, target, f"Z {z_eye_um!r} µm is not a finite number")
    if not math.isfinite(aim):
        return SeedOutcome(None, target, f"below_um {aim!r} µm is not a finite number")
    if not math.isfinite(intercept):
        return SeedOutcome(
            None, target, f"the intercept {intercept!r} µm is not a finite number"
        )
    low, high = law.z_range_um
    if not low <= z_eye_um <= high:
        return SeedOutcome(
            None,
            target,
            f"Z {z_eye_um:.2f} µm lies outside the law's measured range "
            f"[{low:g}, {high:g}] µm",
        )
    offset = float(math.floor((target - intercept) / law.um_per_unit))
    floor, ceiling = limits
    if offset <= floor:
        return SeedOutcome(
            None,
            target,
            f"the law gives offset {offset:g} for Z {target:.2f} µm, at or below the "
            f"floor ({floor:g})",
        )
    if offset > ceiling:
        return SeedOutcome(
            None,
            target,
            f"the law gives offset {offset:g} for Z {target:.2f} µm, above the "
            f"offset's soft limits ({ceiling:g})",
        )
    return SeedOutcome(offset, target)


def place_constant_um(law: OffsetLaw, z_lock_um: float, offset: float) -> float:
    """The law's constant at this place: Z read under a lock at ``offset``, less the slope's part.

    The slope held to about 4 µm over 7500 units across three plates, while
    the constant moved by -66 to +57 µm (m2 §12.14.1): so only the constant is
    read again at each place, and the slope is the law's (§12.14.4 D30).
    """
    return z_lock_um - law.um_per_unit * offset


def agreed_z_um(reads: Sequence[float], tolerance_um: float) -> float | None:
    """The median of ``reads`` when they agree; ``None`` when one is no number or they spread.

    They agree when every read is finite and they lie within ``tolerance_um``
    of each other (m2 §12.14.4 D30). A read 8 µm late among three (#1044) is
    refused by the spread, never outvoted by two that agree: a verdict from
    one read is FM-39, and two of three would choose between a constant 0 and
    8 µm off. No reads agree on nothing.
    """
    values = list(reads)
    if not values or not all(math.isfinite(value) for value in values):
        return None
    if max(values) - min(values) > tolerance_um:
        return None
    return float(statistics.median(values))
