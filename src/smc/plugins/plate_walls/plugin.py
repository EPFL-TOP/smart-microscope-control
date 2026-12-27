"""``plate-walls`` registers the plate from images of the walls of 2-3 wells the operator centred by eye, or of wells smc chooses (m3 §17, §33).

The pure part (the wall finder, the circle fit) is ``algorithm.py``; the choice of the
wells is ``choice.py``. This is the hardware loop around them, which moves the XY stage
around positions the operator recorded or, with ``refs`` empty, around the holder's
estimate of each well smc chose (m3 §33): the candidates are the wells whose whole wall
walk the soft limits allow, taken farthest first, and a well that loses its wall is
passed over for another within ``spare_wells``. The two ways share every decision below;
only a refusal that is *a well's* is ever passed over (a move the layer refused, a frame
of another shape, a frame that is not finite, a halt and a stop end the run), and the
record says which wells were
chosen, which were passed over, and that their starting points are the holder's estimate
and not a measurement (FM-217). The decisions that keep a registration from lying:

* **Everything that can be checked is checked before anything moves** (FM-30):
  a dry run, the wells and the plate, the calibration (it must be of this
  objective and this frame, and its matrix must invert), the frame, the walk's
  size and the stage's soft limits. A refusal moves nothing.
* **The camera's turn is measured, never assumed.** The Ti2-E's 10x camera is
  turned 180 degrees, so the matrix of an upright camera would invert every wall
  offset. A calibration of another objective or frame is a refusal, and so is
  none.
* **A frame is placed where the stage says it was**, not where it was sent
  (FM-142), and the wall of each side is measured in a frame centred on it: every
  side is framed the same way, so the threshold's bias (the meniscus) is the same
  on opposite walls and cancels in the centre.
* **A fit that cannot be trusted is a refusal, not a result** and it names the
  well: a wall that is not found, a well of another size, a circle that does not
  hold, a well that the others do not put where it is. A refusal leaves the
  stage where it is.
* **An engaged autofocus is switched off once, before anything moves** (m3 §5.7
  D1). PFS locked in one well follows its reference over the wall into the next,
  whose plane lay at least 104 µm away at the 40x, with nothing holding the
  microscope (m2 §12.2 D2, FM-223). So after every refusal and the stop check,
  PFS on (or searching) is switched off and read back, every wall and well is
  walked with it off, and the record says so first (``AUTOFOCUS_OFF_LINE``);
  the operator engages it again on the sample. Nothing engages it. A switch-off
  that fails or does not hold fails the run before anything moves (FM-19); one
  that is off is left alone.
* **The Z it ran at is recorded, when it is the operator's focus** (m3 §29 D2).
  The operator focuses at the registration's objective before recording the wells,
  and the walls are imaged in that plane: ``PlateResult.focus_z_um`` holds it, read
  once after the switch-off and before the first move, so that a scan at another
  objective can refuse a start above it. When the switch-off switched an autofocus
  off, Z is where PFS held it (a search's or a stored offset's plane, FM-118,
  FM-154), not a focus by eye: no Z is recorded. A Z that cannot be read, or is not
  a number, is a WARNING and no Z: the registration does not need it (FM-104).
* **Nothing moves to put something back** (FM-88): no return and no ``finally``
  that moves. On any exception a WARNING says where the stage was left. No Z,
  turret or light is touched (Z is read, once), and the autofocus only as above,
  never engaged.
* **A halt is not a refusal** (FM-64): ``SafetyRefusedError`` from a move is a
  refusal that names the well and the side; ``MicroscopeHaltedError`` and
  ``MotionStoppedError`` are not ``SafetyRefusedError``s and pass unchanged.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import useq
from pydantic import Field, field_validator

from smc.hardware.capabilities import (
    Autofocus,
    Camera,
    ObjectiveTurret,
    XYStage,
    ZStage,
)
from smc.hardware.errors import (
    HardwareError,
    MicroscopeHaltedError,
    MotionStoppedError,
)
from smc.plugins.api import PluginParams, RunContext
from smc.plugins.errors import PluginRunError
from smc.plugins.plate_registration.algorithm import (
    MAX_ROTATION_DEG,
    SCALE_TOLERANCE,
    calibrate,
    nominal_offsets,
)
from smc.plugins.plate_walls.algorithm import (
    DEFAULT_SEARCH_FRACTION,
    SIDES,
    STEP_FRACTION,
    walk_offsets_um,
    worst_pair_mismatch,
)
from smc.plugins.plate_walls.choice import (
    MIN_WELLS,
    asked_line,
    asked_reason,
    candidate_wells,
    chosen_line,
    failure_reason,
    next_well,
    orientation_line,
    passed_text,
    wall_reach_um,
)
from smc.plugins.plate_walls.loop import (
    AUTOFOCUS_OFF_LINE,
    NO_LIMITS_LINE,
    SwitchOff,
    WallWalk,
    WellRefused,
    Where,
    check_calibration,
    check_frame,
    check_frame_paths,
    check_soft_limits,
    check_walk_size,
    checked_search,
    measure_well,
    move,
    run_saying_autofocus_left_off,
    stage_bounds,
    switch_off_autofocus,
    warn_left,
)
from smc.plugins.slots import (
    CameraCalibration,
    PlateResult,
    WallImages,
    WellFit,
    WellRef,
    holder_estimate,
    normalise_well,
)
from smc.plugins.slots.plate import (
    LAYOUT_ASSUMED_PREFIX,
    LAYOUT_CLAUSE,
    PlateOrientation,
    WellPassedOver,
    layout_assumed,
)
from smc.run.files import new_token

if TYPE_CHECKING:
    from smc.hardware.microscope import Microscope

__all__ = ["PlateWallsParams", "PlateWallsPlugin"]

_NAME = "plate-walls"
#: The one minimum is ``choice.MIN_WELLS`` (m3 §33 D14); the page's copy is pinned to this name.
_MIN_WELLS = MIN_WELLS
_MAX_WELLS = 6
#: No stage travels a metre: a recorded centre this far out is a unit slip (FM-32).
_MAX_CENTRE_UM = 1_000_000.0
#: The end of the "no wall found" refusal (m3 §20.2, §17.8.4): what to check when
#: a registration cannot find a wall. ``{well}`` is the well's name. The last
#: clause is C3's (F9, #732): an old experiment's water moved at the wall.
_NO_WALL_HINT = (
    "check that the light is on (the inside of a well is brighter than the "
    "plastic in brightfield) and that the stage was in {well} when it was "
    "recorded, then record it again, or record another well if liquid lies at "
    "its wall"
)
#: The same, for the wells smc chose (m3 §33.6): nobody recorded them, so the plate is not
#: "recorded"; the wall may also be liquid, a bubble or a scratch at it. ``{well}`` as above.
_NO_WALL_HINT_CHOSEN = (
    "check that the light is on and that the plate lies where the holder puts it, or "
    "that no bubble, scratch or liquid lies at {well}'s wall"
)
#: The same where the operator showed smc the plate's place (timelapse §4.5.5 D78).
_NO_WALL_HINT_SHOWN = (
    "check that the light is on and that the well brought under the objective was the "
    "one named, or that no bubble, scratch or liquid lies at {well}'s wall"
)
_NO_HOLDER = (
    "no wells given, and the profile has no [holder] plate_centre_xy_um to start from: "
    "give refs, or an expert adds the holder to the profile"
)
#: The same where a centre written in the profile is not used (timelapse §4.5 D56).
_NO_PLACE = (
    "no wells given, and this stand's XY restarts at each power-on, so no place of the "
    "plate is known until one is shown on this connection: give refs, or let the "
    "time-lapse recipe find the plate from a well"
)
_TWO_WELLS_LINE = (
    "two wells: the residual checks their distance only; a third well checks the fit"
)


class PlateWallsParams(PluginParams):
    """The plate, the wells centred by eye, and how far to look for their walls."""

    plate: str = Field(
        "96-well",
        description=(
            "A useq plate name (24-well, 96-well); names are exact. The wells "
            "must be round: the square ones are registered with plate-registration."
        ),
    )
    refs: tuple[WellRef, ...] = Field(
        (),
        description=(
            "Two to six wells, each with the stage position where it was centred "
            'by eye with the joystick, JSON: refs=[{"well": "B3", "x_um": '
            '10200, "y_um": -9700}], the position from smc stage get. Far apart '
            "wells pin the rotation down. Leave it out and smc chooses the wells "
            "from the holder's estimate (the profile's [holder] plate_centre_xy_um) "
            "and the stage's soft limits, with nothing centred by eye."
        ),
    )
    search_um: float | None = Field(
        None,
        gt=0.0,
        le=20_000.0,
        description=(
            "How far, on each axis, the wall may lie from where the recorded "
            "centre puts it, in µm. Default: half the well's radius. It may not "
            "exceed the radius."
        ),
    )
    max_residual_um: float = Field(
        100.0,
        gt=0.0,
        le=1000.0,
        description=(
            "The largest distance, in µm, between a well's measured centre and "
            "where the plate's fit puts it; a well further out is refused."
        ),
    )
    max_rotation_deg: float = Field(
        MAX_ROTATION_DEG,
        gt=0.0,
        le=45.0,
        description=(
            "The largest tilt of the plate from its declared orientation that the "
            "fit accepts; a tilt past it is read as a misnamed well. Raise it "
            "only for a plate that is really tilted in its holder."
        ),
    )
    orientation: PlateOrientation = Field(
        "not-turned",
        description=(
            "Which way the plate lies in its holder: not-turned (A1 at the stage's "
            "-X side, columns toward +X: at -X +Y, or at -X -Y on a stand whose "
            "[holder] back and right say its axes are mirrored) or turned-180 (that "
            "plate turned 180°)."
        ),
    )
    settle_ms: float = Field(
        0.0,
        ge=0.0,
        le=10_000.0,
        description="Wait this long after each move before the frame is taken.",
    )
    save_frames: bool = Field(
        True,
        description=(
            "Save the frame centred on each wall as plate-walls/<token>/"
            "<well>_<side>.tif beside the run document."
        ),
    )
    wells_to_measure: int = Field(
        3,
        ge=MIN_WELLS,
        le=_MAX_WELLS,
        description=(
            "How many wells smc measures when it chooses them: far apart ones, the "
            "farthest first. Two fix the rotation, a third checks the fit. Ignored "
            "when refs are given."
        ),
    )
    spare_wells: int = Field(
        2,
        ge=0,
        le=3,
        description=(
            "How many more wells smc may try when it chooses them, each in place of "
            "a well that lost its wall (a bubble, liquid at the wall). Ignored when "
            "refs are given."
        ),
    )

    @field_validator("plate")
    @classmethod
    def _plate_is_one_useq_knows(cls, value: str) -> str:
        """Refuse a plate name ``useq`` has no definition for, before the stand opens."""
        useq.WellPlate.from_str(value)
        return value


class PlateWallsPlugin:
    """Registers a plate from the walls of 2-3 wells, centred by eye or chosen by smc: A1's centre and the plate's rotation."""

    name = _NAME
    summary = (
        "Register the plate from images of the walls of wells you centred by eye "
        "(refs), or of wells smc chooses from the holder's estimate when you give "
        "none: fits each well's centre and size, then the plate."
    )
    Params = PlateWallsParams
    Result = PlateResult
    requires: tuple[type, ...] = (XYStage, Camera)
    provides = "plate"
    reads: tuple[str, ...] = ("camera-calibration",)
    reads_optional: tuple[str, ...] = ()

    def run(
        self,
        microscope: Microscope,
        params: PlateWallsParams,
        ctx: RunContext,
    ) -> PlateResult:
        """Check, look at each well's four walls, fit the wells and the plate; refuse what cannot be trusted.

        With ``refs`` empty, smc chooses the wells (m3 §33): from the holder's
        estimate, farthest first, within the soft limits; a well that loses its wall
        is passed over for another within ``spare_wells``, and the result says which.

        Raises:
            PluginRunError: A dry run, square wells, references that are fewer
                than two, more than six, off the plate, twice or beyond the
                stage's travel or not the plate's distance apart (with no
                references: no holder in the profile, or
                fewer than two wells whose walk the soft limits allow), a
                calibration that is not of this objective and
                frame, a frame that is too small or holds a whole well, a walk
                that is too long or whose search leaves the soft limits at
                either end, a run folder too long for Windows with
                ``save_frames``, an engaged
                autofocus that could not be switched off or still reads on
                (nothing moved); or, the stage then where it was left: a wall
                that is not found or was lost, a move the layer refused, a frame of another
                shape or one with a pixel that is not finite, a
                well of another size or whose walls do not make a circle, a
                well that the others do not put where it is, a rotation beyond
                ``max_rotation_deg``.
            MicroscopeHaltedError, MotionStoppedError: The stand was stopped;
                the stage is where it is.
            StopRequested: The operator stopped it; the stage is where it is.

        A ``PluginRunError`` raised after the autofocus was switched off ends
        with ``AUTOFOCUS_LEFT_OFF`` (m3 §5.7 D3): the page shows the reason, and
        the switch-off's WARNING is only in the log. The others pass unchanged.
        """
        return run_saying_autofocus_left_off(
            lambda off: self._run(microscope, params, ctx, off)
        )

    def _run(
        self,
        microscope: Microscope,
        params: PlateWallsParams,
        ctx: RunContext,
        off: SwitchOff,
    ) -> PlateResult:
        """``run``'s body; ``off`` records whether the switch-off was made, for a refusal after it."""
        xy = microscope.require(XYStage)
        camera = microscope.require(Camera)
        turret = microscope.get(ObjectiveTurret)
        if ctx.dry_run:
            raise PluginRunError(
                _NAME, "a dry run cannot image the walls; run it without --dry-run"
            )
        plate = useq.WellPlate.from_str(params.plate)
        if not plate.circular_wells:
            raise PluginRunError(
                _NAME,
                f"plate-walls fits round wells, and the {params.plate} plate's are "
                "square: register it with plate-registration",
            )
        # `refs` given: the wells the operator centred (m3 §17). `refs` empty: smc chooses
        # the wells from the holder's estimate (m3 §33), which needs the holder.
        choosing = not params.refs
        # The stand's layout, read once (m3 §35 D7): None when it does not say.
        mirrored = microscope.profile.holder.stage_mirrored
        shown = microscope.plate_was_shown
        estimate = (
            _holder_estimate(microscope, params, mirrored=mirrored is True)
            if choosing
            else None
        )
        refs = (
            () if choosing else _checked_refs(params, float(plate.well_size[0]) * 500.0)
        )

        objective = turret.current() if turret is not None else None
        calibration = ctx.upstream("camera-calibration", CameraCalibration)
        height, width = camera.image_shape()
        shape = (int(height), int(width))
        check_calibration(_NAME, calibration, objective, turret is not None, shape)
        matrix = calibration.matrix_um_per_px
        diameter_um = float(plate.well_size[0]) * 1000.0
        check_frame(_NAME, matrix, shape, diameter_um)

        radius_um = diameter_um / 2.0
        search_um = checked_search(
            _NAME,
            params.search_um,
            radius_um,
            default_um=DEFAULT_SEARCH_FRACTION * radius_um,
        )
        step_um = STEP_FRACTION * min(shape) * calibration.pixel_size_um
        # The worst case counts every well that may be tried, the spares included (FM-74).
        n_wells = (
            params.wells_to_measure + params.spare_wells if choosing else len(refs)
        )
        check_walk_size(
            _NAME,
            n_wells,
            search_um,
            step_um,
            # Only the tool that chooses its wells has these two to lower (m3 §33 D14).
            fewer=(
                f"lower wells_to_measure ({params.wells_to_measure}) or "
                f"spare_wells ({params.spare_wells})"
                if choosing
                else ""
            ),
        )
        offsets = walk_offsets_um(radius_um, search_um, step_um)
        candidates: dict[str, tuple[float, float]] = {}
        plate_wells = 0
        if estimate is not None:
            candidates, limit_lines, plate_wells = _candidates(
                params, xy, estimate, radius_um, search_um
            )
        else:
            limit_lines = check_soft_limits(
                _NAME, xy, refs, radius_um=radius_um, search_um=search_um
            )
        want = min(params.wells_to_measure, len(candidates))
        bound = min(n_wells, len(candidates))

        token = new_token()
        if params.save_frames:
            # The longest path of a frame this run can write, before anything moves (m3
            # §17.11 D4, FM-24): the wells are the refs, or every candidate smc may try.
            check_frame_paths(
                _NAME,
                ctx.run_dir,
                f"plate-walls/{token}",
                [ref.well for ref in refs] if refs else list(candidates),
                "move the run document to a shorter folder, or give "
                f"save_frames=false, then run {_NAME} again",
            )
        walk = WallWalk(
            stage=_NAME,
            plate=params.plate,
            radius_um=radius_um,
            search_um=search_um,
            step_um=step_um,
            matrix=matrix,
            shape=shape,
            pixel_size_um=calibration.pixel_size_um,
            settle_s=params.settle_ms / 1000.0,
            folder=ctx.run_dir / "plate-walls" / token if params.save_frames else None,
            folder_text=f"plate-walls/{token}" if params.save_frames else None,
            no_wall_hint=(
                _NO_WALL_HINT
                if not choosing
                else _NO_WALL_HINT_SHOWN
                if shown
                else _NO_WALL_HINT_CHOSEN
            ),
            z=microscope.get(ZStage),
            pass_over=choosing,
        )

        # After every refusal that can come before the first move, and outside the
        # `try` below: nothing has moved, so no warning says where the stage was
        # left. A stop asked now keeps the lock (m3 §5.7 D1).
        ctx.raise_if_stopped()
        if switch_off_autofocus(_NAME, microscope.get(Autofocus), ctx):
            off.switched = True

        # A stage still travelling from an earlier move reads a fraction of it.
        xy.wait()
        start = xy.position_um()
        # Outside the `try`: nothing has moved, so no warning says where the stage
        # was left, and a halt here is the halt's (FM-64). An autofocus this run
        # switched off held Z where it was, so no focus by eye is recorded.
        focus_z_um = None if off.switched else _read_registration_z(microscope, ctx)
        started = time.monotonic()
        where = Where()
        save_errors: list[str] = []
        series = _Series()
        sides = _Sides(ctx, (want if choosing else len(refs)) * len(SIDES))
        look = _Look(xy, camera, ctx, walk, offsets, where, save_errors, sides)

        try:
            if choosing:
                _measure_chosen(look, series, candidates, want, bound, search_um)
            else:
                for ref in refs:
                    fit, taken = look.well(ref)
                    series.fits.append(fit)
                    series.frames += taken
            fits = series.fits
            measured = tuple(
                WellRef(well=f.well, x_um=f.center_xy_um[0], y_um=f.center_xy_um[1])
                for f in fits
            )
            fitted, residual_um = _fit_plate(
                params, measured, chosen=choosing, mirrored=mirrored
            )
            ctx.raise_if_stopped()
            where.text = f"{fits[-1].well}'s fitted centre"
            move(_NAME, xy, *fits[-1].center_xy_um, where.text)
        except BaseException:
            # A stop, a halt, a fault or a refusal: the stage stays where it is, the
            # exception goes on (FM-88, FM-64), and nothing is caught.
            warn_left(_NAME, ctx, xy, start, where)
            raise

        # The strip shows the first line: the autofocus's when there is one, else the
        # wells chosen (m3 §33.6, FM-217).
        assumed: list[str] = [AUTOFOCUS_OFF_LINE] if off.switched else []
        if choosing:
            assumed.append(chosen_line([f.well for f in fits], shown=shown))
            # Said, not checked: nothing in the walk tells a plate from the same plate
            # turned by a half turn (m3 §33 D10, FM-217).
            assumed.append(orientation_line(params.orientation))
            # Nor the layout, on a stand that does not say it: the wells walked are the
            # estimate's, laid with useq's rows, and a grid lands on itself under the
            # mirror, so the walls of a mirrored plate are found at the same places and
            # fit with no residual, every row named for its mirror, whatever wells
            # were chosen (adversarial review of #1037, m3 §35 D5).
            if mirrored is None:
                assumed.append(
                    layout_assumed(
                        "the well shown" if shown else "the holder's estimate"
                    )
                )
            if series.passed:
                assumed.append(
                    passed_text([(passed.well, passed.why) for passed in series.passed])
                )
        assumed.extend(limit_lines)
        if choosing and len(fits) < params.wells_to_measure:
            # The candidates, not the bound of tries, ended the series when there are fewer
            # than the tries: the soft limits cut them when the plate had the wells, else
            # the plate has too few and the limits are not to blame, whether the stage
            # names some or not (m3 §33.12 D15).
            reason = asked_reason(
                candidates=len(candidates), plate_wells=plate_wells, n_wells=n_wells
            )
            assumed.append(
                asked_line(
                    len(fits),
                    params.wells_to_measure,
                    reason=reason,
                    tried=series.tried,
                )
            )
        if len(fits) == _MIN_WELLS:
            assumed.append(_TWO_WELLS_LINE)
        # The fit's own layout line, when the stand does not say and the wells given lie
        # on one line of the plate (m3 §35 D7): the rest of the fit's lines are its own.
        # Wells smc chose said it above, for every choice.
        if not choosing:
            assumed.extend(
                line
                for line in fitted.assumed
                if line.startswith(LAYOUT_ASSUMED_PREFIX)
            )
        if save_errors:
            assumed.append(
                f"{len(save_errors)} frames could not be saved: {save_errors[0]}"
            )
        return PlateResult(
            plate=params.plate,
            a1_center_xy_um=fitted.a1_center_xy_um,
            rotation_deg=fitted.rotation_deg,
            orientation=fitted.orientation,
            # Named one by one: a field left out here is dropped without a word.
            mirrored=fitted.mirrored,
            method="wall-images",
            residual_um=residual_um,
            scale_error=fitted.scale_error,
            n_refs=len(measured),
            refs=measured,
            fit=None,
            # The plate's own objective (m3 §18.1): the one the frames were taken
            # with, which `check_calibration` has already refused to be an empty position.
            objective=objective,
            focus_z_um=focus_z_um,
            walls=WallImages(
                objective=objective,
                pixel_size_um=calibration.pixel_size_um,
                image_shape_px=shape,
                search_um=search_um,
                wells=tuple(fits),
                frames=series.frames,
                folder=walk.folder_text,
                elapsed_s=time.monotonic() - started,
                chosen=choosing,
                passed_over=tuple(series.passed),
            ),
            assumed=tuple(assumed),
        )


