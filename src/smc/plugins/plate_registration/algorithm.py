"""Where a plate is on the stage, from wells the operator centred or walls they touched (m3 §5).

Calibration measures three numbers, A1's stage position and the plate's
rotation, and takes everything else from the plate's definition: spacing and
well size are a manufacturing property, not something to fit. The nominal
geometry is read back out of ``useq`` (its registry, its names, its forward
model), so this module cannot drift from ``useq``'s conventions: which way rows
run, millimetres against micrometres, which way a positive rotation turns.

Everything here is a pure function of numbers and of the plate's name; a
failure is a ``ValueError`` whose text says what to check, and the plugin that
calls it decides what a refusal means for the run.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import useq

from smc.plugins.geometry import wrap_deg
from smc.plugins.slots import (
    PlateResult,
    WallTouch,
    WellRef,
    normalise_well,
    refuse_image_side,
    well_geometry,
)
from smc.plugins.slots.plate import (
    LAYOUT_CLAUSE,
    ORIENTATION_DEG,
    PlateOrientation,
    layout_assumed,
    plate_definition,
)

__all__ = [
    "DIAMETER_TOLERANCE",
    "GOOD_RESIDUAL_UM",
    "MAX_ROTATION_DEG",
    "REACH_MARGIN_UM",
    "SCALE_TOLERANCE",
    "EdgeCentre",
    "calibrate",
    "centre_from_walls",
    "nearest_well",
    "nominal_offsets",
    "reachable_refs",
    "suggested_refs",
    "wall_position",
]

#: A plate whose well-to-well distance is further than this from the plate
#: definition is the wrong plate type or a misnamed well: refused, not fitted.
SCALE_TOLERANCE = 0.02
#: A registration this good is enough for a well scan with a sensible margin: a
#: position error shifts the scan grid, it does not compound.
GOOD_RESIDUAL_UM = 300.0
#: Two opposite wall touches imply a well size; this far from the plate
#: definition is a touch of another well, or off the wall.
DIAMETER_TOLERANCE = 0.10
#: A plate is put on the stage by hand and is turned by degrees, not by tens of
#: degrees. Two references the same distance apart (A1 and A2, or A1 and B1)
#: fit a turn of 90 degrees with no residual, so the fit alone cannot say that
#: a well was misnamed (FM-121). The bound is a tilt from the declared
#: orientation, not from 0° (m3 §24 D3).
MAX_ROTATION_DEG = 10.0
#: How far inside the stage's soft limits a well's centre must lie to be suggested as a
#: reference (m5 §19.2 D3). It is the room the operator needs after *Go to*: the holder's
#: centre has been 285 µm apart between two seatings of the same plate, and the arrows
#: that centre a well by eye are bound by the same limits. 1 000 µm is three and a half
#: times that spread; it is not a well's radius, which would leave a 6-well nothing.
REACH_MARGIN_UM = 1000.0

#: A wall is named by the stage direction that reaches it from the well's centre,
#: along the plate's own axes. The operator's image words are the plate page's, and
#: it maps them before it gets here (m3 §19): none is read in this frame.
_SIDES = ("-X", "+X", "-Y", "+Y")


@dataclass(frozen=True, slots=True)
class EdgeCentre:
    """A well's centre worked out from wall touches, and what it assumed.

    ``measured_width_um`` and ``measured_height_um`` are the sizes an opposite
    pair measured, ``None`` on an axis where only one wall was touched. That
    axis is then in ``assumed_axes`` (``"x"``, ``"y"``): its centre is one wall
    plus the nominal half-size.
    """

    well: str
    x_um: float
    y_um: float
    measured_width_um: float | None
    measured_height_um: float | None
    assumed_axes: tuple[str, ...]


def _plan_at_origin(plate: str, *, mirrored: bool = False) -> useq.WellPlatePlan:
    """The plate pinned at the origin and not turned: the nominal geometry, as ``useq`` has it.

    ``mirrored`` lays its rows toward +Y (``plate_definition``, m3 §35 D2).
    """
    return useq.WellPlatePlan(
        plate=plate_definition(plate, mirrored=mirrored),
        a1_center_xy=(0.0, 0.0),
        rotation=0.0,
    )


def _xy(position: useq.Position) -> tuple[float, float]:
    """A position's x and y as floats: ``useq`` types them as optional, and a plate plan sets both."""
    return float(position.x), float(position.y)  # type: ignore[arg-type]


