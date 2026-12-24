"""``objective-shift`` measures the plate's shift between the map's objective and the scan's, from the texture two frames of each wall edge share (m3 §34, §34.8).

The cells are found at one objective (the **origin**, the map's 10x) and imaged at another
(the **target**, the scan's 40x), and the two do not centre the same feature at the same
stage position. For each well the operator clicked, two edges of its wall (the top and the
side by default) are imaged at both objectives: the objective in place walks to the wall and
centres its frame on it (``plate-walls``' ``measure_side``), the turret turns, and the other
objective takes one frame **where the stage is** (``wall_here``, the owner's method).

**The measure is the texture, the walls place the frames** (m3 §34.8). The wall is not the
same edge at the two objectives (a soft dark band in phase contrast at the 10x, a sharp edge
further out in DIC at the 40x), so a fit of the two objectives' walls gives the difference of
the imaging modes and not the shift: (-48.1, +51.2) µm on the Ti2-E on 2026-12-15, where the
droplets of the same frames put it at (+17, -38) µm, and ``nis-export`` moved a list by it.
Each edge's shift is what moves the texture inside the well between its two frames
(``texture_shift``); a well's shift is its edges' (two that agree, or one with a line); the
plate's is the wells' mean when they agree (``algorithm``). The walls' fit of two circles is
kept as a record (``ShiftWell.walls_shift_xy_um``), never applied. The value is the plate's
and lives in the run document: ``nis-export`` adds it to the list's positions when it was
measured from the texture; the profile's ``[objectives]`` is compared with, never written
(ADR-0012).

The decisions that keep a shift the list is moved by from lying (m3 §34.2):

* **Nothing turns before every check has passed, and a turn needs the operator's word**
  (FM-14): ``confirm_turns`` is required on every stand; the recipe gives it after its first
  ask named the turns. The plate, the objectives, the wells, the calibrations, the walks, the
  soft limits and the frames' paths are all checked first (FM-30).
* **What the plate shows is a finding; what the stand does is a failure** (D5). An edge not
  found, a wall lost, a texture that does not tell is the well's ``problem``, and the run
  goes on and ends ``done``, with no shift when no well gave one. A turn refused, a turret
  that reads another label, a Z still moving or not back (D6), a move refused, a frame of
  another shape fail it.
* **A shift the images do not support is none** (§34.8 D13, D14): an edge whose texture is
  too poor, or whose best match is not 1.5 times the next, gives no shift and says why; a
  well whose two edges disagree gives none either; the walls' value never fills the gap.
* **Z must come back** (D6): after a turn, Z may differ from that objective's first Z in the
  run by ``Z_RETURN_UM`` at most, else the run fails before anything more moves: a stand that
  does not put the 40x back where it was brings it nearer the plate at every round trip.
* **The wells must agree** (D4): past ``max_spread_um`` the result has no shift and names
  every well's; nothing is averaged past the bound. The same bound holds the two edges of
  a well (D14).
* **Nothing moves or turns back on a failure** (FM-88): a WARNING says where the stage and the
  turret were left. An engaged autofocus is switched off once, before anything moves, and not
  engaged again (FM-223). No Z is set, no light touched.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import numpy.typing as npt
import useq
from pydantic import Field, field_validator, model_validator

from smc.hardware.capabilities import (
    Autofocus,
    Camera,
    ObjectiveTurret,
    XYStage,
    ZStage,
)
from smc.hardware.profile import MAX_XY_OFFSET_UM
from smc.plugins.api import PluginParams, RunContext
from smc.plugins.camera_calibration.plugin import calibration_dated
from smc.plugins.errors import PluginRunError
from smc.plugins.objective_offsets.turns import turn_checked, warn_turret_left
from smc.plugins.objective_shift.algorithm import (
    DEFAULT_MAX_SPREAD_UM,
    DEFAULT_SEARCH_UM,
    DEFAULT_SIDES,
    MAX_WELLS,
    PROFILE_BOUND_UM,
    RMS_PIXELS,
    Z_RETURN_UM,
    Objective,
    TwoCentres,
    edge_order,
    fit_two_centres,
    plate_shift,
)
from smc.plugins.objective_shift.texture import finer_origin, texture_shift
from smc.plugins.objectives import log_frame, plate_for_objective, shift_between
from smc.plugins.plate_registration.algorithm import DIAMETER_TOLERANCE
from smc.plugins.plate_walls.algorithm import (
    STEP_FRACTION,
    walk_offsets_um,
)
from smc.plugins.plate_walls.loop import (
    AUTOFOCUS_OFF_LINE,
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
    measure_side,
    run_saying_autofocus_left_off,
    switch_off_autofocus,
    wall_here,
    warn_left,
)
from smc.plugins.slots import (
    CameraCalibration,
    EdgeTexture,
    ObjectiveShiftResult,
    PlateResult,
    ShiftEdge,
    ShiftWell,
    WallFrame,
    WallSide,
    WellRef,
    normalise_well,
)
from smc.run.files import new_token

if TYPE_CHECKING:
    from smc.hardware.microscope import Microscope

__all__ = ["RUN_DOCUMENT", "ObjectiveShiftParams", "ObjectiveShiftPlugin"]

_NAME = "objective-shift"
#: What ``calibration_origin`` or ``calibration_target`` says when the calibration is the
#: run document's own ``camera-calibration``.
RUN_DOCUMENT = "the run document"
_OPPOSITE: dict[WallSide, WallSide] = {"+X": "-X", "-X": "+X", "+Y": "-Y", "-Y": "+Y"}
_OTHER: dict[Objective, Objective] = {"origin": "target", "target": "origin"}


class ObjectiveShiftParams(PluginParams):
    """The two objectives, the wells and their edges, and the bounds the shift is held to."""

    origin: str = Field(
        description=(
            "The objective the positions are found with (the map's), by turret label."
        )
    )
    target: str = Field(
        description=(
            "The objective the positions are imaged with (the scan's), by turret label."
        )
    )
    wells: tuple[str, ...] = Field(
        min_length=1,
        max_length=MAX_WELLS,
        description=(
            'The wells whose walls are imaged, in order (JSON: wells=["B2","C3"]); '
            "two give the wells' agreement."
        ),
    )
    sides: tuple[WallSide, WallSide] = Field(
        DEFAULT_SIDES,
        description=(
            "The two edges of each well, stage directions (+X, +Y, -X, -Y), not "
            "opposite: one for each axis."
        ),
    )
    calibrations: tuple[Path, ...] = Field(
        (),
        max_length=2,
        description=(
            "Run documents holding a camera-calibration of the origin or of the "
            "target (as typed, relative to the working directory); an objective with "
            "none here takes the run document's own when it is of that objective."
        ),
    )
    confirm_turns: bool = Field(
        False,
        description=(
            "The stage is clear for the turret to turn between the two objectives with "
            "the plate on it, once per edge (FM-14)."
        ),
    )
    search_um: float = Field(
        DEFAULT_SEARCH_UM,
        gt=0.0,
        le=MAX_XY_OFFSET_UM,
        description=(
            "How far each wall may lie from where the plate puts it, in µm; never "
            "above the well's radius."
        ),
    )
    max_spread_um: float = Field(
        DEFAULT_MAX_SPREAD_UM,
        gt=0.0,
        le=100.0,
        description=(
            "How far apart the wells' shifts may lie, and the two edges' texture shifts "
            "of one well, in µm."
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
            "Save each wall's frames as objective-shift/<token>/origin/ and .../target/"
            "<well>_<side>.tif beside the run document."
        ),
    )

    @field_validator("wells")
    @classmethod
    def _wells_named_once(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        names = tuple(normalise_well(well) for well in value)
        for index, name in enumerate(names):
            if name in names[:index]:
                raise ValueError(f"{name} is given twice in wells")
        return names

    @model_validator(mode="after")
    def _sides_not_opposite(self) -> ObjectiveShiftParams:
        first, second = self.sides
        if first == second or _OPPOSITE[first] == second:
            raise ValueError(
                f"sides {first} and {second} give one axis only: give two that are "
                "not opposite, such as +Y and -X"
            )
        return self


@dataclass(frozen=True, slots=True)
class _Objective:
    """What one objective is measured with, fixed before the first turn."""

    role: Objective
    label: str
    calibration: CameraCalibration
    document: str
    walk: WallWalk
    offsets: tuple[float, ...]


@dataclass(slots=True)
class _Turret:
    """Where the turret is and each objective's first Z in this run (m3 §34 D6)."""

    now: Objective
    first_z: dict[Objective, float | None]
    turns: int = 0


