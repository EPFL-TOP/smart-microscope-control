"""``timelapse`` visits positions at time points, takes a Z-stack per channel, and follows a tracker (timelapse §2.10, ADR-0013).

The first acquisition loop smc owns, built to run unattended for a night. What keeps
such a night trustworthy:

* **Everything that can be refused is refused before anything moves**: the plan
  (names that are folder names, FM-24), channels the stand does not have, a tracker
  that does not load, a stand on which no position's Z can be sent (D85), an autofocus
  that does not switch off (step 1, 2).
* **An engaged autofocus is switched off and read back before the first move**
  (FM-223, FM-19, goto-well's helper): a lock carried from one position to the next
  drives Z to the plane its offset names there, unguarded. This version owns Z with
  the stage at every position (D4); #556 hands Z to the autofocus.
* **The target of a visit is the baseline plus the drift, never a readback** (D12):
  the correction is pure, in ``correction.py``, and each step is clamped.
* **The cycle always advances** (LiLiTTool's invariant). A visit whose move or snap
  the layer refuses is that visit's problem, on its line (D19); a tracker that raises
  is that visit's problem too, and three failures in a row stop tracking that
  position only (D18). A halt and a stop of the motion are never a visit's failure.
* **A night that has not begun is not protected**: when no visit of an attempt's first
  time point wrote a stack, the run ends ``failed`` there, while the operator is still
  at the stand, and that time point is not counted done (D86). A later time point with
  no image ends nothing: what failed may come back.
* **No time point is skipped**: one that starts late starts at once and is an
  overrun in the result (D6). The wait between time points is ``ctx.wait_s``, never
  ``time.sleep`` (FM-83).
* **On every path out the light is turned off** and the companions written once more
  (step 6). A STOP saves the checkpoint with where it stopped (D21); a resume
  continues in the same folder at the next time point, with the checkpoint's drift
  (D22).
* **Nothing moves to put something back** (FM-88): Z is not moved back after a stack,
  the stage does not return anywhere.

The tracker runs in the loop's thread with no timeout in this version (D17): the
worker beside the loop and its timeout are #32's, which brings the first tracker that
can be slow.
"""

from __future__ import annotations

import json
import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, TypeVar

import numpy.typing as npt
from pydantic import ValidationError

from smc.hardware.capabilities import (
    Camera,
    Channels,
    LightSource,
    ObjectiveTurret,
    Shutter,
    XYStage,
    ZStage,
)
from smc.hardware.errors import HardwareError, MicroscopeHaltedError, MotionStoppedError
from smc.hardware.stack import acquire_stack
from smc.inference.tracker import (
    Track,
    Tracker,
    TrackerError,
    TrackState,
    load_tracker,
)
from smc.plugins.api import RunContext, StopRequested
from smc.plugins.errors import PluginRunError, UpstreamError
from smc.plugins.goto_well import switch_off_before_move
from smc.plugins.slots import CameraCalibration
from smc.plugins.slots.timelapse import (
    NOTHING_IMAGED,
    CorrectionRecord,
    TimelapseCheckpoint,
    TimelapseResult,
    TrackStepRecord,
    Visit,
    visits_problem_head,
)
from smc.plugins.timelapse.correction import correct, target_um
from smc.plugins.timelapse.plan import (
    NO_CHANNEL,
    TimelapseParams,
    TimelapsePlan,
    TimelapsePosition,
    plan_of,
    plane_offsets_um,
    wait_before,
)
from smc.plugins.timelapse.writer import LiLiTToolLayout
from smc.run.files import AtomicWriteError, append_lines, new_token

if TYPE_CHECKING:
    from smc.hardware.microscope import Microscope
    from smc.plugins.geometry import Matrix2

__all__ = ["TRACKER_GIVE_UP", "TimelapsePlugin"]

_NAME = "timelapse"
_LOG = logging.getLogger(f"smc.plugins.{_NAME}")

#: The plugin's clock, read at each time point and visit; a test replaces it with its own
#: (and ``RunContext.wait_s`` with one that advances it), so that the schedule is tested
#: on a fake clock (FM-197).
_monotonic: Callable[[], float] = time.monotonic

