"""The seed of a first lock, from an objective's offset law (m2 §12.14 D21).

On the Ti2-E a first lock from the offset's floor drops Z some 1200 µm under
the cells, and the operator then turns the knob all the way back (#912). With
a law measured for the objective (``[autofocus.offset_law."<label>"]``), the
first lock is seeded instead with the offset whose plane lies ``below_um``
under the Z the operator focused by eye. This module is the pure arithmetic:
no device, no lock, so that every case is tested on numbers alone.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from smc.hardware.profile import OffsetLaw

__all__ = ["SeedOutcome", "seed_offset"]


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
) -> SeedOutcome:
    """The offset that seeds a first lock from Z by eye, or why there is none (m2 §12.14 D21).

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
    """
    below = law.below_um if away == "decreasing" else -law.below_um
    target = z_eye_um - below
    if not math.isfinite(z_eye_um):
        return SeedOutcome(None, target, f"Z {z_eye_um!r} µm is not a finite number")
    low, high = law.z_range_um
    if not low <= z_eye_um <= high:
        return SeedOutcome(
            None,
            target,
            f"Z {z_eye_um:.2f} µm lies outside the law's measured range "
            f"[{low:g}, {high:g}] µm",
        )
    offset = float(math.floor((target - law.intercept_um) / law.um_per_unit))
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
