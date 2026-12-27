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

from smc.plugins.plate_walls.algorithm import OUTWARD, SIDES, within_limits

if TYPE_CHECKING:
    import useq

__all__ = [
    "LISTED",
    "MIN_WELLS",
    "asked_line",
    "asked_reason",
    "candidate_wells",
    "chosen_line",
    "failure_reason",
    "is_size_why",
    "next_well",
    "orientation_line",
    "passed_text",
    "size_why",
    "wall_reach_um",
]

#: How many wells ``passed_text`` names before it counts the rest: the card and the strip
#: cut a line, and nine wells with their reasons would not fit one.
LISTED = 4
#: The wells a registration needs at least: two fix the rotation (m3 §17). The one minimum
#: (m3 §33 D14): the plugin's ``_MIN_WELLS`` and ``wells_to_measure``'s bound are this value.
MIN_WELLS = 2
#: Distances are compared at this resolution (µm): two wells the same distance away by the
#: plate's geometry differ in the last bits of a float, and the plate's order must decide.
_RESOLUTION_UM = 0.001
#: The two ends of the ``why`` of a well passed over for its size (m3 §33 D11), which
#: ``size_why`` writes and ``is_size_why`` reads back.
_SIZE_WHY_START = "measures "
_SIZE_WHY_END = " µm across"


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
    which is the far end of the search that ``check_soft_limits`` checks, on the same
    arithmetic and the same number (``reach_um`` is ``wall_reach_um(radius, search)``, which
    the check reads too, m3 §17.11 D1): a candidate is never a well whose frame the layer
    will refuse (FM-124, FM-240). ``limits`` is ``((x_low, x_high), (y_low, y_high))``, ``None`` when the stage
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
    """Whether the four walls' farthest points lie inside the limits, by ``check_soft_limits``' own test and the far end of its search (``within_limits``, ``wall_reach_um``, m3 §33 D14, §17.11 D1)."""
    for side in SIDES:
        ox, oy = OUTWARD[side]
        if not within_limits(
            centre[0] + ox * reach_um, centre[1] + oy * reach_um, limits
        ):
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


def chosen_line(measured: Sequence[str], *, shown: bool = False) -> str:
    """The ``assumed`` line that says smc chose the wells, in the order measured (FM-217).

    ``shown`` when they were chosen from the well the operator showed on this connection, and
    not from where the holder puts the plate (timelapse §4.5.5 D78).
    """
    source = "the well shown" if shown else "the holder's estimate"
    return f"wells chosen by smc from {source}, not centred by eye: " + ", ".join(
        measured
    )


def orientation_line(orientation: str) -> str:
    """The ``assumed`` line that says the declared orientation was taken and not checked (m3 §33 D10, FM-217).

    The well grid of every round-well plate is symmetric under a half turn about its
    centre, and the holder's estimate is centred on that centre, so a plate that lies
    ``turned-180`` and is declared ``not-turned`` starts every chosen well on its
    opposite's walls and fits with a residual near zero. Nothing in the walk can tell the
    two apart, so the record says it instead. With ``refs`` the operator named each well
    from the plate itself, and the line is not written.
    """
    return (
        f"the plate is taken to lie {orientation}, and nothing checked it: a plate "
        "lying the other way round registers as well, each well named for its opposite"
    )


def size_why(diameter_um: float) -> str:
    """The ``why`` of a well passed over for its size: ``measures 6900 µm across`` (m3 §33 D11).

    Built here so that ``is_size_why`` reads the very text ``loop.py`` raises with.
    """
    return f"{_SIZE_WHY_START}{diameter_um:.0f}{_SIZE_WHY_END}"


def is_size_why(why: str) -> bool:
    """Whether ``why`` is a ``size_why``: a well's size is the plate's property, not one well's (m3 §33 D11)."""
    return why.startswith(_SIZE_WHY_START) and why.endswith(_SIZE_WHY_END)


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
    measured: int,
    asked: int,
    *,
    reason: Literal["bound", "no-room", "no-well"],
    tried: int,
) -> str:
    """The line for a registration that measured fewer wells than were asked (FM-106): how many, and which bound ended it.

    ``no-room`` is the soft limits that left too few candidates of a plate that had the
    wells; ``no-well`` is the plate having too few, with or without limits (m3 §33 D14,
    D15): ``asked_reason`` chooses.
    """
    ended = {
        "bound": f"the bound of {tried} wells tried was reached",
        "no-room": "no other well keeps its walls inside the stage's soft limits",
        "no-well": "the plate has no other well to try",
    }[reason]
    return f"{measured} of the {asked} wells asked were measured: {ended}"


def asked_reason(
    *, candidates: int, plate_wells: int, n_wells: int
) -> Literal["bound", "no-room", "no-well"]:
    """Which of the three ended a series that measured fewer wells than were asked (m3 §33.12 D15).

    ``n_wells`` is the tries the run may make. The candidates reaching it means the
    bound of tries ended the series. Else the candidates were too few: the soft limits cut
    them when the **plate** had the wells (``plate_wells`` at least ``n_wells``), and when
    it had not, the plate is to blame whatever the limits are: a stage whose limits cut no
    well, or one that names none, must not be told its limits ended it (FM-106).
    """
    if candidates >= n_wells:
        return "bound"
    if plate_wells >= n_wells:
        return "no-room"
    return "no-well"


def failure_reason(
    measured: int,
    passed: Sequence[tuple[str, str]],
    *,
    search_um: float,
    plate: str,
    diameter_um: float,
) -> str:
    """Why no registration: two lines, one next action, the wells passed over and why.

    Line 1 ends with a full stop and says what to check; line 2 opens with a capital,
    because the page shows a failure on one line. Both are bounded, with every well
    passed over counted and four named (FM-205, FM-288).

    The next action follows the reason (m3 §33 D11, D16). A well's size is the plate's
    property: when **no** well was measured, at least one was passed over and **every**
    one was passed over for its size, the plate type is wrong and "check that the light is
    on" would send the operator the wrong way. A well that was measured has the plate's
    size (a size off is what is passed over), so one measured says the type is right: that
    case, and a mix of reasons, keep the light and the holder.
    """
    if measured == 0 and passed and all(is_size_why(why) for _, why in passed):
        first = (
            f"no registration: {measured} of {MIN_WELLS} wells measured, "
            f"{len(passed)} passed over for a size off the {plate} plate's "
            f"{diameter_um:.0f} µm: check the plate type, then run again."
        )
    else:
        first = (
            f"no registration: {measured} of {MIN_WELLS} wells measured, "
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