#: A position's tracking stops after this many tracker failures in a row (D18).
TRACKER_GIVE_UP = 3

#: The visits' lines, appended beside the frames (D16).
VISITS_FILE = "visits.jsonl"
#: Each position's tracker steps, one line per update (D16).
STEPS_FILE = "embryo_tracking/steps.jsonl"

_SWITCHED_OFF_LINE = (
    "the autofocus was switched off before the first move, so that no lock crossed "
    "from one position to the next: this time-lapse holds Z with the stage (D4)"
)

Vector3 = tuple[float, float, float]
Tracked = TrackState | Literal["off"]
T = TypeVar("T")


class _Problem(NamedTuple):
    """A visit's problem, said twice: ``line`` with the exception's class, for the visit's line and the log, ``words`` without, for a page (D88)."""

    line: str = ""
    words: str = ""

    def and_(self, line: str, words: str | None = None) -> _Problem:
        """This problem, then another of the same visit; ``words`` is ``line`` when it names no class."""
        return _Problem(
            _join(self.line, line), _join(self.words, line if words is None else words)
        )


@dataclass
class _Run:
    """What the loop carries from visit to visit, and what the result and the checkpoint say."""

    plan: TimelapsePlan
    token: str
    start_t: int
    drift: dict[str, Vector3]
    epochs: dict[str, int]
    tracked: dict[str, Tracked]
    writer: LiLiTToolLayout | None
    done: int = 0
    #: ``(t, position)`` of the visit under way, or of the next one during a wait.
    current: tuple[int, str] | None = None
    overruns: list[tuple[int, float]] = field(default_factory=list)
    tracks: dict[str, Track] = field(default_factory=dict)
    failures: dict[str, int] = field(default_factory=dict)
    given_up: list[str] = field(default_factory=list)
    walked: int = 0
    #: Visits that ended, each with its line.
    visited: int = 0
    #: Visits that ended with a problem, and the first one's ``(t, position, problem)``.
    failed_visits: int = 0
    first_failure: tuple[int, str, _Problem] | None = None
    #: Visits of the time point under way that wrote at least one stack (D86).
    imaged: int = 0
    #: Lines for ``assumed`` that the loop met (a companion that could not be written).
    notes: list[str] = field(default_factory=list)