@dataclass(slots=True)
class _Series:
    """What a run has measured so far: the wells' fits, the frames they took, the wells passed over and how many were tried."""

    fits: list[WellFit] = field(default_factory=list)
    frames: int = 0
    passed: list[WellPassedOver] = field(default_factory=list)
    tried: int = 0


class _Sides:
    """The sides finished across the run's wells, for the progress (FM-209).

    ``total`` is the sides the wells to measure take, 4 each, and grows by the sides a
    well had finished when it was passed over: those were walked, so ``done`` counts them,
    and it never falls and never passes ``total``.
    """

    __slots__ = ("_ctx", "done", "total")

    def __init__(self, ctx: RunContext, total: int) -> None:
        self._ctx = ctx
        self.done = 0
        self.total = total

    def finished(self, text: str) -> None:
        self.done += 1
        self._ctx.progress(self.done, self.total, text)

    def passed_over(self, sides_before: int) -> None:
        """A well was passed over after it finished the sides since ``sides_before``."""
        self.total += self.done - sides_before


@dataclass(frozen=True, slots=True)
class _Look:
    """The run's fixed means of measuring a well: the stage, the camera, the walk and where to say what it does."""

    xy: XYStage
    camera: Camera
    ctx: RunContext
    walk: WallWalk
    offsets: tuple[float, ...]
    where: Where
    save_errors: list[str]
    sides: _Sides

    def well(self, ref: WellRef) -> tuple[WellFit, int]:
        """One well's fit and the frames it took (``measure_well``); the sides are counted as they finish."""
        return measure_well(
            self.xy,
            self.camera,
            self.ctx,
            self.walk,
            ref,
            self.offsets,
            self.where,
            self.save_errors,
            self.sides.finished,
        )


