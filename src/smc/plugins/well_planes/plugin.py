"""``well-planes`` takes each well's plane of cells at the map objective as an autofocus offset (m5 §30.13).

The operator locks the autofocus on the cells of the first well; that lock is the reference. In
each next well, in the order given, the tool switches the autofocus off, moves to the well's
centre, locks at the reference's offset, sweeps Z around the plane that lock holds there, and
turns the sweep's peak into an offset by locked ``focus_by_um`` corrections (D60). The frame of
the decision is kept (``well-planes/<well>.tif``, FM-285), and the run ends **asking**: the
operator confirms the plane, or focuses by hand, in the well, with Live (D61). The recipe asks
(``AskFor("well-plane", ...)``) and runs the tool again with ``resume=True``; the answer is the
offset and Z read under the lock in that well (D64), and the next well goes on.

What it decides:

* **Every refusal comes before anything moves**, dry run included (FM-30): an autofocus that
  cannot engage, a well that is not on the plate, and on a fresh run an autofocus not locked
  (a read that fails is not locked, FM-19), a stage outside the first well, a sweep beyond the
  Z jog limit, and no factor for the objective in place when a lock must be corrected.
* **No lock crosses a well's wall**: the autofocus is switched off and read back before every
  move between wells (FM-12, FM-223), and each well is locked at the reference's offset, which
  the lock has seen in the first well.
* **Each well's plane is measured in that well** (FM-207), and the checkpoint holds the planes
  taken, replaced whole (FM-70): a STOP, a failure or a question is resumed without measuring a
  well again.
* **A halt, a stop and a layer's refusal pass as they are** (FM-64); nothing is put back after
  them (FM-88).
"""

from __future__ import annotations

import io
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import numpy as np
import numpy.typing as npt
import tifffile
from pydantic import Field, field_validator, model_validator

from smc.hardware.capabilities import (
    Autofocus,
    Camera,
    ObjectiveTurret,
    XYStage,
    ZStage,
)
from smc.hardware.errors import (
    AutofocusLostError,
    HardwareError,
    MicroscopeHaltedError,
    MotionStoppedError,
)
from smc.plugins.api import PluginParams, RunContext
from smc.plugins.cell_focus.algorithm import (
    DEFAULT_SCORE,
    LANDING_FRACTION,
    MAX_RANGE_UM,
    MAX_STEP_UM,
    MIN_STEP_UM,
    ScoreName,
    find_peak,
    plan_planes,
    score_frame,
    sweep_size_problem,
)
from smc.plugins.cell_focus.loop import (
    AutofocusStillOn,
    FocusDriveOffTarget,
    check_sweep_bounds,
    move_checked,
    outside_limits,
    sweep,
    switch_off_for_sweep,
    z_jog_limit_um,
)
from smc.plugins.errors import PluginRunError
from smc.plugins.objectives import log_frame, objective_for, plate_for_objective
from smc.plugins.slots import (
    AskedWhy,
    FocusSweep,
    PlateResult,
    WellGeometry,
    WellPlane,
    WellPlanesCheckpoint,
    WellPlanesResult,
    normalise_well,
    well_geometry,
)
from smc.plugins.well_planes.algorithm import (
    MAX_CORRECTIONS,
    PLANE_TOLERANCE_UM,
    asked_for_peak,
    correction_steps,
    next_correction,
    source_of,
)
from smc.run.files import AtomicWriteError, resolve_in_run, write_atomically

if TYPE_CHECKING:
    from smc.hardware.microscope import Microscope

__all__ = [
    "WHY_WORDS",
    "Z_MOVED_UNLOCKED",
    "WellPlanesParams",
    "WellPlanesPlugin",
    "why_words",
]

_NAME = "well-planes"
_LOG = logging.getLogger(f"smc.plugins.{_NAME}")
#: Where the frame of each decision is kept, under the run's folder (FM-285).
_FOLDER = "well-planes"