class TimelapsePlugin:
    """Visits each position at each time point, a stack per channel, and follows the tracker."""

    name = _NAME
    summary = (
        "Visit positions at time points, take a Z-stack per channel in LiLiTTool's "
        "layout, and follow each position with a tracker."
    )
    Params = TimelapseParams
    Result = TimelapseResult
    requires: tuple[type, ...] = (XYStage, ZStage, Camera)
    provides = "timelapse"
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ("camera-calibration",)
    #: The parameter that holds places in stage XY (``runner.before_the_connection``).
    places_in: tuple[str, ...] = ("positions",)

    def run(
        self,
        microscope: Microscope,
        params: TimelapseParams,
        ctx: RunContext,
    ) -> TimelapseResult:
        """Check, switch the autofocus off, then visit every position at every time point.

        Raises:
            PluginRunError: A check before anything moved refused the run (the plan, a
                channel the stand lacks, a tracker that does not load, no position
                whose Z can be sent, an autofocus that does not switch off); the first
                time point took no image; a file could not be written.
            StopRequested: The operator stopped it, or the stand was halted with a stop
                asked (D21); the checkpoint says where, and a resume continues.
            MicroscopeHaltedError, MotionStoppedError: The stand was halted with no
                stop asked: raised as it came, after the checkpoint and the light off.
        """
        problem = ""
        plan: TimelapsePlan | None = None
        try:
            plan = plan_of(params)
        except ValueError as exc:
            problem = str(exc)
        if plan is None:
            raise PluginRunError(_NAME, problem)
        xy = microscope.require(XYStage)
        microscope.require(ZStage)
        camera = microscope.require(Camera)
        channels = _check_channels(microscope, params)
        tracker = _load(params.tracker)
        matrix, calibration_objective, pixel_size_um, why_untracked = _calibration(
            microscope, camera, ctx, tracking=tracker is not None
        )
        # Before the autofocus is switched off: the drift says where a resume would go.
        checkpoint = ctx.checkpoint(TimelapseCheckpoint)
        names = [p.name for p in plan.positions]
        still: Vector3 = (0.0, 0.0, 0.0)
        if checkpoint is None:
            token, start_t = new_token(), 0
            drift = dict.fromkeys(names, still)
            epochs = dict.fromkeys(names, 0)
        else:
            # The runner refused a resume with other params, so the names are the
            # checkpoint's; a missing one starts still rather than failing the night.
            token, start_t = checkpoint.token, checkpoint.time_points_done
            drift = {name: checkpoint.drift_um.get(name, still) for name in names}
            epochs = {name: checkpoint.epochs.get(name, 0) for name in names}
        _refuse_unreachable(microscope, plan, drift)

        assumed: list[str] = []
        ctx.raise_if_stopped()
        if switch_off_before_move(microscope, ctx, "the first position"):
            assumed.append(_SWITCHED_OFF_LINE)
        if why_untracked is not None:
            assumed.append(why_untracked)
        tracking = tracker if matrix is not None else None

        writer = (
            None
            if ctx.dry_run
            else LiLiTToolLayout(
                ctx.run_dir,
                f"timelapse/{token}",
                channels=plan.channels,
                pixel_size_um=pixel_size_um,
                z_step_um=params.z_step_um,
                interval_s=params.interval_s,
                baselines_um={p.name: (p.x_um, p.y_um, p.z_um) for p in plan.positions},
            )
        )
        if writer is not None and start_t > 0:
            _restore(writer, start_t)
        first: Tracked = "off" if tracking is None else "waiting"
        state = _Run(
            plan=plan,
            token=token,
            start_t=start_t,
            drift=drift,
            epochs=epochs,
            tracked=dict.fromkeys(names, first),
            writer=writer,
            done=start_t,
        )

        stopped = False
        halted = False
        ending: list[str] = []
        try:
            _loop(
                microscope,
                xy,
                channels,
                tracking,
                matrix,
                pixel_size_um,
                params,
                ctx,
                state,
            )
        except StopRequested:
            stopped = True
        except (MicroscopeHaltedError, MotionStoppedError):
            if not ctx.should_stop():
                halted = True
                raise
            stopped = True
        finally:
            # The light first, then what may wait on a disk (FM-241): a share that hangs
            # must not keep the light on the sample.
            ending = _light_off(microscope, ctx)
            if stopped or halted:
                _save(ctx, state, stopped=True)
            ending += _close_writer(state)
        if stopped:
            where = state.current
            _LOG.info(
                "timelapse: stopped at %s, %s time points done", where, state.done
            )
            raise StopRequested

        assumed += [
            f"the tracker gave up on {name} after {TRACKER_GIVE_UP} failures in a row: "
            "its frames were taken uncorrected from then on"
            for name in state.given_up
        ]
        if state.first_failure is not None:
            # Each visit's problem is on its line (D19); a night of refused moves must
            # not read as a night of frames, so the result counts them.
            t, name, first_problem = state.first_failure
            assumed.append(
                f"{visits_problem_head(state.failed_visits, state.visited)}, the "
                f"first at t{t:04d} {name}: {first_problem.line} (each on its line of "
                f"{VISITS_FILE})"
            )
        assumed += state.notes
        assumed += ending
        if ctx.dry_run:
            assumed.append(
                f"dry run: {state.walked} visits of the first time point walked, no "
                "frame taken"
            )
        return TimelapseResult(
            folder=f"timelapse/{token}",
            positions=tuple(names),
            channels=plan.channels,
            time_points_planned=params.time_points,
            time_points_done=0 if ctx.dry_run else state.done,
            overruns=tuple(state.overruns),
            drift_um=dict(state.drift),
            tracker=params.tracker,
            tracker_identity="" if tracker is None else tracker.identity,
            # A dry run starts no track, and a resume with nothing left visits nothing.
            tracked=dict(state.tracked)
            if ctx.dry_run or not state.visited
            else {name: _tracked_of(state, name) for name in names},
            pixel_size_um=pixel_size_um,
            calibration_objective=calibration_objective,
            assumed=tuple(assumed),
            visits=state.visited,
            visits_failed=state.failed_visits,
            first_failure=None
            if state.first_failure is None
            else (
                state.first_failure[0],
                state.first_failure[1],
                state.first_failure[2].words,
            ),
        )