def _holder_estimate(
    microscope: Microscope, params: PlateWallsParams, *, mirrored: bool
) -> useq.WellPlatePlan:
    """The plate as the stand's holder puts it, the starting points of the wells smc chooses (m3 §33.6 step 3).

    ``mirrored`` is the stand's layout, so that the wells smc walks to are where the
    holder puts them on a stand whose rows run toward +Y (m3 §35 D8).

    Raises:
        PluginRunError: No place of the plate (``Microscope.plate_centre_um``), or ``useq``
            cannot place the plate. Nothing has moved; ``useq``'s error is taken as text
            and raised outside its handler (FM-98).
    """
    centre = microscope.plate_centre_um
    if centre is None:
        restarts = microscope.profile.holder.xy_restarts_at_power_on
        raise PluginRunError(_NAME, _NO_PLACE if restarts else _NO_HOLDER)
    problem = ""
    try:
        return holder_estimate(
            params.plate, centre, params.orientation, mirrored=mirrored
        )
    except ValueError as exc:
        problem = str(exc) or "the plate could not be placed from the holder"
    raise PluginRunError(_NAME, problem)


def _candidates(
    params: PlateWallsParams,
    xy: XYStage,
    estimate: useq.WellPlatePlan,
    radius_um: float,
    search_um: float,
) -> tuple[dict[str, tuple[float, float]], list[str], int]:
    """The wells smc may choose from, the ``assumed`` lines about the travel, and how many wells the plate has (m3 §33.6 step 7).

    A candidate is a well whose whole walk, to ``radius_um + search_um`` from its
    estimated centre on each side, lies inside the stage's soft limits, so that no
    frame of its walk is a move the layer will refuse (m3 §33 D3). A stage that names no
    limits keeps every well and the result says that no travel was checked. The plate's
    own well count is carried so that the run chooses the ``asked_line``'s reason from the
    facts and not from the text of a line: the soft limits are to blame for too few
    candidates only when the plate had the wells they cut (m3 §33.12 D15).

    Raises:
        PluginRunError: Fewer than two wells are candidates. Nothing has moved.
    """
    bounds = stage_bounds(xy)
    problem = ""
    found: dict[str, tuple[float, float]] = {}
    try:
        found = candidate_wells(estimate, bounds, wall_reach_um(radius_um, search_um))
    except ValueError as exc:
        problem = str(exc)
    if not problem and len(found) < _MIN_WELLS:
        problem = (
            f"only {len(found)} of the {params.plate} plate's wells keep their walls "
            "inside the stage's soft limits, and two are needed: give refs, or a "
            "smaller search_um"
            if bounds is not None
            else f"the {params.plate} plate has only {len(found)} well to choose from, "
            "and two are needed: give refs"
        )
    if problem:
        # Raised outside the handler: nothing here keeps the value error (FM-98).
        raise PluginRunError(_NAME, problem)
    return (
        found,
        ([NO_LIMITS_LINE] if bounds is None else []),
        len(estimate.all_well_positions),
    )