class ObjectiveShiftPlugin:
    """Measures the plate's shift between two objectives from the texture two frames of each of two wall edges share."""

    name = _NAME
    summary = (
        "Measure the plate's shift between the map's objective and the scan's: two "
        "wall edges per well, imaged at both without a move between, the shift read "
        "on the texture inside the well that both frames show."
    )
    Params = ObjectiveShiftParams
    Result = ObjectiveShiftResult
    requires: tuple[type, ...] = (XYStage, Camera, ObjectiveTurret)
    provides = "objective-shift"
    reads: tuple[str, ...] = ("plate",)
    reads_optional: tuple[str, ...] = ("camera-calibration",)

    def run(
        self,
        microscope: Microscope,
        params: ObjectiveShiftParams,
        ctx: RunContext,
    ) -> ObjectiveShiftResult:
        """Check, then image each edge at both objectives, read each well's shift on the texture of its edges' frames and give the plate's.

        Raises:
            PluginRunError: A dry run, no ``confirm_turns``, a plate of square wells, an
                objective not on the turret or both the same, a well not on the plate, a
                calibration missing, doubled, of another objective or unfit, an origin whose
                pixel is finer than the target's, a walk too long or leaving the soft limits,
                on Windows a run folder too long for the frames, an autofocus that could not
                be switched off (nothing turned or moved); or, the turret and the stage
                then where they were left: a turn the layer refused, a turret that reads
                another label after it, a Z still moving or not back within ``Z_RETURN_UM``,
                a move the layer refused, a frame of another shape.
            MicroscopeHaltedError, MotionStoppedError: The stand was stopped; the stage
                and the turret are where they are.
            StopRequested: The operator stopped it; they are where they are.

        A ``PluginRunError`` raised after the autofocus was switched off ends with
        ``AUTOFOCUS_LEFT_OFF`` (m3 §5.7 D3).
        """
        return run_saying_autofocus_left_off(
            lambda off: self._run(microscope, params, ctx, off)
        )

    def _run(
        self,
        microscope: Microscope,
        params: ObjectiveShiftParams,
        ctx: RunContext,
        off: SwitchOff,
    ) -> ObjectiveShiftResult:
        """``run``'s body; ``off`` records whether the switch-off was made, for a refusal after it."""
        xy = microscope.require(XYStage)
        camera = microscope.require(Camera)
        turret = microscope.require(ObjectiveTurret)
        z_stage = microscope.get(ZStage)

        if ctx.dry_run:
            raise PluginRunError(
                _NAME,
                "a dry run cannot turn the turret or image the walls; run it without "
                "--dry-run",
            )
        if not params.confirm_turns:
            raise PluginRunError(
                _NAME,
                f"objective-shift turns the turret between {params.origin} and "
                f"{params.target} with the plate on the stage, twice per well: check "
                "that each objective clears the plate (its working distance, the "
                "plate's height), then give confirm_turns=true",
            )
        labels = [label for label in turret.labels() if label]
        for label in (params.origin, params.target):
            if label not in labels:
                raise PluginRunError(
                    _NAME,
                    f"objective {label} is not on the turret: {', '.join(labels)}",
                )
        if params.origin == params.target:
            raise PluginRunError(
                _NAME,
                f"origin and target are both {params.origin}: the shift of an objective "
                "from itself is zero; give the map's and the scan's objectives",
            )

        plate = ctx.upstream("plate", PlateResult)
        well_plate = useq.WellPlate.from_str(plate.plate)
        if not well_plate.circular_wells:
            raise PluginRunError(
                _NAME,
                f"objective-shift fits round walls, and the {plate.plate} plate's wells "
                "are square",
            )
        diameter_um = float(well_plate.well_size[0]) * 1000.0
        radius_um = diameter_um / 2.0
        assumed: list[str] = []
        # The wells' nominal centres in the origin's frame (m3 §18): the walls are looked for
        # there, at the objective that walks first.
        frame = plate_for_objective(plate, params.origin, turret)
        log_frame(ctx.logger, plate, frame, turret)
        assumed.extend(frame.assumed)
        refs = _checked_wells(params.wells, frame.plate)

        height, width = camera.image_shape()
        shape = (int(height), int(width))
        search_um = checked_search(
            _NAME, params.search_um, radius_um, default_um=DEFAULT_SEARCH_UM
        )
        calibrations = _checked_calibrations(
            params,
            ctx,
            profile=microscope.profile.microscope.name,
            shape=shape,
            diameter_um=diameter_um,
        )
        # The target's texture is looked for in the origin's frame, which cannot hold it when the
        # origin's pixel is finer: refused here, not edge by edge after the turns and the walks.
        finer = finer_origin(
            calibrations[params.origin][0].pixel_size_um,
            calibrations[params.target][0].pixel_size_um,
        )
        if finer is not None:
            raise PluginRunError(
                _NAME,
                f"origin {params.origin}, target {params.target}: {finer}",
            )
        limit_lines = check_soft_limits(
            _NAME, xy, refs, radius_um=radius_um, search_um=search_um
        )
        assumed.extend(limit_lines)

        token = new_token()
        if params.save_frames:
            # The longest path a frame of this run can have, before anything turns or moves
            # (m3 §17.11 D4, FM-24): "origin" and "target" are as long.
            check_frame_paths(
                _NAME,
                ctx.run_dir,
                f"{_NAME}/{token}/target",
                [ref.well for ref in refs],
                "move the run document to a shorter folder, or give save_frames=false, "
                f"then run {_NAME} again",
            )
        objectives: dict[Objective, _Objective] = {}
        roles: tuple[tuple[Objective, str], ...] = (
            ("origin", params.origin),
            ("target", params.target),
        )
        for role, label in roles:
            calibration, document = calibrations[label]
            step_um = STEP_FRACTION * min(shape) * calibration.pixel_size_um
            check_walk_size(_NAME, len(refs), search_um, step_um)
            folder = f"{_NAME}/{token}/{role}"
            objectives[role] = _Objective(
                role=role,
                label=label,
                calibration=calibration,
                document=document,
                walk=WallWalk(
                    stage=_NAME,
                    plate=plate.plate,
                    radius_um=radius_um,
                    search_um=search_um,
                    step_um=step_um,
                    matrix=calibration.matrix_um_per_px,
                    shape=shape,
                    pixel_size_um=calibration.pixel_size_um,
                    settle_s=params.settle_ms / 1000.0,
                    folder=ctx.run_dir / folder if params.save_frames else None,
                    folder_text=folder if params.save_frames else None,
                    no_wall_hint=(
                        f"check that the light is on and that {label} images the "
                        "wall, and that search_um "
                        f"({search_um:g} µm) covers the shift"
                    ),
                    z=z_stage,
                    pass_over=True,
                ),
                offsets=walk_offsets_um(radius_um, search_um, step_um),
            )

        profile_xy_um, profile_line = shift_between(
            params.origin, params.target, turret
        )
        coarser_um = max(o.calibration.pixel_size_um for o in objectives.values())

        # Every check is done, and nothing has turned or moved: the one switch-off of the
        # run (m3 §5.7 D1). A stop asked now keeps the lock.
        ctx.raise_if_stopped()
        if switch_off_autofocus(_NAME, microscope.get(Autofocus), ctx):
            off.switched = True
            assumed.insert(0, AUTOFOCUS_OFF_LINE)

        # A stage still travelling from an earlier move reads a fraction of it.
        xy.wait()
        start = xy.position_um()
        started = time.monotonic()
        where = Where()
        save_errors: list[str] = []
        wells: list[ShiftWell] = []
        frames = 0
        moved_lines: list[str] = []
        well_lines: list[str] = []
        total = len(refs) * len(params.sides)
        done = 0
        try:
            state = _start(turret, z_stage, objectives, ctx, where)
            for ref in refs:
                centre = (ref.x_um, ref.y_um)
                edges: list[ShiftEdge] = []
                points: dict[Objective, list[npt.NDArray[np.float64]]] = {
                    "origin": [],
                    "target": [],
                }
                problem: str | None = None
                for _well, side, first in edge_order(
                    (ref.well,), params.sides, state.now
                ):
                    edge, taken, found, walked = _edge(
                        xy,
                        camera,
                        turret,
                        z_stage,
                        ctx,
                        objectives,
                        state,
                        where,
                        save_errors,
                        ref.well,
                        centre,
                        side,
                        first,
                    )
                    frames += taken
                    done += 1
                    ctx.progress(done, total, f"{ref.well} {side}")
                    edges.append(edge)
                    if edge.problem is not None:
                        problem = edge.problem
                        break
                    for role, wall_points in found.items():
                        points[role].append(wall_points)
                    if walked:
                        moved_lines.append(
                            f"{ref.well}'s {side} edge: "
                            f"{objectives[_OTHER[first]].label} showed no wall where "
                            f"{objectives[first].label} centred it, so it walked and "
                            f"centred its own frame {edge.moved_um or 0.0:.1f} µm away: "
                            f"the stage's repeatability enters {ref.well}'s shift"
                        )
                well, lines = _well_result(
                    ref.well,
                    tuple(edges),
                    points,
                    problem,
                    centre=centre,
                    radius_um=radius_um,
                    coarser_um=coarser_um,
                    max_spread_um=params.max_spread_um,
                )
                wells.append(well)
                well_lines.extend(lines)
            # The target in place at the end (m3 §34 D2): the recipe's next step is laid out
            # at it.
            if state.now != "target":
                ctx.raise_if_stopped()
                _turn(turret, z_stage, objectives, state, "target", ctx, where)
        except BaseException:
            # A stop, a halt, a fault or a refusal: neither the stage nor the turret is put
            # back, and the exception goes on (FM-88, FM-64).
            warn_left(_NAME, ctx, xy, start, where)
            warn_turret_left(_NAME, ctx, turret)
            raise

        measured = [(w.well, w.shift_xy_um) for w in wells if w.shift_xy_um is not None]
        shift, spread = plate_shift([s for _, s in measured], params.max_spread_um)
        problem_text = _plate_problem(
            wells, measured, spread, params.max_spread_um, objectives
        )
        assumed.extend(moved_lines)
        assumed.extend(well_lines)
        if len(measured) == 1:
            assumed.append(
                f"only {measured[0][0]} gave a shift: no second well checked it"
            )
        if profile_line is not None or profile_xy_um is None:
            assumed.append(
                f"the profile holds no shift between {params.origin} and "
                f"{params.target} to compare with"
            )
        elif shift is not None:
            apart = math.dist(shift, profile_xy_um)
            if apart > PROFILE_BOUND_UM:
                assumed.append(
                    f"the plate's shift ({shift[0]:+.1f}, {shift[1]:+.1f}) µm differs "
                    f"from the profile's ({profile_xy_um[0]:+.1f}, "
                    f"{profile_xy_um[1]:+.1f}) µm by {apart:.1f} µm, more than "
                    f"{PROFILE_BOUND_UM:g} µm: the plate's is used (a plate that moved, "
                    "a turret knocked, or a texture misread)"
                )
        if save_errors:
            assumed.append(
                f"{len(save_errors)} frames could not be saved: {save_errors[0]}"
            )
        return ObjectiveShiftResult(
            origin=params.origin,
            target=params.target,
            wells=tuple(wells),
            shift_xy_um=shift,
            spread_um=spread,
            max_spread_um=params.max_spread_um,
            problem=problem_text,
            profile_xy_um=profile_xy_um if profile_line is None else None,
            calibration_origin=objectives["origin"].document,
            calibration_target=objectives["target"].document,
            frames=frames,
            folder=f"{_NAME}/{token}" if params.save_frames else None,
            elapsed_s=time.monotonic() - started,
            assumed=tuple(assumed),
            measured_from="texture",
            origin_matrix_um_per_px=objectives["origin"].calibration.matrix_um_per_px,
            target_matrix_um_per_px=objectives["target"].calibration.matrix_um_per_px,
        )