def _loop(
    microscope: Microscope,
    xy: XYStage,
    channels: Channels | None,
    tracker: Tracker | None,
    matrix: Matrix2 | None,
    pixel_size_um: float | None,
    params: TimelapseParams,
    ctx: RunContext,
    state: _Run,
) -> None:
    """Every time point from ``state.start_t``, every position in the plan's order (§2.10 step 4, 5)."""
    plan = state.plan
    offsets = plane_offsets_um(plan)
    last_t = state.start_t + 1 if ctx.dry_run else params.time_points
    planned = len(plan.positions) * (last_t - state.start_t)
    visits = 0
    origin = _monotonic()
    for t in range(state.start_t, last_t):
        state.current = (t, plan.positions[0].name)
        state.imaged = 0
        # A resume's schedule starts at the resume (D22): its first time point at once.
        wait_s, late_s = wait_before(
            plan, t - state.start_t, origin_s=origin, now_s=_monotonic()
        )
        if wait_s > 0.0:
            ctx.wait_s(wait_s)
        if late_s > 0.0:
            state.overruns.append((t, late_s))
            # With no interval every time point after the first is late by the time the
            # last one took: recorded (D6), and said aloud only when an interval was asked.
            _LOG.log(
                logging.WARNING if params.interval_s > 0.0 else logging.INFO,
                "timelapse: time point %d started %.1f s late",
                t,
                late_s,
            )
        for index, position in enumerate(plan.positions):
            # Where a STOP between two visits stops: before the next one's move.
            state.current = (t, position.name)
            ctx.raise_if_stopped()
            _visit(
                microscope,
                xy,
                channels,
                tracker,
                matrix,
                pixel_size_um,
                params,
                ctx,
                state,
                t=t,
                position=position,
                offsets=offsets,
                origin=origin,
                late_s=late_s if index == 0 else 0.0,
            )
            visits += 1
            followed = _followed(
                params.tracker, _tracked_of(state, position.name), dry_run=ctx.dry_run
            )
            ctx.progress(
                visits,
                planned,
                f"time point {t + 1} of {params.time_points}, {position.name}{followed}",
            )
        if ctx.dry_run:
            return
        if t == state.start_t and state.imaged == 0:
            # A STOP on the last visit is a stop, not a night with no image.
            ctx.raise_if_stopped()
            # Not counted done and no checkpoint: *Try again* takes this time point (D86).
            assert state.first_failure is not None  # no stack: each visit had a problem
            _, name, failure = state.first_failure
            raise PluginRunError(
                _NAME,
                f"{NOTHING_IMAGED} at time point {t + 1}: {name}: {failure.words}",
            )
        assert state.writer is not None
        # The checkpoint before the companions: they are derived from the visits' lines
        # and written again at the next time point and at the end, so a viewer that
        # holds one open costs a WARNING, never the night nor the time point just taken.
        state.done = t + 1
        _save(ctx, state, stopped=False)
        problem = _companions(state.writer.end_time_point, t)
        if problem and problem not in state.notes:
            state.notes.append(problem)


def _tracked_of(state: _Run, name: str) -> Tracked:
    """A position's state as it is said: one whose track never started is not followed (FM-350).

    A visit that failed before its stack, or a channel the stand read otherwise (FM-188),
    gives the tracker no frame: the position stays ``waiting`` with nothing correcting its
    drift, which the page and the result must not read as a position that is followed.
    """
    return state.tracked[name] if name in state.tracks else "off"


def _followed(tracker: str, tracked: Tracked, *, dry_run: bool) -> str:
    """How a visit's progress line ends: which tracker follows its position (timelapse §4.10 D95).

    The operator is at the stand while it runs, and a position nobody follows (no
    calibration, a tracker that gave up) must not read as one that is. A dry run starts
    no tracker, and says nothing of one.
    """
    if dry_run:
        return ""
    if not tracker:
        return ", no tracker"
    if tracked == "off":
        return ", not followed"
    return f", followed by the tracker {tracker}"


