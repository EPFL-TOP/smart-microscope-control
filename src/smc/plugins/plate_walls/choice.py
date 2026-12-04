"""Which wells ``plate-walls`` measures when nobody names them, and what it says about the choice (m3 §33).

The pure part of the choice: numbers and names in, a well's name out, and the texts. It
reads no plan's stage, no camera and no clock, so the order is tested without a stand.
The loop that measures the wells is ``plugin.py``'s, and the measurement of a well is
``loop.py``'s.

* **A candidate is a well whose whole walk the stage can make** (D3): its estimated
  centre, plus and minus ``wall_reach_um`` on each axis, lies inside the soft limits, by
  the layer's own test (``low <= v <= high``), so that no frame of a candidate's walk is a
  move the layer will refuse. ``REACH_MARGIN_UM`` is not this: it is the operator's room
  after *Go to*, and would keep wells whose walk leaves the travel by 10 mm.
* **The order is farthest first** (D4): the first well is the one farthest from the
  candidates' centroid, then each next one is the candidate whose nearest measured well is
  farthest. A long baseline pins the rotation down, and the third well checks the fit. The
  distances are rounded to a nanometre and a tie goes to the plate's own order, so two runs
  choose the same wells. **The rule is assumed** (FM-267): no plate of the lab's was
  registered with it, and it changes by an issue, never by a parameter.
* **The texts** are one line where the strip shows one, with no angle bracket and no path
  (FM-205, FM-288); a failure is two lines and one next action.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from typing import TYPE_CHECKING, Literal

from smc.plugins.plate_walls.algorithm import OUTWARD, SIDES

if TYPE_CHECKING:
    import useq

__all__ = [
    "LISTED",
    "asked_line",
    "candidate_wells",
    "chosen_line",
    "failure_reason",
    "next_well",
    "passed_text",
    "wall_reach_um",
]

#: How many wells ``passed_text`` names before it counts the rest: the card and the strip
#: cut a line, and nine wells with their reasons would not fit one.
LISTED = 4
#: Distances are compared at this resolution (µm): two wells the same distance away by the
#: plate's geometry differ in the last bits of a float, and the plate's order must decide.
_RESOLUTION_UM = 0.001
#: The wells a registration needs at least: two fix the rotation (m3 §17).
_MIN_MEASURED = 2


def wall_reach_um(radius_um: float, search_um: float) -> float:
    """The farthest from a well's start that a frame of its walk, or the frame centred on its wall, can lie.

    The walk goes out to ``radius_um`` plus the search from the start, and a wall found
    within the search is centred in a frame at its own distance, which is never farther
    than ``radius_um + search_um`` (m3 §33 D3).

    Raises:
        ValueError: An argument is not finite and positive (FM-104).
    """
    for name, value in (("radius_um", radius_um), ("search_um", search_um)):
        if not (math.isfinite(value) and value > 0.0):
            raise ValueError(f"{name} must be finite and positive, got {value!r}")
    return radius_um + search_um


def candidate_wells(
    plan: useq.WellPlatePlan,
    limits: tuple[tuple[float, float], tuple[float, float]] | None,
    reach_um: float,
) -> dict[str, tuple[float, float]]:
    """The wells of ``plan`` whose walk keeps inside ``limits``, each with its estimated centre, in the plate's order.

    A well is a candidate when its centre moved ``reach_um`` out along each of the four
    walls' directions stays inside both limits (``low <= v <= high``, the edge counts),
    which is the soft-limit check of the walk itself, ``check_soft_limits``, on the same
    arithmetic: a candidate is never a well whose frame the layer will refuse (FM-124,
    FM-240). ``limits`` is ``((x_low, x_high), (y_low, y_high))``, ``None`` when the stage
    names none, and then every well is a candidate. The centres come from one
    ``all_well_positions`` call (FM-145).

    Raises:
        ValueError: ``reach_um`` is not finite and positive, or a well's centre is not
            finite.
    """
    if not (math.isfinite(reach_um) and reach_um > 0.0):
        raise ValueError(f"reach_um must be finite and positive, got {reach_um!r}")
    centres: dict[str, tuple[float, float]] = {}
    for position in plan.all_well_positions:
        # ``useq`` types a position's axes as optional; a plate plan always sets both.
        x, y = position.x, position.y
        if x is None or y is None or not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError(f"the centre of well {position.name} is not finite")
        centres[str(position.name)] = (float(x), float(y))
    kept: dict[str, tuple[float, float]] = {}
    for row in plan.all_well_names:
        for name in row:
            centre = centres[str(name)]
            if limits is None or _walk_inside(centre, limits, reach_um):
                kept[str(name)] = centre
    return kept


def _walk_inside(
    centre: tuple[float, float],
    limits: tuple[tuple[float, float], tuple[float, float]],
    reach_um: float,
) -> bool:
    """Whether the centre and the four walls' farthest points lie inside the limits, by ``check_soft_limits``' own test."""
    (x_low, x_high), (y_low, y_high) = limits
    for side in SIDES:
        ox, oy = OUTWARD[side]
        x, y = centre[0] + ox * reach_um, centre[1] + oy * reach_um
        if not (x_low <= x <= x_high and y_low <= y <= y_high):
            return False
    return True


def next_well(
    candidates: Mapping[str, tuple[float, float]],
    measured: Sequence[str],
    passed_over: Collection[str],
) -> str | None:
    """The next well to measure, or ``None`` when no candidate is left (m3 §33 D4).

    With none measured yet: the candidate farthest from the centroid of all the
    candidates (those passed over included, so that a pass-over does not move the
    centre the first well is judged from). Otherwise the candidate whose nearest
    measured well is farthest: a farthest-point order. Wells measured or passed over
    are not offered again. Distances are the estimated centres', rounded to a
    nanometre, and the first of equal ones in the order of ``candidates`` wins, so that
    a well passed over is replaced by the one the rule would have chosen without it and
    nothing is random.

    Raises:
        ValueError: A well measured is not one of the candidates.
    """
    unknown = [name for name in measured if name not in candidates]
    if unknown:
        raise ValueError(f"{unknown[0]} is measured and is not a candidate")
    taken = set(measured) | set(passed_over)
    left = [name for name in candidates if name not in taken]
    if not left:
        return None
    if measured:
        anchors = [candidates[name] for name in measured]
    else:
        count = len(candidates)
        anchors = [
            (
                math.fsum(x for x, _ in candidates.values()) / count,
                math.fsum(y for _, y in candidates.values()) / count,
            )
        ]
    best: str | None = None
    best_distance = -1.0
    for name in left:
        centre = candidates[name]
        # The nearest anchor; with the centroid there is one, so this is its distance.
        distance = min(math.dist(centre, anchor) for anchor in anchors)
        distance = round(distance / _RESOLUTION_UM) * _RESOLUTION_UM
        if distance > best_distance:
            best, best_distance = name, distance
    return best


def chosen_line(measured: Sequence[str]) -> str:
    """The ``assumed`` line that says smc chose the wells, in the order measured (FM-217)."""
    return (
        "wells chosen by smc from the holder's estimate, not centred by eye: "
        + ", ".join(measured)
    )


def passed_text(passed: Sequence[tuple[str, str]]) -> str:
    """``passed over: B3 (no wall on the +X side); ...``: the first ``LISTED`` wells with their reasons, then how many more.

    Empty for no well passed over: there is nothing to say.
    """
    if not passed:
        return ""
    shown = "; ".join(f"{well} ({why})" for well, why in passed[:LISTED])
    more = len(passed) - LISTED
    return f"passed over: {shown}" + (f"; and {more} more" if more > 0 else "")


def asked_line(
    measured: int, asked: int, *, reason: Literal["bound", "no-room"], tried: int
) -> str:
    """The line for a registration that measured fewer wells than were asked (FM-106): how many, and which bound ended it."""
    ended = (
        f"the bound of {tried} wells tried was reached"
        if reason == "bound"
        else "no other well keeps its walls inside the stage's soft limits"
    )
    return f"{measured} of the {asked} wells asked were measured: {ended}"


def failure_reason(
    measured: int, passed: Sequence[tuple[str, str]], *, search_um: float
) -> str:
    """Why no registration: two lines, one next action, the wells passed over and why.

    Line 1 ends with a full stop and says what to check; line 2 opens with a capital,
    because the page shows a failure on one line. Both are bounded, with every well
    passed over counted and four named (FM-205, FM-288).
    """
    first = (
        f"no registration: {measured} of {_MIN_MEASURED} wells measured, "
        f"{len(passed)} passed over: check that the light is on and the plate lies in "
        "its holder, then run again."
    )
    started = (
        "Started where the holder puts each well and searched within "
        f"{search_um:.0f} µm of that"
    )
    listed = passed_text(passed)
    second = (
        f"{started}; {listed}. If it fails again, an expert registers the plate on "
        "the bench."
        if listed
        else f"{started}. If it fails again, an expert registers the plate on the bench."
    )
    return f"{first}\n{second}"
