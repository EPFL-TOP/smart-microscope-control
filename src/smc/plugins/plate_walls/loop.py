"""The hardware loop that measures a well's centre from images of its four walls (m3 §17.4, §20.2).

``plate-walls`` registers a plate with it, and ``objective-offsets`` measures
the same wells again under another objective with it (m3 §20): one loop, so
that a refusal, a bound or a frame's framing cannot differ between the two
tools. Everything here that refuses names the **stage** (``PluginRunError``'s
first argument and the warning that says where the stage was left), the
plugin whose run it is.

The decisions that keep a measurement from lying live here, and they are the
ones ``plugin.py``'s docstring (``plate-walls``) lists: everything that can be
checked is checked before anything moves (FM-30); a frame is placed where the
stage says it was, not where it was sent (FM-142); the wall of each side is
measured in a frame centred on it, so that the threshold's bias is the same on
opposite walls and cancels in the centre; a fit that cannot be trusted is a
refusal that names the well; nothing moves to put something back (FM-88).
"""

from __future__ import annotations

import math
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

import numpy as np
import numpy.typing as npt

from smc.hardware.capabilities import XY, Autofocus, Camera, XYStage, ZStage
from smc.hardware.errors import (
    HardwareError,
    MicroscopeHaltedError,
    MotionStoppedError,
    SafetyRefusedError,
)
from smc.plugins.api import RunContext
from smc.plugins.errors import PluginRunError
from smc.plugins.geometry import Matrix2, fov_of
from smc.plugins.plate_registration.algorithm import DIAMETER_TOLERANCE
from smc.plugins.plate_walls.algorithm import (
    MAX_FRAMES,
    MAX_RMS_FRACTION,
    MIN_FRAME_SIDE_PX,
    OUTWARD,
    SIDES,
    along_um,
    encode_wall_frame,
    find_wall,
    fit_circle,
    wall_points_um,
    why_no_wall,
    within_limits,
)
from smc.plugins.plate_walls.choice import size_why, wall_reach_um
from smc.plugins.slots import (
    CameraCalibration,
    WallFrame,
    WallSide,
    WellFit,
    WellRef,
)
from smc.run.files import resolve_in_run, temporary_path, write_atomically

__all__ = [
    "AUTOFOCUS_LEFT_OFF",
    "AUTOFOCUS_OFF_LINE",
    "KEPT_WALK_FRAMES",
    "MAX_PATH",
    "NO_LIMITS_LINE",
    "ON_WINDOWS",
    "SwitchOff",
    "WallWalk",
    "WellRefused",
    "Where",
    "check_calibration",
    "check_frame",
    "check_frame_paths",
    "check_soft_limits",
    "check_walk_size",
    "checked_search",
    "found_name",
    "frame_names",
    "lost_name",
    "measure_side",
    "measure_well",
    "move",
    "run_saying_autofocus_left_off",
    "seen_name",
    "stage_bounds",
    "switch_off_autofocus",
    "walk_name",
    "wall_here",
    "warn_left",
]

#: Below this a matrix is a camera that images nothing (``smc.plugins.geometry``'s
#: own bound): the walls' directions cannot be turned into pixels.
_MIN_DETERMINANT = 1e-12
_NO_OBJECTIVE = "an unknown objective"
#: Public since m3 §33: ``plate-walls`` says it too when it chooses the wells with no travel
#: to choose them inside.
NO_LIMITS_LINE = (
    "the stage reports no soft limits, so the frames' moves were not checked "
    "against any travel"
)
#: The first ``assumed`` line of a run that switched the autofocus off (m3 §5.7
#: D1), first so that the page's strip shows it. The record is where it is kept:
#: ``plate`` is read by every later tool, so it gets no field of its own.
AUTOFOCUS_OFF_LINE = (
    "the autofocus was switched off before anything moved, so that no lock crossed "
    "a well's wall: engage it again on the sample"
)
#: The end of the reason of a run that switched the autofocus off and then failed
#: (m3 §5.7 D3), after ``; ``: the page's strip shows the reason, and D1's WARNING
#: is only in the log. It says what this run did, never that PFS "is off now": an
#: operator may have engaged it since (FM-129, FM-165).
AUTOFOCUS_LEFT_OFF = (
    "; the autofocus was switched off before anything moved and was not engaged "
    "again: engage it again on the sample"
)
#: A side that is not found keeps the first this many frames of its walk (m3
#: §17.8.3): the walk alternates out from the nominal wall, so they are the
#: nearest to it. Seven is a 24-well plate's whole walk at the 10x on the
#: Ti2-E, and bounds what is held (FM-74).
KEPT_WALK_FRAMES = 7
#: Windows' MAX_PATH, which counts the terminating NUL: a path of 260 characters is not
#: one a write can make. The scan's, the cell focus's and the dataset's copies are not
#: shared on purpose (m3 §17.11 D4). Module attributes, read at the call, so that a test
#: sets them.
MAX_PATH: int = 260
ON_WINDOWS: bool = os.name == "nt"
_T = TypeVar("_T")
#: A frame the loop holds: its pixels, where the stage read when it was taken, the
#: offset it was sent to (a target), and the focus drive's readback right after it
#: (``None``: not read, m3 §17.9.4).
_Held = tuple[npt.NDArray[np.generic], tuple[float, float], float, float | None]