def _visit(
    microscope: Microscope,
    xy: XYStage,
    channels: Channels | None,
    tracker: Tracker | None,
    matrix: Matrix2 | None,
    pixel_size_um: float | None,
    params: TimelapseParams,
    ctx: RunContext,
    state: _Run,
    *,
    t: int,
    position: TimelapsePosition,
    offsets: tuple[float, ...],
    origin: float,
    late_s: float,
) -> None:
    """One visit: the move, a stack per channel, the tracker, the visit's line (§2.10 step 4)."""
    name = position.name
    started = _monotonic()
    carried = state.drift[name]
    target = target_um((position.x_um, position.y_um, position.z_um), carried)
    readback: tuple[float | None, float | None, float | None] = (None, None, None)
    files: list[str] = []
    step_record: TrackStepRecord | None = None
    correction_record: CorrectionRecord | None = None
    problem = _Problem()
    try:
        landed = xy.move_to_um(target[0], target[1])
        readback = (landed.x_um, landed.y_um, None)
        for channel in state.plan.channels:
            tracking = (
                tracker is not None
                and matrix is not None
                and pixel_size_um is not None
                and channel == state.plan.tracking_channel
                and state.tracked[name] != "off"
            )
            mislit = False
            if channel != NO_CHANNEL and channels is not None:
                # ``select`` returns what the stand then matches, not what was asked
                # (FM-188): a filter wheel that did not turn would file DAPI's frames
                # as FITC. The stack is still taken (a preset whose one setting reads
                # otherwise may light the sample as asked), and the line says so; it
                # is never given to the tracker, whose step would move the stage
                # from frames of another channel.
                lit = channels.select(channel)
                mislit = lit != channel
                if mislit:
                    problem = problem.and_(
                        f"channel {channel}: the stand reads "
                        f"{'no preset' if lit is None else lit}; its stack was taken "
                        f"and filed as {channel}"
                        + (", and not given to the tracker" if tracking else ""),
                    )
            if ctx.dry_run:
                continue
            stack = acquire_stack(
                microscope,
                [target[2] + offset for offset in offsets],
                before_plane=ctx.raise_if_stopped,
            )
            assert state.writer is not None
            relative = _written(
                "a stack", partial(state.writer.write, name, t, channel, stack.planes)
            )
            files.append(relative)
            middle = len(stack.z_um) // 2
            readback = (landed.x_um, landed.y_um, stack.z_um[middle])
            ctx.show_frame(
                stack.planes[middle],
                xy_um=(landed.x_um, landed.y_um),
                label=f"{name} t{t:04d} {channel}",
                file=relative,
            )
            if (
                tracking
                and not mislit
                and tracker is not None
                and matrix is not None
                and pixel_size_um is not None
            ):
                tracked = _track(
                    tracker,
                    matrix,
                    pixel_size_um,
                    params,
                    state,
                    t,
                    position,
                    stack.planes,
                )
                if isinstance(tracked, _Problem):
                    problem = problem.and_(*tracked)
                elif tracked is not None:
                    step_record, correction_record = tracked
    except (MicroscopeHaltedError, MotionStoppedError):
        raise
    except HardwareError as exc:
        # The visit's own failure (D19): on its line, and the loop goes on.
        problem = problem.and_(_one_line(exc), _words(exc))
    if problem.line:
        _LOG.warning("timelapse: t%04d %s: %s", t, name, problem.line)
        state.failed_visits += 1
        if state.first_failure is None:
            state.first_failure = (t, name, problem)
    state.visited += 1
    if files:
        state.imaged += 1
    if ctx.dry_run:
        state.walked += 1
        return
    visit = Visit(
        t=t,
        position=name,
        target_um=target,
        readback_um=readback,
        drift_um=carried,
        files=tuple(files),
        started_s=max(0.0, started - origin),
        took_s=max(0.0, _monotonic() - started),
        late_s=late_s,
        step=step_record,
        correction=correction_record,
        problem=problem.line,
    )
    assert state.writer is not None
    root = state.writer.root
    _written(
        "a visit's line",
        lambda: _append_line(root / VISITS_FILE, visit.model_dump_json()),
    )