def _measure_chosen(
    look: _Look,
    series: _Series,
    candidates: dict[str, tuple[float, float]],
    want: int,
    bound: int,
    search_um: float,
) -> None:
    """Measure the wells smc chose, farthest first, passing over the ones that lose their wall (m3 §33.6).

    While fewer than ``want`` wells are measured and fewer than ``bound`` are tried, the
    next well is the one ``next_well`` gives from the wells measured and passed over;
    each starts at its estimated centre, an absolute move from wherever the last one left
    the stage (nothing is put back, FM-88). **Only a ``WellRefused`` is passed over**: a
    move the layer refused, a frame of another shape, a frame that is not finite, a halt
    and a stop propagate and end the run (FM-64). The handler keeps two strings and no exception (FM-98), and a well
    passed over is an INFO line, not a WARNING: it is the rule working.

    Raises:
        PluginRunError: Fewer than two wells were measured: the failure's two lines, with
            the wells passed over and why. Raised here, inside the caller's ``try``, so
            that the WARNING says where the stage was left.
    """
    while len(series.fits) < want and series.tried < bound:
        name = next_well(
            candidates,
            [fit.well for fit in series.fits],
            [passed.well for passed in series.passed],
        )
        if name is None:
            break
        start = candidates[name]
        series.tried += 1
        sides_before = look.sides.done
        try:
            fit, taken = look.well(WellRef(well=name, x_um=start[0], y_um=start[1]))
        except WellRefused as refused:
            # Two strings and an int, no exception (FM-98).
            why, text, spent = refused.why, refused.reason, refused.frames
        else:
            series.fits.append(fit)
            series.frames += taken
            continue
        # The frames a well took before it was passed over are frames of the walk too, as
        # ``elapsed_s`` covers their time (m3 §33 D14).
        series.frames += spent
        series.passed.append(WellPassedOver(well=name, recorded_xy_um=start, why=why))
        look.sides.passed_over(sides_before)
        look.ctx.logger.info("%s: %s passed over (%s): %s", _NAME, name, why, text)
    if len(series.fits) < _MIN_WELLS:
        # A stop asked during the last frame of the last well is a stop, not a registration
        # that failed: the walk checks the flag before each move only (FM-64).
        look.ctx.raise_if_stopped()
        raise PluginRunError(
            _NAME,
            failure_reason(
                len(series.fits),
                [(passed.well, passed.why) for passed in series.passed],
                search_um=search_um,
                plate=look.walk.plate,
                diameter_um=2.0 * look.walk.radius_um,
            ),
        )