@dataclass(frozen=True, slots=True)
class WallWalk:
    """What one run looks with: the camera, the nominal well and the walk, fixed before the first move.

    ``stage`` is the plugin whose refusals these are. ``no_wall_hint`` is the
    end of the "no wall found" refusal, after its first clause, with ``{well}``
    where the well's name goes: what to check differs by tool (a registration
    asks whether the stage was in the well when it was recorded, the offsets of
    another objective whether it images the wall as the first one did).

    ``z`` is the stand's focus drive, ``None`` on a stand without one: it is read
    right after every frame, for that frame's ``z_um`` (m3 §17.9.4), and never
    moved. It has no default, so that a tool that builds a walk and forgets it
    fails the type check instead of recording no Z.

    ``pass_over`` is set by a tool that has another well to try (``plate-walls``
    choosing its wells, m3 §33): the five refusals that are *a well's* are then raised
    as ``WellRefused``, which the tool catches. It is ``False`` for the others, which
    raise the plain ``PluginRunError`` they always raised.
    """

    stage: str
    plate: str
    radius_um: float
    search_um: float
    step_um: float
    matrix: Matrix2
    shape: tuple[int, int]
    pixel_size_um: float
    settle_s: float
    folder: Path | None
    folder_text: str | None
    no_wall_hint: str
    z: ZStage | None
    pass_over: bool = False


class WellRefused(PluginRunError):  # noqa: N818 (the name is fixed by m3 §33.4; it reads as a refusal)
    """A refusal that is the well's: another well may do (m3 §33.4).

    It is a ``PluginRunError``, so the text is as it was and a caller that catches the
    base class is unchanged. ``why`` is one of the five short reasons (``no wall on the
    +X side``, ``wall lost on the -Y side``, ``walls do not make a circle``,
    ``measures 6900 µm across``, ``wall points off a circle``); only a tool that
    chooses its wells tells it from a refusal that ends the run: a move the layer
    refused, a frame of another shape, a frame that is not finite, a halt, a stop. It
    never leaves ``run``: the run
    document keeps an error as ``<Type>: <message>`` and the plate page prints it, so
    the tool catches it inside its loop, and what ends a run is a plain
    ``PluginRunError``.

    ``frames`` is how many frames the well took before it was refused: a well passed over
    took them, and ``WallImages.frames`` counts every frame of the walk, as ``elapsed_s``
    covers its time (m3 §33 D14).
    """

    def __init__(
        self, plugin: str, reason: str, *, well: str, why: str, frames: int = 0
    ) -> None:
        super().__init__(plugin, reason)
        self.well = well
        self.why = why
        self.frames = frames

    def __reduce__(self) -> tuple[Any, ...]:
        # A keyword-only argument cannot be given to the class by pickle: a function
        # does it, as the layer's errors do (``smc.plugins.errors``).
        return (
            _rebuild_well_refused,
            (self.plugin, self.reason, self.well, self.why, self.frames),
        )


def _rebuild_well_refused(
    plugin: str, reason: str, well: str, why: str, frames: int = 0
) -> WellRefused:
    """What ``WellRefused.__reduce__`` calls to build the error again in another process."""
    return WellRefused(plugin, reason, well=well, why=why, frames=frames)


def _refusal(
    walk: WallWalk, well: str, text: str, why: str, *, frames: int
) -> PluginRunError:
    """The refusal of a well's measurement: a ``WellRefused`` when the tool passes wells over, else the plain error it always was.

    The text is the same either way, so ``objective-offsets`` and ``plate-check``, which
    share ``measure_well``, raise what they raised, with the type the run document keeps
    (``PluginRunError: ...``). The caller raises the result, outside any handler of the
    error it stands for (FM-98). ``frames`` is every frame the well took up to this
    refusal; only a ``WellRefused`` carries it.
    """
    if walk.pass_over:
        return WellRefused(walk.stage, text, well=well, why=why, frames=frames)
    return PluginRunError(walk.stage, text)


class Where:
    """What the loop is doing, for the warning that says where the stage was left.

    Text such as ``B3's +X wall``: a move's refusal names the same thing, so the
    operator reads one name in both.
    """

    __slots__ = ("text",)

    def __init__(self) -> None:
        self.text = "before the first move"


def check_calibration(
    stage: str,
    calibration: CameraCalibration,
    objective: str | None,
    has_turret: bool,
    shape: tuple[int, int],
) -> None:
    """Refuse a calibration that is not of this objective and frame, or whose matrix cannot be inverted.

    A calibration of another objective or binning is silently wrong, not merely
    stale: the camera's turn decides which way every wall lies (the Ti2-E's 10x
    camera is turned 180°). A turret at an empty position reports the label
    ``""``, which is no objective and not one called nothing (FM-125). The
    matrix's determinant is checked the way its downstream user would
    (``not >=``, so that ``nan`` is refused too).
    """
    ask = (
        f"run camera-calibration with {objective} in place, on a field with "
        "texture: a well's wall will do"
        if objective
        else "run camera-calibration on a field with texture: a well's wall will do"
    )
    if has_turret and not objective:
        raise PluginRunError(
            stage,
            "no objective is in place: the turret is at an empty position; turn "
            "it to an objective and run camera-calibration there",
        )
    if calibration.objective != objective:
        was = (
            calibration.objective
            if calibration.objective is not None
            else _NO_OBJECTIVE
        )
        now = objective if objective is not None else _NO_OBJECTIVE
        raise PluginRunError(
            stage,
            f"the camera calibration is not of this stand: it is of {was}, the camera is at {now}; {ask}",
        )
    if calibration.image_shape_px != shape:
        raise PluginRunError(
            stage,
            "the camera calibration is not of this stand: it is of a frame of "
            f"{calibration.image_shape_px}, the camera gives {shape}; {ask}",
        )
    (m00, m01), (m10, m11) = calibration.matrix_um_per_px
    determinant = m00 * m11 - m01 * m10
    if not abs(determinant) >= _MIN_DETERMINANT:
        raise PluginRunError(
            stage,
            "the camera calibration's matrix cannot be inverted (determinant "
            f"{determinant!r}); {ask}",
        )


def check_frame(
    stage: str, matrix: Matrix2, shape: tuple[int, int], diameter_um: float
) -> None:
    """Refuse a frame too small to tell a wall from its own corner, or a field that holds a whole well."""
    if min(shape) < MIN_FRAME_SIDE_PX:
        raise PluginRunError(
            stage,
            f"a frame of {shape[0]} \N{MULTIPLICATION SIGN} {shape[1]} px is too "
            "small to find a wall in",
        )
    field_um = max(fov_of(matrix, shape))
    if field_um >= diameter_um:
        raise PluginRunError(
            stage,
            f"the field of {field_um:.0f} µm holds a whole well of "
            f"{diameter_um:.0f} µm: use a higher magnification",
        )