#: Why a well is focused by hand, in the question's words (D63): ``{range}`` the half-range
#: in µm, ``{first}`` the first well. The recipe puts them in ``FOCUS_PLANE_BY_HAND``.
WHY_WORDS: Final[dict[str, str]] = {
    "flat": "no peak within {range} µm of {first}'s plane",
    "at-edge": "the sharpest plane at the sweep's edge",
    "two-peaks": "two planes of cells",
    "no-lock": "the autofocus did not lock there",
    "off-target": "the lock did not reach the plane it found",
}
#: The refusal of an answer given with Z moved and the autofocus off (D64, FM-118): a lock now
#: would drive Z to the offset's plane, not to where the operator focused.
Z_MOVED_UNLOCKED: Final = (
    "Z was moved in {well} with the autofocus off, and a lock would leave that plane: lock "
    "the autofocus there, focus with the focus knob, then press Try again"
)
#: The refusal of an answer with no lock in the asked well (D64).
_LOCK_IN_WELL = "lock the autofocus on the cells in {well}, then press Try again"


def why_words(asked: AskedWhy, *, range_um: float, first: str) -> str:
    """The words of a focus by hand, for ``asked``; ``confirm`` has none and is refused."""
    if asked == "confirm":
        raise ValueError("a confirmation is not a focus by hand: it has no why")
    return WHY_WORDS[asked].format(range=f"{range_um:g}", first=first)


class WellPlanesParams(PluginParams):
    """The wells, the first being the reference, and the sweep made in each of the others."""

    wells: list[str] = Field(
        description=(
            'The wells, as a JSON list ("[\\"B2\\", \\"B3\\"]"): the first is where the '
            "autofocus is locked on the cells, each other is swept and asked in that order."
        ),
    )
    range_um: float = Field(
        30.0,
        gt=0.0,
        le=MAX_RANGE_UM,
        description=(
            "The sweep's half-range in µm around the plane the first well's offset holds in "
            "a well. Assumed, not measured at the 10x (m5 §30.13 D62)."
        ),
    )
    step_um: float = Field(
        2.0,
        ge=MIN_STEP_UM,
        le=MAX_STEP_UM,
        description=(
            "The distance between two planes of the sweep, in µm. Assumed: about a third of "
            "the 10x's depth of field."
        ),
    )
    score: ScoreName = Field(DEFAULT_SCORE, description="The focus score of the sweep.")

    @field_validator("wells")
    @classmethod
    def _wells_named_once(cls, value: list[str]) -> list[str]:
        wells = [normalise_well(well) for well in value]
        if not wells:
            raise ValueError("give at least one well: the first is the reference")
        seen: set[str] = set()
        for well in wells:
            if well in seen:
                raise ValueError(f"well {well} is given twice: name each well once")
            seen.add(well)
        return wells

    @model_validator(mode="after")
    def _a_sweep_with_planes(self) -> WellPlanesParams:
        problem = sweep_size_problem(self.range_um, self.step_um, "range_um", "step_um")
        if problem is not None:
            raise ValueError(problem)
        return self


@dataclass(frozen=True)
class _Asked:
    """A well ends asking: what the checkpoint keeps of it."""

    well: str
    asked: AskedWhy
    sweep: FocusSweep | None
    dz_um: float | None
    sweep_offset: float | None


