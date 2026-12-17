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
  (a read that fails is not locked, FM-19), a stage outside the first well, and a sweep beyond
  the Z jog limit. A stand with no factor for the objective in place, or no offset jog limit,
  corrects no lock: a plane the lock does not hold is asked by hand (``off-target``).
* **No lock crosses a well's wall**: the autofocus is switched off and read back before every
  move between wells (FM-12, FM-223), and each well is locked at the reference's offset, which
  the lock has seen in the first well.
* **Each well's plane is measured in that well** (FM-207), and the checkpoint holds the planes
  taken, replaced whole (FM-70): a STOP, a failure or a question is resumed without measuring a
  well again.
* **A halt, a stop and a layer's refusal pass as they are** (FM-64); nothing is put back after
  them (FM-88).
* **One late Z read costs one plane** (m5 §30.13.7, #1044; the Ti2-E's 8 µm reads, session
  10): a plane still off its target after its second read is left out and counted
  (``FocusSweep.left_out_um``, D82), and the well ends only when too few landed or two were
  left out where the peak is made. The frame kept is the sweep's own frame of its best plane,
  so no move is made for a picture (D80); the return to the centre before the relock may miss
  with a WARNING (D81). Every failed sweep leaves its curve in the checkpoint
  (``failed_sweep``, D83).
* **A wrong first focus is focused again, from a question** (m5 §30.13.8, #1046; the Ti2-E's
  C3 locked 56 µm under its cells, session 10): with ``refocus_first`` the tool goes back to
  the first well, locks there at the first focus's offset and asks there (D91); the answer
  is the operator's own lock, read with **no engage** (an engage would lock at the offset in
  place, which may be the wrong one, FM-118), taken as a new reference, and every other well
  is swept again (D92). The planes of the old reference go to ``replaced``, carried by every
  save (FM-70) and kept in the result, never used.