def nominal_offsets(
    plate: str, *, mirrored: bool = False
) -> dict[str, tuple[float, float]]:
    """The offset of every well's centre from A1's, in µm, per ``useq``'s own geometry.

    Built from one call that asks ``useq`` for all the positions of a plate
    pinned at the origin (3 ms for 1536 wells): ``well_geometry`` per well
    would give the same numbers 100 times slower. ``mirrored`` gives the offsets
    of a layout whose rows run toward +Y (m3 §35 D5); the distances between wells
    are the same on both.

    Raises:
        ValueError: ``useq`` has no plate of this name (its error, unchanged).
    """
    return {
        str(p.name): _xy(p)
        for p in _plan_at_origin(plate, mirrored=mirrored).all_well_positions
    }


def _on_one_line(plate: str, names: Sequence[str]) -> bool:
    """Whether wells lie on one line of the plate's grid: then they cannot tell its layout.

    A mirror and a rotation of a set of points on one line give the same set, so a
    rigid fit of such wells is as good under either layout (m3 §35 D5): one or two
    wells always, three or more when every (row, column) difference from the first
    is parallel to every other (one row, one column, or a diagonal).
    """
    if len(names) <= 2:
        return True
    grid = _plan_at_origin(plate).all_well_names
    index = {
        str(name): (r, c) for r, row in enumerate(grid) for c, name in enumerate(row)
    }
    r0, c0 = index[names[0]]
    steps = [(index[name][0] - r0, index[name][1] - c0) for name in names[1:]]
    first_r, first_c = steps[0]
    return all(first_r * c - first_c * r == 0 for r, c in steps[1:])


def suggested_refs(plate: str) -> tuple[str, ...]:
    """A1 and the two far corners: wells that make a good calibration.

    A long baseline is what pins the rotation down, because adjacent wells
    barely constrain it, so the corners are worth the extra stage travel. A
    plate with a single well (a coverslip) has one name, listed once.
    """
    names = _plan_at_origin(plate).all_well_names
    return tuple(
        dict.fromkeys(str(n) for n in (names[0][0], names[0][-1], names[-1][0]))
    )


def reachable_refs(
    plan: useq.WellPlatePlan,
    xy_limits_um: tuple[tuple[float, float], tuple[float, float]],
    *,
    margin_um: float = REACH_MARGIN_UM,
) -> tuple[str, ...]:
    """The far corners of the wells a stage can reach: ``suggested_refs`` cut by its soft limits.

    On a stand whose soft limits are narrower than the plate in its holder (the
    Ti2-E's Greiner 24-well has A6 and D1 outside them) ``suggested_refs`` names
    wells that ``Go to`` refuses, and the layer's refusal is the guard, not
    something a list may walk into (FM-169). A well is *reachable* when its
    centre in ``plan`` lies ``margin_um`` or more inside the limits on both axes,
    the edge included as ``WellGeometry.contains`` counts it. Over the plate's
    grid of names the result is, in this order: the reachable well with the
    smallest (row, column); the reachable well of its row with the largest
    column; the reachable well of its column with the largest row; a well named
    twice is listed once. When every well is reachable these are
    ``suggested_refs``' names.

    Positions come from one ``all_well_positions`` call, as ``nominal_offsets``
    does: a ``well_geometry`` per well is 100 times slower (FM-145).

    Args:
        plan: The plate as placed on the stage (the holder's estimate before a
            registration); only its well names and centres are read.
        xy_limits_um: ``((x_low, x_high), (y_low, y_high))``, as ``[safety]`` has it.
        margin_um: How far inside the limits a centre must lie.

    Returns:
        Up to three well names, or ``()`` when no well of the plate is inside.

    Raises:
        ValueError: ``margin_um`` is negative or not finite.
    """
    if not (math.isfinite(margin_um) and margin_um >= 0.0):
        raise ValueError(
            f"margin_um must be finite and not negative, got {margin_um!r}"
        )
    (x_low, x_high), (y_low, y_high) = xy_limits_um
    centres = {str(p.name): _xy(p) for p in plan.all_well_positions}

    def reachable(name: str) -> bool:
        x, y = centres[name]
        return (
            x_low + margin_um <= x <= x_high - margin_um
            and y_low + margin_um <= y <= y_high - margin_um
        )

    grid = [[str(name) for name in row] for row in plan.all_well_names]
    first = next(
        (
            (r, c)
            for r, row in enumerate(grid)
            for c, name in enumerate(row)
            if reachable(name)
        ),
        None,
    )
    if first is None:
        return ()
    row, column = first
    last_column = max(c for c, name in enumerate(grid[row]) if reachable(name))
    last_row = max(r for r in range(len(grid)) if reachable(grid[r][column]))
    return tuple(
        dict.fromkeys(
            (grid[row][column], grid[row][last_column], grid[last_row][column])
        )
    )