def checked_search(
    stage: str, search_um: float | None, radius_um: float, *, default_um: float
) -> float:
    """The search distance: the parameter, or the caller's default; never more than the radius (FM-121).

    A search past the radius would look for a wall beyond the well's centre
    on the other side. The default is held to the same bound as the parameter,
    so that a caller's default cannot slip past it.
    """
    value = default_um if search_um is None else search_um
    if value > radius_um:
        raise PluginRunError(
            stage,
            f"search_um {value:g} is more than the well's radius {radius_um:g} µm",
        )
    return value


def check_walk_size(
    stage: str, n_wells: int, search_um: float, step_um: float, *, fewer: str = ""
) -> None:
    """Refuse a run that could take more than ``MAX_FRAMES`` frames, counted before any walk is built (FM-74).

    The worst case is every side walking its whole list and then taking its
    centred frame. The length of a walk is arithmetic (``1 + 2 * floor(search /
    step)``), in Python ints and capped, so that a pixel size far too small does
    not make the count itself an allocation. ``fewer`` is what else lowers the
    count, for a tool whose wells are a parameter (``plate-walls`` choosing its wells
    gives ``lower wells_to_measure (3) or spare_wells (2)``, m3 §33 D14): the refusal
    then ends ``, or <fewer>``; the others give nothing and read what they read.
    """
    ratio = search_um / step_um
    steps = min(math.floor(ratio), MAX_FRAMES) if math.isfinite(ratio) else MAX_FRAMES
    worst = n_wells * len(SIDES) * (1 + 2 * steps + 1)
    if worst > MAX_FRAMES:
        raise PluginRunError(
            stage,
            f"up to {worst} frames: use a lower magnification or a smaller search_um"
            + (f", or {fewer}" if fewer else ""),
        )


def stage_bounds(
    xy: XYStage,
) -> tuple[tuple[float, float], tuple[float, float]] | None:
    """The stage's soft limits as ``((x_low, x_high), (y_low, y_high))``, or ``None`` when it names none.

    ``limits_um()`` is converted here once, for ``check_soft_limits`` and for the choice of
    the wells (``algorithm.within_limits`` takes this shape), so that the two cannot read
    the same limits two ways (m3 §33 D14). ``None`` is unknown, not unlimited.
    """
    limits = xy.limits_um()
    if limits is None:
        return None
    x_limits, y_limits = limits
    return (
        (x_limits.low_um, x_limits.high_um),
        (y_limits.low_um, y_limits.high_um),
    )


def check_soft_limits(
    stage: str,
    xy: XYStage,
    refs: tuple[WellRef, ...],
    *,
    radius_um: float,
    search_um: float,
) -> list[str]:
    """Refuse a search that leaves the stage's soft limits at either end; say when there are none to check.

    The test is the layer's own (``within_limits``: ``low <= v <= high`` on both axes). The
    walk's frames and the frame centred on the wall that it finds all lie between the
    search's two ends, ``radius_um - search_um`` and ``wall_reach_um(radius_um,
    search_um)`` out of the recorded centre, and the limits are a box, so a segment is
    inside it when both its ends are (m3 §17.11 D1). The centred frame is why the walk's
    own offsets are not enough: the wall is found at its measured distance, which can be
    a step past the walk's last offset, and the layer then refuses that move mid-run with
    PFS off and the walk's frames taken, the stage left where it was. The far end is read
    from ``choice.wall_reach_um``, the number the choice of the wells reads too, so that a
    well the choice keeps is never one this refuses.

    The cost is a refusal that the walk's own offsets would have kept: a well whose nominal
    wall is inside the travel and whose search is not is refused before anything moves,
    where it used to run until a wall was found near the end of the search (not clipped:
    a wall in the part that was cut would be "no wall found", a wrong diagnosis). The text
    names the search, and ``search_um`` is the remedy. ``limits_um()`` is ``None`` when
    the stand does not say, and then the result says that no travel was checked: what is
    true of the layer, not what to do about it.

    Raises:
        PluginRunError: A side's far end, else its near end, is outside the limits; the
            first of the refs, sides in ``SIDES`` order.
        ValueError: ``radius_um`` or ``search_um`` is not finite and positive.
    """
    bounds = stage_bounds(xy)
    if bounds is None:
        return [NO_LIMITS_LINE]
    reach_um = wall_reach_um(radius_um, search_um)
    for ref in refs:
        for side in SIDES:
            ox, oy = OUTWARD[side]
            for end, d in (("far", reach_um), ("near", radius_um - search_um)):
                x, y = ref.x_um + ox * d, ref.y_um + oy * d
                if not within_limits(x, y, bounds):
                    raise PluginRunError(
                        stage,
                        f"{ref.well}'s {side} wall would be looked for at "
                        f"({x + 0.0:.1f}, {y + 0.0:.1f}) µm (the {end} end of its "
                        f"search of {search_um:g} µm, {d:.0f} µm out of the recorded "
                        "centre), outside the stage's soft limits",
                    )
    return []