def _checked_wells(wells: tuple[str, ...], plate: PlateResult) -> tuple[WellRef, ...]:
    """Each well on the plate, at its centre in the origin's frame; the refusal names the first that is not."""
    refs: list[WellRef] = []
    problem = ""
    for well in wells:
        try:
            x_um, y_um = plate.well_center_um(well)
        except ValueError as exc:
            problem = f"{exc}; give wells of the {plate.plate} plate"
            break
        refs.append(WellRef(well=well, x_um=x_um, y_um=y_um))
    if problem:
        # Raised outside the handler: nothing here keeps the lookup's error (FM-98).
        raise PluginRunError(_NAME, problem)
    return tuple(refs)


def _checked_calibrations(
    params: ObjectiveShiftParams,
    ctx: RunContext,
    *,
    profile: str,
    shape: tuple[int, int],
    diameter_um: float,
) -> dict[str, tuple[CameraCalibration, str]]:
    """One usable calibration of each objective, with where it came from, or the refusal (m3 §34 D7).

    The documents in ``calibrations`` are matched by the objective they record, never by
    their place, as ``objective-offsets`` matches them; an objective with none there takes
    the run document's own ``camera-calibration`` when it is of that objective.
    """
    wanted = (params.origin, params.target)
    found: dict[str, tuple[CameraCalibration, str]] = {}
    for path in params.calibrations:
        dated = calibration_dated(_NAME, path, profile=profile, dry_run=ctx.dry_run)
        objective = dated.calibration.objective
        typed = path.as_posix()
        if objective is None or objective not in wanted:
            raise PluginRunError(
                _NAME,
                f"the calibration in {typed} is of "
                f"{objective if objective is not None else 'an unknown objective'}, "
                f"neither {params.origin} nor {params.target}: give one calibration of "
                "each",
            )
        if objective in found:
            raise PluginRunError(
                _NAME,
                f"{found[objective][1]} and {typed} are both calibrations of "
                f"{objective}: give one of each",
            )
        found[objective] = (dated.calibration, typed)
    own = ctx.upstream_or_none("camera-calibration", CameraCalibration)
    for label in wanted:
        if label in found:
            continue
        if own is not None and own.objective == label:
            found[label] = (own, RUN_DOCUMENT)
            continue
        raise PluginRunError(
            _NAME,
            f"no camera calibration of {label}: neither in calibrations nor the run "
            f'document\'s own; turn to it (smc objective set "{label}" --confirm), run '
            "smc run camera-calibration --run-doc <a document of its own> on a well's "
            "wall, and add that document to calibrations",
        )
    for label in wanted:
        calibration, _ = found[label]
        check_calibration(_NAME, calibration, label, True, shape)
        check_frame(_NAME, calibration.matrix_um_per_px, shape, diameter_um)
    return found