"""

from __future__ import annotations

import io
import logging
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn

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
    SafetyRefusedError,
)
from smc.plugins.api import PluginParams, RunContext, StopRequested
from smc.plugins.cell_focus.algorithm import (
    DEFAULT_SCORE,
    LANDING_FRACTION,
    MAX_RANGE_UM,
    MAX_STEP_UM,
    MIN_STEP_UM,
    Peak,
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
    WHY_WORDS,
    Z_MOVED_UNLOCKED,
    AskedWhy,
    EdgeSide,
    FocusSweep,
    PlateResult,
    SweepSoFar,
    WellGeometry,
    WellPlane,
    WellPlanesCheckpoint,
    WellPlanesResult,
    normalise_well,
    signed_um,
    well_geometry,
    why_words,
)
from smc.plugins.well_planes.algorithm import (
    LEFT_OUT_NEAR_PEAK,
    MAX_CORRECTIONS,
    PLANE_TOLERANCE_UM,
    SAME_OFFSET_NATIVE,
    asked_for_peak,
    correction_steps,
    edge_side,
    left_out_near_peak,
    next_correction,
    source_of,
    too_few_landed,
)
from smc.run.document import RunDocumentError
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

#: The refusal of an answer with no lock in the asked well (D64).
_LOCK_IN_WELL = "lock the autofocus on the cells in {well}, then press Try again"
#: ``refocus_first`` with no question to go back from (m5 §30.13.8 D91).
_NOTHING_TO_FOCUS_AGAIN = (
    "nothing to focus again: no well's question waits; run well-planes without "
    "refocus_first"
)
#: The question in the first well after ``refocus_first`` (D91): the recipe asks it in its
#: own words, and the tool's run ends on these.
_FOCUS_AGAIN_WAITING = (
    "waiting for the operator in {first}: turn the focus knob to its cells, the autofocus "
    "locked; the other wells are measured again from there"
)
#: The answer to D91's question with the stage out of the first well (D92).
_NOT_IN_FIRST = (
    "the stage is not in {first} (it is at ({x:.0f}, {y:.0f}) µm): go to {first}, lock the "
    "autofocus on its cells, then press Try again"
)
#: Said when a halt, a stop or a layer's refusal ends a sweep the autofocus was switched off
#: for: nothing is put back after them (FM-88), so the operator must hear what was left.
_LEFT_OFF_WARNING = (
    "well-planes ended early in {well}: the autofocus was left off and Z was left where it "
    "stopped. Lock the autofocus on the cells again before imaging"
)


def _left_as_it_is(switched_off: bool) -> str:
    """What a failed sweep left: the autofocus off, or still on because it would not switch off."""
    if switched_off:
        return "the autofocus was left off; Z was left where it stopped"
    return (
        "the autofocus still reads on and nothing was swept: switch it off at the stand, "
        "lock it again on the cells, then run well-planes again"
    )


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
    refocus_first: bool = Field(
        False,
        description=(
            "Go back to the first well from a question, lock there at the first focus's "
            "offset and ask there: its answer is a new reference, from which every other "
            "well is measured again (m5 §30.13.8 D91). Needs a checkpoint (resume)."
        ),
    )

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
    #: The side of an ``at-edge`` (D96); ``None`` for every other question.
    edge: EdgeSide | None = None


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
    #: Passed to one resume only, the press of *Focus {first} again* (m5 §30.13.8 D90): the
    #: runner does not refuse a resume on it (``check_ready``).
    resume_may_change: tuple[str, ...] = ("refocus_first",)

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
        max_step_um = _max_correction_um(microscope, objective)

        saved = ctx.checkpoint(WellPlanesCheckpoint)
        if params.refocus_first:
            if saved is None:
                raise PluginRunError(_NAME, _NOTHING_TO_FOCUS_AGAIN)
            _check_saved(saved, params.wells)
            _refocus_first(ctx, xy, z, af, saved, params, geometries[first])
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

        # The planes taken from an earlier first focus (D92): every save carries them on, or a
        # save would lose the record (FM-70).
        replaced: tuple[WellPlane, ...] = () if saved is None else saved.replaced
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
                    replaced=replaced,
                )
            ctx.save_checkpoint(
                WellPlanesCheckpoint(
                    planes=planes,
                    left_z_um=reference.z_um,
                    range_um=params.range_um,
                    replaced=replaced,
                )
            )
        else:
            planes = saved.planes
            if saved.refocus:
                # D92: the operator's lock in the first well is the new reference; the planes
                # of the old one are replaced, and every other well is swept again from here.
                again = _take_reference_again(xy, z, af, first, geometries)
                replaced = (*replaced, *saved.planes)
                planes = (again,)
                ctx.save_checkpoint(
                    WellPlanesCheckpoint(
                        planes=planes,
                        left_z_um=again.z_um,
                        range_um=params.range_um,
                        replaced=replaced,
                    )
                )
                _LOG.warning(
                    "well-planes: %s focused again: the planes of %s taken from offset %g "
                    "are replaced and measured again",
                    first,
                    ", ".join(plane.well for plane in saved.planes),
                    saved.planes[0].pfs_offset,
                )
            elif saved.asked_well is not None and saved.asked is not None:
                answer = _answer(
                    xy, z, af, saved, saved.asked_well, saved.asked, geometries
                )
                planes = (*planes, answer)
                ctx.save_checkpoint(
                    WellPlanesCheckpoint(
                        planes=planes,
                        left_z_um=planes[-1].z_um,
                        range_um=params.range_um,
                        replaced=replaced,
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
            taken_planes = planes

            def keep_curve(curve: SweepSoFar) -> None:
                # D83: the planes taken, no question, and the curve of the sweep that
                # ended; a resume measures the well again and its next save keeps none.
                ctx.save_checkpoint(
                    WellPlanesCheckpoint(
                        planes=taken_planes,
                        left_z_um=taken_planes[-1].z_um,
                        range_um=params.range_um,
                        failed_sweep=curve,
                        replaced=replaced,
                    )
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
                keep_curve,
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
                    replaced=replaced,
                    edge=question.edge,
                )
            )
            words = (
                f"confirm the plane smc found, {_signed(question.dz_um)} µm from {first}'s"
                if question.asked == "confirm"
                else why_words(
                    question.asked,
                    range_um=params.range_um,
                    first=first,
                    edge=question.edge,
                )
            )
            raise PluginRunError(
                _NAME, f"waiting for the operator in {question.well}: {words}"
            )

        return WellPlanesResult(
            objective=objective,
            reference=first,
            planes=planes,
            assumed=tuple(assumed),
            replaced=replaced,
        )


def _signed(dz_um: float | None) -> str:
    """``+15.0``: a difference with its sign and one decimal; ``?`` when there is none."""
    return "?" if dz_um is None else signed_um(dz_um)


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


def _max_correction_um(microscope: Microscope, objective: str | None) -> float | None:
    """The farthest one unforced correction may go, in µm; ``None`` when no correction may be made.

    A correction is a locked ``focus_by_um``: the layer converts it by the objective's
    ``[autofocus] offset_per_um`` and bounds it by Z's jog limit and the offset's
    (``[safety] max_autofocus_offset_jog``). Splitting a correction into moves each within both
    keeps every guard and needs no ``force`` (FM-90). With no factor for the objective in place,
    or no offset jog limit (every offset change then needs ``force``, which a tool never asks
    for here), no correction is made: a sweep's peak the lock does not already hold is asked by
    hand (``off-target``), and a peak it holds is still confirmed.
    """
    factor = (
        None
        if objective is None
        else microscope.profile.autofocus.offset_per_um.get(objective)
    )
    offset_jog = microscope.profile.safety.max_autofocus_offset_jog
    if factor is None or factor == 0.0 or offset_jog is None:
        return None
    return min(z_jog_limit_um(microscope), float(offset_jog) / abs(factor))


def _check_saved(saved: WellPlanesCheckpoint, wells: Sequence[str]) -> None:
    """Refuse a checkpoint of other wells: its planes must be the first of ``wells``, its question the next.

    A focus again's checkpoint (``refocus``, m5 §30.13.8 D91) asks in the first well, the
    planes of the old reference kept until the answer: its planes are the first of ``wells``
    and its question is in ``wells[0]``.

    Raises:
        PluginRunError: The saved planes are not the start of ``wells``.
    """
    taken = [plane.well for plane in saved.planes]
    if saved.refocus:
        if not wells or saved.asked_well != wells[0]:
            raise PluginRunError(
                _NAME,
                f"the saved question is in {saved.asked_well or 'no well'}, not in the "
                f"first well of {', '.join(wells)}: run well-planes again without resume",
            )
    elif saved.asked_well is not None:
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


def _refocus_first(
    ctx: RunContext,
    xy: XYStage,
    z: ZStage,
    af: Autofocus,
    saved: WellPlanesCheckpoint,
    params: WellPlanesParams,
    geometry: WellGeometry,
) -> NoReturn:
    """Lock again in the first well at the first focus's offset, and ask there (m5 §30.13.8 D91).

    The operator then corrects the focus with the knob under the lock, as at every other
    well's question: on the Ti2-E a focus by eye and a *Lock* press would engage at the
    offset in place and undo the eye's focus (D91, *Not chosen*). An engage that does not
    lock is asked all the same: the recipe refuses the answer until the operator locks
    (D95), and the resume refuses it too (D92). The planes are kept as they are until the
    answer, so that a STOP or a refusal loses nothing; the question that waited is not kept.

    The refocus checkpoint is saved once before anything moves, and again once locked: a STOP,
    a halt or a refusal after the first save leaves a checkpoint that waits in the first well,
    never the other well's question with the lock switched off. That question's checkpoint
    left behind would be taken by the next resume as the other well's answer, from the old
    reference and with no question (the adversarial review of #1046). A resume from the first
    save takes the reference under the lock the recipe's restart of the step makes in the
    first well, as a fresh run does, and every other well is swept and asked again.

    Raises:
        PluginRunError: Always: ``waiting for the operator in {first}: ...``, the checkpoint
            saved; or the autofocus would not switch off, or the landing was outside the
            first well, the checkpoint waiting in the first well.
        MicroscopeHaltedError, MotionStoppedError, SafetyRefusedError, StopRequested:
            Passed as they are (FM-64), the checkpoint as it was when the STOP came before
            anything moved, else waiting in the first well.
    """
    first = geometry.well
    ctx.raise_if_stopped()
    ctx.save_checkpoint(
        WellPlanesCheckpoint(
            planes=saved.planes,
            asked_well=first,
            left_z_um=z.position_um(),
            range_um=params.range_um,
            refocus=True,
            replaced=saved.replaced,
        )
    )
    _move_into(xy, af, geometry)
    old = saved.planes[0].pfs_offset
    # The autofocus is off: setting the offset moves no Z, and the lock then comes at the
    # offset the operator's own first lock was seen at (the ``_seen`` gate decides).
    if abs(af.offset_native() - old) > SAME_OFFSET_NATIVE:
        af.set_offset_native(old)
    _engage(af)
    ctx.save_checkpoint(
        WellPlanesCheckpoint(
            planes=saved.planes,
            asked_well=first,
            left_z_um=z.position_um(),
            range_um=params.range_um,
            refocus=True,
            replaced=saved.replaced,
        )
    )
    raise PluginRunError(_NAME, _FOCUS_AGAIN_WAITING.format(first=first))


def _take_reference_again(
    xy: XYStage,
    z: ZStage,
    af: Autofocus,
    first: str,
    geometries: dict[str, WellGeometry],
) -> WellPlane:
    """The new reference after a focus again: the operator's own lock in the first well (D92).

    **No engage is sent**: an engage would lock at the offset in place, which may be the
    wrong one (FM-118), and the reference is the operator's lock. Z is not compared with the
    Z the run left: the operator moved it, as asked.

    Raises:
        PluginRunError: The stage is not in the first well, or the autofocus does not read
            on and locked (FM-19); nothing was sent, and the checkpoint is kept.
    """
    here = xy.position_um()
    if not geometries[first].contains(here.x_um, here.y_um):
        raise PluginRunError(
            _NAME, _NOT_IN_FIRST.format(first=first, x=here.x_um, y=here.y_um)
        )
    if not _locked(af):
        raise PluginRunError(_NAME, _LOCK_IN_WELL.format(well=first))
    return WellPlane(
        well=first,
        source="reference",
        z_um=z.position_um(),
        pfs_offset=af.offset_native(),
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
    keep_curve: Callable[[SweepSoFar], None],
) -> _Asked:
    """Sweep ``well`` at the reference's offset and correct the lock to its peak; the question it ends with.

    Every well ends asking (D61): ``confirm`` a peak the lock reached, else a focus by hand.

    What is kept (m5 §30.13.7): a plane whose Z, read again once, is still off its target is
    left out with a WARNING and counted in ``FocusSweep.left_out_um`` (D82); the well ends
    only when fewer than ``MIN_PLANES`` landed, or when more than ``LEFT_OUT_NEAR_PEAK`` were
    left out where a peak is made. The frame kept is the sweep's own frame of its best plane,
    written before Z goes back to the centre (D80); a miss on that return is a WARNING and the
    well goes on to its relock, its corrections and its question (D81). Every path that ends
    the well once the autofocus was switched off for the sweep first hands the curve read so
    far to ``keep_curve`` (D83); before a halt, a stop or a refusal, a save that fails is a
    WARNING and the original passes (FM-64).

    Raises:
        PluginRunError: A move, the sweep, D82's checks, the frame's write or the return
            to the centre failed; the curve is kept in the checkpoint.
        MicroscopeHaltedError, MotionStoppedError, SafetyRefusedError, StopRequested,
            KeyboardInterrupt: Passed as they are, after the curve was handed over (FM-64).
        RunDocumentError: The curve could not be saved before a ``PluginRunError``, whose
            text is then logged as a WARNING.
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
    # The tool's own curve, from the sweep's callbacks (D82): the planes that landed, their
    # scores and frames, and the targets left out. The frames wait for the best plane's
    # (D80), at most ``MAX_PLANES`` of them, and are dropped once it is chosen.
    landed_z: list[float] = []
    landed_scores: list[float] = []
    frames: list[npt.NDArray[Any]] = []
    left_out: list[float] = []

    def on_plane(k: int, readback: float, frame: npt.NDArray[Any]) -> None:
        landed_z.append(readback)
        landed_scores.append(score_frame(frame, params.score))
        # A copy: ``Camera.snap`` does not promise a new array, and a camera that reuses its
        # buffer would turn the kept frame into the last plane's pixels (FM-285).
        frames.append(np.array(frame, copy=True))

    def on_off_target(k: int, target_um: float, reason: str) -> None:
        left_out.append(target_um)
        _LOG.warning(
            "well-planes: the plane at %.2f µm of the sweep in %s is left out: %s",
            target_um,
            well,
            reason,
        )

    peak: Peak | None = None

    def curve(error: str) -> SweepSoFar:
        """The curve read so far, and what ended it (D83)."""
        return SweepSoFar(
            well=well,
            score=params.score,
            centre_um=centre,
            z_um=tuple(landed_z),
            scores=tuple(landed_scores),
            left_out_um=tuple(left_out),
            best_z_um=None if peak is None else peak.z_um,
            error=error,
        )

    # What ends the well with a PluginRunError, each set in a handler and raised after it
    # (FM-98): an error of the stand, D82's own reasons, or a frame not written.
    error: str | None = None
    ended: str | None = None
    unwritten: str | None = None
    missed: str | None = None
    image: npt.NDArray[Any] | None = None
    relative = f"{_FOLDER}/{well}.tif"
    # What the operator is told depends on it: an autofocus that would not switch off is
    # still locked, Z where the lock held it; one switched off is off, Z where the sweep
    # stopped.
    switched_off = False
    # One try around the sweep, the decision, the frame and the return (D83): the curve is
    # saved once, from here, whichever of them failed (two failed paths never save twice).
    try:
        switch_off_for_sweep(af)
        switched_off = True
        sweep(
            z,
            camera,
            planes,
            params.step_um,
            params.score,
            raise_if_stopped=ctx.raise_if_stopped,
            wait_s=ctx.wait_s,
            on_plane=on_plane,
            on_off_target=on_off_target,
        )
        ended = too_few_landed(len(landed_z), len(planes))
        if ended is None:
            peak = find_peak(landed_z, landed_scores)
            if peak.outcome == "peak" and peak.z_um is not None:
                near = left_out_near_peak(landed_z, left_out, peak.best_index)
                if len(near) > LEFT_OUT_NEAR_PEAK:
                    targets = ", ".join(f"{t:.2f}" for t in near)
                    ended = (
                        f"{len(near)} planes next to the peak at {peak.z_um:.2f} µm did "
                        f"not land ({targets} µm): the peak is not bracketed"
                    )
        if ended is None and peak is not None:
            # D80: the sweep's own frame of its best plane, in every outcome; no move and
            # no snap for the picture, whose miss lost a found peak on 2026-12-15.
            image = frames[peak.best_index]
            frames.clear()
            try:
                _write(
                    ctx.run_dir,
                    relative,
                    image,
                    {
                        "well": well,
                        "z_um": landed_z[peak.best_index],
                        "score": landed_scores[peak.best_index],
                        "score_name": params.score,
                    },
                )
            except PluginRunError as exc:
                # The reason names the frame and the fix; the operator must also learn
                # that the autofocus is off and Z where the sweep stopped, not on the lock.
                unwritten = exc.reason
                error = _one_line(exc)
            if unwritten is None:
                # D81: back to the plane the lock held, so that the relock starts where it
                # held. A miss is said and the well goes on: the relock drives Z itself, and
                # the corrections and the answer read Z under the lock. A STOP pressed
                # during the sweep's last plane is seen before Z moves again.
                ctx.raise_if_stopped()
                try:
                    move_checked(z, centre, tolerance_um, wait_s=ctx.wait_s)
                except FocusDriveOffTarget as exc:
                    lines = str(exc).splitlines()
                    missed = lines[0] if lines else ""
    except (
        MicroscopeHaltedError,
        MotionStoppedError,
        StopRequested,
        SafetyRefusedError,
        KeyboardInterrupt,
    ) as exc:
        # A halt, a stop (the page's, or Ctrl-C on the command line) or a layer's refusal
        # passes as it is (FM-64), and nothing is put back after it (FM-88): what was left
        # is said, the curve kept, then it passes.
        frames.clear()
        if switched_off:
            _LOG.warning("%s", _LEFT_OFF_WARNING.format(well=well))
            _keep_before_passing(keep_curve, curve, _one_line(exc), well)
        raise
    except (HardwareError, FocusDriveOffTarget, AutofocusStillOn) as exc:
        error = _one_line(exc)
    # Raised outside the handler (FM-98).
    if error is not None or ended is not None:
        what = ended or error or ""
        left = _left_as_it_is(switched_off)
        reason = (
            f"{unwritten}; {left}"
            if unwritten is not None
            else f"the focus sweep in {well} ended ({what}); {left}"
        )
        frames.clear()
        kept = ""
        if switched_off:
            try:
                keep_curve(curve(what))
            except RunDocumentError:
                # The save propagates, as any save's does (no halt is in flight), but what
                # was left at the stand is still said: its text lives only in the reason.
                _LOG.warning(
                    "well-planes: %s; the curve read could not be kept in the checkpoint",
                    reason,
                )
                raise
            kept = _kept_words(len(landed_z), peak)
        raise PluginRunError(_NAME, f"{reason}{kept}")
    if missed is not None:
        _LOG.warning(
            "well-planes: Z did not read the centre after the sweep in %s (%s); the lock "
            "takes Z from where it is",
            well,
            missed,
        )
    if image is None or peak is None:  # unreachable: every other path raised above
        raise PluginRunError(
            _NAME, f"the focus sweep in {well} kept no frame; run well-planes again"
        )
    here = xy.position_um()
    ctx.show_frame(image, xy_um=(here.x_um, here.y_um), label=well, file=relative)
    swept = FocusSweep(
        score=params.score,
        centre_um=centre,
        z_um=tuple(landed_z),
        scores=tuple(landed_scores),
        outcome=peak.outcome,
        best_z_um=peak.z_um,
        left_out_um=tuple(left_out),
    )
    # Locked again at the reference's offset: Z back to the centre's plane, which Live shows
    # for a focus by hand, and from which a peak is reached by corrections.
    if not _engage(af):
        return _Asked(well, "no-lock", swept, None, None)
    if peak.z_um is None:
        # D96: an at-edge says on which side, read from the curve as find_peak read it.
        side = edge_side(landed_scores) if peak.outcome == "at-edge" else None
        return _Asked(well, asked_for_peak(peak), swept, None, None, side)
    dz_um = peak.z_um - centre
    z_now = z.position_um()
    made = 0
    lost = False
    try:
        # No correction without a factor and an offset jog limit (``_max_correction_um``).
        while max_step_um is not None and made < MAX_CORRECTIONS:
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


def _one_line(exc: BaseException) -> str:
    """``<Type>: <first line>`` of an exception; its type alone when it says nothing (a stop)."""
    lines = str(exc).splitlines()
    first = lines[0].strip() if lines else ""
    name = type(exc).__name__
    return f"{name}: {first}" if first else name


def _kept_words(landed: int, peak: Peak | None) -> str:
    """D83's suffix of a failure: the curve is in the checkpoint, with its peak when it had one."""
    at = "" if peak is None or peak.z_um is None else f", peak at {peak.z_um:.2f} µm"
    return f"; the curve read is kept in the checkpoint ({landed} planes{at})"


def _keep_before_passing(
    keep_curve: Callable[[SweepSoFar], None],
    curve: Callable[[str], SweepSoFar],
    error: str,
    well: str,
) -> None:
    """Hand the curve over while a halt, a stop or a refusal is in flight; a save that fails is said.

    The exception in flight is what the operator must see (FM-64): a run document that cannot
    be written here, or a curve that does not validate, must not replace it, so its failure
    is a WARNING, in text (FM-98).
    """
    problem: str | None = None
    try:
        keep_curve(curve(error))
    except (RunDocumentError, ValueError) as exc:
        problem = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    if problem is not None:
        _LOG.warning(
            "well-planes: the curve read in %s could not be kept in the checkpoint: %s",
            well,
            problem,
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
        kept = exc.kept if isinstance(exc, AtomicWriteError) else None
        if kept is not None and isinstance(cause, PermissionError):
            # Windows refuses to replace a file another program holds open: no disk is
            # full and no share dropped, so that advice would send the operator astray.
            reason = (
                f"the frame {relative} cannot be replaced: another program holds it open "
                "(a viewer, a backup or antivirus agent): close it, then run well-planes again"
            )
        else:
            # ``strerror`` carries no path, whose backslashes a message would double.
            told = (
                cause.strerror
                if isinstance(cause, OSError) and cause.strerror
                else cause
            )
            reason = (
                f"the frame {relative} could not be written ({told}): free some space if the "
                "disk is full, or check the network share, then run well-planes again"
            )
            del told
        del cause, kept
    # Raised outside the handler (FM-98).
    if reason:
        raise PluginRunError(_NAME, reason)