def switch_off_autofocus(
    stage: str, autofocus: Autofocus | None, ctx: RunContext
) -> bool:
    """Switch an engaged autofocus off and read it back, once, before anything moves; whether this switched it off (m3 §5.7 D1).

    A walk moves the stage from well to well, and PFS locked in one well follows
    its reference over the wall into the next, whose plane lies at least 104 µm
    away at the 40x (F11), with no action holding the microscope and no guard
    (m2 §12.2 D2, FM-223). Switched off once here, every wall and every well of
    the run is walked with PFS off and Z where PFS held it. Nothing engages it
    again (FM-88): a lock in a new well at the 40x is the operator's first lock
    from below, which a tool cannot ask for. ``is_engaged()`` decides, not
    ``is_locked()``: PFS on and searching drives Z the moment it finds its
    reference. One that is off is left off, and nothing is said. No branch for a
    dry run: both tools refuse one before they get here.

    Called after every refusal that can happen before the first move and after
    the stop check, outside the ``try`` that says where the stage was left:
    nothing has moved, and a refusal later would have switched PFS off for a run
    that never moves.

    Args:
        stage: The plugin whose run it is, for the texts.
        autofocus: The stand's autofocus, ``None`` when it has none.
        ctx: For the logger.

    Raises:
        PluginRunError: A read or the switch-off raised, or it still reads on:
            PFS may be on, so nothing may move (FM-19). Raised outside the
            handler, with the error's text only (FM-98).
        MicroscopeHaltedError, MotionStoppedError: Passed first (FM-64). On a
            halted stand the switch-off is made and the first move raises.
    """
    if autofocus is None:
        return False
    cause: str | None = None
    still_on = False
    try:
        if not autofocus.is_engaged():
            return False
        autofocus.disengage()
        still_on = autofocus.is_engaged()
    except (MicroscopeHaltedError, MotionStoppedError):
        raise
    except HardwareError as exc:
        cause = _one_line(exc)
    if cause is not None:
        raise PluginRunError(
            stage,
            f"the autofocus could not be switched off before anything moved "
            f"({cause}): nothing moved, and PFS may still be on: switch it off at "
            f"the stand, then run {stage} again",
        )
    if still_on:
        raise PluginRunError(
            stage,
            "the autofocus still reads on after it was switched off: nothing "
            f"moved: switch it off at the stand, then run {stage} again",
        )
    ctx.logger.warning(
        "%s: the autofocus was switched off before anything moved, so that no lock "
        "crosses a well's wall (m2 §12.2 D2): engage it again after the run",
        stage,
    )
    return True


@dataclass(slots=True)
class SwitchOff:
    """Whether this run switched the autofocus off: the tool sets ``switched`` where it inserts ``AUTOFOCUS_OFF_LINE``.

    Read by ``run_saying_autofocus_left_off`` when the run ends in a refusal. It
    is a fact about this run and nothing else (FM-165): an autofocus that was off
    at the start, a stand without one and a refusal before the switch-off all
    leave it ``False``.
    """

    switched: bool = False


def run_saying_autofocus_left_off(body: Callable[[SwitchOff], _T]) -> _T:
    """Run ``body``; a refusal after it switched the autofocus off ends with ``AUTOFOCUS_LEFT_OFF`` (m3 §5.7 D3).

    D1 says the switch-off in a WARNING and in the result's ``assumed``, and a
    run that fails has no result: the WARNING is then the only trace, and the
    page's strip shows the reason, which tells the operator to fix the walk and
    run again. Only a ``PluginRunError`` is given the sentence. A halt, a motion
    stop, a stop and Ctrl-C are read by their type (the page's ``stopped by
    STOP``, the record's ``stopped``, exit 130), so they pass unchanged (FM-64).
    So does a raw ``HardwareError``, for another reason: converting it would drop
    its traceback, the diagnosis of a device fault (#524).

    The new error is raised **after** the handler (FM-98, the scan's way): the
    handler keeps two strings and no exception, so nothing here puts the
    refusal on the new error's traceback or keeps the stand's frames alive. The
    refusal's own traceback is not kept: its text is its diagnosis.
    """
    state = SwitchOff()
    plugin = ""
    reason = ""
    try:
        return body(state)
    except PluginRunError as exc:
        if not state.switched:
            raise
        plugin, reason = exc.plugin, exc.reason
    raise PluginRunError(plugin, reason + AUTOFOCUS_LEFT_OFF)


def _one_line(exc: BaseException) -> str:
    """``<Type>: <first line of the message>``: a device's error, for the run's text."""
    lines = str(exc).splitlines()
    return f"{type(exc).__name__}: {lines[0] if lines else ''}".rstrip()


def move(
    stage: str, xy: XYStage, x_um: float, y_um: float, what: str
) -> tuple[float, float]:
    """Move there and return the readback: where the stage says it is, never where it was sent (FM-142).

    A refusal of the layer (the soft limits, a move already under way) names what
    the move was for, the well and the side. A halt and a stop are not
    ``SafetyRefusedError``s and pass unchanged (FM-64). A readback that is not
    finite is refused.
    """
    problem = ""
    try:
        reached = xy.move_to_um(x_um, y_um)
    except SafetyRefusedError as exc:
        problem = (
            f"{what}: the move to ({x_um + 0.0:.1f}, {y_um + 0.0:.1f}) µm was "
            f"refused: {exc}"
        )
    else:
        if not (math.isfinite(reached.x_um) and math.isfinite(reached.y_um)):
            problem = "the stage's readback is not a finite position"
        else:
            return (reached.x_um, reached.y_um)
    # Raised outside the handler: nothing here keeps the layer's error (FM-98).
    raise PluginRunError(stage, problem)


def _read_z(walk: WallWalk, ctx: RunContext, where: str) -> float | None:
    """The focus drive's readback right after a frame, for its ``z_um`` (m3 §17.9.4); ``None`` when it is not read.

    Not read: the stand has no drive, the read failed, or it was not a finite
    number. A frame whose Z cannot be read is never a refusal, since a wall is
    found without it: it is a WARNING that names the frame, and the frame is
    recorded without a Z. ``MicroscopeHaltedError`` and ``MotionStoppedError`` are
    ``HardwareError``s too and pass first (FM-64). Nothing here moves (FM-88).
    """
    z_stage = walk.z
    if z_stage is None:
        return None
    cause: str | None = None
    try:
        z_um = z_stage.position_um()
    except (MicroscopeHaltedError, MotionStoppedError):
        raise
    except HardwareError as exc:
        cause = _one_line(exc)
    else:
        if math.isfinite(z_um):
            return z_um
        cause = f"Z read {z_um} µm"
    ctx.logger.warning(
        "%s could not read Z for the frame at %s (%s): its z_um is not recorded",
        walk.stage,
        where,
        cause,
    )
    return None