def _start(
    turret: ObjectiveTurret,
    z_stage: ZStage | None,
    objectives: dict[Objective, _Objective],
    ctx: RunContext,
    where: Where,
) -> _Turret:
    """Where the run starts: the objective in place, its Z read before any turn; neither in place, a turn to the target first (m3 §34 D2)."""
    now = turret.current()
    z_now = _read_z(z_stage)
    if now == objectives["origin"].label:
        return _Turret("origin", {"origin": z_now, "target": None})
    if now == objectives["target"].label:
        return _Turret("target", {"origin": None, "target": z_now})
    state = _Turret("target", {"origin": None, "target": None})
    ctx.raise_if_stopped()
    _turn(turret, z_stage, objectives, state, "target", ctx, where)
    return state


def _read_z(z_stage: ZStage | None) -> float | None:
    """Z now, ``None`` without a focus drive; a read that raises is not caught (it is not a Z)."""
    if z_stage is None:
        return None
    z_um = z_stage.position_um()
    return z_um if math.isfinite(z_um) else None


def _turn(
    turret: ObjectiveTurret,
    z_stage: ZStage | None,
    objectives: dict[Objective, _Objective],
    state: _Turret,
    to: Objective,
    ctx: RunContext,
    where: Where,
) -> None:
    """Turn to ``to`` (``turn_checked``), then hold Z to that objective's first Z in the run (m3 §34 D6)."""
    label = objectives[to].label
    where.text = f"the turn to {label}"
    # A STOP pressed during the last move, snap or save of the walk before it is seen
    # here, before the turret turns over the loaded plate (FM-14; the adversarial review
    # of #924 turned the turret after a STOP set inside a centred frame's snap).
    ctx.raise_if_stopped()
    z_um = turn_checked(_NAME, turret, z_stage, label, ctx)
    state.turns += 1
    state.now = to
    first = state.first_z[to]
    if first is None:
        state.first_z[to] = z_um
        return
    if z_um is None:
        return
    if not abs(z_um - first) <= Z_RETURN_UM:
        raise PluginRunError(
            _NAME,
            f"Z reads {z_um:.2f} µm after the turn back to {label}, where it read "
            f"{first:.2f} µm the first time: {abs(z_um - first):.2f} µm apart, more "
            f"than {Z_RETURN_UM:g} µm; the stand does not put {label} back where it "
            "was, so nothing more is turned or moved: check the focus drive and the "
            "profile's turn step at the stand",
        )