def _track(
    tracker: Tracker,
    matrix: Matrix2,
    pixel_size_um: float,
    params: TimelapseParams,
    state: _Run,
    t: int,
    position: TimelapsePosition,
    planes: npt.NDArray[Any],
) -> tuple[TrackStepRecord, CorrectionRecord] | _Problem | None:
    """Start the position's track or update it; the records, ``None`` on a start, or the visit's problem (D8, D18).

    An ``Exception`` from the tracker is caught, never a ``BaseException``: a Ctrl-C is
    not the tracker's finding. Its text is kept, never the exception (FM-98).
    """
    name = position.name
    failure: _Problem | None = None
    try:
        track = state.tracks.get(name)
        if track is None:
            state.tracks[name] = tracker.start(
                name,
                planes,
                position.rois,
                (pixel_size_um, params.z_step_um),
            )
            state.epochs[name] = state.epochs.get(name, 0) + 1
            state.failures[name] = 0
            state.tracked[name] = "waiting"
            return None
        step = track.update(planes, t)
        record = TrackStepRecord.of(step)
        drift, done = correct(
            state.drift[name],
            step,
            matrix=matrix,
            z_step_um=params.z_step_um,
            clamp_xy_um=params.clamp_xy_um,
            clamp_z_um=params.clamp_z_um,
            z_owner=position.z_owner,
        )
        correction = CorrectionRecord(
            step_um=done.step_um, applied_um=done.applied_um, clamped=done.clamped
        )
        if not all(math.isfinite(v) for v in drift):
            raise ValueError(f"the step makes a drift that is not finite: {drift}")
    except Exception as exc:
        failure = _Problem(_one_line(exc), _words(exc))
    if failure is not None:
        count = state.failures.get(name, 0) + 1
        state.failures[name] = count
        if count >= TRACKER_GIVE_UP:
            state.tracked[name] = "off"
            state.given_up.append(name)
        return _Problem(
            f"the tracker failed ({failure.line})",
            f"the tracker failed ({failure.words})"
            if failure.words
            else "the tracker failed",
        )
    state.failures[name] = 0
    state.drift[name] = drift
    state.tracked[name] = step.state
    assert state.writer is not None
    line = json.dumps(
        {
            "t": t,
            "epoch": state.epochs.get(name, 0),
            "step": record.model_dump(mode="json"),
            "correction": correction.model_dump(mode="json"),
        }
    )
    root = state.writer.root
    _written("a tracker's line", lambda: _append_line(root / name / STEPS_FILE, line))
    return record, correction


def _check_channels(microscope: Microscope, params: TimelapseParams) -> Channels | None:
    """The stand's ``Channels`` when the plan names channels; refused before anything moves (§2.10 step 1)."""
    if not params.channels:
        return None
    channels = microscope.get(Channels)
    if channels is None:
        raise PluginRunError(
            _NAME,
            f"channels {', '.join(params.channels)} were asked, and this stand has no "
            "Channels: run with channels=[] to take the light as it stands",
        )
    names = channels.names()
    missing = [c for c in params.channels if c not in names]
    if missing:
        raise PluginRunError(
            _NAME,
            f"{', '.join(missing)} is not a channel of this stand (its channels: "
            f"{', '.join(names) or 'none'}): nothing moved",
        )
    return channels


def _load(name: str) -> Tracker | None:
    """The tracker named, or ``None`` with none; its ``TrackerError`` a ``PluginRunError`` with its words."""
    if not name:
        return None
    problem = ""
    try:
        return load_tracker(name)
    except TrackerError as exc:
        problem = str(exc)
    raise PluginRunError(_NAME, f"{problem}: nothing moved")