def calibrate(
    plate: str,
    refs: Sequence[WellRef],
    *,
    max_rotation_deg: float = MAX_ROTATION_DEG,
    orientation: PlateOrientation = "not-turned",
    mirrored: bool | None = False,
) -> PlateResult:
    """Fit A1's stage position and the plate's rotation from wells centred under the objective.

    One reference sets A1 and takes its rotation from ``orientation`` (a *seed*:
    enough to drive to every other well to within a few hundred µm). Two or more
    also fit the rotation, by a rigid 2-D fit (rotation and translation, Kabsch)
    with the scale fixed by the plate definition; three or more make the residual
    say something about the centring.

    The scale is checked before the fit and the rotation after it, because
    neither the scale nor the residual can see a mislabelled pair of equidistant
    wells: it fits at 90 degrees exactly (FM-121). The rotation is compared with
    the declared ``orientation`` (m3 §24 D3): a plate turned 180° lands on itself,
    so only the operator's well names show the turn, and a fit within
    ``max_rotation_deg`` of the *other* orientation is refused with the words
    that say so (the plate lies the other way, or two references are swapped,
    which fits at 180° exactly).

    ``mirrored`` is the stand's layout (m3 §35 D5): ``True`` fits a plate whose rows
    run toward +Y from A1 (``+Y`` is towards row A on a plate that is not turned on
    a stand whose rows run toward -Y, and away from it on a mirrored one), and the
    result carries it. ``None`` is a stand that does not say: the fit is made as
    ``False``, the result's ``assumed`` says so when the references lie on one line
    of the plate (they then fit either layout equally well), and every refusal of
    the rotation ends with the clause that names the other layout, so that
    ``turned-180`` is never the only advice a mirrored plate gets.

    Raises:
        ValueError: No reference; a well that is not on the plate, or given
            twice (after ``normalise_well``); a spacing off the plate
            definition by more than ``SCALE_TOLERANCE``; or a fitted rotation
            beyond ``max_rotation_deg`` of the declared orientation.
    """
    if not refs:
        raise ValueError("need at least one reference well")
    layout = bool(mirrored)
    offsets = nominal_offsets(plate, mirrored=layout)
    names: list[str] = []
    for ref in refs:
        if normalise_well(ref.well) not in offsets:
            raise ValueError(f"well {ref.well!r} is not on the {plate} plate")
        names.append(normalise_well(ref.well))
    seen: set[str] = set()
    for name in names:
        if name in seen:
            raise ValueError(f"well {name} given twice")
        seen.add(name)

    nominal = [offsets[name] for name in names]
    measured = [(ref.x_um, ref.y_um) for ref in refs]
    normalised = tuple(
        WellRef(well=name, x_um=x, y_um=y)
        for name, (x, y) in zip(names, measured, strict=True)
    )
    count = len(names)
    # What the references could not tell, on a stand that does not say (m3 §35 D5).
    layout_lines: tuple[str, ...] = ()
    if mirrored is None and _on_one_line(plate, names):
        why = (
            "one reference well"
            if count == 1
            else "the references lie on one line of the plate"
        )
        layout_lines = (layout_assumed(why),)

    if count == 1:
        # The well's nominal offset turned by the declared orientation: on a plate
        # turned 180° A1 is at the far corner from the well, not the near one.
        seed_deg = ORIENTATION_DEG[orientation]
        seed = math.radians(seed_deg)
        nx, ny = nominal[0]
        return PlateResult(
            plate=plate,
            a1_center_xy_um=(
                measured[0][0] - (math.cos(seed) * nx - math.sin(seed) * ny),
                measured[0][1] - (math.sin(seed) * nx + math.cos(seed) * ny),
            ),
            rotation_deg=seed_deg,
            method="seed",
            residual_um=None,
            scale_error=None,
            n_refs=1,
            refs=normalised,
            orientation=orientation,
            mirrored=layout,
            assumed=(
                f"one reference well ({names[0]}): rotation {seed_deg:g}° assumed "
                f"from the declared orientation ({orientation}), not measured",
                *layout_lines,
            ),
        )

    scale_error = _scale_error(nominal, measured)
    if abs(scale_error) > SCALE_TOLERANCE:
        raise ValueError(
            f"the measured well spacing is off the {plate} definition by "
            f"{scale_error:+.1%}: wrong plate type, or a misidentified well; "
            f"check the plate and the well names"
        )

    d_mean = (sum(p[0] for p in nominal) / count, sum(p[1] for p in nominal) / count)
    m_mean = (sum(p[0] for p in measured) / count, sum(p[1] for p in measured) / count)
    cross = 0.0
    dot = 0.0
    for (dx, dy), (mx, my) in zip(nominal, measured, strict=True):
        dx, dy = dx - d_mean[0], dy - d_mean[1]
        mx, my = mx - m_mean[0], my - m_mean[1]
        cross += dx * my - dy * mx
        dot += dx * mx + dy * my
    theta = math.atan2(cross, dot)
    cos, sin = math.cos(theta), math.sin(theta)
    a1 = (
        m_mean[0] - (cos * d_mean[0] - sin * d_mean[1]),
        m_mean[1] - (sin * d_mean[0] + cos * d_mean[1]),
    )
    rotation_deg = math.degrees(theta)
    _check_rotation(
        rotation_deg, orientation, max_rotation_deg, layout_said=mirrored is not None
    )

    # The fitted centres go through the slot's own geometry, so that the
    # residual is the distance to the centre that `well_center_um` will report;
    # the plan carries the layout fitted, or the residual measures the other one.
    plan = useq.WellPlatePlan(
        plate=plate_definition(plate, mirrored=layout),
        a1_center_xy=a1,
        rotation=rotation_deg,
    )
    residual = max(
        math.dist(point, well_geometry(plan, name).center_um)
        for name, point in zip(names, measured, strict=True)
    )
    return PlateResult(
        plate=plate,
        a1_center_xy_um=a1,
        rotation_deg=rotation_deg,
        method="references",
        residual_um=residual,
        scale_error=scale_error,
        n_refs=count,
        refs=normalised,
        orientation=orientation,
        mirrored=layout,
        assumed=layout_lines,
    )