class WellPlanesPlugin:
    """Takes each well's plane of cells as an autofocus offset, one well and one question at a time."""

    name = _NAME
    summary = (
        "Lock the autofocus on the cells of the first well, then sweep each other well at the "
        "first's offset and take its plane as an offset; the operator confirms each well."
    )
    Params = WellPlanesParams
    Result = WellPlanesResult
    requires: tuple[type, ...] = (XYStage, ZStage, Camera, Autofocus)
    provides = "well-planes"
    reads: tuple[str, ...] = ("plate",)
    reads_optional: tuple[str, ...] = ()

    def run(
        self,
        microscope: Microscope,
        params: WellPlanesParams,
        ctx: RunContext,
    ) -> WellPlanesResult:
        """The reference, the answer a resume brings, then the next well, swept and asked.

        Raises:
            PluginRunError: A check refused it before anything moved; a well ends asking
                (``waiting for the operator in {well}: ...``, its checkpoint saved); an answer
                was refused (Z moved with the autofocus off, no lock), the checkpoint kept;
                or a move, a sweep or a frame's write failed, with the planes taken kept.
            MicroscopeHaltedError, MotionStoppedError, SafetyRefusedError: Passed as they
                are (FM-64).
            StopRequested: The operator stopped it; the planes taken are kept.
        """
        xy = microscope.require(XYStage)
        z = microscope.require(ZStage)
        camera = microscope.require(Camera)
        af = microscope.require(Autofocus)
        if not af.can_engage():
            raise PluginRunError(
                _NAME,
                "the autofocus holds focus one shot at a time: it never locks, so no well's "
                "plane can be taken as an offset; focus each well by hand instead",
            )
        plate = ctx.upstream("plate", PlateResult)
        turret = microscope.get(ObjectiveTurret)
        objective, _ = objective_for(_NAME, None, turret)
        frame = plate_for_objective(plate, objective, turret)
        log_frame(ctx.logger, plate, frame, turret)
        geometries = _geometries(frame.plate, params.wells)
        first = params.wells[0]
        max_step_um = _max_correction_um(microscope, objective, len(params.wells))

        saved = ctx.checkpoint(WellPlanesCheckpoint)
        if saved is not None:
            _check_saved(saved, params.wells)
        else:
            if not _locked(af):
                raise PluginRunError(
                    _NAME, f"lock the autofocus on the cells in {first} first"
                )
            here = xy.position_um()
            if not geometries[first].contains(here.x_um, here.y_um):
                raise PluginRunError(
                    _NAME,
                    f"the stage is not in {first} (it is at ({here.x_um:.0f}, "
                    f"{here.y_um:.0f}) µm): go to {first}, lock the autofocus on its cells, "
                    "then run well-planes again",
                )
            if len(params.wells) > 1:
                check_sweep_bounds(
                    _NAME,
                    _NAME,
                    microscope,
                    z,
                    "range_um",
                    params.range_um,
                    params.step_um,
                )

        assumed = [*frame.assumed]
        if len(params.wells) > 1:
            assumed.append(
                f"the sweep's ±{params.range_um:g} µm at {params.step_um:g} µm is assumed, "
                f"not measured at {objective or 'this objective'}"
            )

        if saved is None:
            reference = WellPlane(
                well=first,
                source="reference",
                z_um=z.position_um(),
                pfs_offset=af.offset_native(),
            )
            planes: tuple[WellPlane, ...] = (reference,)
            if ctx.dry_run:
                # Nothing moves in a dry run, and nothing is measured: the reference is read,
                # and no other well has a plane.
                assumed.append(
                    "dry run: no well was swept; only the reference's plane was read"
                )
                return WellPlanesResult(
                    objective=objective,
                    reference=first,
                    planes=planes,
                    assumed=tuple(assumed),
                )
            ctx.save_checkpoint(
                WellPlanesCheckpoint(
                    planes=planes,
                    left_z_um=reference.z_um,
                    range_um=params.range_um,
                )
            )
        else:
            planes = saved.planes
            if saved.asked_well is not None and saved.asked is not None:
                answer = _answer(
                    xy, z, af, saved, saved.asked_well, saved.asked, geometries
                )
                planes = (*planes, answer)
                ctx.save_checkpoint(
                    WellPlanesCheckpoint(
                        planes=planes,
                        left_z_um=planes[-1].z_um,
                        range_um=params.range_um,
                    )
                )

        reference = planes[0]
        taken = {plane.well for plane in planes}
        remaining = [well for well in params.wells if well not in taken]
        if remaining:
            well = remaining[0]
            ctx.progress(
                len(planes),
                len(params.wells),
                f"sweeping {well} ({len(planes) + 1} of {len(params.wells)})",
            )
            question = _measure(
                ctx,
                xy,
                z,
                camera,
                af,
                params,
                well,
                geometries[well],
                reference,
                max_step_um,
            )
            ctx.save_checkpoint(
                WellPlanesCheckpoint(
                    planes=planes,
                    asked_well=question.well,
                    asked=question.asked,
                    sweep=question.sweep,
                    dz_um=question.dz_um,
                    sweep_offset=question.sweep_offset,
                    left_z_um=z.position_um(),
                    range_um=params.range_um,
                )
            )
            words = (
                f"confirm the plane smc found, {_signed(question.dz_um)} µm from {first}'s"
                if question.asked == "confirm"
                else why_words(question.asked, range_um=params.range_um, first=first)
            )
            raise PluginRunError(
                _NAME, f"waiting for the operator in {question.well}: {words}"
            )

        return WellPlanesResult(
            objective=objective,
            reference=first,
            planes=planes,
            assumed=tuple(assumed),
        )