def _edge(
    xy: XYStage,
    camera: Camera,
    turret: ObjectiveTurret,
    z_stage: ZStage | None,
    ctx: RunContext,
    objectives: dict[Objective, _Objective],
    state: _Turret,
    where: Where,
    save_errors: list[str],
    well: str,
    centre: tuple[float, float],
    side: WallSide,
    first: Objective,
) -> tuple[ShiftEdge, int, dict[Objective, npt.NDArray[np.float64]], bool]:
    """One edge at both objectives: the first walks and centres, the turret turns, the other takes a frame where the stage is (m3 §34 D2); then the texture of the two frames gives the edge's shift (§34.8 D13).

    Only when that frame shows no wall inside the search does the other objective walk too.
    A refusal that is the well's (``WellRefused``) is the edge's ``problem``; anything else
    goes on. Returns the edge, the frames it took and the points of each objective found.
    """
    second = _OTHER[first]
    one, two = objectives[first], objectives[second]
    where.text = f"{well}'s {side} wall under {one.label}"
    taken = 0
    refusal = ""
    try:
        first_frame, first_points, first_pixels = measure_side(
            xy,
            camera,
            ctx,
            one.walk,
            well,
            centre,
            side,
            one.offsets,
            save_errors,
            taken=0,
        )
    except WellRefused as exc:
        refusal = f"under {one.label}: {exc.reason}"
        taken = exc.frames
    if refusal:
        return (
            _shift_edge(side, first, None, None, None, refusal),
            taken,
            {},
            False,
        )
    taken += first_frame.frames
    # Held across the turn and the second objective's snaps: a camera that hands back its
    # own buffer would overwrite it (the loop returns the frame as snapped, D18).
    first_pixels = np.array(first_pixels, copy=True)

    _turn(turret, z_stage, objectives, state, second, ctx, where)
    where.text = f"{well}'s {side} wall under {two.label}"
    here = wall_here(xy, camera, ctx, two.walk, well, centre, side, save_errors)
    taken += 1
    if isinstance(here, str):
        try:
            second_frame, second_points, second_pixels = measure_side(
                xy,
                camera,
                ctx,
                two.walk,
                well,
                centre,
                side,
                two.offsets,
                save_errors,
                taken=0,
            )
        except WellRefused as exc:
            refusal = (
                f"under {two.label}, the frame where {one.label} found the wall {here}, "
                f"and the walk: {exc.reason}"
            )
            taken += exc.frames
        if refusal:
            return (
                _shift_edge(side, first, first_frame, None, None, refusal),
                taken,
                {},
                True,
            )
        taken += second_frame.frames
        walked = True
    else:
        second_frame, second_points, second_pixels = here
        walked = False
    moved = math.hypot(
        second_frame.x_um - first_frame.x_um, second_frame.y_um - first_frame.y_um
    )
    points = {first: first_points, second: second_points}
    texture = _edge_texture(
        objectives,
        side,
        {first: first_frame, second: second_frame},
        {first: first_pixels, second: second_pixels},
        points["target"],
        two.walk.search_um,
    )
    return (
        _shift_edge(side, first, first_frame, second_frame, moved, None, texture),
        taken,
        points,
        walked,
    )