def _check_rotation(
    rotation_deg: float,
    orientation: PlateOrientation,
    max_rotation_deg: float,
    *,
    layout_said: bool,
) -> None:
    """Refuse a fitted rotation that is not a tilt of the declared orientation (m3 §24 D3).

    ``atan2`` gives (-180, 180], so a turned plate can read -179.8°: every angle
    is compared through ``wrap_deg``. The other orientation is checked first, so
    that a plate put down the other way, or two references swapped (which fit at
    180° exactly), are told apart from a misnamed well at another angle. Written
    ``not ... <=`` so that a nan is refused. On a stand that does not say its
    layout (``layout_said`` false) both refusals end with the clause that names a
    mirrored stand: two wells of one column of a mirrored plate fit at 180°, and
    the ``turned-180`` advice alone would then swap its columns (m3 §35 D5).

    Raises:
        ValueError: The rotation is beyond ``max_rotation_deg`` of
            ``orientation``.
    """
    delta = wrap_deg(rotation_deg - ORIENTATION_DEG[orientation])
    if abs(delta) <= max_rotation_deg:
        return
    clause = "" if layout_said else LAYOUT_CLAUSE
    other = "turned-180" if orientation == "not-turned" else "not-turned"
    if abs(wrap_deg(rotation_deg - ORIENTATION_DEG[other])) <= max_rotation_deg:
        raise ValueError(
            f"the fit turns the plate by {rotation_deg:.1f}°: it lies turned 180° "
            f"from the declared orientation ({orientation}), or two reference "
            f"wells are swapped; if A1 is at the other corner, declare "
            f"orientation={other}, else check the well names{clause}"
        )
    suffix = " from turned-180" if orientation == "turned-180" else ""
    raise ValueError(
        f"the fit turns the plate by {delta:.1f}°{suffix}, beyond "
        f"±{max_rotation_deg:g}°: a reference well is misidentified (two "
        f"references the same distance apart fit either way){clause}"
    )