def _signed(dz_um: float | None) -> str:
    """``+15.0``: a difference with its sign and one decimal; ``?`` when there is none."""
    return "?" if dz_um is None else f"{dz_um:+.1f}"


def _geometries(framed: PlateResult, wells: Sequence[str]) -> dict[str, WellGeometry]:
    """Each well's geometry on the plate in the frame of the objective in place; a well not on it is refused.

    Raises:
        PluginRunError: A well is not on the plate; nothing moved.
    """
    plan = framed.to_plan()
    found: dict[str, WellGeometry] = {}
    problem = ""
    for well in wells:
        try:
            found[well] = well_geometry(plan, well)
        except ValueError as exc:
            problem = f"{exc}; give wells of the {framed.plate} plate"
            break
    # Raised outside the handler (FM-98).
    if problem:
        raise PluginRunError(_NAME, problem)
    return found


def _max_correction_um(
    microscope: Microscope, objective: str | None, n_wells: int
) -> float | None:
    """The farthest one unforced correction may go, in µm; refused with no factor for a lock that must be corrected.

    A correction is a locked ``focus_by_um``: the layer converts it by the objective's
    ``[autofocus] offset_per_um`` and bounds it by Z's jog limit and the offset's
    (``[safety] max_autofocus_offset_jog``). Splitting a correction into moves each within both
    keeps every guard and needs no ``force`` (FM-90).

    Raises:
        PluginRunError: More than one well, and no factor for the objective in place: every
            correction would be refused, after a sweep.
    """
    if n_wells < 2:
        return None
    factor = (
        None
        if objective is None
        else microscope.profile.autofocus.offset_per_um.get(objective)
    )
    if factor is None or factor == 0.0:
        raise PluginRunError(
            _NAME,
            "well-planes moves the lock to each well's plane through the offset, which needs "
            f"[autofocus] offset_per_um for {objective or 'the objective in place'}: measure "
            "it, or focus each well by hand",
        )
    limits = [z_jog_limit_um(microscope)]
    offset_jog = microscope.profile.safety.max_autofocus_offset_jog
    if offset_jog is not None:
        limits.append(float(offset_jog) / abs(factor))
    return min(limits)


def _check_saved(saved: WellPlanesCheckpoint, wells: Sequence[str]) -> None:
    """Refuse a checkpoint of other wells: its planes must be the first of ``wells``, its question the next.

    Raises:
        PluginRunError: The saved planes are not the start of ``wells``.
    """
    taken = [plane.well for plane in saved.planes]
    if saved.asked_well is not None:
        taken.append(saved.asked_well)
    if not taken or taken != list(wells[: len(taken)]):
        raise PluginRunError(
            _NAME,
            f"the saved planes are of {', '.join(taken) or 'no well'}, not of "
            f"{', '.join(wells)} in that order: run well-planes again without resume",
        )


def _locked(af: Autofocus) -> bool:
    """On and locked; a read that fails is not locked (FM-19), and a halt passes (FM-64)."""
    try:
        return af.is_engaged() and af.is_locked()
    except (MicroscopeHaltedError, MotionStoppedError):
        raise
    except HardwareError:
        return False