def _edge_texture(
    objectives: dict[Objective, _Objective],
    side: WallSide,
    frames: dict[Objective, WallFrame],
    pixels: dict[Objective, npt.NDArray[Any]],
    target_wall_um: npt.NDArray[np.float64],
    search_um: float,
) -> EdgeTexture:
    """What the texture of an edge's two frames says of the shift, each frame read at its own readback (m3 §34.8 D13).

    A frame the measure refuses (it cannot, after the checks of the run: the calibrations
    are invertible and ``_snap`` refused a frame that is not a number) is the edge's finding
    and not an exception that would end the run with the turret turned and the stage left
    (FM-88): the edge says it could not be measured.
    """
    origin, target = objectives["origin"], objectives["target"]
    try:
        measured = texture_shift(
            pixels["origin"],
            origin.calibration.matrix_um_per_px,
            (frames["origin"].x_um, frames["origin"].y_um),
            pixels["target"],
            target.calibration.matrix_um_per_px,
            (frames["target"].x_um, frames["target"].y_um),
            side=side,
            target_wall_um=target_wall_um,
            search_um=search_um,
        )
    except ValueError as exc:
        return EdgeTexture(
            shift_xy_um=None,
            peak=None,
            ratio=None,
            problem=f"the texture could not be measured: {exc}",
        )
    return EdgeTexture(
        shift_xy_um=measured.shift_xy_um,
        peak=measured.peak,
        ratio=measured.ratio,
        problem=measured.problem,
    )