def _read_registration_z(microscope: Microscope, ctx: RunContext) -> float | None:
    """The Z the registration runs at, read once; ``None`` when the stand has none or it cannot be read.

    The operator focuses at this objective before recording the wells, so Z is the
    plane the walls are imaged in (m3 §29 D2). The registration does not need it,
    so a ``HardwareError`` or a read that is not a number leaves it unrecorded with
    a WARNING instead of ending the run; ``MicroscopeHaltedError`` and
    ``MotionStoppedError`` are ``HardwareError``s too and pass first (FM-64). Nothing
    here moves (FM-88).
    """
    z_stage = microscope.get(ZStage)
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
        "%s could not read Z for the registration's focus (%s): a scan at another "
        "objective will not check its start plane against it",
        _NAME,
        cause,
    )
    return None


def _one_line(exc: BaseException) -> str:
    """``<Type>: <first line of the message>``: a device's error, for a one-line text."""
    lines = str(exc).splitlines()
    return f"{type(exc).__name__}: {lines[0] if lines else ''}".rstrip()


def _checked_refs(params: PlateWallsParams, radius_um: float) -> tuple[WellRef, ...]:
    """The references with their names normalised, or the refusal; nothing has moved.

    A well that is not on the plate, a well given twice and a coordinate no
    stage reaches are each a refusal that names the well: a typo in a well's
    name or a unit slip would otherwise send the stage to look for a wall where
    there is none (FM-32). Last, the wells are checked against each other: two
    recorded positions whose distance is not the plate's for those two wells, beyond
    what a well centred by eye allows, are a refusal that names the pair (m3 §17.11 D2).
    That one is the only check of a typed position that needs no soft limits: a
    position ten times too large is inside the bound of ±1 000 000 µm, and a stand that
    names no limits would move for it. ``radius_um`` is the plate's well radius.
    """
    refs = params.refs
    if len(refs) < _MIN_WELLS:
        raise PluginRunError(
            _NAME,
            "give at least two wells in refs, each with the stage position where "
            "it was centred by eye",
        )
    if len(refs) > _MAX_WELLS:
        raise PluginRunError(
            _NAME, f"give at most {_MAX_WELLS} wells in refs, got {len(refs)}"
        )
    wells = nominal_offsets(params.plate)
    seen: set[str] = set()
    checked: list[WellRef] = []
    for ref in refs:
        name = normalise_well(ref.well)
        if name not in wells:
            raise PluginRunError(
                _NAME, f"{ref.well} is not a well of the {params.plate} plate"
            )
        if name in seen:
            raise PluginRunError(_NAME, f"{name} is given twice in refs")
        seen.add(name)
        if max(abs(ref.x_um), abs(ref.y_um)) > _MAX_CENTRE_UM:
            raise PluginRunError(
                _NAME,
                f"{name}'s recorded position ({ref.x_um:g}, {ref.y_um:g}) µm is "
                f"beyond ±{_MAX_CENTRE_UM:g} µm: is it in µm?",
            )
        checked.append(WellRef(well=name, x_um=ref.x_um, y_um=ref.y_um))
    mismatch = worst_pair_mismatch(
        wells, checked, radius_um=radius_um, scale_tolerance=SCALE_TOLERANCE
    )
    if mismatch is not None:
        raise PluginRunError(
            _NAME,
            f"{mismatch.well_a} and {mismatch.well_b} were recorded "
            f"{mismatch.recorded_um:.0f} µm apart and the {params.plate} plate's wells "
            f"are {mismatch.nominal_um:.0f} µm apart; a well centred by eye lies within "
            f"{radius_um:.0f} µm of its centre, so they may differ by "
            f"{mismatch.bound_um:.0f} µm at most: are the positions in µm, and is each "
            "recorded in the well it is named for?",
        )
    return tuple(checked)