def _snap(
    camera: Camera, ctx: RunContext, walk: WallWalk, where: str
) -> tuple[npt.NDArray[np.generic], float | None]:
    """Settle, then one frame, which must be the calibration's shape (a binning or region change is a refusal) and, when it is a floating one, finite; and the Z it was taken at.

    A floating frame with a pixel that is not a finite number ends the run with a
    plain ``PluginRunError`` and never a ``WellRefused`` (m3 §17.11 D3): it is the
    camera's, not the well's, so a tool that chooses its wells does not pass the well over
    for another and go on with a camera that gives no numbers. Before this the walk
    went on past a ``nan`` it could not tell from a frame with no wall (and a ``+inf``
    gave an edge). An integer frame holds no such pixel and is not tested. Nothing is
    written for a refused frame, as for one of another shape (m3 §17.8.3); the stage is
    where the last move left it and the caller's WARNING says where.

    Z is read after both checks, so that a refused frame costs no read, and
    never before the first frame: nothing here asks the drive anything until a
    frame exists to say it for.
    """
    ctx.wait_s(walk.settle_s)
    frame = np.asarray(camera.snap())
    if frame.shape != walk.shape:
        raise PluginRunError(
            walk.stage,
            f"the frame has shape {frame.shape}, the calibration {walk.shape}: "
            "check the camera's binning and region",
        )
    if frame.dtype.kind == "f":
        # Counted, never compared: a nan in a comparison is a RuntimeWarning (FM-131).
        unusable = frame.size - int(np.count_nonzero(np.isfinite(frame)))
        if unusable:
            raise PluginRunError(
                walk.stage,
                f"the camera's frame for {where} has {unusable} of {frame.size} pixels "
                f"that are not finite numbers (a {frame.dtype} frame): give the camera "
                "a mode that returns numbers",
            )
    return frame, _read_z(walk, ctx, where)


def measure_well(
    xy: XYStage,
    camera: Camera,
    ctx: RunContext,
    walk: WallWalk,
    ref: WellRef,
    offsets: tuple[float, ...],
    where: Where,
    save_errors: list[str],
    on_side: Callable[[str], None],
) -> tuple[WellFit, int]:
    """One well: its four walls, then the circle fitted to them and the refusals of that fit.

    The loop does not count progress: the caller knows how many sides the whole
    run has (a registration's wells, the offsets' wells under each target), so
    it gets ``on_side("<well> <side>")`` after each side and counts.
    """
    well = ref.well
    recorded = (ref.x_um, ref.y_um)
    points: list[npt.NDArray[np.float64]] = []
    wall_frames: list[WallFrame] = []
    taken = 0
    for side in SIDES:
        where.text = f"{well}'s {side} wall"
        # The frame itself is for `objective-shift` (m3 §34.8 D18): a registration keeps
        # the wall's points, and the frame only as the file `measure_side` saved.
        wall, wall_points, _frame = measure_side(
            xy,
            camera,
            ctx,
            walk,
            well,
            recorded,
            side,
            offsets,
            save_errors,
            taken=taken,
        )
        wall_frames.append(wall)
        points.append(wall_points)
        taken += wall.frames
        on_side(f"{well} {side}")

    problem = ""
    try:
        fit = fit_circle(np.vstack(points), floor_um=2.0 * walk.pixel_size_um)
    except ValueError as exc:
        problem = f"{well}'s walls do not fit a circle: {exc}"
    if problem:
        # Raised outside the handler: nothing here keeps the fit's error (FM-98).
        raise _refusal(walk, well, problem, "walls do not make a circle", frames=taken)

    nominal_um = 2.0 * walk.radius_um
    size_error = fit.diameter_um / nominal_um - 1.0
    seen_at = ", ".join(f"{w.side} ({w.x_um:.0f}, {w.y_um:.0f})" for w in wall_frames)
    if abs(size_error) > DIAMETER_TOLERANCE:
        raise _refusal(
            walk,
            well,
            f"{well} measures {fit.diameter_um:.0f} µm across and the {walk.plate} "
            f"plate's wells {nominal_um:.0f} µm: is it the right plate type? Its "
            f"walls were imaged at {seen_at} µm",
            size_why(fit.diameter_um),
            frames=taken,
        )
    bound_um = MAX_RMS_FRACTION * walk.radius_um
    if fit.rms_um > bound_um:
        raise _refusal(
            walk,
            well,
            f"{well}'s wall points lie {fit.rms_um:.3g} µm from a circle on average, "
            f"more than {bound_um:.3g} µm: a frame may show something else than the "
            "wall (a bubble, a scratch, a label); look at its frames, imaged at "
            f"{seen_at} µm",
            "wall points off a circle",
            frames=taken,
        )
    return (
        WellFit(
            well=well,
            recorded_xy_um=recorded,
            center_xy_um=fit.center_xy_um,
            diameter_um=fit.diameter_um,
            size_error=size_error,
            rms_um=fit.rms_um,
            n_points=fit.n_used,
            walls=tuple(wall_frames),
        ),
        taken,
    )