def _shift_edge(
    side: WallSide,
    first: Objective,
    first_frame: WallFrame | None,
    second_frame: WallFrame | None,
    moved_um: float | None,
    problem: str | None,
    texture: EdgeTexture | None = None,
) -> ShiftEdge:
    """The edge's record, its frames put under ``origin`` and ``target`` by which objective took them."""
    origin, target = (
        (first_frame, second_frame)
        if first == "origin"
        else (second_frame, first_frame)
    )
    return ShiftEdge(
        side=side,
        first=first,
        origin=origin,
        target=target,
        moved_um=moved_um,
        problem=problem,
        texture=texture,
    )


def _walls_fit(
    well: str,
    points: dict[Objective, list[npt.NDArray[np.float64]]],
    *,
    centre: tuple[float, float],
    radius_um: float,
    coarser_um: float,
    lines: list[str],
) -> TwoCentres | None:
    """The walls' two circles of one radius, kept as a record (m3 §34.8 D15); ``None`` with a line when the fit is refused or past its bounds.

    The bounds are D3's. They no longer decide the shift (the texture does): a fit past
    them says that a frame may show something else than the wall, and the well's shift
    stands on its edges' texture.
    """
    try:
        fit = fit_two_centres(
            np.vstack(points["origin"]),
            np.vstack(points["target"]),
            start_xy_um=centre,
            start_radius_um=radius_um,
        )
    except ValueError as exc:
        lines.append(
            f"the fit of {well}'s two walls was refused ({exc}): the walls are a record "
            "only, the shift is the texture's"
        )
        return None
    size_error = fit.radius_um / radius_um - 1.0
    bound_um = RMS_PIXELS * coarser_um
    if not abs(size_error) <= DIAMETER_TOLERANCE:
        lines.append(
            f"{well}'s wall fits a radius of {fit.radius_um:.0f} µm and the plate's "
            f"wells are {radius_um:.0f} µm: a frame may show something else than the "
            "wall; the walls are a record only, the shift is the texture's"
        )
        return None
    if not fit.rms_um <= bound_um:
        lines.append(
            f"{well}'s wall points lie {fit.rms_um:.3g} µm from the two circles on "
            f"average, more than {bound_um:.3g} µm ({RMS_PIXELS:g} pixels of the "
            "coarser objective): a frame may show something else than the wall (a "
            "bubble, a scratch); the walls are a record only, the shift is the texture's"
        )
        return None
    return fit


def _edge_reasons(edges: tuple[ShiftEdge, ...]) -> list[str]:
    """Why each edge gave no texture shift, in the order taken: its wall problem, or what its texture said."""
    reasons: list[str] = []
    for edge in edges:
        if edge.problem is not None:
            reasons.append(edge.problem)
        elif edge.texture is not None and edge.texture.shift_xy_um is None:
            reasons.append(f"{edge.side} edge: {edge.texture.problem}")
    return reasons


