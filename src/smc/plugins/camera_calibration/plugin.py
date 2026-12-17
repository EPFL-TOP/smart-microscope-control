"""``camera-calibration`` moves the stage a known distance and measures how the image moved (m3 §4.2).

The pure part (phase correlation, the matrix) is ``algorithm.py``. This is the
hardware loop around it: a reference frame, a probe in +X and one in +Y, a
return, and the decisions at each move that keep a calibration from doing
harm.

* **A return is a move, and it runs only when the measurement returned
  normally** (FM-88). After a stop, a halt or a fault the stage is left where
  it is and a WARNING says where; nothing is caught and carried on after
  (FM-64), so the operator's stop ends the stage and is not a failed field.
* **The return runs before the fit is judged.** An operator who calibrated on
  an empty field gets the stage back where they chose it, and then the reason
  the field was no good.
* **A frame with no light is named before anything else is blamed** (F8, #408).
  Dark frames correlate well at a zero shift, so a calibration with the light
  path on the eyepiece measured two shifts of zero and asked whether the stage
  had moved. The reference frame is judged before the first move, and each
  probe frame after the return, so that "parallel shifts" follows only frames
  that carry signal.
* **A sparse field gets a second look before it is refused** (F14, #625, m3
  §4.4). The sensor's own pattern wins the phase correlation on a field that
  holds almost nothing of the sample, so a stage that moved reads as one that
  did not. When the fit says "parallel shifts" and a probe read zero, the three
  frames already in memory are correlated again away from zero shift; what that
  gives is believed only when it stands out and is a rigid camera's, the fit
  then judges it as ever, and the result says it was read this way. No move, no
  snap: the second look runs after the return, on arithmetic.
* **A refusal says first what the stage's own readback says** (#614, FM-167). A stage
  that accepts a probe move and goes nowhere gives two shifts of zero, which the fit
  can only call a texture problem; ``move_to_um`` had returned where the stage read it
  was, and the plugin discarded it. When a probe's readback is within a micrometre of
  the start, the refusal says the move did not arrive and that the frames are not the
  cause. Only a refusal reads the readbacks: a fit that is trustworthy is the
  measurement, and readbacks that left the start change no word.
* **A reuse never names the document the run writes** (F15, #626). The runner
  marks the stage ``running`` in its own document before ``run``, which replaces
  the calibration a ``from_run_doc`` of that same document would copy: the refusal
  that followed left the morning's calibration ``failed``. ``check_run_doc`` refuses
  it first, from the declaration ``reuses_from``, and writes nothing.
* **The stage is waited for before its start is read** (FM-85), and the step is
  sized from the camera's own pixel size only when that is finite and positive
  (FM-104): a pixel size of 0 means "not measured".
* **A search tries fields; only a field's own refusal goes on to the next** (ADR-0012,
  m3 §32). With ``search_well`` the stage's start is taken as the well's centre and
  ``_search`` tries the fields of ``search.py`` in order, bounded in fields and in time,
  each with ``_measure_here``, the measurement above. A dark or saturated frame, a probe
  that left the sample, a fit that does not hold on a stage that did move are the
  field's (``FieldRefused``); a stage that did not arrive, a fault, a stop and a soft
  limit end the run, because no other field cures them (FM-222). The search ends where it
  began, calibrated or not (m3 §32.11, D8), and only when it ended normally (FM-88). **A field the measurement accepted and labelled weak is
  passed over too** (m3 §32.10, #841): one only the second look read, one whose X and Y
  scales are more than 1 % apart, one whose return could not be checked, judged by
  ``weak_field`` on what ``_measure_here`` returned. ``_measure_here`` itself is not
  changed, so a plain run, which is the operator's own field, keeps a second-look read.
* **Nothing is written to the layer or the profile.** The camera has no setter
  and a stage that changed the stand's configuration would be hidden state; the
  scan plan picks this slot by objective and frame shape, and a WARNING names
  the profile value to update when the camera's own pixel size is off.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import numpy.typing as npt
from pydantic import Field, ValidationError, model_validator

from smc.hardware.capabilities import XY, Camera, ObjectiveTurret, XYStage
from smc.plugins.api import PluginParams, RunContext
from smc.plugins.camera_calibration.algorithm import (
    BARELY_CORRELATE_NOTE,
    DEFAULT_STEP_FRACTION,
    FALLBACK_STEP_UM,
    FIXED_PATTERN_EXCLUDE_PX,
    MIN_PEAK_RATIO,
    MIN_RESPONSE,
    PARALLEL_SHIFTS_NOTE,
    AwayShift,
    Fit,
    Shift,
    carries_signal,
    check_window_px,
    drift,
    expected_shift_px,
    fit,
    measure_shift,
    measure_shift_away_from_zero,
    measure_shift_near,
    precision_reasons,
    reads_the_fixed_pattern,
    shifts_of_a_rigid_camera,
    signal_floor_counts,
    signal_spread,
)
from smc.plugins.camera_calibration.search import (
    MAX_FIELDS,
    WHY_DARK,
    WHY_LEFT,
    WHY_NO_SHIFT,
    WHY_SATURATED,
    SearchStop,
    candidate_fields,
    dark_start_reason,
    failure_reason,
    half_diagonal_um,
    reach_um,
    step_in_reach,
    stop_sentence,
    weak_field,
)
from smc.plugins.errors import PluginRunError
from smc.plugins.kept import (
    STAND_DATA_ENV,
    KeptError,
    KeptRecord,
    StandDataError,
    keep,
    kept_label,
    kept_path,
    read_kept,
    stand_data_root,
)
from smc.plugins.slots import CameraCalibration, holder_estimate, well_geometry
from smc.plugins.slots.camera_calibration import FieldTried
from smc.run.document import RunDocument, RunDocumentError
from smc.run.files import AtomicWriteError

if TYPE_CHECKING:
    from smc.hardware.microscope import Microscope

__all__ = [
    "CameraCalibrationParams",
    "CameraCalibrationPlugin",
    "DatedCalibration",
    "FieldRefused",
    "calibration_dated",
    "calibration_from",
    "measured_of_a_reuse",
    "precision_reasons_of",
]

#: A step this fraction of the smaller side (in pixels) or more may have wrapped
#: in the correlation (m3 §4.1): the hint is added to a failed fit's reason.
_WRAP_FRACTION = 0.4
#: The camera's own pixel size is contradicted when the measured one differs by more.
_PIXEL_SIZE_TOLERANCE = 0.02
#: The stage coming back further than ``max(2 µm, 4 pixels)`` is reported.
_RETURN_FLOOR_UM = 2.0
_RETURN_PIXELS = 4.0
#: The largest probe, given or derived. The default step is a quarter of the
#: field from the camera's *reported* pixel size, which is the very value a
#: calibration exists to correct: a size 100 times too large would otherwise be
#: sent as 9.6 mm of absolute moves, which no jog guard covers (FM-121).
_MAX_STEP_UM = 2000.0
#: A probe move whose readback is within ``min(_STILL_UM, _STILL_SHARE * step)`` of the
#: start did not arrive (#614). **Assumed**, not measured at a stand: the demo stage lands
#: within 0.005 µm of a command and ``FakeCore`` exactly, and a stage that goes nowhere
#: reads its start with the very same read, so 1 µm is two hundred times the demo's
#: rounding and far under any step the tool sends (a quarter of the field, 50 µm at the
#: least by default). The share keeps the claim true for a step under 20 µm.
_STILL_UM = 1.0
_STILL_SHARE = 0.05
#: The ``assumed`` line of a calibration the second look read: its return check is blind
#: (the camera's own pattern wins at zero shift whether or not the stage came back), so
#: ``return_error_um`` is unknown and not 0. One line, well under the strip's 160 (FM-205).
_BLIND_RETURN_LINE = (
    "the return could not be checked: on this field the camera's own pattern "
    "wins the correlation at zero shift"
)


class FieldRefused(PluginRunError):  # noqa: N818 (the name is fixed by m3 §32.3; it reads as a refusal)
    """A refusal that is the field's: another field may do (m3 §32.3).

    It is a ``PluginRunError``, so the text is as it was and a caller that catches the
    base class is unchanged; ``why`` is one of the search's ``WHY_*`` words, and only a
    search tells it from a refusal that ends the run: a camera's fault, or a stage that
    did not arrive, which no other field cures (FM-222). It never leaves ``run``: the
    run document keeps an error as ``<Type>: <message>`` and the plate page prints it,
    so ``run`` makes it the plain ``PluginRunError`` it was before a search existed. It
    lives here, with the raise sites, and not in ``search.py``, which has no error of the
    plugin layer.
    """

    def __init__(self, plugin: str, reason: str, *, why: str) -> None:
        super().__init__(plugin, reason)
        self.why = why

    def __reduce__(self) -> tuple[Any, ...]:
        # A keyword-only argument cannot be given to the class by pickle: a function
        # does it, as the layer's errors do (``smc.plugins.errors``).
        return (_rebuild_field_refused, (self.plugin, self.reason, self.why))


def _rebuild_field_refused(plugin: str, reason: str, why: str) -> FieldRefused:
    """What ``FieldRefused.__reduce__`` calls to build the error again in another process."""
    return FieldRefused(plugin, reason, why=why)


class CameraCalibrationParams(PluginParams):
    """The probe distance, the wait after a move, an earlier calibration to reuse, and a search for a field."""

    step_um: float | None = Field(
        None,
        gt=0.0,
        le=_MAX_STEP_UM,
        description=(
            "Probe distance in µm; default a quarter of the smaller side of the "
            "frame, from the camera's pixel size (50 µm when it reports none), "
            "never more than 2000 µm."
        ),
    )
    settle_ms: float = Field(
        0.0,
        ge=0.0,
        le=10_000.0,
        description="Wait after each move, before the frame is taken.",
    )
    from_run_doc: Path | None = Field(
        None,
        description=(
            "Reuse the calibration in this run document instead of measuring: "
            "nothing moves, and the objective and frame shape must be the same."
        ),
    )
    from_kept: bool = Field(
        False,
        description=(
            "Reuse the stand's kept calibration of the objective in place, checked "
            "on the plate first (two probes and a return); refused when it is too "
            "old or fails the check, and an expert then measures it again."
        ),
    )
    search_well: str | None = Field(
        None,
        description=(
            "Look for a field to calibrate on in this well (A1) instead of calibrating "
            "where the stage stands: the stage's position is taken as the well's "
            "centre, and fields are tried around it, nearest first, until one "
            "calibrates. Needs search_plate; not with from_run_doc or from_kept."
        ),
    )
    search_plate: str | None = Field(
        None,
        description=(
            "The useq plate name (96-well, greiner-24-well) that gives the well's size "
            "to the search; needs search_well."
        ),
    )
    search_max_fields: int = Field(
        MAX_FIELDS,
        ge=1,
        le=MAX_FIELDS,
        description=(
            "The most fields the search tries, the start included (at most 13). "
            "Ignored without search_well."
        ),
    )
    search_max_s: float = Field(
        60.0,
        gt=0.0,
        le=600.0,
        description=(
            "Seconds after which the search tries no new field; the field in progress "
            "finishes, and the first is always tried. Ignored without search_well."
        ),
    )

    @model_validator(mode="after")
    def _one_source_to_reuse(self) -> CameraCalibrationParams:
        # Two sources would leave which one was copied to the order of two lines
        # of code; the run must be the one that was asked for (FM-128).
        if self.from_run_doc is not None and self.from_kept:
            raise ValueError("give from_run_doc or from_kept, not both")
        return self

    @model_validator(mode="after")
    def _a_search_has_its_plate_and_no_reuse(self) -> CameraCalibrationParams:
        # The plate gives the well's size, and the well says a search is wanted: one
        # without the other is a mistake the run would otherwise act on half of. A
        # reuse that silently ignored the search would be a trap (m3 §32.5).
        if (self.search_well is None) != (self.search_plate is None):
            raise ValueError("give search_well and search_plate together")
        if self.search_well is not None and (
            self.from_run_doc is not None or self.from_kept
        ):
            raise ValueError(
                "give search_well to measure, or from_run_doc or from_kept to "
                "reuse, not both"
            )
        return self


class CameraCalibrationPlugin:
    """Measures the camera matrix by moving the stage in X and Y, or reuses an earlier one."""

    name = "camera-calibration"
    summary = (
        "Measure how the camera's pixels map to the stage: size, rotation, mirror."
    )
    Params = CameraCalibrationParams
    Result = CameraCalibration
    requires: tuple[type, ...] = (XYStage, Camera)
    provides = "camera-calibration"
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    #: The one parameter that copies this stage from another run document: the
    #: runner refuses it before anything is written when it names the document the
    #: run writes, whose ``camera-calibration`` the run would first replace (F15,
    #: #626; ``check_run_doc``).
    reuses_from: tuple[str, ...] = ("from_run_doc",)

    def run(
        self,
        microscope: Microscope,
        params: CameraCalibrationParams,
        ctx: RunContext,
    ) -> CameraCalibration:
        """Measure (two probes and a return) or reuse; raise when nothing usable comes out.

        With ``search_well`` the measurement is made on the first field of the well that
        calibrates (m3 §32). A refusal that is a field's (``FieldRefused``) is the
        search's to pass over and no one else's: it leaves here as the
        ``PluginRunError`` it always was, so that the record and the page, which print
        the error's type, say what they said.

        Raises:
            PluginRunError: A dry run was asked to measure, the fit is
                unusable (no texture, a stage that did not move), the
                calibration to reuse does not fit this stand, or a search found no
                field.
            StopRequested: The operator stopped it; the stage is where it was.
        """
        try:
            return self._measure_or_reuse(microscope, params, ctx)
        except FieldRefused as refused:
            plugin, reason = refused.plugin, refused.reason
        # Raised outside the handler: the type of the error is the one thing it carries
        # that must not reach a record (the run document keeps ``<Type>: <message>``).
        raise PluginRunError(plugin, reason)

    def _measure_or_reuse(
        self,
        microscope: Microscope,
        params: CameraCalibrationParams,
        ctx: RunContext,
    ) -> CameraCalibration:
        """What ``run`` does, before a ``FieldRefused`` that no search took is made a plain error."""
        xy = microscope.require(XYStage)
        camera = microscope.require(Camera)
        turret = microscope.get(ObjectiveTurret)
        objective = turret.current() if turret is not None else None
        height, width = camera.image_shape()
        shape = (int(height), int(width))

        if params.from_run_doc is not None:
            return _reuse(microscope, params.from_run_doc, ctx, objective, shape)
        if params.from_kept:
            return _reuse_kept(microscope, params, ctx, objective, shape)
        if ctx.dry_run:
            raise PluginRunError(
                self.name,
                "a dry run cannot measure the camera; run it without --dry-run",
            )

        reported_um = camera.pixel_size_um()
        # A search's refusals come before any move, each with its next action (m3 §32.5).
        searching: _WellToSearch | None = None
        if params.search_well is not None and params.search_plate is not None:
            searching = _well_to_search(
                reported_um, shape, params.search_plate, params.search_well
            )
        # The floor of a frame with no light is for the camera's own bit depth.
        bit_depth = int(camera.bit_depth())
        assumed: list[str] = []
        used_fallback = False
        if searching is not None:
            # A probe of a search stays in the reach (m3 §32.11 D9): the derived step is the
            # raw quarter of the smaller side, which the search's own cap, lower than
            # ``_MAX_STEP_UM``, cuts, and its line says so in place of that one.
            step_um, cap_line = _search_step(
                self.name,
                DEFAULT_STEP_FRACTION * min(shape) * reported_um,
                params.step_um,
            )
            if cap_line is not None:
                assumed.append(cap_line)
        elif params.step_um is not None:
            step_um = params.step_um
        elif _usable(reported_um):
            step_um = DEFAULT_STEP_FRACTION * min(shape) * reported_um
            if step_um > _MAX_STEP_UM:
                step_um = _MAX_STEP_UM
                assumed.append(
                    f"step capped at {_MAX_STEP_UM:g} µm: a quarter of the field, "
                    "from the camera's pixel size, is further than the largest probe"
                )
        else:
            step_um = FALLBACK_STEP_UM
            used_fallback = True
            assumed.append(f"step of {FALLBACK_STEP_UM:g} µm: no pixel size was known")

        settle_s = params.settle_ms / 1000.0
        step_lines = tuple(assumed)

        def attempt(progress: Callable[[int, str], None]) -> CameraCalibration:
            return _measure_here(
                xy,
                camera,
                ctx,
                objective=objective,
                shape=shape,
                bit_depth=bit_depth,
                reported_um=reported_um,
                step_um=step_um,
                used_fallback=used_fallback,
                step_lines=step_lines,
                settle_s=settle_s,
                progress=progress,
            )

        if searching is None:
            measured = attempt(lambda done, label: ctx.progress(done, 3, label))
        else:
            measured = _search(
                ctx,
                xy,
                well=searching.well,
                reach=searching.reach_um,
                max_fields=params.search_max_fields,
                max_s=params.search_max_s,
                settle_s=settle_s,
                attempt=attempt,
            )
        # Said once, from the calibration the run keeps: a field a search passed over
        # logs nothing here, its INFO line is its record (m3 §32.11 D12).
        _warn_if_the_pixel_size_differs(
            ctx, reported_um, objective, measured.pixel_size_um
        )
        # Only a measurement is kept: never a dry run (it cannot measure, above) and
        # never a reuse of either kind (they returned before), m3 §30.5. A search's
        # is kept with the fields it tried.
        return _kept_for_the_stand(microscope, ctx, measured)


def _measure_here(
    xy: XYStage,
    camera: Camera,
    ctx: RunContext,
    *,
    objective: str | None,
    shape: tuple[int, int],
    bit_depth: int,
    reported_um: float,
    step_um: float,
    used_fallback: bool,
    step_lines: tuple[str, ...],
    settle_s: float,
    progress: Callable[[int, str], None],
) -> CameraCalibration:
    """The measurement on the field the stage is on: a reference, two probes, a return, and the fit (m3 §4.2).

    Everything a calibration does between the stage's start and its result, for
    ``run`` and for each field of a search (m3 §32.5). ``step_lines`` are the
    ``assumed`` lines the step already has, copied into a list of this call's own: two
    attempts that shared one would repeat the precision line. ``progress(done, label)``
    is how it reports, ``done`` counting 1 to 3 within this field. It does **not** log
    the camera's misreported pixel size: a search may pass this field over, and a
    warning from a measurement it rejected would blame the profile for it; ``run``
    says it once, from the calibration it keeps (m3 §32.11 D12).

    Raises:
        FieldRefused: The field is no good and another may do: no signal in the
            reference or a probe frame, a frame at full scale, a fit that is not
            trustworthy and a stage that did move (m3 §32.3).
        PluginRunError: Any other refusal: a camera's fault, or a stage that did
            not arrive, so that no other field will help.
        StopRequested: The operator stopped it; the stage is where it was.
    """
    name = CameraCalibrationPlugin.name
    assumed = list(step_lines)
    # A stage still travelling from an earlier move reads a fraction of it.
    xy.wait()
    start = xy.position_um()
    reference = _checked_frame(name, camera.snap(), shape, bit_depth)
    probes = (("+X probe", step_um, 0.0), ("+Y probe", 0.0, step_um))
    shifts = []
    # The probe frames stay in memory (12 MB for the three frames at 1412 x
    # 1412 and 16 bits): the second look needs them after the return, and
    # asks the camera for nothing (FM-88).
    probe_frames: list[npt.NDArray[Any]] = []
    # Where the stage read it was once each probe move returned: a refusal
    # compares them with the start (#614). Nothing is read for them.
    landed: list[XY] = []
    # Per probe frame: whether it carries light, and the spread the message quotes.
    signals: list[tuple[bool, float]] = []
    # Whether a move was sent and the return has not arrived: a stop before
    # the first move, or during the settle after the return, leaves the
    # stage at its start and has nothing to warn about.
    away = False
    try:
        for done, (label, dx_um, dy_um) in enumerate(probes, start=1):
            ctx.raise_if_stopped()
            away = True
            landed.append(xy.move_to_um(start.x_um + dx_um, start.y_um + dy_um))
            ctx.wait_s(settle_s)
            probe_frame = camera.snap()
            probe_frames.append(probe_frame)
            shifts.append(measure_shift(reference, probe_frame))
            signals.append(
                (carries_signal(probe_frame, bit_depth), signal_spread(probe_frame))
            )
            progress(done, label)
        # Both probes returned normally, so the return runs (FM-88), and
        # before the fit is judged: an empty field still gets the stage back.
        ctx.raise_if_stopped()
        xy.move_to_um(start.x_um, start.y_um)
        away = False
        ctx.wait_s(settle_s)
    except BaseException:
        # A stop, a halt, a fault or a refused move: the stage stays where it
        # is, the exception goes on (FM-88, FM-64), and nothing is caught.
        if away:
            _warn_left(ctx, xy, start)
        raise
    shift_x, shift_y = shifts

    # Before the fit: a probe frame with no light gives a shift of zero, and
    # the fit would blame the stage for it ("parallel shifts"). The return
    # was sent and came back normally; where it landed is not read here
    # (a move that returns is not a move that arrived, FM-167), so the
    # refusal says what was done and not where the stage is.
    for (label, _dx_um, _dy_um), (lit, spread) in zip(probes, signals, strict=True):
        if not lit:
            raise FieldRefused(
                name,
                _dark_probe_reason(label, spread, bit_depth, step_um),
                why=WHY_LEFT,
            )

    fitted = fit(shift_x, shift_y, step_um=step_um, image_shape_px=shape)
    # The second look (m3 §4.4): only where the fit says "parallel shifts"
    # and a probe read zero, for both probes or neither, on the frames in
    # memory. It is believed when it stands out and is a camera's; the re-fit
    # then decides, as for any pair of shifts.
    ratios: tuple[float, float] | None = None
    read_away = False
    if _wants_a_second_look(fitted, (shift_x, shift_y), shape):
        looked = (
            measure_shift_away_from_zero(reference, probe_frames[0]),
            measure_shift_away_from_zero(reference, probe_frames[1]),
        )
        ratios = (looked[0].peak_ratio, looked[1].peak_ratio)
        if _second_look_holds(looked):
            read_away = True
            shift_x, shift_y = looked[0].shift, looked[1].shift
            fitted = fit(shift_x, shift_y, step_um=step_um, image_shape_px=shape)
    if not fitted.trustworthy:
        # Only a refusal reads the readbacks: a fit that is trustworthy is the
        # measurement, whatever a stale readback says (#614).
        still = tuple(
            (label, _distance_um(start, there))
            for (label, _dx_um, _dy_um), there in zip(probes, landed, strict=True)
            if _stood_still(start, there, step_um)
        )
        unusable = _unusable_reason(
            fitted,
            step_um,
            shape,
            reported_um,
            used_fallback,
            tuple(spread for _lit, spread in signals),
            ratios,
            still,
        )
        if still:
            # The stage did not arrive: the frames are not the cause, and another
            # field will not help (FM-222).
            raise PluginRunError(name, unusable)
        raise FieldRefused(name, unusable, why=WHY_NO_SHIFT)
    if ratios is not None and read_away:
        # After the step lines, before the precision line's (m3 §4.4.2 D5).
        assumed.append(sparse_field_line(ratios))
    reasons = precision_reasons(fitted, step_um, shape)
    if reasons:
        better_um = suggested_step_um(fitted.pixel_size_um, shape)
        assumed.append(
            precision_line(step_um, reasons, better_um if better_um > step_um else None)
        )

    after_return = measure_shift(reference, camera.snap())
    progress(3, "return")
    return_error_um: float | None = None
    if read_away:
        # The frame after the return is read by the first look, which finds the camera's
        # own pattern at zero shift on exactly this field, whatever the stage did: a
        # return error of 0 would be a measurement it is not. Unknown beats guessed.
        assumed.append(_BLIND_RETURN_LINE)
    # `>=` as the positive test: a response that is nan goes to the else.
    elif after_return.response >= MIN_RESPONSE:
        (m00, m01), (m10, m11) = fitted.matrix_um_per_px
        return_error_um = math.hypot(
            m00 * after_return.d_col_px + m01 * after_return.d_row_px,
            m10 * after_return.d_col_px + m11 * after_return.d_row_px,
        )
        if return_error_um > max(
            _RETURN_FLOOR_UM, _RETURN_PIXELS * fitted.pixel_size_um
        ):
            assumed.append(
                f"the stage came back {return_error_um:.1f} µm off: its "
                "repeatability limits the scan's stitching"
            )
    else:
        assumed.append(
            "the return could not be checked: the frame after it did not "
            f"correlate ({after_return.response:.2f})"
        )

    return CameraCalibration(
        objective=objective,
        image_shape_px=shape,
        matrix_um_per_px=fitted.matrix_um_per_px,
        pixel_size_um=fitted.pixel_size_um,
        rotation_deg=fitted.rotation_deg,
        mirrored=fitted.mirrored,
        residual_um=fitted.residual_um,
        response=min(shift_x.response, shift_y.response),
        return_error_um=return_error_um,
        step_um=step_um,
        reused_from=None,
        assumed=tuple(assumed),
    )


#: The clock a search reads, a module attribute read at the call and never bound as a
#: default argument, so that a test replaces it (FM-157): ``time.monotonic`` does not
#: go back with the PC's clock.
_SEARCH_CLOCK = time.monotonic
#: What a refusal that quotes ``useq``'s own words keeps of them: line 1 of a text
#: stays under the strip's 160 characters with a plate name typed at length (FM-205).
_USEQ_TEXT_CHARS = 100
#: A move between two fields that the stage read further than ``max(_ARRIVED_UM,
#: _ARRIVED_SHARE * the move)`` from its target did not arrive (FM-167, FM-222).
#: **Assumed**: the demo stage lands within 0.005 µm, and a move of a few mm on a
#: Ti2-E ends within a few µm; 10 µm is a fifth of a 10x frame's pixel row at the
#: least, and two per cent of a ring's chord is far under any field.
_ARRIVED_UM = 10.0
_ARRIVED_SHARE = 0.02


@dataclass(frozen=True, slots=True)
class _WellToSearch:
    """The well a search looks in, by its canonical name, and how far from its centre a frame may lie."""

    well: str
    reach_um: float


def _well_to_search(
    reported_um: float, shape: tuple[int, int], plate: str, well: str
) -> _WellToSearch:
    """The well to search and the reach of a frame in it; raise, with the next action, before anything moves (m3 §32.5).

    Three refusals, in this order, none of which needs the stage: the camera's pixel
    size is what sizes the fields, so one that is not reported (0 means "not measured",
    FM-104) cannot be searched with; the plate must be one ``useq`` knows; and the well
    must be on it. The plate and the well are read the way ``goto-well`` reads them
    (m3 §5.5 D3), so that the two never disagree about a name. ``useq``'s own text is
    taken in the handler and raised outside it, so that nothing keeps its error (FM-98).
    """
    name = CameraCalibrationPlugin.name
    if not _usable(reported_um):
        raise PluginRunError(
            name,
            "the search sizes its fields from the camera's pixel size, which this "
            "camera does not report: measure on one field first (leave search_well out)",
        )
    problem = ""
    found: _WellToSearch | None = None
    try:
        # A well's size and name only, never its place: the layout cannot change
        # either, so the stand's is not read (m3 §35 D8).
        plan = holder_estimate(plate, (0.0, 0.0), "not-turned", mirrored=False)
    except ValueError as exc:
        problem = (
            f"{_cut(str(exc), _USEQ_TEXT_CHARS)}; give a useq plate name "
            "(96-well, greiner-24-well)"
        )
    else:
        try:
            geometry = well_geometry(plan, well)
            found = _WellToSearch(
                geometry.well,
                reach_um(geometry.size_um, half_diagonal_um(reported_um, shape)),
            )
        except ValueError as exc:
            problem = (
                f"{_cut(str(exc), _USEQ_TEXT_CHARS)}; give a well of the {plate} plate"
            )
    if found is None:
        raise PluginRunError(name, problem)
    return found


def _search_step(
    name: str, derived_um: float, explicit_um: float | None
) -> tuple[float, str | None]:
    """The probe a search sends and the line that says it was cut, or a refusal before anything moves (m3 §32.11 D9).

    ``derived_um`` is a quarter of the camera's smaller side, **not** yet cut by
    ``_MAX_STEP_UM``: the search's bound is the lower, and one line says the cap that
    applied. The pure ``step_in_reach`` decides; its text is taken in the handler and
    raised outside it, so that nothing keeps its error (FM-98).
    """
    problem = ""
    try:
        return step_in_reach(derived_um, explicit_um)
    except ValueError as exc:
        problem = str(exc)
    raise PluginRunError(name, problem)


def _warn_if_the_pixel_size_differs(
    ctx: RunContext, reported_um: float, objective: str | None, measured_um: float
) -> None:
    """Warn, once, that the pixel size the camera reports is not the one the calibration measured (the profile's to update).

    It reads the calibration the run keeps and not each measurement: a field a search
    passed over is not the stand's measurement, and its warning blamed the profile
    for a number the search rejected (m3 §32.11 D12). The camera's own size counts
    only when it is a size at all (0 means "not measured", FM-104).
    """
    if _usable(reported_um) and abs(measured_um / reported_um - 1.0) > (
        _PIXEL_SIZE_TOLERANCE
    ):
        ctx.logger.warning(
            "the camera reports %g µm per pixel for %s, measured %g: update "
            "the profile's pixel size",
            reported_um,
            objective if objective is not None else "this stand",
            measured_um,
        )


def _search(
    ctx: RunContext,
    xy: XYStage,
    *,
    well: str,
    reach: float,
    max_fields: int,
    max_s: float,
    settle_s: float,
    attempt: Callable[[Callable[[int, str], None]], CameraCalibration],
) -> CameraCalibration:
    """Try the fields of ``well`` around where the stage is until one calibrates, within the bounds (m3 §32.5).

    The stage's position is taken as the well's centre, which the result says: the
    plate is not read (§32.6). The start is always tried, and a field in progress
    always finishes, so a search ends within ``max_s`` plus one attempt. **Only a
    ``FieldRefused`` goes on to the next field**: a stage that did not arrive, a fault,
    a stop and the layer's own refusal (a soft limit, FM-64) end the run, because no
    other field cures them. A measurement that went through is passed over too, as a
    ``FieldRefused`` the search raises itself, when ``weak_field`` says it is weak: a
    second-look read, X and Y scales further apart than the bound, a return that could
    not be checked (§32.10); a result that none of these touches is kept. **Calibrated
    or not, the search ends where it began** (§32.11 D8), so that a second one, or
    *Calibrate* pressed twice, starts where the first did and not on the field that
    served: the stage comes back, and only when the search ended normally (FM-88). After
    a stop or a fault a WARNING says where the stage is, and no move is sent; a stop
    before the return of a field that calibrated loses that measurement, a stop wins
    (FM-64). A return that did not arrive is a WARNING and does not take the measurement
    away (FM-34). **A first field that reads no light ends the search before any move**
    (D10): the cause is the light or a stage that is not at the well, and no other field
    cures either.

    ``attempt`` is the measurement on the field the stage is on, given a ``progress``
    hook; it is a function so that the loop is tested with no stand. It is not offered to
    the reuse's check (§32.11 D11): ``weak_field`` judges a fresh measurement, and a
    reuse has no return check, so every field of it would be passed over.

    Raises:
        PluginRunError: Nothing calibrates (the text is two lines, the first ends with
            what to do), the first field reads no light, or the stage did not arrive
            where a move sent it.
        StopRequested: The operator stopped it.
    """
    name = CameraCalibrationPlugin.name
    xy.wait()
    origin = xy.position_um()
    if not (math.isfinite(origin.x_um) and math.isfinite(origin.y_um)):
        raise PluginRunError(
            name,
            "the stage read a position that is not a number, so the search cannot "
            "start from it; check the stage (its controller on, nothing else holding it)",
        )
    candidates = candidate_fields((origin.x_um, origin.y_um), reach)
    fields = candidates[:max_fields]
    count = len(fields)
    started = _SEARCH_CLOCK()
    passed: list[tuple[float, float, str]] = []
    here = origin
    calibrated: CameraCalibration | None = None
    timed_out = False
    # The first field read no light: the handler says so, the loop ends, and the error is
    # raised outside the handler (FM-98).
    dark_start = False
    # Whether a move between fields was sent and the stage is not back at the origin.
    away = False

    def come_back() -> None:
        """Bring the stage back to the origin, for a search that calibrated and for one that did not (m3 §32.11 D8).

        The return runs only because the search ended normally (FM-88). ``away`` goes
        down once the move is over: a stop in the settle that follows leaves the stage
        at the origin and has nothing to warn about.
        """
        nonlocal away
        ctx.raise_if_stopped()
        if (here.x_um, here.y_um) != (origin.x_um, origin.y_um):
            back = xy.move_to_um(origin.x_um, origin.y_um)
            away = False
            if not _arrived(back, (origin.x_um, origin.y_um), here):
                # The longest move of the search, and the one the operator counts on: a
                # stage that ignored it is said where it is (FM-167); the failure that
                # follows is the search's, as ever, and a measurement that was made
                # is kept (FM-34).
                _warn_left(ctx, xy, origin)
            ctx.wait_s(settle_s)
        away = False

    try:
        for number, (target_x, target_y) in enumerate(fields, start=1):
            if number > 1 and _SEARCH_CLOCK() - started >= max_s:
                timed_out = True
                break
            ctx.raise_if_stopped()
            progress = _progress_in_field(ctx, number, count)
            if number > 1:
                progress(0, "moving")
                away = True
                here = _move_between_fields(
                    xy, here, (target_x, target_y), number, count, name
                )
                ctx.wait_s(settle_s)
            try:
                measured = attempt(progress)
                # The measurement went through; whether a search keeps it is the
                # search's judgement, on what the measurement returned (m3 §32.10).
                # The seam is the one line the measurement appends only for a second
                # look, and the return's own number: not its locals.
                weak = weak_field(
                    matrix_um_per_px=measured.matrix_um_per_px,
                    read_away=_BLIND_RETURN_LINE in measured.assumed,
                    return_checked=measured.return_error_um is not None,
                )
                if weak is not None:
                    raise FieldRefused(name, weak.reason, why=weak.why)
                calibrated = measured
            except FieldRefused as refused:
                if number == 1 and refused.why == WHY_DARK:
                    # Refused before any probe, so nothing moved (§32.3): the light, and
                    # no other field cures it. No entry, no INFO line, nothing kept.
                    dark_start = True
                    break
                passed.append((here.x_um, here.y_um, refused.why))
                # A field passed over is routine, not a warning: its text is the
                # refusal's own, in full.
                ctx.logger.info(
                    "field %d of %d passed over: %s", number, count, refused.reason
                )
                continue
            break
        if dark_start:
            raise PluginRunError(name, dark_start_reason(well))
        come_back()
    except BaseException:
        # A stop, a halt, a fault or a refused move: the stage stays where it is and
        # the exception goes on (FM-88); the attempt said where its own field began.
        if away:
            _warn_left(ctx, xy, origin)
        raise

    if calibrated is not None:
        tried = (
            *(FieldTried(x_um=x, y_um=y, why=why) for x, y, why in passed),
            FieldTried(x_um=here.x_um, y_um=here.y_um),
        )
        line = (
            f"field search in {well} took the stage's start as the well's centre, "
            f"not read from a plate: field {len(tried)} calibrated, "
            f"{len(passed)} passed over"
        )
        # Through validation, never `model_copy`, which skips it.
        return CameraCalibration.model_validate(
            {
                **calibrated.model_dump(),
                "well": well,
                "fields_tried": [field.model_dump() for field in tried],
                "assumed": [line, *calibrated.assumed],
            }
        )

    stop: SearchStop = "exhausted"
    if timed_out:
        stop = "time"
    elif len(candidates) == 1:
        stop = "no-room"
    elif count < len(candidates):
        stop = "fields"
    raise PluginRunError(
        name,
        failure_reason(
            well,
            [(x - origin.x_um, y - origin.y_um, why) for x, y, why in passed],
            seconds=_SEARCH_CLOCK() - started,
            sentence=stop_sentence(stop, max_fields=max_fields, max_s=max_s),
        ),
    )


def _progress_in_field(
    ctx: RunContext, number: int, count: int
) -> Callable[[int, str], None]:
    """The hook of field ``number`` of ``count``: its three steps follow the three of every field before it.

    The runner shows one bar for the whole search, ``3 * count`` steps long, whose
    label says which field the step belongs to.
    """
    behind = 3 * (number - 1)

    def progress(done: int, label: str) -> None:
        ctx.progress(behind + done, 3 * count, f"field {number} of {count}: {label}")

    return progress


def _arrived(landed: XY, target: tuple[float, float], came_from: XY) -> bool:
    """Whether a move that returned arrived: the readback within ``max(_ARRIVED_UM, _ARRIVED_SHARE * the move)`` of the target (FM-167).

    ``<=`` is the positive test, so that a readback that is not a number is a stage that
    did not arrive.
    """
    move_um = math.hypot(target[0] - came_from.x_um, target[1] - came_from.y_um)
    off_um = math.hypot(landed.x_um - target[0], landed.y_um - target[1])
    return off_um <= max(_ARRIVED_UM, _ARRIVED_SHARE * move_um)


def _move_between_fields(
    xy: XYStage,
    here: XY,
    target: tuple[float, float],
    number: int,
    count: int,
    name: str,
) -> XY:
    """Move to the next field and return where the stage read it was; raise when it did not arrive.

    A move that returns is not a move that arrived (FM-167): a stage that accepts the
    command and goes nowhere reads its old place, and the frames of that field are not
    the cause of whatever follows, so the run ends with the stage's name on it and no
    further field is tried (FM-222). Further than ``max(_ARRIVED_UM, _ARRIVED_SHARE *
    the move)`` from the target; ``not <=`` as the test, so that a readback that is not a
    number is a stage that did not arrive. Two lines, so that the first stays under the
    strip's 160 characters (FM-205) with the next action on the second.
    """
    target_x, target_y = target
    landed = xy.move_to_um(target_x, target_y)
    if not _arrived(landed, target, here):
        raise PluginRunError(
            name,
            f"the stage read ({landed.x_um + 0.0:.0f}, {landed.y_um + 0.0:.0f}) µm after "
            f"a move to field {number} of {count} at "
            f"({target_x + 0.0:.0f}, {target_y + 0.0:.0f}) µm: it did "
            "not arrive, so the field is not the cause.\n"
            "Check the stage (its controller on, nothing else holding it).",
        )
    return landed


def precision_reasons_of(calibration: CameraCalibration) -> tuple[str, ...]:
    """Why ``calibration`` fits poorly, one text per reason; none for a measurement that fits (m3 §30.9).

    The judgement ``_measure_here`` writes as the precision line, made again from the
    result's own numbers by the very function it uses (``precision_reasons``), so
    that the line and the decision to keep the calibration for the stand cannot
    differ. The ``Fit`` is rebuilt with no notes: a calibration that exists is a
    trustworthy fit.
    """
    fitted = Fit(
        matrix_um_per_px=calibration.matrix_um_per_px,
        pixel_size_um=calibration.pixel_size_um,
        rotation_deg=calibration.rotation_deg,
        mirrored=calibration.mirrored,
        residual_um=calibration.residual_um,
        notes=(),
    )
    return precision_reasons(fitted, calibration.step_um, calibration.image_shape_px)


#: The last ``assumed`` line of a measurement that fits poorly: the store is not read
#: and not written, so the calibration kept before, if any, is as it was (86 characters,
#: no angle bracket, FM-205).
_NOT_KEPT_POOR_FIT_LINE = (
    "not kept for the stand: it fits poorly, so the calibration kept before, if any, "
    "stands"
)


def _kept_for_the_stand(
    microscope: Microscope, ctx: RunContext, measured: CameraCalibration
) -> CameraCalibration:
    """``measured``, once kept as the stand's latest calibration at its objective (m3 §30.5).

    A measurement that fits poorly is not offered to the store (#793, m3 §30.9): the
    store keeps the latest record only, so a quick probe of a short step would
    replace a good calibration, and the next ``from_kept`` would be refused as too
    short to check. It is judged first, before any access to the store, from the
    measurement's own numbers (``precision_reasons_of``): the precision line it
    already carries stays first, and a last line says that the calibration kept
    before, if any, stands.

    A failed keep never fails the measurement (FM-34, FM-108): the calibration is the
    run's result, and the stage already moved for it. A WARNING names the store's
    file and the error, and the result says, in its last ``assumed`` line, that a
    ``from_kept`` will not find it. A home the OS cannot name (``Path.home()`` raises
    ``RuntimeError``), a relative ``SMC_STAND_DATA`` (``StandDataError``) and a
    profile with an empty name (the record refuses it) are such failures too.
    """
    name = CameraCalibrationPlugin.name
    reasons = precision_reasons_of(measured)
    if reasons:
        ctx.logger.info(
            "the camera calibration was not kept for the stand: it fits poorly (%s)",
            "; ".join(reasons),
        )
        # Through validation, never `model_copy`, which skips it.
        return CameraCalibration.model_validate(
            {
                **measured.model_dump(),
                "assumed": [*measured.assumed, _NOT_KEPT_POOR_FIT_LINE],
            }
        )
    profile = microscope.profile.microscope.name
    where = "the stand's store"
    try:
        where = kept_path(
            stand_data_root(), name, profile, measured.objective
        ).as_posix()
        keep(
            KeptRecord(
                kind="camera-calibration",
                profile=profile,
                objective=measured.objective,
                measured_utc=datetime.now(timezone.utc).replace(microsecond=0),
                run_doc=ctx.run_doc.as_posix(),
                result=measured.model_dump(mode="json"),
            )
        )
    except (OSError, RuntimeError, ValueError) as exc:
        if isinstance(exc, AtomicWriteError) and exc.kept is not None:
            # Only the rename failed (antivirus holding the record, FM-24): the
            # temporary beside it is nobody's, and would pile up in a shared folder.
            with suppress(OSError):
                exc.kept.unlink()
        why = (exc.strerror if isinstance(exc, OSError) else None) or type(exc).__name__
        if isinstance(exc, StandDataError):
            # The setting named, not the class: the line is read by the operator. The
            # WARNING below keeps the error's own text, with the value as typed.
            why = f"{STAND_DATA_ENV} is a relative path"
        # The OS's words, never the error's own text: an OSError spells its file
        # with repr(), which doubles every backslash of a Windows path (FM-288).
        detail = (
            why if isinstance(exc, OSError) else (str(exc).splitlines() or [why])[0]
        )
        ctx.logger.warning(
            "the camera calibration was not kept for the stand in %s: %s", where, detail
        )
        line = f"not kept for the stand ({why}): a from_kept will not find it"
        # Through validation, never `model_copy`, which skips it.
        return CameraCalibration.model_validate(
            {**measured.model_dump(), "assumed": [*measured.assumed, line]}
        )
    return measured


def _usable(pixel_size_um: float) -> bool:
    """Whether a pixel size can size a move: finite and positive (FM-104).

    Infinity is above 0, and 0 means "not measured": neither is a size.
    """
    return math.isfinite(pixel_size_um) and pixel_size_um > 0.0


def _checked_frame(
    name: str, frame: npt.NDArray[Any], shape: tuple[int, int], bit_depth: int
) -> npt.NDArray[Any]:
    """The reference frame, once it is known that every probe can be judged against it.

    ``measure_shift`` refuses a frame that is not 2-D or holds a value that is
    not finite, but only after the +X probe has moved the stage a quarter field:
    a colour camera's ``(h, w, 3)`` frame, a different region than the camera
    reports, or a ``nan`` is known now, before anything moves. So is a frame
    with no light on it (the light path on the eyepiece, F8): it correlates well
    at a zero shift, and the fit would blame the stage after two moves.
    """
    array = np.asarray(frame)
    if array.shape != shape:
        raise PluginRunError(
            name,
            f"the camera's frame has shape {array.shape} but it reports {shape}; "
            "nothing was moved. Use a monochrome mode and the region the "
            "camera reports",
        )
    if not np.isfinite(array).all():
        raise PluginRunError(
            name,
            "the camera's frame has a value that is not finite; nothing was "
            "moved. Give the camera a mode that returns numbers",
        )
    if not carries_signal(array, bit_depth):
        detail = _spread_detail(signal_spread(array), bit_depth)
        # Both refusals are the field's to a search (it may be the light, which a
        # search cannot tell from the field, and a reference refused before any move
        # costs one snap, m3 §32.3).
        # A frame at full scale is no light path to look for: the remedy is the
        # opposite one (one message, many causes).
        if float(np.median(array)) >= 2.0 ** min(max(bit_depth, 1), 16) - 1.0:
            raise FieldRefused(
                name,
                f"the camera's frame is saturated ({detail}): lower the exposure "
                "or the light; nothing was moved",
                why=WHY_SATURATED,
            )
        raise FieldRefused(
            name,
            f"the camera's frame is dark or flat ({detail}): is the light on and "
            "the light path on the camera? nothing was moved",
            why=WHY_DARK,
        )
    return frame


def _spread_detail(spread: float, bit_depth: int) -> str:
    """What was measured, and the floor, so that a surprise at a stand is a number to report."""
    return (
        f"the 1st to 99th percentile spans {spread:.0f} counts, "
        f"under {signal_floor_counts(bit_depth):g}"
    )


def _dark_probe_reason(
    label: str, spread: float, bit_depth: int, step_um: float
) -> str:
    """Why a probe frame with no light is refused, the stage back at its start: the measurement's and the check's text."""
    return (
        f"the frame after the {label} is dark or flat "
        f"({_spread_detail(spread, bit_depth)}): did the light go off, "
        f"or did the step of {step_um:g} µm leave the lit sample? the "
        "stage was sent back to its start"
    )


def suggested_step_um(pixel_size_um: float, image_shape_px: tuple[int, int]) -> float:
    """A quarter of the smaller side at this pixel size, to two significant figures, at most 2000 µm.

    What a run that fitted poorly says to try next. It is the default step the
    plugin would have chosen had it known the pixel size, so it cannot wrap
    (§4.1), and two figures because the pixel size it comes from is a
    measurement of a poor fit: 969.0 is 970. ``pixel_size_um`` is a measured
    one, finite and positive (the caller has a trustworthy fit).
    """
    quarter_um = DEFAULT_STEP_FRACTION * min(image_shape_px) * pixel_size_um
    digits = 1 - math.floor(math.log10(quarter_um))
    return min(_MAX_STEP_UM, round(quarter_um, digits))


def precision_line(
    step_um: float, reasons: tuple[str, ...], suggested_um: float | None
) -> str:
    """The ``assumed`` line of a probe that fitted poorly, with the step to try instead.

    One line, under the 160 characters the page's strip keeps of the first
    ``assumed`` line (FM-205), and without the suggestion when it is not a
    larger step than the one used: a residual that is large at a quarter of the
    field is not cured by a probe of the same size.
    """
    line = f"step of {step_um:g} µm fits poorly ({'; '.join(reasons)})"
    if suggested_um is not None:
        line += f": run again with step_um={suggested_um:g}"
    return line


def _wants_a_second_look(
    fitted: Fit, first_shifts: tuple[Shift, Shift], shape: tuple[int, int]
) -> bool:
    """Whether the probes are read again away from zero shift (m3 §4.4.2 D3).

    Only where the fit says "parallel shifts" **and** a probe's first shift is the
    camera's own pattern (within 2 px of zero): nothing else is the sparse-field
    failure, so a fit whose only note is "barely correlate", a rigid-camera
    refusal and a trustworthy fit keep their paths. A frame too small to leave a
    peak outside the exclusion is not looked at again (the algorithm would raise
    ``ValueError``): the first refusal stands, with no sentence about a look that
    did not happen.
    """
    return (
        PARALLEL_SHIFTS_NOTE in fitted.notes
        and any(reads_the_fixed_pattern(shift) for shift in first_shifts)
        and min(shape) > 4 * FIXED_PATTERN_EXCLUDE_PX
    )


def _second_look_holds(looked: tuple[AwayShift, AwayShift]) -> bool:
    """Whether the second look is believed: both peaks stand out and are a rigid camera's.

    Two guards that fail independently: the peak ratio (a peak that is the best of
    a crowd is noise) and the shifts' shape (two peaks of the sample's own
    periodicity are not at a right angle and of one length). ``>=`` as the
    positive test, so that a ratio that is not a number is not believed. ``fit``
    judges what comes out as it judges every pair of shifts.
    """
    return all(away.peak_ratio >= MIN_PEAK_RATIO for away in looked) and (
        shifts_of_a_rigid_camera(looked[0].shift, looked[1].shift)
    )


def sparse_field_line(ratios: tuple[float, float]) -> str:
    """The ``assumed`` line of a calibration the second look read (m3 §4.4.2 D5).

    It says why the result was read this way, because the ``response`` of such a
    calibration counts the camera's own pattern too and is no evidence of the
    sample's texture. One line, under the 160 characters the page's strip keeps
    of the first ``assumed`` line (FM-205), the ratios to one decimal.
    """
    return (
        "sparse field: the camera's own pattern won at zero shift, so both "
        "shifts are the strongest peaks away from it "
        f"({_times(ratios)} times the next, {MIN_PEAK_RATIO:g} asked)"
    )


def _times(ratios: tuple[float, float]) -> str:
    """The two peak ratios, to one decimal: ``4.7 and 4.9``."""
    return " and ".join(f"{ratio:.1f}" for ratio in ratios)


def _warn_left(ctx: RunContext, xy: XYStage, start: XY) -> None:
    """Say where the stage was left, reading it in a ``try`` of its own.

    A read that fails must not hide the error that is already on its way: the
    caller re-raises that one, whatever happens here. ``+ 0.0`` turns a ``-0.0``
    (the demo stage reads one at its origin) into ``0.0`` in the message.
    """
    try:
        here = xy.position_um()
    except Exception:
        ctx.logger.warning(
            "the stage is left at an unknown position, not returned to (%.1f, %.1f) µm",
            start.x_um + 0.0,
            start.y_um + 0.0,
        )
        return
    ctx.logger.warning(
        "the stage is left at (%.1f, %.1f) µm, not returned to (%.1f, %.1f) µm",
        here.x_um + 0.0,
        here.y_um + 0.0,
        start.x_um + 0.0,
        start.y_um + 0.0,
    )


def _distance_um(start: XY, there: XY) -> float:
    """How far ``there`` is from ``start`` over both axes, in µm."""
    return math.hypot(there.x_um - start.x_um, there.y_um - start.y_um)


def _stood_still(start: XY, landed: XY, step_um: float) -> bool:
    """Whether a probe move's readback is the start: the move did not arrive (#614, FM-167).

    ``move_to_um`` returns where the stage read it was once the move was done, and
    a move that returns is not a move that arrived: a stage that accepts the
    command and goes nowhere reads its start. Within ``min(_STILL_UM, _STILL_SHARE
    * step_um)`` of it, over both axes. ``<=`` as the positive test, so that a
    readback that is not a number (``nan``; ``inf`` is further than anything) is
    not taken for the start, and the claim is never made on a value that is not one
    (FM-104).
    """
    tolerance_um = min(_STILL_UM, _STILL_SHARE * step_um)
    return _distance_um(start, landed) <= tolerance_um


def _stood_still_line(still: tuple[tuple[str, float], ...]) -> str:
    """What the stage read after the probes that did not arrive, and where to look.

    It names each probe with the distance read from the start, so that a surprise at
    a stand is a number to report. It takes the readback at its word: a stage whose
    position read is stale over a field the frames cannot show (F12's, say) would
    send the operator to the stage for a texture problem, the reverse of FM-222's
    error, and a refusal that the stand shows to be one is the cue to loosen this.
    The causes it names are checks, not a diagnosis. One probe is enough for the
    frames not to be the cause: an axis that goes nowhere gives a zero column and
    parallel shifts whatever the frames hold. No angle bracket: the plate page puts
    the text in a pane that a browser parses as HTML (#625).
    """
    after = " and ".join(
        f"after the {label} ({distance_um:.1f} µm from it)"
        for label, distance_um in still
    )
    moves = "the moves did" if len(still) > 1 else "that move did"
    return (
        f"the stage read its start {after}: {moves} not arrive, so the frames are "
        "not the cause; check the stage (its controller on, nothing else holding it)"
    )


def _unusable_reason(
    fitted: Fit,
    step_um: float,
    shape: tuple[int, int],
    reported_um: float,
    used_fallback: bool,
    probe_spreads: tuple[float, ...] = (),
    away_ratios: tuple[float, float] | None = None,
    stood_still: tuple[tuple[str, float], ...] = (),
) -> str:
    """Why the fit is no good, the step that was tried, and a hint when it may have wrapped.

    When the stage's own readback stayed at the start after a probe (``stood_still``:
    the probe's label and the distance read, #614), the reason leads with that and the
    texture advice goes: ``PARALLEL_SHIFTS_NOTE`` ranks the frames above the stage, and
    the probe frames' spread, the second look's ratios, the wrap hint and the reuse
    sentence are all about the frames or the step. The fit's other notes stay after the
    stage's line (a featureless field is a fact of its own), then the step. Readbacks
    that left the start change nothing: the reason is what it was.

    Parallel shifts name the frames first (``PARALLEL_SHIFTS_NOTE``), and the
    message gives the contrast of the probe frames, the 1st to 99th percentile
    spread in counts: the number to bring back from a stand, which tells a
    frame with a little light from one with a lot, since the percentiles of a
    still background (dust, shading) read as contrast the sample does not have
    (F12, #545). When the second look ran (``away_ratios``, the two peaks' ratios;
    ``None`` when it did not), the message says what it saw, so that a field it
    could not read is a number to bring back as well (m3 §4.4.2 D5).

    A refusal for texture ends with the way out that needs none: the calibration
    of an earlier run at this objective can be reused, and nothing moves (D6).
    The tool reads no other document, so the sentence is conditional and names a
    placeholder, not a path it does not hold. The placeholder has no angle
    brackets: the plate page puts this text in a ``Str`` pane, which a browser
    parses as HTML, and ``<its run document>`` vanished there as a tag (#625,
    read in Chromium, Panel 1.11.0).
    """
    if stood_still:
        others = tuple(note for note in fitted.notes if note != PARALLEL_SHIFTS_NOTE)
        return "; ".join(
            (_stood_still_line(stood_still), *others, f"step {step_um:g} µm")
        )
    reason = "; ".join(fitted.notes)
    if PARALLEL_SHIFTS_NOTE in fitted.notes and probe_spreads:
        shown = " and ".join(f"{spread:.0f}" for spread in probe_spreads)
        reason += f"; the probe frames span {shown} counts (1st to 99th percentile)"
    if away_ratios is not None:
        reason += (
            "; away from the camera's own pattern the best peaks are "
            f"{_times(away_ratios)} times the next ({MIN_PEAK_RATIO:g} asked)"
        )
    reason += f"; step {step_um:g} µm"
    wide = _usable(reported_um) and step_um / reported_um >= _WRAP_FRACTION * min(shape)
    if used_fallback or wide:
        reason += "; a step over 40 % of the field may wrap: give a smaller step_um"
    if PARALLEL_SHIFTS_NOTE in fitted.notes or BARELY_CORRELATE_NOTE in fitted.notes:
        reason += (
            "; if this camera was calibrated at this objective before, reuse "
            "that calibration with from_run_doc=PATH_TO_ITS_RUN_DOCUMENT (nothing moves)"
        )
    return reason


#: The time a record cannot give: a text, like every time of this reader, never a guess.
UNKNOWN_TIME = "at an unknown time"
#: The line a reuse adds to ``assumed``, written by ``_reuse`` and read back by
#: ``measured_of_a_reuse`` from the same two pieces, so that the wording cannot change on one side.
_REUSE_LINE = "camera calibration reused from {where}, measured {when}"
_REUSE_LINE_PATTERN = re.compile(
    r"^camera calibration reused from .*, measured "
    rf"(?P<when>\d{{4}}-\d{{2}}-\d{{2}}T\S+|{UNKNOWN_TIME})$"
)


@dataclass(frozen=True, slots=True)
class DatedCalibration:
    """A calibration read from another run document, with when it was measured and when it was reused (#735).

    ``measured`` is the time of the measurement: the record's ``finished_utc`` to the
    second for a measurement, and for a reuse (``calibration.reused_from`` is set) the
    time its first ``reused from …, measured …`` line carries, however many reuses
    came between. ``at an unknown time`` when the record cannot say. ``reused`` is
    ``None`` for a measurement and, for a reuse, the time of the copy (the record's
    ``finished_utc`` to the second, or ``at an unknown time``).
    """

    calibration: CameraCalibration
    measured: str
    reused: str | None


def calibration_dated(
    stage: str, path: Path, *, profile: str, dry_run: bool
) -> DatedCalibration:
    """The calibration another run document holds, when it was measured and, for a reuse, when it was reused; the objective and frame are the caller's to check.

    The first half of reusing one, public because ``objective-offsets`` (m3
    §20) loads one calibration per objective it turns to, by the same rule: the
    runner's own ``unusable`` decides whether the other document's stage can be
    used (not ``done``, another profile, a dry run read by a real one), and the
    record's result is validated, never trusted. Each refusal is a
    ``PluginRunError`` of ``stage``, the plugin whose run it is. ``path`` is
    named as typed, spelt with forward slashes by ``as_posix()`` (FM-24) and
    never resolved (FM-50: an absolute one names a user's folder).

    **A reuse is dated by what it copied** (F15, #735). The runner stamps a reuse's
    record with the time of the copy, and the calibration drifts with the stand's
    days (+0.9° in two weeks at the Ti2-E): its age is the measurement's. The
    measurement's time is the first reuse line of ``assumed``, because every reuse
    appends its own after the source's lines, and ``_reuse`` writes the
    measurement's time on it, so a chain keeps it; a line written before #735 names
    the source record's own time, which is right at the first step and the reason
    the first line is the one read. A reuse with no line that reads (a hand-edited
    record, FM-125) is ``at an unknown time``, never the copy's: unknown beats guessed.

    Raises:
        PluginRunError: The document cannot be read, holds no usable
            ``camera-calibration``, or its result is not one this smc reads.
    """
    name = CameraCalibrationPlugin.name
    where = path.as_posix()
    problem: str | None = None
    try:
        other = RunDocument.load(path)
    except RunDocumentError as exc:
        problem = f"{where}: {exc.reason}"
    if problem is not None:
        # Raised outside the handler: nothing here keeps the load's error.
        raise PluginRunError(stage, problem)

    reason = other.unusable(name, profile=profile, dry_run=dry_run)
    record = other.provider(name)
    if reason is not None or record is None or record.result is None:
        raise PluginRunError(stage, f"in {where}: {reason or 'it holds no result'}")
    try:
        found = CameraCalibration.model_validate(record.result)
    except ValidationError:
        problem = (
            f"the result in {where} is not one this smc reads; run "
            f"camera-calibration again there"
        )
    if problem is not None:
        raise PluginRunError(stage, problem)
    finished = (
        record.finished_utc.isoformat(timespec="seconds")
        if record.finished_utc is not None
        else UNKNOWN_TIME
    )
    if found.reused_from is None:
        return DatedCalibration(found, finished, None)
    return DatedCalibration(found, measured_of_a_reuse(found.assumed), finished)


def measured_of_a_reuse(assumed: tuple[str, ...]) -> str:
    """The time of the first reuse line of ``assumed`` that carries a time, or ``at an unknown time``.

    Public because the page reads the run document's own calibration with no other
    document in the way, and that one can be a reuse too (#735).
    """
    for line in assumed:
        matched = _REUSE_LINE_PATTERN.match(line)
        if matched is None:
            continue
        when = matched.group("when")
        if when == UNKNOWN_TIME:
            return when
        try:
            datetime.fromisoformat(when)
        except ValueError:
            return UNKNOWN_TIME
        return when
    return UNKNOWN_TIME


def calibration_from(
    stage: str, path: Path, *, profile: str, dry_run: bool
) -> tuple[CameraCalibration, str]:
    """The calibration another run document holds, and when it was measured: ``calibration_dated`` without the time of a reuse (m3 §20.3).

    Kept with the two values the design fixed for the readers that need no more
    (``plate-check``); a reuse's ``measured`` is the measurement's time, not the copy's.

    Raises:
        PluginRunError: As ``calibration_dated``.
    """
    dated = calibration_dated(stage, path, profile=profile, dry_run=dry_run)
    return dated.calibration, dated.measured


def _reuse(
    microscope: Microscope,
    path: Path,
    ctx: RunContext,
    objective: str | None,
    shape: tuple[int, int],
) -> CameraCalibration:
    """The calibration of another run document, if it is of this stand as it is now.

    Nothing moves, so a dry run may reuse. The runner's own rule decides
    whether the other document's stage is usable (``unusable``: not ``done``, another
    profile, a dry run read by a real one), then the objective in place and the
    frame shape must be the ones it was measured with: a calibration of another
    objective or binning is silently wrong, not merely stale. ``path`` goes into
    the result as typed, spelt with forward slashes by ``as_posix()`` (FM-24) and
    never resolved (FM-50: an absolute one names a user's folder).
    """
    name = CameraCalibrationPlugin.name
    where = path.as_posix()
    dated = calibration_dated(
        name,
        path,
        profile=microscope.profile.microscope.name,
        dry_run=ctx.dry_run,
    )
    found = dated.calibration
    if objective is not None and found.objective != objective:
        was = found.objective if found.objective is not None else "an unknown objective"
        raise PluginRunError(
            name,
            f"the calibration in {where} is of {was}, the objective in place "
            f"is {objective}; put {was} in place or run camera-calibration "
            f"with {objective}",
        )
    if found.image_shape_px != shape:
        raise PluginRunError(
            name,
            f"the calibration in {where} is of a frame of {found.image_shape_px}, "
            f"the camera gives {shape} (binning or the region changed); run "
            f"camera-calibration again with this camera setting",
        )
    line = _REUSE_LINE.format(where=where, when=dated.measured)
    # Through validation, never `model_copy`, which skips it.
    return CameraCalibration.model_validate(
        {
            **found.model_dump(),
            "reused_from": where,
            "return_error_um": None,
            "assumed": [*_of_the_measurement(found, dated.measured), line],
        }
    )


def _measured_on(measured: str) -> str:
    """The date of a measurement's time, or ``at an unknown time`` when the record could not say.

    ``measured`` is what ``_REUSE_LINE`` carries: an ISO time to the second, or
    ``UNKNOWN_TIME``. The date is the UTC one, as every date of a kept record's refusals is.
    """
    try:
        return datetime.fromisoformat(measured).date().isoformat()
    except ValueError:
        return UNKNOWN_TIME


def _of_the_measurement(found: CameraCalibration, measured: str) -> list[str]:
    """The lines of the calibration being reused, each said to be the measurement's and not this run's (#1048).

    A reuse's ``assumed`` is what the measurement wrote, then the reuse's own two lines
    (``_REUSE_LINE`` and the check's). Unlabelled, the first lines read as this run's: on
    2026-12-15 in B3 a Ti2-E result said ``field search in C3 took the stage's start as the
    well's centre`` and ``the return could not be checked``, both of the measurement of
    2026-12-07, and the write-up took them for a stage standing in the wrong well. Each is
    ``measured <date>: <line>``; ``well`` and ``fields_tried`` stay the measurement's (m3
    §32.4: the record describes the measurement), and one more line says so when it has them.

    A calibration that is itself a reuse (``reused_from`` set) is given back as it is: its
    lines were labelled when it was made, and its reuse lines must stay unlabelled for
    ``measured_of_a_reuse`` to read them.
    """
    if found.reused_from is not None:
        return list(found.assumed)
    on = _measured_on(measured)
    lines = [f"measured {on}: {line}" for line in found.assumed]
    if found.well is not None:
        lines.append(
            f"measured {on}: well {found.well} and fields_tried are of that "
            "measurement; this run searched no field"
        )
    return lines


#: A kept record dated this far after the PC's clock is refused: a clock set back,
#: or a record copied from a PC whose clock ran ahead (m3 §30.5 step 3).
_FUTURE_TOLERANCE_S = 60.0
#: A ``<reason>`` of a kept record that cannot be read is cut to this many
#: characters in the refusal, so that the text stays under the strip's 160 with the
#: Ti2-E's longest label (FM-205); the WARNING carries it whole.
_KEPT_REASON_CHARS = 60
#: The line a dry run's reuse of the kept calibration carries in place of the check's.
_NOT_CHECKED_LINE = "not checked on the plate: a dry run moves nothing"


def _reuse_kept(
    microscope: Microscope,
    params: CameraCalibrationParams,
    ctx: RunContext,
    objective: str | None,
    shape: tuple[int, int],
) -> CameraCalibration:
    """The stand's kept calibration at this objective, once it is young enough and a check on the plate says it still holds (m3 §30.5).

    ADR-0012 reuses a measurement of the stand by default, and a camera that was
    turned by 0.9° between two sessions (#737) would put every position of the
    morning's list off the cells: so the kept calibration is refused past the
    profile's age, and checked with two probes of its own step and a return. The
    check compares the **matrix** the two probes give with the kept one (turn,
    scale, mirror), not each probe's error, which a sparse field pulls by half a
    percent (§30.1); each probe's peak is looked for in a window around where the
    kept calibration puts it, so that two cells over the camera's own pattern
    suffice. The kept calibration, not the check's matrix, is the result: it was
    measured on a field an expert chose, and the check says only that it holds.

    Every refusal ends with one next action. A dry run refuses as a real run does
    for nothing kept, the age or the shape, and skips only the check, saying so.
    """
    name = CameraCalibrationPlugin.name
    profile = microscope.profile.microscope.name
    limits = microscope.profile.kept
    at = objective if objective is not None else "no objective"
    label = kept_label(name, profile, objective)

    # 1. The record, read and validated; the reason is raised outside the handler.
    problem: str | None = None
    record: KeptRecord | None = None
    root: Path | None = None
    # A service whose account has no home folder (Path.home() raises) and no
    # SMC_STAND_DATA has no store: a refusal that names the setting, not a fault. So
    # has a relative one (#793), a different folder for each process.
    relative: StandDataError | None = None
    try:
        root = stand_data_root()
    except StandDataError as exc:  # before RuntimeError, which it is
        relative = exc
    except RuntimeError:
        pass
    if relative is not None:
        # The refusal cuts the value to the strip's width (FM-205); the WARNING has it whole.
        ctx.logger.warning("the stand's store cannot be used: %s", relative)
        raise PluginRunError(
            name,
            f'the stand\'s store is the relative path "{_cut(relative.value, 40)}": '
            "set SMC_STAND_DATA to a full path and run again",
        )
    if root is None:
        raise PluginRunError(
            name,
            "the stand's store has no folder (this account has no home folder): "
            "set SMC_STAND_DATA to the stand's store and run again",
        )
    try:
        record = read_kept(name, profile=profile, objective=objective, root=root)
    except KeptError as exc:
        problem = exc.reason
    if record is None and problem is None:
        # The file looked at, for the expert who measured one and is told it is not
        # there: two accounts, two stores (docs/ui/service.md).
        ctx.logger.warning(
            "no kept calibration at %s",
            kept_path(root, name, profile, objective).as_posix(),
        )
        raise PluginRunError(
            name,
            f"no camera calibration is kept for {profile} at {at}: an expert runs "
            "camera-calibration there, on a field with cells",
        )
    kept: CameraCalibration | None = None
    if record is not None:
        try:
            kept = CameraCalibration.model_validate(record.result)
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(part) for part in first["loc"]) or "result"
            problem = f"its result: {where}: {first['msg']}"
    if kept is not None and kept.objective != objective:
        problem = f"its result is of {kept.objective or 'no objective'}"
    elif kept is not None and kept.step_um > _MAX_STEP_UM:
        # A hand-edited step would be sent as an absolute move no jog guard covers
        # (FM-121): a measurement never keeps one over the largest probe.
        problem = f"its step of {kept.step_um:g} µm is over {_MAX_STEP_UM:g} µm"
    elif kept is not None:
        # A hand-edited matrix that maps no move to a shift: judged here, before
        # anything moves and in a dry run too, and not as a probe "too short" (#793).
        problem = _matrix_problem(kept)
    if problem is not None or kept is None or record is None:
        reason = problem or "it holds no result"
        ctx.logger.warning("the kept calibration %s cannot be read: %s", label, reason)
        raise PluginRunError(
            name,
            f"the kept calibration at {at} cannot be read "
            f"({_cut(reason, _KEPT_REASON_CHARS)}): an expert redoes it",
        )

    # 2. The frame shape: a calibration of another binning is silently wrong.
    if kept.image_shape_px != shape:
        (kept_h, kept_w), (h, w) = kept.image_shape_px, shape
        raise PluginRunError(
            name,
            f"the kept calibration at {at} is of a {kept_h} x {kept_w} frame, the "
            f"camera gives {h} x {w}: an expert redoes it at this binning",
        )

    # 3. The age, against this PC's clock.
    date = record.measured_utc.date().isoformat()
    age_s = (datetime.now(timezone.utc) - record.measured_utc).total_seconds()
    if age_s < -_FUTURE_TOLERANCE_S:
        raise PluginRunError(
            name,
            f"the kept calibration at {at} is dated {date}, after this PC's clock: "
            "an expert redoes it",
        )
    max_age_days = limits.camera_calibration_max_age_days
    age_days = age_s / 86400.0
    if age_days > max_age_days:
        raise PluginRunError(
            name,
            f"the kept calibration at {at} was measured {date}, {age_days:.1f} days "
            f"ago, over the {max_age_days:g} days the profile allows: an expert "
            "redoes it",
        )

    measured = record.measured_utc.isoformat(timespec="seconds")
    reuse_line = _REUSE_LINE.format(where=label, when=measured)
    # 4. A dry run moves nothing: the kept calibration, unchecked, and said so.
    if ctx.dry_run:
        return _kept_result(
            kept, label, (reuse_line, _NOT_CHECKED_LINE), measured=measured
        )

    # 5 and 6. The check on the plate, then its judgement.
    turn_deg, scale_pct = _check_on_the_plate(microscope, params, ctx, kept, date, at)
    max_turn = limits.camera_calibration_max_turn_deg
    max_scale = limits.camera_calibration_max_scale_pct
    checked = (
        f"checked on the plate: turned {turn_deg:+.2f}°, pixel size "
        f"{scale_pct:+.2f} % since measured ({max_turn:g}° and {max_scale:g} % allowed)"
    )
    # 7. The kept calibration, with the date of its measurement (#735).
    return _kept_result(kept, label, (reuse_line, checked), measured=measured)


def _matrix_problem(kept: CameraCalibration) -> str | None:
    """Why the kept matrix cannot be used to check the camera, or ``None`` when it can (m3 §30.5 step 1).

    Judged by calling ``expected_shift_px`` on it, not by a second copy of its
    floor: a hand-edited record whose determinant is not over ``fit``'s minimum
    maps no move to a shift. #791 let the check turn that ``ValueError`` into a
    shift of ``(0, 0)``, and the refusal read "probes 0 px, too short ... a longer
    step_um", which a longer step cannot cure.
    """
    try:
        expected_shift_px(kept.matrix_um_per_px, 0.0, 0.0)
    except ValueError:
        (m00, m01), (m10, m11) = kept.matrix_um_per_px
        # `+ 0.0` turns a determinant of -0.0 into 0.0: "-0" would read as a sign.
        determinant = m00 * m11 - m01 * m10 + 0.0
        return f"its matrix cannot be inverted, determinant {determinant:.3g}"
    return None


def _check_on_the_plate(
    microscope: Microscope,
    params: CameraCalibrationParams,
    ctx: RunContext,
    kept: CameraCalibration,
    date: str,
    at: str,
) -> tuple[float, float]:
    """Two probes of the kept step and a return, and the turn and scale they read; raise when the camera changed.

    The loop is the measurement's (FM-85, FM-88, FM-64): the stage waited for
    before its start is read, the reference judged before anything moves, a stop
    or a fault leaves the stage where it is with a WARNING, and the return runs
    before anything is judged. Returns ``(turn_deg, scale_pct)`` within the
    profile's limits. ``kept``'s matrix can be inverted: step 1 of ``_reuse_kept``
    judged it (``_matrix_problem``), so it is not caught here.

    Raises:
        PluginRunError: The kept step is too short to check, a probe frame is
            dark, the field cannot be read, the image moved out of the window, the
            shifts are no rigid camera's, or the camera turned, rescaled or
            mirrored beyond the profile's limits.
        StopRequested: The operator stopped it; the stage is where it was.
    """
    name = CameraCalibrationPlugin.name
    limits = microscope.profile.kept
    xy = microscope.require(XYStage)
    camera = microscope.require(Camera)
    bit_depth = int(camera.bit_depth())
    step_um = kept.step_um
    shape = kept.image_shape_px
    probes = (("+X check", step_um, 0.0), ("+Y check", 0.0, step_um))
    # Where the kept calibration puts the content, known before anything moves: a
    # probe too short for a window that clears the camera's own pattern at zero
    # shift is refused here, not after a move (the algorithm would raise there).
    # The matrix was judged by ``_reuse_kept``'s step 1 (``_matrix_problem``), so it
    # inverts here; a ``ValueError`` would be a bug, not a probe "too short" (#793).
    expected = [
        expected_shift_px(kept.matrix_um_per_px, dx_um, dy_um)
        for _label, dx_um, dy_um in probes
    ]
    if (
        any(
            not math.hypot(*shift) - check_window_px(shift) > FIXED_PATTERN_EXCLUDE_PX
            for shift in expected
        )
        or not min(shape) > 4 * FIXED_PATTERN_EXCLUDE_PX
    ):
        short_px = min(math.hypot(*shift) for shift in expected)
        raise PluginRunError(
            name,
            f"the kept calibration at {at} probes {short_px:.0f} px, too short to "
            "check against the camera's own pattern: an expert redoes it with a "
            "longer step_um",
        )

    settle_s = params.settle_ms / 1000.0
    xy.wait()
    start = xy.position_um()
    reference = _checked_frame(name, camera.snap(), shape, bit_depth)
    nears: list[AwayShift] = []
    frames: list[npt.NDArray[Any]] = []
    signals: list[tuple[bool, float]] = []
    # Where the stage read it was after each probe: a refusal of the field compares
    # them with the start, as the measurement's does (#614, FM-222).
    landed: list[XY] = []
    away = False
    try:
        for done, ((label, dx_um, dy_um), shift) in enumerate(
            zip(probes, expected, strict=True), start=1
        ):
            ctx.raise_if_stopped()
            away = True
            landed.append(xy.move_to_um(start.x_um + dx_um, start.y_um + dy_um))
            ctx.wait_s(settle_s)
            frame = camera.snap()
            frames.append(frame)
            nears.append(
                measure_shift_near(
                    reference, frame, shift, radius_px=check_window_px(shift)
                )
            )
            signals.append((carries_signal(frame, bit_depth), signal_spread(frame)))
            ctx.progress(done, 3, label)
        ctx.raise_if_stopped()
        xy.move_to_um(start.x_um, start.y_um)
        away = False
        ctx.wait_s(settle_s)
        ctx.progress(3, 3, "return")
    except BaseException:
        if away:
            _warn_left(ctx, xy, start)
        raise

    for (label, _dx_um, _dy_um), (lit, spread) in zip(probes, signals, strict=True):
        if not lit:
            raise PluginRunError(
                name, _dark_probe_reason(label, spread, bit_depth, step_um)
            )

    # A stage that accepted a probe and went nowhere gives frames that did not move:
    # a refusal of the field, or of the shifts, then says first what the stage's own
    # readback says, as the measurement's does (#614, FM-222). Only a refusal reads
    # them: a check that holds is a stage that moved, whatever a stale readback says.
    still = tuple(
        (label, _distance_um(start, there))
        for (label, _dx_um, _dy_um), there in zip(probes, landed, strict=True)
        if _stood_still(start, there, step_um)
    )
    if still and not all(near.peak_ratio >= MIN_PEAK_RATIO for near in nears):
        raise PluginRunError(name, _stood_still_line(still))

    # A probe whose peak does not stand out of the rest: a camera that moved the
    # image out of the window, or a field the check cannot read.
    if not all(near.peak_ratio >= MIN_PEAK_RATIO for near in nears):
        for near, frame, shift in zip(nears, frames, expected, strict=True):
            if near.peak_ratio >= MIN_PEAK_RATIO:
                continue
            look = measure_shift_away_from_zero(reference, frame)
            off_col = look.shift.d_col_px - shift[0]
            off_row = look.shift.d_row_px - shift[1]
            outside = max(abs(off_col), abs(off_row)) > check_window_px(shift)
            if look.peak_ratio >= MIN_PEAK_RATIO and outside:
                raise PluginRunError(
                    name,
                    f"the image moved {math.hypot(off_col, off_row):.0f} px from "
                    f"where the kept calibration of {date} puts it: the camera was "
                    "turned or changed; an expert redoes it",
                )
        ratio_x, ratio_y = (near.peak_ratio for near in nears)
        raise PluginRunError(
            name,
            f"the check could not read this field (its peaks stand {ratio_x:.1f} and "
            f"{ratio_y:.1f} times the next, {MIN_PEAK_RATIO:g} asked): move to a "
            "field with cells and run again",
        )

    near_x, near_y = nears
    fitted = fit(near_x.shift, near_y.shift, step_um=step_um, image_shape_px=shape)
    # "Barely correlate" is not a refusal here: the window and its ratio judged
    # each peak, and two cells over a still background correlate poorly overall.
    if any(note != BARELY_CORRELATE_NOTE for note in fitted.notes):
        raise PluginRunError(
            name,
            _stood_still_line(still)
            if still
            else (
                "the check's shifts do not fit a rigid camera (did each axis move "
                "its full command?): an expert checks the stage"
            ),
        )
    found = drift(kept.rotation_deg, kept.pixel_size_um, kept.mirrored, fitted)
    if found.mirrored_changed:
        raise PluginRunError(
            name,
            f"the camera's image is mirrored against the kept calibration of {date}: "
            "an expert redoes it",
        )
    max_turn = limits.camera_calibration_max_turn_deg
    max_scale = limits.camera_calibration_max_scale_pct
    # `not <=`, so that a turn or a scale that is not a number is a refusal.
    if not (abs(found.turn_deg) <= max_turn and abs(found.scale_pct) <= max_scale):
        raise PluginRunError(
            name,
            f"the camera turned {found.turn_deg:+.2f}° and its pixel size changed "
            f"{found.scale_pct:+.2f} % since the kept calibration of {date} "
            f"({max_turn:g}° and {max_scale:g} % allowed): an expert redoes it",
        )
    return found.turn_deg, found.scale_pct


def _kept_result(
    kept: CameraCalibration, label: str, lines: tuple[str, ...], *, measured: str
) -> CameraCalibration:
    """The kept calibration as this run's result: reused from ``label``, its lines after the kept ones, which are labelled as the measurement's.

    The reuse line comes first among the new ones, with the measurement's time
    (``measured``, an ISO time to the second), so that ``measured_of_a_reuse`` reads it and
    a later ``from_run_doc`` of this run keeps the measurement's date (#735). The kept
    ones are the measurement's and say so (``_of_the_measurement``, #1048). Through
    validation, never ``model_copy``.
    """
    return CameraCalibration.model_validate(
        {
            **kept.model_dump(),
            "reused_from": label,
            "return_error_um": None,
            "assumed": [*_of_the_measurement(kept, measured), *lines],
        }
    )


def _cut(text: str, limit: int) -> str:
    """``text`` cut to ``limit`` characters, the last one ``…`` when it was longer."""
    return text if len(text) <= limit else text[: limit - 1] + "…"