def _fit_plate(
    params: PlateWallsParams,
    measured: tuple[WellRef, ...],
    *,
    chosen: bool,
    mirrored: bool | None,
) -> tuple[PlateResult, float]:
    """The plate from the fitted centres, and its worst well's distance from where the others put it.

    ``calibrate`` refuses a spacing off the plate's definition and a rotation
    beyond the bound (FM-121: two wells the same distance apart fit 90° with no
    residual); the residual bound is this plugin's, 100 µm, because a wall's
    centre is measured to a micrometre or two and a well further out than that
    is a wrong well or a wrong plate. ``chosen`` is whether smc chose the wells:
    nobody recorded them then, and the choice is deterministic, so a run again walks
    the same wells: the refusal names ``refs`` and not "record it again" (m3 §33 D12).
    ``mirrored`` is the stand's layout (``None``: it does not say), which ``calibrate``
    fits with and labels as assumed when the wells cannot tell (m3 §35 D5, D7).
    """
    problem = ""
    try:
        fitted = calibrate(
            params.plate,
            measured,
            max_rotation_deg=params.max_rotation_deg,
            orientation=params.orientation,
            mirrored=mirrored,
        )
    except ValueError as exc:
        problem = str(exc) or "the plate fit was refused"
    if problem:
        # Raised outside the handler: nothing here keeps the fit's error (FM-98).
        raise PluginRunError(_NAME, problem)
    worst, distance = max(
        (
            (m.well, math.dist(fitted.well_center_um(m.well), (m.x_um, m.y_um)))
            for m in measured
        ),
        key=lambda pair: pair[1],
    )
    if distance > params.max_residual_um:
        raise PluginRunError(
            _NAME,
            f"{worst} is {distance:.0f} µm from where the other wells put it "
            f"(bound {params.max_residual_um:g} µm): "
            + (
                "smc chooses the same wells each run: give refs centred by eye, or "
                "check the plate type"
                if chosen
                else "record it again, or check the plate type"
            )
            # A mirrored plate fitted with useq's layout can leave a residual of a pitch
            # rather than a refused rotation: the other reading, as every refusal on a
            # stand that does not say (m3 §35 D5, D7).
            + (LAYOUT_CLAUSE if mirrored is None else ""),
        )
    return fitted, distance