def measure_side(
    xy: XYStage,
    camera: Camera,
    ctx: RunContext,
    walk: WallWalk,
    well: str,
    recorded: tuple[float, float],
    side: WallSide,
    offsets: tuple[float, ...],
    save_errors: list[str],
    *,
    taken: int,
) -> tuple[WallFrame, npt.NDArray[np.float64], npt.NDArray[Any]]:
    """One wall: walk until it is found, centre a frame on it, and keep that frame's points alone.

    Only the centred frame's points are kept: every side is framed the same way,
    so the threshold's bias (the meniscus darkens the inside towards the wall)
    is the same on opposite walls and cancels in the centre (§17.1). The walk
    ends at the first frame whose wall lies within ``search_um`` of the nominal
    radius, and goes on otherwise.

    The centred frame itself comes last, as ``_snap`` gave it and not a copy:
    ``objective-shift`` measures the shift on the texture this frame shares with the
    other objective's (m3 §34.8 D18), where the wall's points only place it. A
    caller that holds it across another snap copies it.

    A side that is not found keeps what it saw (m3 §17.8): the first
    ``KEPT_WALK_FRAMES`` frames of its walk, or the frame that saw the wall and
    the one centred on it that lost it. They are copies, held whether or not
    there is a folder (the refusal's text reads the first), and written just
    before the refusal is raised: a stop or a halt in the walk writes nothing
    (FM-64).
    """
    outward = OUTWARD[side]
    what = f"{well}'s {side} wall"
    frames = 0
    found: float | None = None
    # The nearest first.
    held: list[_Held] = []
    seen: _Held | None = None
    first_out: float | None = None
    for d in offsets:
        ctx.raise_if_stopped()
        at = move(
            walk.stage,
            xy,
            recorded[0] + outward[0] * d,
            recorded[1] + outward[1] * d,
            what,
        )
        frame, z_um = _snap(camera, ctx, walk, what)
        frames += 1
        if len(held) < KEPT_WALK_FRAMES:
            held.append((frame.copy(), at, d, z_um))
        edge = find_wall(frame, outward_xy=outward, matrix=walk.matrix)
        if edge is None:
            continue
        out = along_um(
            wall_points_um(
                edge.points_px, *at, matrix=walk.matrix, image_shape_px=walk.shape
            ),
            recorded,
            outward,
        )
        if abs(out - walk.radius_um) <= walk.search_um:
            found = out
            held.clear()
            if walk.folder is not None:
                seen = (frame.copy(), at, d, z_um)
            break
        if frames == 1:
            first_out = out
    if found is None:
        # The hint's ``{well}`` is replaced, not formatted: a label in it may hold braces.
        hint = walk.no_wall_hint.replace("{well}", well)
        shown = (
            f"shows a wall {first_out + 0.0:.0f} µm out of the recorded centre, "
            "outside the search"
            if first_out is not None
            else _showed(held[0][0], outward, walk)
        )
        first_side = (
            f"; {side} is the first side walked, so no wall of {well} was seen"
            if side == SIDES[0]
            else ""
        )
        kept = _keep_walk(walk, well, side, held, frames)
        held.clear()
        # Raised here, outside any handler: `_save` kept strings only (FM-98).
        raise _refusal(
            walk,
            well,
            f"no wall found on {well}'s {side} side in {frames} frames, from "
            f"{walk.radius_um - walk.search_um:.0f} to "
            f"{walk.radius_um + walk.search_um:.0f} µm out of the recorded centre "
            f"({recorded[0] + 0.0:.1f}, {recorded[1] + 0.0:.1f}) µm{first_side}; "
            f"the frame at the nominal wall {shown}{kept}: {hint}",
            f"no wall on the {side} side",
            frames=taken + frames,
        )

    ctx.raise_if_stopped()
    at = move(
        walk.stage,
        xy,
        recorded[0] + outward[0] * found,
        recorded[1] + outward[1] * found,
        what,
    )
    frame, z_um = _snap(camera, ctx, walk, what)
    frames += 1
    edge = find_wall(frame, outward_xy=outward, matrix=walk.matrix)
    kept_points: npt.NDArray[np.float64] | None = None
    out_centred: float | None = None
    if edge is not None:
        kept_points = wall_points_um(
            edge.points_px, *at, matrix=walk.matrix, image_shape_px=walk.shape
        )
        out_centred = along_um(kept_points, recorded, outward)
        if abs(out_centred - walk.radius_um) > walk.search_um:
            kept_points = None
    if edge is None or kept_points is None:
        shown = (
            f"shows it {out_centred + 0.0:.0f} µm out, outside the search of "
            f"{walk.radius_um - walk.search_um:.0f} to "
            f"{walk.radius_um + walk.search_um:.0f} µm"
            if out_centred is not None
            else _showed(frame, outward, walk)
        )
        kept = _keep_seen_and_lost(walk, well, side, seen, (frame, at, found, z_um))
        raise _refusal(
            walk,
            well,
            f"the wall of {well}'s {side} side was lost in the frame centred on it "
            f"at ({at[0] + 0.0:.1f}, {at[1] + 0.0:.1f}) µm: the walk saw it "
            f"{found + 0.0:.0f} µm out of the recorded centre, and the centred "
            f"frame {shown}{kept}; a bubble or a speck at the wall may end a frame "
            "as the plastic does: another well may have none",
            f"wall lost on the {side} side",
            frames=taken + frames,
        )

    file = _save(
        walk,
        frame,
        found_name(well, side),
        {"well": well, "side": side, "x_um": at[0], "y_um": at[1], "z_um": z_um},
        save_errors,
    )
    return (
        WallFrame(
            side=side,
            x_um=at[0],
            y_um=at[1],
            n_points=len(edge.points_px),
            frames=frames,
            file=file,
            z_um=z_um,
        ),
        kept_points,
        frame,
    )