def _refuse_unreachable(
    microscope: Microscope, plan: TimelapsePlan, drift: dict[str, Vector3]
) -> None:
    """Refuse the run when the layer would refuse Z at every position, before anything moves (D85).

    A Zeiss before its first objective turn refuses every absolute Z, and a loop that keeps
    each refusal as a finding would walk the whole night with no image. The lowest and the
    highest plane of each position are asked, its drift included. One position that passes,
    and the run goes on: another that does not stays its visits' problem (D19), so that one
    mark too high costs no night. A dry run asks what the real run does (FM-361).

    Raises:
        PluginRunError: No position's planes can be sent; it says the first one's why.
    """
    offsets = plane_offsets_um(plan)
    refused: tuple[str, str] | None = None
    for position in plan.positions:
        z_um = target_um(
            (position.x_um, position.y_um, position.z_um), drift[position.name]
        )[2]
        why = ""
        try:
            for offset in (min(offsets), max(offsets)):
                microscope.check_z_target_um(z_um + offset)
            return
        except HardwareError as exc:
            why = _words(exc)
        if refused is None:
            refused = (position.name, why)
    if refused is not None:
        name, why = refused
        raise PluginRunError(
            _NAME, f"{NOTHING_IMAGED}: {name}: {why.rstrip('.')}: nothing moved"
        )


def _calibration(
    microscope: Microscope, camera: Camera, ctx: RunContext, *, tracking: bool
) -> tuple[Matrix2 | None, str | None, float | None, str | None]:
    """The calibration's matrix, its objective, the files' pixel size, and why nothing is tracked (D13).

    The calibration is used when its objective is the turret's current label (both
    ``None`` with no turret) and its frame is the camera's. Otherwise the files' pixel
    size is the camera's when above 0, else none (unknown beats guessed); and with a
    tracker named the last item says why nothing is tracked.
    """
    reason: str | None = None
    calibration: CameraCalibration | None = None
    try:
        calibration = ctx.upstream_or_none("camera-calibration", CameraCalibration)
    except UpstreamError as exc:
        reason = exc.reason
    turret = microscope.get(ObjectiveTurret)
    objective = None if turret is None else turret.current()
    shape = tuple(int(n) for n in camera.image_shape())
    if calibration is not None:
        if calibration.objective != objective:
            reason = (
                f"the camera calibration is of {calibration.objective!r}, and "
                f"{objective!r} is in place: run camera-calibration with it"
            )
        elif tuple(calibration.image_shape_px) != shape:
            reason = (
                f"the camera calibration was measured on frames of "
                f"{tuple(calibration.image_shape_px)} px, and the camera gives {shape}: "
                "set the binning back, or run camera-calibration again"
            )
        else:
            return (
                calibration.matrix_um_per_px,
                calibration.objective,
                calibration.pixel_size_um,
                None,
            )
    elif reason is None:
        reason = (
            f"camera-calibration not read: {ctx.why_not_read('camera-calibration')}"
        )
    size = camera.pixel_size_um()
    pixel_size_um = size if math.isfinite(size) and size > 0.0 else None
    why = (
        f"nothing was tracked: {reason}; the frames were taken, uncorrected"
        if tracking
        else None
    )
    return None, None, pixel_size_um, why


def _restore(writer: LiLiTToolLayout, start_t: int) -> None:
    """Give the writer the files of the time points an earlier attempt finished, from the visits' lines (D22).

    A last line a Ctrl-C cut short does not parse and is left out (``docs/plugins/
    timelapse.md``); so is any other that does not, with a WARNING.
    """
    path = writer.root / VISITS_FILE
    lines: list[str] = []
    unread = ""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        _LOG.warning(
            "timelapse: %s is missing: the companions list this attempt only", path
        )
        return
    except OSError as exc:
        unread = f"{type(exc).__name__}: {exc.strerror or exc}"
    if unread:
        raise PluginRunError(
            _NAME,
            f"the visits' lines cannot be read ({unread}): check the disk, then resume",
        )
    files: list[str] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        visit: Visit | None = None
        try:
            visit = Visit.model_validate_json(line)
        except ValidationError:
            _LOG.warning(
                "timelapse: line %d of %s does not parse: left out", number, path
            )
        if visit is not None and visit.t < start_t:
            files.extend(visit.files)
    writer.restore(files)


def _save(ctx: RunContext, state: _Run, *, stopped: bool) -> None:
    """The checkpoint: the token, the time points done, the drift and the epochs (D21, D22); none in a dry run."""
    if ctx.dry_run:
        return
    ctx.save_checkpoint(
        TimelapseCheckpoint(
            token=state.token,
            time_points_done=state.done,
            drift_um=dict(state.drift),
            epochs=dict(state.epochs),
            stopped_at=state.current if stopped else None,
        )
    )