def _engage(af: Autofocus) -> bool:
    """``engage()``'s answer; a lock lost on the way is no lock, and a refusal or a halt passes (FM-64)."""
    try:
        return af.engage()
    except AutofocusLostError:
        return False


def _move_into(xy: XYStage, af: Autofocus, geometry: WellGeometry) -> None:
    """Switch the autofocus off, move to the well's centre, and check the landing is inside it (FM-12).

    Raises:
        PluginRunError: The autofocus still reads on (nothing moved), or the stage landed
            outside the well.
    """
    try:
        switch_off_for_sweep(af)
    except AutofocusStillOn as exc:
        message = str(exc)
        raise PluginRunError(_NAME, f"{message}: switch it off at the stand") from None
    landed = xy.move_to_um(*geometry.center_um)
    if not geometry.contains(landed.x_um, landed.y_um):
        raise PluginRunError(
            _NAME,
            f"the stage read ({landed.x_um:.0f}, {landed.y_um:.0f}) µm after a move to "
            f"{geometry.well}'s centre, outside the well",
        )


def _answer(
    xy: XYStage,
    z: ZStage,
    af: Autofocus,
    saved: WellPlanesCheckpoint,
    well: str,
    asked: AskedWhy,
    geometries: dict[str, WellGeometry],
) -> WellPlane:
    """The asked well's plane, read under the lock in that well (D64); ``well`` and ``asked`` are the checkpoint's.

    Raises:
        PluginRunError: Z was moved with the autofocus off (``Z_MOVED_UNLOCKED``), or no lock
            came; nothing else was sent, and the checkpoint is kept.
    """
    geometry = geometries[well]
    here = xy.position_um()
    if not geometry.contains(here.x_um, here.y_um):
        # A Try again that went through the step's GoTo to the first well.
        _move_into(xy, af, geometry)
        locked = _engage(af)
    elif not af.is_engaged():
        z_now = z.position_um()
        if not (
            math.isfinite(z_now) and abs(z_now - saved.left_z_um) <= PLANE_TOLERANCE_UM
        ):
            raise PluginRunError(_NAME, Z_MOVED_UNLOCKED.format(well=well))
        locked = _engage(af)
    else:
        locked = _locked(af) or _engage(af)
    if not locked:
        raise PluginRunError(_NAME, _LOCK_IN_WELL.format(well=well))
    offset = af.offset_native()
    return WellPlane(
        well=well,
        source=source_of(asked, offset, saved.sweep_offset),
        z_um=z.position_um(),
        pfs_offset=offset,
        dz_um=saved.dz_um,
        sweep=saved.sweep,
        asked=asked,
    )