def wall_here(
    xy: XYStage,
    camera: Camera,
    ctx: RunContext,
    walk: WallWalk,
    well: str,
    centre_xy_um: tuple[float, float],
    side: WallSide,
    save_errors: list[str],
) -> tuple[WallFrame, npt.NDArray[np.float64], npt.NDArray[Any]] | str:
    """One frame where the stage is, its wall's points and the frame itself if it shows the wall inside the search; else why not (m3 §34 D2, §34.8 D18).

    The owner's method for the shift between two objectives: the first objective centres
    its frame on the wall (``measure_side``), the turret turns, and the second objective
    takes one frame **without a move**, so that the stage's repeatability does not enter
    the shift. Nothing here moves: the position is the stage's readback, read once, and
    the frame is placed there (FM-142). The window is ``measure_side``'s: the wall's
    distance out of ``centre_xy_um`` along the side lies within ``search_um`` of the
    radius. A frame that shows the wall is saved as ``measure_side`` saves its centred
    frame (``found_name``) in ``walk``'s folder.

    A frame that shows no wall, or a wall outside the window, is no refusal: the caller
    decides (``objective-shift`` walks with ``measure_side``), so the answer is the text of
    what the frame showed (``why_no_wall``'s predicate, as a refusal names a frame). A
    frame of another shape or with a pixel that is not a number, a readback that is not
    finite, a stop and a halt raise as they do in ``measure_side``.
    """
    outward = OUTWARD[side]
    what = f"{well}'s {side} wall"
    ctx.raise_if_stopped()
    here = xy.position_um()
    if not (math.isfinite(here.x_um) and math.isfinite(here.y_um)):
        raise PluginRunError(
            walk.stage, "the stage's readback is not a finite position"
        )
    at = (here.x_um, here.y_um)
    frame, z_um = _snap(camera, ctx, walk, what)
    edge = find_wall(frame, outward_xy=outward, matrix=walk.matrix)
    if edge is None:
        return _showed(frame, outward, walk)
    points = wall_points_um(
        edge.points_px, *at, matrix=walk.matrix, image_shape_px=walk.shape
    )
    out = along_um(points, centre_xy_um, outward)
    if abs(out - walk.radius_um) > walk.search_um:
        return (
            f"shows a wall {out + 0.0:.0f} µm out of the well's centre, outside the "
            f"search of {walk.radius_um - walk.search_um:.0f} to "
            f"{walk.radius_um + walk.search_um:.0f} µm"
        )
    file = _save(
        walk,
        frame,
        found_name(well, side),
        {"well": well, "side": side, "x_um": at[0], "y_um": at[1], "z_um": z_um},
        save_errors,
    )
    return (
        WallFrame(
            side=side,
            x_um=at[0],
            y_um=at[1],
            n_points=len(edge.points_px),
            frames=1,
            file=file,
            z_um=z_um,
        ),
        points,
        frame,
    )


def _showed(
    frame: npt.NDArray[np.generic], outward: tuple[float, float], walk: WallWalk
) -> str:
    """What the frame showed, as ``why_no_wall`` says it: a predicate of the frame (m3 §17.8.2).

    Asked only of the one frame a refusal names, never of each frame of a walk.
    ``find_wall`` found no wall in that frame, so ``why_no_wall`` has a reason;
    the fallback is a sentence that is true if it ever has none.
    """
    return why_no_wall(frame, outward_xy=outward, matrix=walk.matrix) or (
        "shows a wall of no distance that could be read"
    )


def _keep_walk(
    walk: WallWalk,
    well: str,
    side: WallSide,
    held: list[_Held],
    frames: int,
) -> str:
    """Write the held frames of a walk that found no wall; the clause that says where they are (m3 §17.8.4).

    ``<well>_<side>_walk<k>.tif`` with ``k`` from 1, in the order the frames were
    taken, in the folder of the found walls' frames. The errors are the
    refusal's own: the run fails and has no result to carry them. Empty without
    a folder.
    """
    if walk.folder is None or walk.folder_text is None:
        return ""
    errors: list[str] = []
    written = 0
    for k, (frame, at, d, z_um) in enumerate(held, start=1):
        meta = {
            "well": well,
            "side": side,
            "x_um": at[0],
            "y_um": at[1],
            "z_um": z_um,
            "walk_offset_um": d,
        }
        if _save(walk, frame, walk_name(well, side, k), meta, errors) is not None:
            written += 1
    if not errors:
        return (
            f"; {written} of its {frames} frames are kept in {walk.folder_text}/ as "
            f"{well}_{side}_walk*.tif"
        )
    if written == 0:
        return f"; its frames could not be saved: {errors[0]}"
    return (
        f"; {written} of its {frames} frames are kept in {walk.folder_text}/ as "
        f"{well}_{side}_walk*.tif, {len(errors)} could not be saved: {errors[0]}"
    )


def _keep_seen_and_lost(
    walk: WallWalk,
    well: str,
    side: WallSide,
    seen: _Held | None,
    lost: _Held,
) -> str:
    """Write the frame that saw a wall and the one centred on it that lost it; the clause that says where they are (m3 §17.8.4).

    ``walk_offset_um`` of the lost frame is the distance the walk found, which
    the stage was sent to: a target, not a readback. Empty without a folder.
    """
    if walk.folder is None or walk.folder_text is None or seen is None:
        return ""
    errors: list[str] = []
    saved: list[str] = []
    for name, (frame, at, d, z_um) in (
        (seen_name(well, side), seen),
        (lost_name(well, side), lost),
    ):
        meta = {
            "well": well,
            "side": side,
            "x_um": at[0],
            "y_um": at[1],
            "z_um": z_um,
            "walk_offset_um": d,
        }
        if _save(walk, frame, name, meta, errors) is not None:
            saved.append(name)
    where = walk.folder_text
    if not errors:
        return (
            f"; both are kept in {where}/ as {seen_name(well, side)} and "
            f"{lost_name(well, side)}"
        )
    if not saved:
        return f"; neither could be saved: {errors[0]}"
    return (
        f"; {saved[0]} is kept in {where}/, the other could not be saved: {errors[0]}"
    )


def _save(
    walk: WallWalk,
    frame: npt.NDArray[np.generic],
    name: str,
    meta: dict[str, Any],
    save_errors: list[str],
) -> str | None:
    """Write a frame whole (FM-38); the name, or ``None`` when it is not saved or could not be.

    A frame that cannot be written is not the measurement's failure: the
    measurement is in the result already. The line says what the OS said,
    without the path: the result is attached to issues (FM-50). The caller
    names the file and its metadata: a found wall's centred frame, or a frame
    kept of a side that was not found (m3 §17.8.3).
    """
    if walk.folder is None:
        return None
    try:
        write_atomically(walk.folder / name, encode_wall_frame(frame, meta))
    except OSError as exc:
        why = exc.strerror or "could not be written"
        save_errors.append(" ".join(f"{type(exc).__name__}: {why}".split()))
        return None
    return name


