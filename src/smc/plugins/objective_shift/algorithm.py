"""The arithmetic of ``objective-shift``: two centres of one radius, the order of the edges, the plate's shift (m3 §34.2 D3, D4).

Pure: no device and no file. A well's wall is a circle, and the two objectives image it
through frames of two widths (the Ti2-E's 10x 1553 µm, its 40x 392 µm). A wall's position
read as the median projection of its points carries the arc's sagitta at the median
distance from the frame's centre line, which grows with the frame's width (about 24 µm over
the 10x frame against 1.5 µm over the 40x's at a 96-well's radius), and the shift's
component along the wall moves where the frame's centre line meets the circle: a
difference of projections is off by both (m3 §34.1). So both objectives' points of one
well are fitted as two circles of **one** radius, and the shift is the difference of the
two centres, whatever the widths (``fit_two_centres``).

No matrix product on coordinates (FM-131): the Jacobian is built element by element and
solved with ``np.linalg.lstsq``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

import numpy as np
import numpy.typing as npt

from smc.plugins.objective_offsets.algorithm import mean_shift_um, spread_um
from smc.plugins.slots.plate import WallSide

__all__ = [
    "DEFAULT_MAX_SPREAD_UM",
    "DEFAULT_SEARCH_UM",
    "DEFAULT_SIDES",
    "MAX_ITERATIONS",
    "MAX_WELLS",
    "MIN_ARC_SPAN_DEG",
    "MIN_POINTS",
    "PROFILE_BOUND_UM",
    "RMS_PIXELS",
    "Z_RETURN_UM",
    "Objective",
    "TwoCentres",
    "edge_order",
    "fit_two_centres",
    "plate_shift",
]

Objective = Literal["origin", "target"]

#: At most this many wells in one run: four turns each for two edges, over a loaded plate.
MAX_WELLS: Final = 4
#: The top of the well and its side, as the owner's method takes them (#924).
DEFAULT_SIDES: Final[tuple[WallSide, WallSide]] = ("+Y", "-X")
#: How far the wall may lie from its nominal place: the stand's one number (167 µm across,
#: session 7) and a margin. Chosen.
DEFAULT_SEARCH_UM: Final = 300.0
#: The wells may disagree by this much (the issue's bound). Chosen.
DEFAULT_MAX_SPREAD_UM: Final = 5.0
#: The plate's shift may differ from the profile's by this much before a line says so:
#: twice the wells' bound. Chosen.
PROFILE_BOUND_UM: Final = 10.0
#: A fit whose rms is above this many pixels of the coarser objective is refused (0.16 to
#: 0.22 µm measured on the demo at 1 µm/px, m3 §34.1). Chosen.
RMS_PIXELS: Final = 3.0
#: Gauss-Newton gives up after this many steps.
MAX_ITERATIONS: Final = 50
#: How far Z may come back from an objective's first Z in the run after a turn to it (the
#: Ti2-E's turn steps differ by 0.6 µm a round trip at most, m3 §34 D6). Chosen.
Z_RETURN_UM: Final = 5.0
#: Each objective needs at least this many points.
MIN_POINTS: Final = 3
#: Each objective's points must spread over this angle around the start centre, so that two
#: edges, not one arc, fix its centre: a single 10x arc at a 96-well's radius spans 28°, two
#: edges a quarter turn apart about 100°. Chosen between the two.
MIN_ARC_SPAN_DEG: Final = 45.0
#: A Gauss-Newton step shorter than this, in µm, is convergence.
_STEP_TOLERANCE_UM: Final = 1e-7


@dataclass(frozen=True, slots=True)
class TwoCentres:
    """Two circles of one radius: the origin's centre, the target's, the radius and the rms of the distances to them."""

    origin_xy_um: tuple[float, float]
    target_xy_um: tuple[float, float]
    radius_um: float
    rms_um: float


def _checked(points_um: npt.NDArray[np.float64], name: str) -> npt.NDArray[np.float64]:
    """``points_um`` as an ``(n, 2)`` float array of finite numbers with ``n >= MIN_POINTS``, or the refusal."""
    points = np.asarray(points_um, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 2:
        raise ValueError(f"the {name} points must be (n, 2), got {points.shape}")
    if points.shape[0] < MIN_POINTS:
        raise ValueError(
            f"{points.shape[0]} {name} points are too few to fit a circle: "
            f"{MIN_POINTS} at least"
        )
    finite = int(np.count_nonzero(np.isfinite(points)))
    if finite != points.size:
        raise ValueError(f"the {name} points hold a value that is not a finite number")
    return points


def _span_deg(points: npt.NDArray[np.float64], centre: tuple[float, float]) -> float:
    """The angle the points cover around ``centre``: a full turn less the largest gap between two of them."""
    angles = np.sort(np.arctan2(points[:, 1] - centre[1], points[:, 0] - centre[0]))
    gaps = np.diff(angles)
    wrap = angles[0] + 2.0 * math.pi - angles[-1]
    largest = max(float(gaps.max()) if gaps.size else 0.0, float(wrap))
    return math.degrees(2.0 * math.pi - largest)


def fit_two_centres(
    origin_points_um: npt.NDArray[np.float64],
    target_points_um: npt.NDArray[np.float64],
    *,
    start_xy_um: tuple[float, float],
    start_radius_um: float,
) -> TwoCentres:
    """Fit the origin's and the target's points as two circles of one radius, by Gauss-Newton (m3 §34 D3).

    Five unknowns: the two centres and the radius. Each point's residual is its distance to
    its own objective's centre minus the radius; both centres start at ``start_xy_um`` (the
    well's centre) and the radius at ``start_radius_um`` (the plate's nominal). The radius
    is fitted, not held at the plate's: held at nominal +-50 µm it moved the shift by 0.5 to
    1.4 µm on the demo (m3 §34.1).

    Raises:
        ValueError: Fewer than ``MIN_POINTS`` points for an objective, a point that is not
            finite, an objective's points that cover less than ``MIN_ARC_SPAN_DEG`` around
            the start (one arc: its centre slides along its normal with the radius), a
            start that is not finite and positive, a step that is not finite, or no
            convergence in ``MAX_ITERATIONS``.
    """
    origin = _checked(origin_points_um, "origin")
    target = _checked(target_points_um, "target")
    if not (
        math.isfinite(start_xy_um[0])
        and math.isfinite(start_xy_um[1])
        and math.isfinite(start_radius_um)
        and start_radius_um > 0.0
    ):
        raise ValueError(
            f"the start ({start_xy_um!r}, radius {start_radius_um!r}) is not finite and "
            "positive"
        )
    for points, name in ((origin, "origin"), (target, "target")):
        span = _span_deg(points, start_xy_um)
        if span < MIN_ARC_SPAN_DEG:
            raise ValueError(
                f"the {name} points cover {span:.0f}° of the wall around the well's "
                f"centre, less than {MIN_ARC_SPAN_DEG:g}°: one arc, not two edges"
            )

    n_origin = origin.shape[0]
    xs = np.concatenate((origin[:, 0], target[:, 0]))
    ys = np.concatenate((origin[:, 1], target[:, 1]))
    is_origin = np.zeros(xs.size, dtype=bool)
    is_origin[:n_origin] = True
    ox, oy = start_xy_um
    tx, ty = start_xy_um
    radius = start_radius_um
    for _ in range(MAX_ITERATIONS):
        cx = np.where(is_origin, ox, tx)
        cy = np.where(is_origin, oy, ty)
        dx = xs - cx
        dy = ys - cy
        distance = np.hypot(dx, dy)
        if not bool(np.all(distance > 0.0)):
            raise ValueError("a point lies on a centre: no direction to fit along")
        residual = distance - radius
        ux = dx / distance
        uy = dy / distance
        jacobian = np.zeros((xs.size, 5), dtype=np.float64)
        jacobian[:, 0] = np.where(is_origin, -ux, 0.0)
        jacobian[:, 1] = np.where(is_origin, -uy, 0.0)
        jacobian[:, 2] = np.where(is_origin, 0.0, -ux)
        jacobian[:, 3] = np.where(is_origin, 0.0, -uy)
        jacobian[:, 4] = -1.0
        step, _residuals, rank, _sv = np.linalg.lstsq(jacobian, -residual, rcond=None)
        if rank < 5:
            raise ValueError(
                "the points do not fix two centres and a radius: they are one arc"
            )
        if not bool(np.all(np.isfinite(step))):
            raise ValueError("the fit's step is not a finite number")
        ox += float(step[0])
        oy += float(step[1])
        tx += float(step[2])
        ty += float(step[3])
        radius += float(step[4])
        if float(np.max(np.abs(step))) < _STEP_TOLERANCE_UM:
            break
    else:
        raise ValueError(f"the fit did not converge in {MAX_ITERATIONS} steps")

    cx = np.where(is_origin, ox, tx)
    cy = np.where(is_origin, oy, ty)
    residual = np.hypot(xs - cx, ys - cy) - radius
    rms = math.sqrt(math.fsum(float(r) * float(r) for r in residual) / residual.size)
    return TwoCentres(
        origin_xy_um=(ox, oy),
        target_xy_um=(tx, ty),
        radius_um=radius,
        rms_um=rms,
    )


def edge_order(
    wells: Sequence[str],
    sides: tuple[WallSide, WallSide],
    first: Objective,
) -> tuple[tuple[str, WallSide, Objective], ...]:
    """Every edge in the order taken, with the objective that walks first for it (m3 §34 D2).

    The objective in place goes first; after an edge the turret is at the other one, which
    then goes first for the next edge, so the turret turns once per edge. Starting at the
    target with an even number of edges (two per well), the run ends at the target.
    """
    order: list[tuple[str, WallSide, Objective]] = []
    now: Objective = first
    for well in wells:
        for side in sides:
            order.append((well, side, now))
            now = "origin" if now == "target" else "target"
    return tuple(order)


def plate_shift(
    shifts: Sequence[tuple[float, float]], max_spread_um: float
) -> tuple[tuple[float, float] | None, float | None]:
    """The plate's shift and the wells' spread: their mean only when they agree (m3 §34 D4).

    No well: ``(None, None)``. One: its shift, no spread. Two or more: the spread is the
    largest distance between two wells' shifts (``spread_um``); within ``max_spread_um`` the
    shift is their mean, past it ``None``: the wells are never averaged past the bound.
    """
    if not shifts:
        return None, None
    if len(shifts) == 1:
        return shifts[0], None
    spread = spread_um(shifts)
    # `not <=`: a spread that is not a number is past the bound (FM-104).
    if not spread <= max_spread_um:
        return None, spread
    return mean_shift_um(shifts), spread