def _texture_shift_of(
    well: str,
    edges: tuple[ShiftEdge, ...],
    max_spread_um: float,
    lines: list[str],
) -> tuple[tuple[float, float] | None, str | None]:
    """The well's shift from its edges' texture shifts, and why it has none (m3 §34.8 D14).

    Two edges that lie within ``max_spread_um`` of each other: their mean. One: that
    edge's, with a line naming the other and why it gave none. Two that disagree, or none:
    no shift, and the reason names each edge's value or reason; the walls never fill in.
    """
    told: list[tuple[WallSide, tuple[float, float]]] = [
        (edge.side, edge.texture.shift_xy_um)
        for edge in edges
        if edge.texture is not None and edge.texture.shift_xy_um is not None
    ]
    reasons = _edge_reasons(edges)
    if len(told) == 2:
        shift, _spread = plate_shift([found for _, found in told], max_spread_um)
        if shift is not None:
            return shift, None
        values = " and ".join(
            f"the {side} edge's ({dx:+.2f}, {dy:+.2f})" for side, (dx, dy) in told
        )
        apart = math.dist(told[0][1], told[1][1])
        return None, (
            f"{well}'s two edges do not agree on the shift: {values} µm, {apart:.2f} µm "
            f"apart against a bound of {max_spread_um:g} µm; they are not averaged, so "
            f"{well} has no shift: look at the edges' frames"
        )
    if len(told) == 1:
        side, found = told[0]
        other = "; ".join(reasons) if reasons else "the other edge was not measured"
        lines.append(
            f"{well}'s shift is the {side} edge's texture alone, no second edge checked "
            f"it: {other}"
        )
        return found, None
    return None, "; ".join(reasons) if reasons else f"no edge of {well} was measured"


def _well_result(
    well: str,
    edges: tuple[ShiftEdge, ...],
    points: dict[Objective, list[npt.NDArray[np.float64]]],
    problem: str | None,
    *,
    centre: tuple[float, float],
    radius_um: float,
    coarser_um: float,
    max_spread_um: float,
) -> tuple[ShiftWell, list[str]]:
    """The well's shift from its edges' texture, the walls' two circles as a record, and the lines that say what was assumed (m3 §34.8 D14, D15).

    ``problem`` is the wall problem of the edge that ended the well's edges, ``None`` when
    both were measured; the walls' fit runs only then.
    """
    lines: list[str] = []
    fit = (
        _walls_fit(
            well,
            points,
            centre=centre,
            radius_um=radius_um,
            coarser_um=coarser_um,
            lines=lines,
        )
        if problem is None
        else None
    )
    shift, why = _texture_shift_of(well, edges, max_spread_um, lines)
    walls: tuple[float, float] | None = None
    if fit is not None:
        walls = (
            fit.target_xy_um[0] - fit.origin_xy_um[0] + 0.0,
            fit.target_xy_um[1] - fit.origin_xy_um[1] + 0.0,
        )
        if shift is not None:
            apart = math.dist(walls, shift)
            if apart > PROFILE_BOUND_UM:
                lines.append(
                    f"{well}'s walls give a shift of ({walls[0]:+.1f}, {walls[1]:+.1f}) "
                    f"µm, {apart:.1f} µm from the texture's ({shift[0]:+.1f}, "
                    f"{shift[1]:+.1f}) µm, more than {PROFILE_BOUND_UM:g} µm: the wall's "
                    "edges do not lie at one place under the two objectives, so the "
                    "texture's is the shift and the walls' a record"
                )
    return (
        ShiftWell(
            well=well,
            edges=edges,
            origin_centre_xy_um=fit.origin_xy_um if fit is not None else None,
            target_centre_xy_um=fit.target_xy_um if fit is not None else None,
            radius_um=fit.radius_um if fit is not None else None,
            rms_um=fit.rms_um if fit is not None else None,
            shift_xy_um=shift,
            problem=why,
            walls_shift_xy_um=walls,
        ),
        lines,
    )


def _plate_problem(
    wells: list[ShiftWell],
    measured: list[tuple[str, tuple[float, float]]],
    spread: float | None,
    max_spread_um: float,
    objectives: dict[Objective, _Objective],
) -> str | None:
    """Why the plate has no shift, ``None`` when it has one (m3 §34 D4, D5)."""
    if not measured:
        reasons = "; ".join(f"{w.well}: {w.problem}" for w in wells)
        return (
            f"no well gave a shift between {objectives['origin'].label} and "
            f"{objectives['target'].label}, so the list is not corrected: {reasons}"
        )
    if spread is not None and not spread <= max_spread_um:
        shifts = ", ".join(
            f"{well} ({dx:+.2f}, {dy:+.2f})" for well, (dx, dy) in measured
        )
        return (
            f"the wells do not agree on the shift: {shifts} µm, {spread:.2f} µm apart "
            f"against a bound of {max_spread_um:g} µm; they are not averaged, so the "
            "list is not corrected: look at the wells' frames"
        )
    return None