def _scale_error(
    nominal: Sequence[tuple[float, float]], measured: Sequence[tuple[float, float]]
) -> float:
    """The measured distance over the nominal one, minus 1, on the longest nominal baseline.

    A scale error shows most on the longest baseline. The first pair, in the
    order the references were given, wins a tie.
    """
    best_nominal = 0.0
    best_measured = 0.0
    for i in range(len(nominal)):
        for j in range(i + 1, len(nominal)):
            distance = math.dist(nominal[i], nominal[j])
            if distance > best_nominal:
                best_nominal = distance
                best_measured = math.dist(measured[i], measured[j])
    return best_measured / best_nominal - 1.0


def centre_from_walls(
    plate: str, well: str, touches: Sequence[WallTouch]
) -> EdgeCentre:
    """A well's centre from stage positions at its walls.

    At 40x a well is not visible (the field is a few hundred µm, a 96-well well
    6 400), so the centre is never judged by eye: touch one wall, then the
    opposite one, and take the midpoint. An opposite pair also measures the
    well, which checks that the right wall was touched; one wall gives the
    centre only with the nominal half-size, and the axis is reported as assumed.

    Each axis is read from its own coordinate: ``-X`` and ``+X`` use ``x_um``,
    ``-Y`` and ``+Y`` use ``y_um`` (``+Y`` is towards row A on a plate that is
    not turned on a stand whose rows run toward -Y, and away from it on a mirrored
    one), and the other
    coordinate of a touch is never read (FM-73). A side is a stage direction: the
    ``-X`` wall is the one the stage reaches by going -X from the well's centre,
    whatever the camera shows there. The sizes are the plate's, width for X and
    height for Y.

    Raises:
        ValueError: The well is not on the plate; no touch, or a touch of
            another well; a side given twice; no wall for X or for Y; an
            opposite pair that is swapped (its signed size is a well's size
            with the wrong sign, the symptom of a direction named in another
            frame); or an opposite pair whose size is off the plate's by more
            than ``DIAMETER_TOLERANCE``.
    """
    geometry = well_geometry(_plan_at_origin(plate), well)
    name = geometry.well
    if not touches:
        raise ValueError(f"give at least one wall touch for {name}")
    by_side: dict[str, WallTouch] = {}
    for touch in touches:
        other = normalise_well(touch.well)
        if other != name:
            raise ValueError(f"a touch of {other} was given for {name}")
        if touch.side in by_side:
            raise ValueError(f"{name}: the {touch.side} wall is given twice")
        by_side[touch.side] = touch
    if "-X" not in by_side and "+X" not in by_side:
        raise ValueError(f"no X wall for {name}: give -X and/or +X")
    if "-Y" not in by_side and "+Y" not in by_side:
        raise ValueError(f"no Y wall for {name}: give -Y and/or +Y")

    width_um, height_um = geometry.size_um
    x_walls = [by_side[side] for side in ("-X", "+X") if side in by_side]
    y_walls = [by_side[side] for side in ("-Y", "+Y") if side in by_side]
    assumed: list[str] = []

    measured_width: float | None = None
    if len(x_walls) == 2:
        minus_x, plus_x = x_walls
        measured_width = plus_x.x_um - minus_x.x_um
        _check_size(measured_width, width_um, plate, name, ("-X", "+X"), "width")
        x_um = (minus_x.x_um + plus_x.x_um) / 2.0
    else:
        assumed.append("x")
        (only_x,) = x_walls
        sign = 1.0 if only_x.side == "-X" else -1.0
        x_um = only_x.x_um + sign * width_um / 2.0

    measured_height: float | None = None
    if len(y_walls) == 2:
        minus_y, plus_y = y_walls
        measured_height = plus_y.y_um - minus_y.y_um
        _check_size(measured_height, height_um, plate, name, ("-Y", "+Y"), "height")
        y_um = (plus_y.y_um + minus_y.y_um) / 2.0
    else:
        assumed.append("y")
        (only_y,) = y_walls
        sign = 1.0 if only_y.side == "-Y" else -1.0
        y_um = only_y.y_um + sign * height_um / 2.0

    return EdgeCentre(
        well=name,
        x_um=x_um,
        y_um=y_um,
        measured_width_um=measured_width,
        measured_height_um=measured_height,
        assumed_axes=tuple(assumed),
    )