def found_name(well: str, side: WallSide) -> str:
    """The file of the frame centred on a side's wall: ``<well>_<side>.tif`` (m3 §17.8.3)."""
    return f"{well}_{side}.tif"


def walk_name(well: str, side: WallSide, k: int) -> str:
    """The file of the ``k``-th frame of a walk that found no wall, ``k`` from 1: ``<well>_<side>_walk<k>.tif``."""
    return f"{well}_{side}_walk{k}.tif"


def seen_name(well: str, side: WallSide) -> str:
    """The file of the frame that saw a wall that the frame centred on it then lost: ``<well>_<side>_seen.tif``."""
    return f"{well}_{side}_seen.tif"


def lost_name(well: str, side: WallSide) -> str:
    """The file of the frame centred on a wall that it lost: ``<well>_<side>_lost.tif``."""
    return f"{well}_{side}_lost.tif"


def frame_names(well: str) -> tuple[str, ...]:
    """Every file name a well can have in the run's folder: the four kinds, for each side, ``k`` in ``1..KEPT_WALK_FRAMES``.

    The writes name their files with the same functions, so that ``check_frame_paths``
    measures the names a run can write and cannot differ from them (FM-24's rule for
    ``temporary_path``); a test reads the run's folder against this list.
    """
    names: list[str] = []
    for side in SIDES:
        names.append(found_name(well, side))
        names.extend(walk_name(well, side, k) for k in range(1, KEPT_WALK_FRAMES + 1))
        names.append(seen_name(well, side))
        names.append(lost_name(well, side))
    return tuple(names)


def check_frame_paths(
    stage: str, run_dir: Path, folder: str, wells: Iterable[str], remedy: str
) -> None:
    """On Windows, refuse a run whose longest frame path reaches ``MAX_PATH``, before anything moves (m3 §17.11 D4, FM-24).

    The longest file a run writes is the temporary file of ``write_atomically``
    (``temporary_path``, 18 characters more than the name) of the longest name of a well
    that ``frame_names`` lists, which is a walk frame's (``H12_+X_walk7.tif``) and not the
    found wall's, measured as the loop writes it (``run_dir / folder / name`` made
    absolute, links not followed: the limit is Windows's on the string it is given). A
    write that fails today is a line in ``assumed`` that says what the OS said, whatever
    its cause; a refusal here names the cause and costs nothing. ``folder``
    is the run-relative folder the frames go in (``plate-walls/<token>``), ``wells`` the
    wells the run can write, ``remedy`` the sentence that ends the text. A run that does
    not save its frames does not call this, and a run off Windows has no such limit.

    Raises:
        PluginRunError: The longest path reaches ``MAX_PATH``, or the run folder cannot be
            resolved (a share that dropped, FM-116). Raised outside the handler (FM-98).
    """
    if not ON_WINDOWS:
        return
    names = [name for well in wells for name in frame_names(well)]
    if not names:
        return
    longest = max(names, key=len)
    problem = ""
    length = 0
    try:
        # The loop writes under the run folder as the run has it, not as the OS resolves
        # it: through a link, a mapped drive or a short name the two lengths differ, and
        # Windows applies its limit to the one that is written (FM-24). The resolve is
        # still made, to learn that the folder cannot be read or that it leads out of
        # the run folder; it is not what is measured.
        resolve_in_run(run_dir, f"{folder}/{longest}")
        written = Path(os.path.abspath(run_dir / folder / longest))
        length = len(str(temporary_path(written)))
    except (ValueError, OSError) as exc:
        # `resolve_in_run` wraps the OS's refusal in a ValueError whose cause it is.
        unreadable = exc if isinstance(exc, OSError) else exc.__cause__
        if isinstance(unreadable, OSError):
            problem = (
                f"the run folder cannot be read ({unreadable.strerror or unreadable}): "
                f"check the disk or the network share, then run {stage} again"
            )
        else:
            # Its own text: `resolve_in_run`'s names a file nobody typed and the run
            # folder's whole path (FM-50), and says nothing of what to do.
            problem = (
                f"{folder} cannot be used inside the run folder (a link that leads "
                f"outside it is the usual cause): move the run document to a folder "
                f"with no such link, or give save_frames=false, then run {stage} again"
            )
        del unreadable
    if problem:
        # Raised outside the handler: nothing here keeps the OS's error (FM-98).
        raise PluginRunError(stage, problem)
    if length >= MAX_PATH:
        raise PluginRunError(
            stage,
            f"a frame's path would reach {length} characters while it is written, and "
            f"Windows takes {MAX_PATH - 1} at most unless long paths are enabled (not "
            f"assumed): {remedy}",
        )


def warn_left(
    stage: str, ctx: RunContext, xy: XYStage, start: XY, where: Where
) -> None:
    """Say where the stage was left, reading it in a ``try`` of its own.

    A read that fails must not hide the error that is already on its way: the
    caller re-raises that one, whatever happens here. ``+ 0.0`` turns a ``-0.0``
    (the demo stage reads one at its origin) into ``0.0`` in the message.
    """
    try:
        here = xy.position_um()
    except Exception:
        ctx.logger.warning(
            "%s stopped at %s: the stage is left at an unknown position "
            "(it started at (%.1f, %.1f) µm)",
            stage,
            where.text,
            start.x_um + 0.0,
            start.y_um + 0.0,
        )
        return
    ctx.logger.warning(
        "%s stopped at %s: the stage is left at (%.1f, %.1f) µm, not "
        "returned to (%.1f, %.1f) µm where it started",
        stage,
        where.text,
        here.x_um + 0.0,
        here.y_um + 0.0,
        start.x_um + 0.0,
        start.y_um + 0.0,
    )