def _measure(
    ctx: RunContext,
    xy: XYStage,
    z: ZStage,
    camera: Camera,
    af: Autofocus,
    params: WellPlanesParams,
    well: str,
    geometry: WellGeometry,
    reference: WellPlane,
    max_step_um: float | None,
) -> _Asked:
    """Sweep ``well`` at the reference's offset and correct the lock to its peak; the question it ends with.

    Every well ends asking (D61): ``confirm`` a peak the lock reached, else a focus by hand.

    Raises:
        PluginRunError: A move, the sweep or the frame's write failed.
    """
    ctx.raise_if_stopped()
    _move_into(xy, af, geometry)
    # The autofocus is off: setting the offset moves no Z, and the lock then comes at the
    # offset the first well's lock was seen at.
    af.set_offset_native(reference.pfs_offset)
    if not _engage(af):
        return _Asked(well, "no-lock", None, None, None)
    centre = z.position_um()
    limits = z.limits_um()
    planes = plan_planes(centre, params.range_um, params.step_um)
    refusal = (
        f"Z reads {centre!r} under the lock in {well}: no sweep is centred on it"
        if not math.isfinite(centre)
        else None
        if limits is None
        else outside_limits(centre, planes, limits)
    )
    if refusal is not None:
        raise PluginRunError(_NAME, f"{refusal}; the autofocus is locked in {well}")

    tolerance_um = LANDING_FRACTION * params.step_um
    error: str | None = None
    peak = None
    readbacks: tuple[float, ...] = ()
    scores: tuple[float, ...] = ()
    try:
        switch_off_for_sweep(af)
        readbacks, scores = sweep(
            z,
            camera,
            planes,
            params.step_um,
            params.score,
            raise_if_stopped=ctx.raise_if_stopped,
            wait_s=ctx.wait_s,
        )
        peak = find_peak(readbacks, scores)
        target = peak.z_um if peak.z_um is not None else centre
        landed = move_checked(z, target, tolerance_um, wait_s=ctx.wait_s)
        image = np.asarray(camera.snap())
    except (FocusDriveOffTarget, AutofocusStillOn) as exc:
        error = f"{type(exc).__name__}: {exc}"
    # Raised outside the handler (FM-98).
    if error is not None or peak is None:
        raise PluginRunError(
            _NAME,
            f"the focus sweep in {well} ended ({error}); the autofocus was left off; Z was "
            "left where it stopped",
        )
    relative = f"{_FOLDER}/{well}.tif"
    _write(
        ctx.run_dir,
        relative,
        image,
        {
            "well": well,
            "z_um": landed,
            "score": score_frame(image, params.score),
            "score_name": params.score,
        },
    )
    here = xy.position_um()
    ctx.show_frame(image, xy_um=(here.x_um, here.y_um), label=well, file=relative)
    swept = FocusSweep(
        score=params.score,
        centre_um=centre,
        z_um=readbacks,
        scores=scores,
        outcome=peak.outcome,
        best_z_um=peak.z_um,
    )
    # Locked again at the reference's offset: Z back to the centre's plane, which Live shows
    # for a focus by hand, and from which a peak is reached by corrections.
    if not _engage(af):
        return _Asked(well, "no-lock", swept, None, None)
    if peak.z_um is None:
        return _Asked(well, asked_for_peak(peak), swept, None, None)
    dz_um = peak.z_um - centre
    z_now = z.position_um()
    made = 0
    lost = False
    try:
        while made < MAX_CORRECTIONS:
            correction = next_correction(peak.z_um, z_now)
            if correction is None:
                break
            for move_um in correction_steps(correction, max_step_um):
                ctx.raise_if_stopped()
                af.focus_by_um(move_um)
            made += 1
            z_now = z.position_um()
    except AutofocusLostError:
        # The offset moved and no lock came again: the autofocus is off (m2 §3.5).
        lost = True
    if lost:
        return _Asked(well, "no-lock", swept, dz_um, None)
    reached = math.isfinite(z_now) and abs(peak.z_um - z_now) <= PLANE_TOLERANCE_UM
    _LOG.info(
        "%s: %s µm from %s's plane, %d corrections, Z %.2f µm against the peak's %.2f µm",
        well,
        _signed(dz_um),
        reference.well,
        made,
        z_now,
        peak.z_um,
    )
    return _Asked(
        well,
        asked_for_peak(peak) if reached else "off-target",
        swept,
        dz_um,
        af.offset_native() if reached else None,
    )


def _write(
    run_dir: Path, relative: str, frame: npt.NDArray[Any], meta: dict[str, Any]
) -> None:
    """Write one frame whole (FM-38) as a TIFF with ``meta`` as its JSON metadata.

    Raises:
        PluginRunError: The path leaves the run folder, or the file could not be written.
    """
    buffer = io.BytesIO()
    tifffile.imwrite(buffer, frame, metadata=meta)
    reason = ""
    try:
        write_atomically(resolve_in_run(run_dir, relative), buffer.getvalue())
    except (OSError, ValueError) as exc:
        cause = exc.cause if isinstance(exc, AtomicWriteError) else exc
        reason = (
            f"the frame {relative} could not be written ({cause}): free some space if the "
            "disk is full, or check the network share, then run well-planes again"
        )
        del cause
    # Raised outside the handler (FM-98).
    if reason:
        raise PluginRunError(_NAME, reason)