def _check_size(
    size_um: float,
    nominal_um: float,
    plate: str,
    well: str,
    sides: tuple[str, str],
    dimension: str,
) -> None:
    """Refuse an opposite pair whose distance is not the plate's well size.

    The size is signed (``+`` wall minus ``-`` wall), so a pair whose sides were
    exchanged measures a well's size with the wrong sign. That is not "another
    well": it is the symptom of a direction named in one frame and read in
    another (FM-189), and it says so, where the generic refusal would name a wrong
    cause. The size refusal is written ``not ... <=`` so that a nan is refused.
    """
    lo, hi = sides
    if size_um < 0.0 and abs(-size_um / nominal_um - 1.0) <= DIAMETER_TOLERANCE:
        raise ValueError(
            f"{well}'s {lo} and {hi} walls are swapped: the {hi} wall is "
            f"{-size_um:.0f} µm on the {lo} side of the {lo} wall, a {plate} "
            f"well's {dimension}; touch them again, each named by its direction "
            "from the well's centre"
        )
    if not abs(size_um / nominal_um - 1.0) <= DIAMETER_TOLERANCE:
        raise ValueError(
            f"{well}'s {lo} and {hi} walls are {size_um:.0f} µm apart, a {plate} "
            f"well is {nominal_um:.0f} µm ({size_um / nominal_um - 1:+.1%}): a "
            "touch of another well, or off the wall; touch them again"
        )


def wall_position(result: PlateResult, well: str, side: str) -> tuple[float, float]:
    """The stage point at one wall of a well: the centre plus the half-size along the plate's own axes.

    The offset is turned by the plate's tilt from its orientation,
    ``wrap_deg(rotation_deg - ORIENTATION_DEG[orientation])``, so that on a tilted
    plate the point is on the wall and not on the stage axis. Not by the whole
    rotation: ``side`` is a stage direction (m3 §19), and on a plate turned 180°
    the whole rotation would send ``+X`` to the stage's -X wall (m3 §24 D9,
    FM-189). ``-X`` or ``+X`` is along the plate's X, ``-Y`` or ``+Y`` along its Y
    (``+Y`` is towards row A on a plate that is not turned on a stand whose rows
    run toward -Y, and away from it on a mirrored one), and the half-size is
    the well's width for X and its height for Y (FM-73). A side named on the image
    is refused, not read in this frame.

    Raises:
        ValueError: ``side`` is not one of the four, or is a side on the image;
            the well is not on the plate.
    """
    refuse_image_side(side)
    if side not in _SIDES:
        raise ValueError(f"side {side!r} is not one of -X, +X, -Y, +Y")
    geometry = well_geometry(result.to_plan(), well)
    half_w, half_h = geometry.size_um[0] / 2.0, geometry.size_um[1] / 2.0
    ox, oy = {
        "-X": (-half_w, 0.0),
        "+X": (half_w, 0.0),
        "-Y": (0.0, -half_h),
        "+Y": (0.0, half_h),
    }[side]
    angle = math.radians(
        wrap_deg(result.rotation_deg - ORIENTATION_DEG[result.orientation])
    )
    cos, sin = math.cos(angle), math.sin(angle)
    cx, cy = geometry.center_um
    return (cx + cos * ox - sin * oy, cy + sin * ox + cos * oy)


def nearest_well(result: PlateResult, x_um: float, y_um: float) -> tuple[str, float]:
    """The well whose centre is nearest a stage point, and the distance to it in µm.

    There is no cut-off: a point far from the plate still has a nearest well,
    and the distance says how far. On a tie the first well in ``useq``'s order
    wins.

    Raises:
        ValueError: A coordinate is not finite.
    """
    if not (math.isfinite(x_um) and math.isfinite(y_um)):
        raise ValueError(f"the point must be finite, got ({x_um!r}, {y_um!r})")
    best_name = ""
    best = math.inf
    for position in result.to_plan().all_well_positions:
        distance = math.dist((x_um, y_um), _xy(position))
        if distance < best:
            best_name, best = str(position.name), distance
    return best_name, best