def _light_off(microscope: Microscope, ctx: RunContext) -> list[str]:
    """The shutter closed and the light source off; the lines for ``assumed`` (§2.10 step 6).

    First on every path out, before anything that may wait on a disk (FM-241). Never
    raises a ``HardwareError``: an error here must not hide the one that ended the run;
    each is logged and is a line. Both switches are the layer's safe calls, which run
    while halted. A dry run switched no light on, so it leaves the operator's as it is
    (D20).
    """
    lines: list[str] = []
    if ctx.dry_run:
        return lines
    shutter = microscope.get(Shutter)
    if shutter is not None:
        try:
            shutter.set_open(False)
        except HardwareError as exc:
            line = f"the shutter could not be closed at the end ({_one_line(exc)})"
            _LOG.warning("timelapse: %s", line)
            lines.append(line)
    light = microscope.get(LightSource)
    if light is not None:
        try:
            light.set_on(False)
        except HardwareError as exc:
            # The demo's LED is a State device with no switch smc knows (measured, §1):
            # a line, not a failure; the shutter above cuts the light.
            line = f"the light source was not switched off ({_one_line(exc)})"
            _LOG.info("timelapse: %s", line)
            lines.append(line)
    return lines


def _close_writer(state: _Run) -> list[str]:
    """The companions once more, after the light is off; a line for ``assumed`` if they fail."""
    writer = state.writer
    if writer is None:
        return []
    problem = _companions(lambda _t: writer.close(), 0)
    return [problem] if problem else []


def _companions(write: Callable[[int], object], t: int) -> str:
    """Write the companions; ``""``, or the line that says they could not be (logged).

    They are derived files: the next time point and the end write them again from the
    same records, and a resume rebuilds them from the visits' lines. A viewer or an
    antivirus that holds one open past the atomic write's retries (FM-24) is a WARNING
    and a line, never the run's failure. The error's text only is kept (FM-98).
    """
    failure = ""
    try:
        write(t)
    except (OSError, ValueError) as exc:
        failure = _os_text(exc)
    if not failure:
        return ""
    line = (
        f"the companions could not be written ({failure}): the stacks are on disk, "
        "and the next resume writes them again"
    )
    _LOG.warning("timelapse: %s", line)
    return line


def _written(what: str, write: Callable[[], T]) -> T:
    """Run a write; an ``OSError`` ends the run as a ``PluginRunError`` that names what and says what to do.

    A full disk, a share that dropped or a file a viewer holds open would fail every
    next visit the same way: it is the run's failure, not a visit's (as ``scan``'s).
    Raised outside the handler, with the error's text only (FM-98): no local of this
    frame holds the exception once the handler ends.
    """
    failure = ""
    try:
        return write()
    except OSError as exc:
        failure = _os_text(exc)
    raise PluginRunError(
        _NAME,
        f"{what} could not be written ({failure}): free some space if the disk is full, "
        "close a viewer that holds a file open, or check the network share, then "
        "resume (smc run timelapse --resume, or Try again)",
    )


def _os_text(exc: BaseException) -> str:
    """``<Type>: <strerror>`` of an ``OSError``, of an atomic write's cause, or of any error."""
    cause = exc.cause if isinstance(exc, AtomicWriteError) else exc
    if isinstance(cause, OSError):
        return f"{type(cause).__name__}: {cause.strerror or cause}"
    return _one_line(cause)


def _append_line(path: Path, text: str) -> None:
    """Append one line and close the file (D16): ``append_lines``, in folders made first.

    A torn last line is ended first, so that it alone is lost on a resume, not the line
    appended after it as well (FM-352).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    append_lines(path, (text,))


def _join(first: str, second: str) -> str:
    return f"{first}; {second}" if first else second


def _one_line(exc: BaseException) -> str:
    """``<Type>: <first line of the message>``: a visit's problem, on one line."""
    return f"{type(exc).__name__}: {_words(exc)}".rstrip()


def _words(exc: BaseException) -> str:
    """The first line of the message, without the exception's class."""
    lines = str(exc).splitlines()
    return lines[0] if lines else ""
