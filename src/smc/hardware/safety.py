"""Safety guards and the executor every hardware call goes through (design §7).

The guards live in the layer, not in the tools, so a tool cannot opt out of
them (CLAUDE.md, architecture rules):

* **Jog guard.** A relative XY move larger than ``max_jog_um``, or a
  relative Z move larger than ``max_z_jog_um``, is refused unless the call
  site passes ``force=True``. A mistyped relative move (``1000`` for ``100``)
  is the classic way to drive a stage out of the well or into the plate
  holder, and a mistyped focus jog drives the objective into the sample; an
  absolute move is not guarded, because crossing a plate is legitimate
  travel. The two limits are separate: a Z jog that is a long way for a
  focus drive is nothing for a stage. ``force=True`` unlocks the jog guard
  only; the soft limits below still bound a forced jog.
* **Soft limits.** A target outside the profile's travel range is refused
  and cannot be forced: the limits describe where the objective or the
  holder would collide, and no tool knows better at run time. No limits
  configured means no check, not a default range.
* **The frame of Z** (m4 §15). A focus drive that declares its frame in
  doubt (the Zeiss before its first objective turn after a power-on) reads Z
  6 mm away from the frame its limits are written in: while it does, an
  absolute Z move is refused, the Z soft limits are not in force, and a Z jog
  beyond its limit cannot be forced.
* **Non-finite targets** (``nan``, ``inf``) are refused whatever the limits:
  ``nan`` compares false against every bound and would otherwise slip
  through each check and reach the stage driver.
* **The autofocus offset** (m2 §3.8) has the same guards in its own units,
  with one difference: with no ``max_autofocus_offset_jog`` in the profile,
  every non-zero relative change needs ``force=True``. A Z jog limit can be
  assumed in µm; nobody can assume one for a unit the stand defines.

``Executor`` runs every action (a mutation, an acquisition) under the
microscope's one re-entrant lock and implements dry-run. In dry-run,
mutations are logged and skipped, but *reads still reach the hardware*: a
dry-run session shows the real stage position and never moves it.

* **No action while something moves** (design §13). An action holds the
  lock from its first check to its readback, including the wait of a move,
  so only the thread inside it sends commands and waits for them. Reads
  (``wait()`` included), stops and closing a shutter never take the lock:
  MMCore, not smc, keeps concurrent calls to one device safe (measured,
  §13). There is no ``wait=False``: a motion outlives its action only when
  the action gave up on it, and then it refuses every action until the
  device reports idle, a stop gets through, or the operator resumes.

This module is pure: it imports no Micro-Manager code.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Generic, Literal, TypeVar

from smc.hardware.errors import (
    DeviceTimeoutError,
    HardwareError,
    MicroscopeBusyError,
    MicroscopeHaltedError,
    MotionInProgressError,
    MotionStoppedError,
    SafetyRefusedError,
    StopNote,
    StopOutcome,
    StopRefusedError,
    note_stop,
)

__all__ = [
    "DEFAULT_MAX_Z_JOG_UM",
    "LINE_DIGITS",
    "MAX_SEGMENTS",
    "MAX_Z_LANDING_WAIT_S",
    "MIN_SEGMENT_CAP_UM",
    "POLL_INTERVAL_S",
    "SEGMENT_END_TOLERANCE_UM",
    "Executor",
    "Landing",
    "Motion",
    "SafeCall",
    "Safety",
    "SegmentPlan",
    "Step",
    "StopLink",
    "ZFrame",
    "line_coords_um",
    "segment_cap_below_floor",
    "segment_targets_um",
    "segment_without_refusal",
    "z_landing_wait_refusal",
]

T = TypeVar("T")

#: The Z jog limit used when a profile sets none. It is a guess, not a
#: measurement: no travel range or objective tells a sensible focus jog, so
#: the guard says whenever it shows that the number is assumed (design §12).
DEFAULT_MAX_Z_JOG_UM = 100.0

#: How far a segment's readback may lie from its target before the next
#: segment is sent (m2 §11.12 D3). Chosen: ten times the Ti2-E's largest
#: landing error (0.1 µm XY, 0.08 µm Z, session 2, #334).
SEGMENT_END_TOLERANCE_UM = 1.0

#: The longest wait for a Z move's end read the profile may ask for (m2 §16 D2).
#: Chosen: twice the longest late return of Ti2-E session 8 (40-60 s); the wait
#: holds the microscope lock.
MAX_Z_LANDING_WAIT_S = 120.0

#: The most segments one move may have (m2 §11.12.8 D6). Chosen, not measured:
#: 4.5 times the Ti2-E's largest plan (44 Z segments), and at 40 to 80 s of calls
#: long, but still a move whose every segment logs a line and not a stand that
#: looks hung. A plan beyond it is refused before any list is built.
MAX_SEGMENTS = 200

#: The least a segment cap may be (m2 §11.12.8 D7): every segment of ``n >= 2``
#: equal ones is longer than ``cap / 2``, so a cap of twice the landing tolerance
#: leaves every segment longer than the tolerance, and the landing check (D3) can
#: fire on a segment that never moved. Derived, not chosen.
MIN_SEGMENT_CAP_UM = 2 * SEGMENT_END_TOLERANCE_UM


def segment_cap_below_floor(key: str, cap: float) -> str:
    """Why a segment cap under ``MIN_SEGMENT_CAP_UM`` is refused (m2 §11.12.8 D7).

    One text for the profile's validator and for ``Safety``, which code may
    build directly. ``cap`` is written as given (``0.005``, ``1.0``): the
    operator finds that number in their file.
    """
    return (
        f"{key} must be at least {MIN_SEGMENT_CAP_UM:g} µm, got {cap}: a segment no "
        f"longer than the {SEGMENT_END_TOLERANCE_UM:g} µm landing tolerance reads as "
        f"landed even if it never moved, so the check that bounds a stop (m2 §11.12 "
        f"D3) could not fire; raise {key}, or remove it"
    )


def segment_without_refusal(key: str, role: str) -> str:
    """Why a segment key is refused without its role's declared refusal (m2 §11.12.3).

    One text for the profile's validator and for ``Safety``, which code may
    build directly.
    """
    return (
        f"{key} cuts a move on a stand that refuses its stop, but stop_refused_by "
        f"does not name {role}, so a stop already ends its moves: remove {key}, or "
        f"declare the refusal the stand showed"
    )


def z_landing_wait_refusal(value: float) -> str | None:
    """Why ``[safety] z_landing_wait_s`` may not be ``value``, or ``None`` when it may (m2 §16 D2).

    One text for the profile's validator and for ``Safety``, which code may
    build directly. The wait holds the microscope lock, so ``inf`` would hold
    every other action for ever and ``nan`` would never end; a value is
    refused, never clamped.
    """
    if isinstance(value, bool):
        return f"z_landing_wait_s must be a number, not a boolean (got {value})"
    if not math.isfinite(value) or value <= 0 or value > MAX_Z_LANDING_WAIT_S:
        return (
            f"z_landing_wait_s must be a finite number of seconds above 0 and at "
            f"most {MAX_Z_LANDING_WAIT_S:g}, got {value}: the wait holds the "
            f"microscope lock; leave it out to read a move's end once"
        )
    return None


def segment_targets_um(
    start: tuple[float, ...],
    target: tuple[float, ...],
    max_segment_um: float,
    *,
    key: str = "max_segment_um",
) -> tuple[tuple[float, ...], ...]:
    """The end of each segment of a straight move, the last being ``target`` itself (D2).

    ``n = ceil(d / max_segment_um)`` equal segments along the line, ``d`` the
    Euclidean distance (``|dz|`` for one coordinate). The last end is the
    move's own target as given, never recomputed: ``start + (target - start)``
    in floating point may miss it by a rounding, and the move must land where
    it was asked to.

    A plan of more than ``MAX_SEGMENTS`` is refused before anything is built
    (m2 §11.12.8 D6): the count is bounded on the float ``d / max_segment_um``,
    because a finite ratio of ``1e306`` would turn the list comprehension for
    ever and one of ``inf`` would make ``math.ceil`` raise (FM-74). The floor of
    ``MIN_SEGMENT_CAP_UM`` is not enforced here: ``Safety`` validated the cap, and
    this stays arithmetic.

    Args:
        start: Where the move starts, one coordinate per axis.
        target: Where it ends, as many coordinates as ``start``.
        max_segment_um: The cap of one segment.
        key: The ``[safety]`` key ``max_segment_um`` comes from, which a
            refusal names so that the operator knows which one to look at.

    Raises:
        ValueError: The two points differ in length, a coordinate is not
            finite, or ``max_segment_um`` is not finite and > 0.
        SafetyRefusedError: The plan would have more than ``MAX_SEGMENTS``
            segments, or the move has no finite length (the subtraction
            overflowed). Never forceable; nothing was sent.
    """
    if len(start) != len(target):
        raise ValueError(
            f"start {start!r} and target {target!r} have different dimensions"
        )
    if not all(math.isfinite(value) for value in (*start, *target)):
        raise ValueError(
            f"a move is cut only between finite points, got {start!r} -> {target!r}"
        )
    if not math.isfinite(max_segment_um) or max_segment_um <= 0:
        raise ValueError(
            f"max_segment_um must be finite and > 0, got {max_segment_um!r}"
        )
    distance = math.dist(start, target)
    if not math.isfinite(distance):
        # Finite points whose difference overflows: ``math.dist`` is ``inf``
        # without an exception, and the full numbers are the diagnosis.
        raise SafetyRefusedError(
            f"a move from {_coords(start)} to {_coords(target)} µm has no finite "
            f"length, so it cannot be cut at {max_segment_um:g} µm ([safety] {key}); "
            f"nothing was sent"
        )
    # ``not ratio <= MAX_SEGMENTS`` also refuses ``inf``, which ``math.ceil`` cannot take.
    if not distance / max_segment_um <= MAX_SEGMENTS:
        raise SafetyRefusedError(
            f"a move of {distance:.4g} µm cut at {max_segment_um:g} µm ([safety] "
            f"{key}) would be more than the {MAX_SEGMENTS} segments one move may "
            f"have; nothing was sent. Move less far, or check {key}"
        )
    n = max(1, math.ceil(distance / max_segment_um))
    ends = [
        tuple(a + (b - a) * k / n for a, b in zip(start, target, strict=True))
        for k in range(1, n)
    ]
    return (*ends, tuple(target))


def _check_range(name: str, bounds: tuple[float, float]) -> tuple[float, float]:
    low, high = bounds
    if not (math.isfinite(low) and math.isfinite(high)) or low > high:
        raise ValueError(f"{name} must be finite with low <= high, got {bounds!r}")
    return (float(low), float(high))


def _check_z_within(z_um: float, limits: tuple[float, float] | None) -> None:
    """Refuse ``z_um`` outside ``limits`` (``None``: no check); never forceable."""
    if limits is None:
        return
    low, high = limits
    if not low <= z_um <= high:
        raise SafetyRefusedError(
            f"Z target {z_um} µm is outside the soft limits [{low}, {high}] µm; "
            f"change [safety] in the profile if the limits are wrong"
        )


@dataclass(frozen=True, slots=True)
class ZFrame:
    """What the focus drive says of the frame its Z is read in (m4 §15)."""

    absolute: bool
    #: Where the stand's own display reads 0, in the drive's frame; None: not read.
    origin_um: float | None
    #: Why it is in doubt, naming the device; "" when absolute.
    cause: str
    #: What to do, as the device words it; "" when it says nothing.
    advice: str


class Safety:
    """The guards for one microscope, built from plain numbers.

    Plain arguments keep this module independent of the profile model; the
    ``Microscope`` facade builds a ``Safety`` from ``profile.safety``.
    """

    def __init__(
        self,
        *,
        max_jog_um: float,
        z_soft_limits_um: tuple[float, float] | None = None,
        xy_soft_limits_um: tuple[tuple[float, float], tuple[float, float]]
        | None = None,
        max_z_jog_um: float | None = None,
        max_autofocus_offset_jog: float | None = None,
        autofocus_offset_soft_limits: tuple[float, float] | None = None,
        offset_unit: str = "",
        stop_refused_by: frozenset[str] = frozenset(),
        max_engage_excursion_um: float | None = None,
        z_away_from_sample: Literal["decreasing", "increasing"] | None = None,
        first_lock_max_rise_um: float | None = None,
        max_segment_um: float | None = None,
        max_z_segment_um: float | None = None,
        z_landing_wait_s: float | None = None,
        z_frame: Callable[[], ZFrame | None] | None = None,
    ) -> None:
        #: Reads the frame of the focus's Z live; ``None``: no stand to read it
        #: from (offline, no focus), and Z is taken as absolute (m4 §15.2 D4).
        self._z_frame = z_frame
        #: The roles' values whose device refuses ``stop()`` (``"xy_stage"``):
        #: the backends set ``Motion.stop_refused`` from it (m2 §11.3).
        self.stop_refused_by = frozenset(stop_refused_by)
        # As the profile validates them, for code that builds this (m2 §11.12.4).
        for key, cap, role in (
            ("max_segment_um", max_segment_um, "xy_stage"),
            ("max_z_segment_um", max_z_segment_um, "focus"),
        ):
            if cap is None:
                continue
            if isinstance(cap, bool) or not math.isfinite(cap) or cap <= 0:
                raise ValueError(f"{key} must be finite and > 0, got {cap!r}")
            if cap < MIN_SEGMENT_CAP_UM:
                raise ValueError(segment_cap_below_floor(key, cap))
            if role not in self.stop_refused_by:
                raise ValueError(segment_without_refusal(key, role))
        #: Cut an XY move into segments of at most this; ``None``: sent whole
        #: (m2 §11.12 D1).
        self.max_segment_um = None if max_segment_um is None else float(max_segment_um)
        #: The same for a Z move.
        self.max_z_segment_um = (
            None if max_z_segment_um is None else float(max_z_segment_um)
        )
        # As the profile validates it, for code that builds this (m2 §16 D2).
        if z_landing_wait_s is not None:
            refusal = z_landing_wait_refusal(z_landing_wait_s)
            if refusal is not None:
                raise ValueError(refusal)
        #: How long a Z move's end read is read again when it lies beyond
        #: ``SEGMENT_END_TOLERANCE_UM`` of its target; ``None``: read once, as
        #: before. Read at each move, never cached (m2 §16 D2).
        self.z_landing_wait_s = (
            None if z_landing_wait_s is None else float(z_landing_wait_s)
        )
        # As the profile validates it, for code that builds this: any other
        # value would read as "unknown" and silently refuse every first lock,
        # or worse, as a direction (m2 §12.10.4).
        if z_away_from_sample not in (None, "decreasing", "increasing"):
            raise ValueError(
                f'z_away_from_sample must be "decreasing", "increasing" or None, '
                f"got {z_away_from_sample!r}"
            )
        #: Which way Z moves away from the sample; ``None``: unknown, and no
        #: first lock from below runs (m2 §12.10 D5).
        self.z_away_from_sample: Literal["decreasing", "increasing"] | None = (
            z_away_from_sample
        )
        if max_engage_excursion_um is not None and (
            not math.isfinite(max_engage_excursion_um) or max_engage_excursion_um <= 0
        ):
            raise ValueError(
                f"max_engage_excursion_um must be finite and > 0, got "
                f"{max_engage_excursion_um!r}"
            )
        #: How far Z may move while an autofocus engages, beyond where it
        #: started or held; ``None``: only the Z soft limits bound it (m2 §12).
        self.max_engage_excursion_um = (
            None if max_engage_excursion_um is None else float(max_engage_excursion_um)
        )
        # As the profile validates it, for code that builds this (m2 §12.11 D8).
        if first_lock_max_rise_um is not None and (
            not math.isfinite(first_lock_max_rise_um) or first_lock_max_rise_um <= 0
        ):
            raise ValueError(
                f"first_lock_max_rise_um must be finite and > 0, got "
                f"{first_lock_max_rise_um!r}"
            )
        if (
            first_lock_max_rise_um is not None
            and self.max_engage_excursion_um is not None
            and first_lock_max_rise_um > self.max_engage_excursion_um
        ):
            raise ValueError(
                f"first_lock_max_rise_um ({first_lock_max_rise_um:g} µm) must not be "
                f"above max_engage_excursion_um ({self.max_engage_excursion_um:g} "
                f"µm): a first lock bounded more loosely than an engage at a seen "
                f"offset (m2 §12.11 D8)"
            )
        #: How far Z may move toward the sample during a first lock from the
        #: floor; ``None``: ``max_engage_excursion_um`` (m2 §12.11 D8).
        self.first_lock_max_rise_um = (
            None if first_lock_max_rise_um is None else float(first_lock_max_rise_um)
        )
        if not math.isfinite(max_jog_um) or max_jog_um < 0:
            raise ValueError(f"max_jog_um must be finite and >= 0, got {max_jog_um!r}")
        self.max_jog_um = float(max_jog_um)
        # An infinite limit is refused, never read as "no guard", as for XY.
        if max_z_jog_um is not None and (
            not math.isfinite(max_z_jog_um) or max_z_jog_um < 0
        ):
            raise ValueError(
                f"max_z_jog_um must be finite and >= 0, got {max_z_jog_um!r}"
            )
        self.z_jog_assumed = max_z_jog_um is None
        self.max_z_jog_um = (
            DEFAULT_MAX_Z_JOG_UM if max_z_jog_um is None else float(max_z_jog_um)
        )
        #: The profile's Z soft limits, as given, whatever the frame; what is in
        #: force is ``z_soft_limits_um`` (m4 §15.2 D4).
        self.declared_z_soft_limits_um = (
            None
            if z_soft_limits_um is None
            else _check_range("z_soft_limits_um", z_soft_limits_um)
        )
        self.xy_soft_limits_um = (
            None
            if xy_soft_limits_um is None
            else (
                _check_range("xy_soft_limits_um[x]", xy_soft_limits_um[0]),
                _check_range("xy_soft_limits_um[y]", xy_soft_limits_um[1]),
            )
        )
        if max_autofocus_offset_jog is not None and (
            not math.isfinite(max_autofocus_offset_jog) or max_autofocus_offset_jog < 0
        ):
            raise ValueError(
                f"max_autofocus_offset_jog must be finite and >= 0, got "
                f"{max_autofocus_offset_jog!r}"
            )
        #: ``None``: no limit is known, so every non-zero offset jog needs force.
        self.max_autofocus_offset_jog = (
            None
            if max_autofocus_offset_jog is None
            else float(max_autofocus_offset_jog)
        )
        self.autofocus_offset_soft_limits = (
            None
            if autofocus_offset_soft_limits is None
            else _check_range(
                "autofocus_offset_soft_limits", autofocus_offset_soft_limits
            )
        )
        #: For messages: the profile's unit, or "device units" when unknown.
        self._offset_unit = offset_unit.strip() or "device units"

    @property
    def z_soft_limits_um(self) -> tuple[float, float] | None:
        """The Z soft limits in force: ``None`` while the frame of Z is in doubt (m4 §15.2 D4).

        The profile's limits are written in the drive's absolute frame; a Z
        read in the frame of the Zeiss's power-on is 6 mm away from it
        (#968), so no comparison may mix the two. Every comparison of a Z with
        the soft limits in the layer reads this property: while it is
        ``None`` the limits are unknown, not absent. No frame is read when no
        limit is declared.
        """
        declared = self.declared_z_soft_limits_um
        if declared is None:
            return None
        frame = self.read_z_frame()
        if frame is None or frame.absolute:
            return declared
        return None

    def read_z_frame(self) -> ZFrame | None:
        """The frame of the focus's Z, read live; never raises (m4 §15.2 D4).

        ``None`` when the stand declares no frame (every stand but the Zeiss)
        or nothing can be read. A source that raises is a frame in doubt
        naming the failure: unknown beats guessed (FM-19).
        """
        source = self._z_frame
        if source is None:
            return None
        try:
            return source()
        except Exception as exc:
            return ZFrame(
                absolute=False,
                origin_um=None,
                cause=(
                    f"the frame of Z could not be read: {type(exc).__name__}: {exc}"
                ),
                advice="",
            )

    def check_jog_um(self, dx_um: float, dy_um: float, *, force: bool) -> None:
        """Refuse a relative XY move above ``max_jog_um`` unless forced.

        Raises:
            SafetyRefusedError: The jog is too large (forceable), or not finite
                (never forceable).
        """
        if not (math.isfinite(dx_um) and math.isfinite(dy_um)):
            raise SafetyRefusedError(
                f"jog ({dx_um}, {dy_um}) µm is not a finite distance"
            )
        size = max(abs(dx_um), abs(dy_um))
        if size > self.max_jog_um and not force:
            raise SafetyRefusedError(
                f"jog ({dx_um}, {dy_um}) µm exceeds the jog limit of {self.max_jog_um} µm",
                how_to_force="pass force=True",
            )

    def check_z_jog_um(self, dz_um: float, *, force: bool) -> None:
        """Refuse a relative Z move above ``max_z_jog_um`` unless forced.

        Within the limit the check depends only on the distance, so it can
        run before the action takes the lock or reads a position. ``force``
        unlocks this guard only: the soft limits still apply to the target.
        Beyond the limit the frame of Z is read: while it is in doubt the soft
        limits are not in force and nothing else bounds a forced jog, so the
        jog is refused, forced or not (m4 §15.2 D4).

        Raises:
            SafetyRefusedError: The jog is too large (forceable in an absolute
                frame, never while the frame is in doubt), or not finite (never
                forceable).
        """
        if not math.isfinite(dz_um):
            raise SafetyRefusedError(f"Z jog {dz_um} µm is not a finite distance")
        if abs(dz_um) > self.max_z_jog_um:
            # A default nobody chose is named as such, so that an operator who
            # reads the refusal knows the number is not the stand's.
            assumed = (
                " (assumed: the profile sets no [safety] max_z_jog_um)"
                if self.z_jog_assumed
                else ""
            )
            frame = self.read_z_frame()
            if frame is not None and not frame.absolute:
                raise SafetyRefusedError(
                    f"Z jog {dz_um} µm exceeds the Z jog limit of "
                    f"{self.max_z_jog_um} µm{assumed}, and it cannot be forced while "
                    f"the frame of Z is in doubt ({frame.cause}): no soft limit "
                    f"bounds it."
                )
            if force:
                return
            raise SafetyRefusedError(
                f"Z jog {dz_um} µm exceeds the Z jog limit of "
                f"{self.max_z_jog_um} µm{assumed}",
                how_to_force="pass force=True",
            )

    def check_xy_target_um(self, x_um: float, y_um: float) -> None:
        """Refuse an XY target outside the soft limits; never forceable.

        Raises:
            SafetyRefusedError: The target is outside the limits or not finite.
        """
        if not (math.isfinite(x_um) and math.isfinite(y_um)):
            raise SafetyRefusedError(
                f"XY target ({x_um}, {y_um}) µm is not a finite position"
            )
        if self.xy_soft_limits_um is None:
            return
        (x_low, x_high), (y_low, y_high) = self.xy_soft_limits_um
        if not (x_low <= x_um <= x_high and y_low <= y_um <= y_high):
            raise SafetyRefusedError(
                f"XY target ({x_um}, {y_um}) µm is outside the soft limits "
                f"x [{x_low}, {x_high}], y [{y_low}, {y_high}] µm; change "
                f"[safety] in the profile if the limits are wrong"
            )

    def check_z_target_um(self, z_um: float) -> None:
        """Refuse a Z target outside the soft limits; never forceable.

        Raises:
            SafetyRefusedError: The target is outside the limits or not finite.
        """
        if not math.isfinite(z_um):
            raise SafetyRefusedError(f"Z target {z_um} µm is not a finite position")
        _check_z_within(z_um, self.z_soft_limits_um)

    def check_z_absolute_target_um(self, z_um: float) -> None:
        """Refuse an absolute Z target while the frame of Z is in doubt; never forceable.

        Every absolute Z the layer sends goes through ``ZStage.move_to_um``,
        whatever its caller computed it from (m4 §15.2 D5): a Z stored in the
        absolute frame lands 6 mm away when the drive reads the power-on one
        (#968). In a frame that is absolute, or on a stand that declares
        none, the soft limits judge it as ``check_z_target_um`` does. The
        frame is read once, so the refusal and the limits agree.

        Raises:
            SafetyRefusedError: The frame is in doubt (the text says what to
                do), or the target is outside the limits or not finite.
        """
        if not math.isfinite(z_um):
            raise SafetyRefusedError(f"Z target {z_um} µm is not a finite position")
        frame = self.read_z_frame()
        if frame is not None and not frame.absolute:
            advice = f"{frame.advice} " if frame.advice else ""
            raise SafetyRefusedError(
                f"Z move to {line_coords_um((z_um,))} µm refused: the frame of Z is "
                f"in doubt ({frame.cause}). {advice}Jogs (smc z jog) stay allowed "
                f"within [safety] max_z_jog_um."
            )
        _check_z_within(z_um, self.declared_z_soft_limits_um)

    def check_z_jog_target_um(self, z_um: float, dz_um: float) -> None:
        """Refuse the end of a jog whose line said the soft limits judge it; never forceable.

        Asked inside the jog's action, once its target is known (m4 §15.4
        D16). The limits were in force when the jog was described, so a frame
        that reads in doubt now leaves nothing to judge the target with, and
        the jog is not sent. The refusal speaks of the jog: the absolute
        move's text said that jogs stay allowed, to somebody who had just
        asked for one (FM-155). The frame is read once, so the refusal and the
        limits agree.

        Raises:
            SafetyRefusedError: The frame is in doubt, or the target is
                outside the limits or not finite.
        """
        if not math.isfinite(z_um):
            raise SafetyRefusedError(f"Z target {z_um} µm is not a finite position")
        frame = self.read_z_frame()
        if frame is not None and not frame.absolute:
            advice = f" {frame.advice}" if frame.advice else ""
            raise SafetyRefusedError(
                f"Z jog {line_coords_um((dz_um,))} µm refused: the frame of Z is in "
                f"doubt ({frame.cause}), so the soft limits cannot judge where it "
                f"would end; nothing was sent.{advice}"
            )
        _check_z_within(z_um, self.declared_z_soft_limits_um)

    def z_limits_lacking(self) -> str:
        """Why ``ZStage.limits_um()`` read ``None``, for the refusal of a tool that needs them.

        A profile that declares its limits is right: while the frame of Z is
        in doubt they are not in force, and "the profile must set" them would
        send the operator to a file with nothing to correct (m4 §15.4 D12,
        FM-155). No frame is read when no limit is declared. Limits that are in
        force at this read were not a moment ago, when the caller asked: the
        frame's read had failed. A stand that declares no frame has no such read
        to fail, so there the limits are only missing from the drive the caller
        asked, and the text is the one for a stand with none.
        """
        unset = "the profile must set [safety] z_soft_limits_um"
        if self.declared_z_soft_limits_um is None:
            return unset
        frame = self.read_z_frame()
        if frame is None:
            return unset
        if frame.absolute:
            return (
                "the frame of Z could not be read a moment ago, so the [safety] "
                "z_soft_limits_um were not in force: run it again"
            )
        advice = f" {frame.advice}" if frame.advice else ""
        return (
            f"the [safety] z_soft_limits_um are not in force while the frame of Z is "
            f"in doubt ({frame.cause}).{advice}"
        )

    def check_offset_jog_native(self, delta: float, *, force: bool) -> None:
        """Refuse a relative autofocus-offset change above the profile's limit unless forced.

        With no ``max_autofocus_offset_jog``, every non-zero change needs
        ``force``: a jog of 50 is nothing in one stand's offset units and a
        crash in another's, so no default is assumed (m2 §3.2). As for Z, the
        check depends only on the distance and runs before the action.

        Raises:
            SafetyRefusedError: The jog is too large or no limit is set
                (forceable), or not finite (never forceable).
        """
        unit = self._offset_unit
        if not math.isfinite(delta):
            raise SafetyRefusedError(
                f"autofocus offset jog {delta} {unit} is not a finite distance"
            )
        if force:
            return
        limit = self.max_autofocus_offset_jog
        if limit is None:
            if delta != 0:
                raise SafetyRefusedError(
                    f"autofocus offset jog {delta} {unit}: the profile sets no "
                    f"[safety] max_autofocus_offset_jog, so every relative offset "
                    f"change needs force=True",
                    how_to_force=(
                        "pass force=True, or set [safety] max_autofocus_offset_jog "
                        "in the profile"
                    ),
                )
            return
        if abs(delta) > limit:
            raise SafetyRefusedError(
                f"autofocus offset jog {delta} {unit} exceeds the offset jog limit "
                f"of {limit} {unit}",
                how_to_force="pass force=True",
            )

    def check_offset_target_native(self, value: float) -> None:
        """Refuse an autofocus-offset target outside the soft limits; never forceable.

        Raises:
            SafetyRefusedError: The target is outside the limits or not finite.
        """
        unit = self._offset_unit
        if not math.isfinite(value):
            raise SafetyRefusedError(
                f"autofocus offset target {value} {unit} is not a finite position"
            )
        if self.autofocus_offset_soft_limits is None:
            return
        low, high = self.autofocus_offset_soft_limits
        if not low <= value <= high:
            raise SafetyRefusedError(
                f"autofocus offset target {value} {unit} is outside the soft limits "
                f"[{low}, {high}] {unit}; change [safety] "
                f"autofocus_offset_soft_limits in the profile if the limits are wrong"
            )


#: How often a wait asks the device whether it is still busy.
POLL_INTERVAL_S = 0.01

# What a declared refusal of stop() makes the lines and errors say (m2 §11.4).
#: The note on the WARNING line of a stop the device refused.
_DECLARED_LINE_NOTE = (
    "; the profile declares this refusal ([safety] stop_refused_by), so a move "
    "under way runs to its target"
)
#: What a give-up's stop did, in its error message.
_GAVE_UP_DECLARED = (
    "the stand refuses its stop, as the profile declares ([safety] "
    "stop_refused_by), so it runs to its target"
)
#: The detail of the ``MotionStoppedError`` of a stop requested during the move.
_STOPPED_DECLARED = (
    "a stop was requested during the move, but the profile declares that it "
    "refuses its stop ([safety] stop_refused_by), so it may have run to its target"
)
#: How often a caller waiting for the lock looks at the halt and at what the
#: holder is doing, so that it is refused as soon as the stand is halted or
#: the holder starts waiting for a motion.
_LOCK_POLL_S = 0.05


@dataclass(frozen=True, slots=True)
class Motion:
    """A device the layer sets moving, as the ``Executor`` sees it (design §13).

    The backend builds it from its device calls; the ``Executor`` needs only
    these callables, which keeps this module free of Micro-Manager code.
    """

    device: str  # registry and stop-generation key: the device label
    name: str  # for messages: "xy_stage XY", "z Z", "Dichroic"
    is_busy: Callable[[], bool]
    stop: Callable[[], None] | None  # None: cannot be stopped (a State device)
    # The profile declares that the device refuses stop() (m2 §11).
    stop_refused: bool = False


@dataclass(frozen=True)
class Landing(Generic[T]):
    """Where a move's end read must lie, and how long it is read again (m2 §16).

    The device reading idle does not prove that a move has ended: Ti2-E session
    8 read Z 8 µm from its target at the end of 19 moves of 163, some of which
    reached it 40-60 s later. A ``Step`` that carries one has its end read
    compared with ``target`` (D1), by ``Executor._move``, inside the action's
    lock section.
    """

    target: tuple[float, ...]
    position: Callable[[T], tuple[float, ...]]  # a readback as coordinates
    wait_s: float | None  # None: one read
    say_off: bool = True  # False for an intermediate segment, whose check raises (D3)


@dataclass(frozen=True)
class Step(Generic[T]):
    """What an action sends and reads back, decided inside its lock section.

    An action builds its ``Step`` under the lock, after the halt check and the
    guard, so a relative move computes its target from a position no other
    caller can change before the command (design §13).
    """

    log: str  # the INFO line: "xy_stage: move_to (1.0, 2.0) µm"
    send: Callable[[], object]
    readback: Callable[[], T]
    dry_result: T  # returned in dry-run instead of sending
    landing: Landing[T] | None = None  # None: the readback is not compared (XY)


@dataclass(frozen=True)
class SegmentPlan(Generic[T]):
    """A move cut into segments, built inside the move's lock section (m2 §11.12).

    Built there, as a relative move's ``Step`` is, so that the start it is cut
    from is where the stage is when the first segment is sent (D2).
    """

    log: str  # the move's INFO line, as a Step's: used alone when n == 1
    targets: tuple[tuple[float, ...], ...]  # from segment_targets_um
    # One segment's Step, from its INFO line and its target.
    step: Callable[[str, tuple[float, ...]], Step[T]]
    position: Callable[[T], tuple[float, ...]]  # a readback as coordinates (D3)
    key: str  # "max_segment_um" or "max_z_segment_um", for the messages
    max_segment_um: float


def _named(failure: BaseException) -> str:
    """``failure`` for a log line or a message: ``str()`` is empty for an interrupt, so its type names it.

    The one copy: ``backends/mm.py``, ``backends/mm_stabilizer.py`` and
    ``microscope.py`` import it from here. It also names a failure whose
    ``str()`` itself fails: a line that only informs must not turn a finished
    move into an error (FM-98), and a read that is unknown is never an error
    (#166).
    """
    try:
        return str(failure) or type(failure).__name__
    except Exception:
        return type(failure).__name__


def _coords(point: tuple[float, ...], digits: int | None = None) -> str:
    """A point as the move lines write it: ``12.0`` for Z, ``(1.0, 2.0)`` for XY.

    ``digits`` rounds each value for a line an operator reads at the console: a third of
    250 µm was logged as ``-83.33333333333333`` (#514). The diagnosis of a segment that did
    not land keeps the full values (``None``): it compares a reading with a tolerance, and
    two rounded numbers could look equal while one is beyond it. ``+ 0.0`` keeps a
    ``-0.0`` from showing.
    """
    values = point if digits is None else tuple(round(v, digits) + 0.0 for v in point)
    if len(values) == 1:
        return str(values[0])
    return f"({', '.join(str(value) for value in values)})"


#: How many decimals a position has in an INFO line (#514, #545): 0.01 µm, finer
#: than any stage of the project resolves.
LINE_DIGITS = 2


def line_coords_um(point: tuple[float, ...]) -> str:
    """A position as an INFO line writes it: rounded to ``LINE_DIGITS`` and never ``-0.0``.

    One rounding for every coordinate a move's line prints, its whole target as
    well as its segments': a jog from a stage that read ``0.2000000000007276``
    logged the float's noise beside a rounded segment (Ti2-E session 5, #545).
    A figure a comparison reads keeps its digits (``_coords`` without any).
    """
    return _coords(point, LINE_DIGITS)


@dataclass(frozen=True, slots=True)
class SafeCall:
    """A call that always gets through and wins over an action it races (design §13).

    Closing a shutter: it never waits for the microscope lock and is never
    refused, so the light can always be cut. An action on the same device
    that was called before it (opening that shutter) is cancelled if it has
    not been sent yet, and followed by this call again if it was being sent,
    so the shutter never ends open after a close that reported success.
    """

    device: str  # the key it shares with the actions it wins over: the label
    log: str  # the INFO line: "shutter: close"
    send: Callable[[], object]


@dataclass(eq=False)
class StopLink:
    """A ``linked_stop`` in place: what a stop of its device also calls, first.

    ``reached`` is set in the registry section where a stop takes its
    snapshot, before it calls ``stop``: a block that reads it once its link
    is removed knows whether a stop has called it or is about to (the
    review of #140). ``live`` is cleared as the first statement of the
    block's ``finally``, with no lock: a removal that a second Ctrl-C skips
    leaves a link that no stop calls, and the next registration drops it.
    """

    stop: Callable[[], None]
    reached: bool = False
    live: bool = True


@dataclass(eq=False)
class _Registration:
    """A motion that outlived its action: its action gave up while it still moved.

    One object per registration, compared by identity: a caller that saw the
    device idle drops only the registration it read before it looked, never
    one made since for a newer give-up.
    """

    motion: Motion


@dataclass
class _Holder:
    """The action holding the microscope lock. Read and written under the registry lock."""

    description: str
    since: float
    #: The motion the action is waiting for, from just before its command
    #: until the device reads idle: a command can block for the whole
    #: traverse, and callbacks run inside it (#68).
    waiting_for: str | None = None
    #: The thread that holds the lock: a record left by another thread (its
    #: clean-up has not run yet) is not this thread's.
    thread: int = field(default_factory=threading.get_ident)
    #: The lock was taken outside the ``Executor`` before this action, so it
    #: has been held for longer than ``since`` says.
    external: bool = False
    #: Inside a ``compound``: what the outermost one recorded when it was
    #: called. Its nested actions are cancelled by a stop, a safe call or a
    #: halt since then, not only since their own call (m2 §3.7).
    called: _Called | None = None


@dataclass(frozen=True, slots=True)
class _Called:
    """The stop generations and the halt mark a ``compound`` recorded when it was called."""

    generations: Mapping[str, int]
    halt_mark: int | None


class _HeldLines(threading.local):
    """The lines ``Executor.hold_log`` keeps back on one thread; ``None`` while it keeps none."""

    lines: list[tuple[int, str, tuple[object, ...]]] | None = None


def _lock_is_owned(lock: threading.RLock) -> bool:
    """Whether the calling thread holds ``lock``.

    ``_is_owned`` is what ``threading.Condition`` uses; both the C and the
    Python ``RLock`` have it.
    """
    is_owned = getattr(lock, "_is_owned", None)
    return bool(is_owned()) if is_owned is not None else False


class Executor:
    """Runs every action under the microscope's lock, honouring dry-run (design §13).

    One ``RLock`` per microscope keeps actions sequential across a UI thread
    and a worker. An action holds it from its first check to its readback,
    wait included; a caller that finds it held by an action waiting for a
    motion is refused at once, any other waits up to ``lock_timeout_s``.
    Reads, ``wait()``, stops and closing a shutter never take it.

    The registry lock guards the small shared state (motions that outlived
    their action, stop generations, the halt, who holds the lock). No code
    here holds it across a device call or a log call, or takes the
    microscope lock while holding it. It is re-entrant because Python runs
    a signal handler on the main thread, between two of its bytecodes,
    whichever thread the signal reached: a Ctrl-C handler that calls
    ``Microscope.stop()`` can land while the main thread is inside a
    registry section, and a plain lock would block the stop for ever
    (FM-70). Such a stop can run at any point of a section,
    even inside one statement, so every section stays correct when it does:
    it iterates a snapshot taken in one call, and a drop tolerates an entry
    that is already gone.
    """

    def __init__(
        self,
        *,
        dry_run: bool,
        lock: threading.RLock,
        logger: logging.Logger,
        lock_timeout_s: float = 60.0,
    ) -> None:
        if (
            not math.isfinite(lock_timeout_s)
            or lock_timeout_s <= 0
            or lock_timeout_s > threading.TIMEOUT_MAX
        ):
            # nan would make acquire() raise, inf would wait for ever (FM-32),
            # and above TIMEOUT_MAX every acquire() raises OverflowError.
            raise ValueError(
                f"lock_timeout_s must be finite, > 0 and <= threading.TIMEOUT_MAX, "
                f"got {lock_timeout_s!r}"
            )
        self._dry_run = dry_run
        self._lock = lock
        self._logger = logger
        self._lock_timeout_s = float(lock_timeout_s)
        self._registry_lock = threading.RLock()
        self._registry: dict[str, _Registration] = {}
        #: Per device: how many explicit stops (or, for a shutter, closes) it
        #: has had. Only ``stop()`` and ``safe()`` advance it, so a give-up
        #: never cancels another caller's action.
        self._generations: dict[str, int] = {}
        #: Per device: what a stop of it also calls, first (``linked_stop``).
        #: A tuple, replaced whole, so that a stop that re-enters reads the
        #: old one or the new one, never one being built (FM-70).
        self._links: dict[str, tuple[StopLink, ...]] = {}
        self._halted = False
        #: How many halts there have been. An action records it when it is
        #: called, as it records the stop generation, so a halt that lands
        #: while it waits for the lock refuses it even after ``resume()``.
        self._halt_epoch = 0
        self._holder: _Holder | None = None
        self._held = _HeldLines()

    @property
    def dry_run(self) -> bool:
        """Whether mutations are skipped; fixed at construction."""
        return self._dry_run

    @property
    def halted(self) -> bool:
        """Whether every action is refused until ``resume()``."""
        return self._halted

    # --- the lock section --------------------------------------------------

    def _section(
        self, description: str, body: Callable[[], T], halt_mark: int | None
    ) -> T:
        """Run ``body`` holding the microscope lock (design §13, "The lock").

        A thread that already holds the lock runs ``body`` inside it
        (``_nested``). Ownership is asked of the lock itself, not of the holder
        record, which a second Ctrl-C can leave stale.

        Otherwise ``acquire()`` is called here, in the frame whose ``finally``
        releases the lock, and nothing else runs between it and the ``try``:
        a ``KeyboardInterrupt`` delivered as ``acquire()`` returns would
        otherwise leave the lock held for good (#59). It can still land before
        ``acquired`` is set, so the ``finally`` also asks the lock whether this
        thread took it. The lock is released before the holder record is
        cleared, so an interrupt in that clean-up cannot keep it.

        ``halt_mark`` is what the action recorded of the halt when it was
        called. ``body`` checks it once the lock is taken; while the lock is
        held by another thread, ``_contention`` checks it at every poll, and
        inside this thread's own lock ``_nested`` checks it first.
        """
        if _lock_is_owned(self._lock):
            return self._nested(description, body, halt_mark)
        started = time.monotonic()
        deadline = started + self._lock_timeout_s
        acquired = False
        record: _Holder | None = None
        try:
            while not acquired:
                remaining = deadline - time.monotonic()
                acquired = self._lock.acquire(
                    timeout=min(_LOCK_POLL_S, max(remaining, 0.0))
                )
                if not acquired:
                    # Expired only once an attempt made at the deadline failed.
                    self._contention(started, halt_mark, expired=remaining <= 0)
            record = _Holder(description, time.monotonic())
            with self._registry_lock:
                self._holder = record
            return body()
        finally:
            if acquired or _lock_is_owned(self._lock):
                self._lock.release()
                self._clear_holder(record)

    def _nested(
        self, description: str, body: Callable[[], T], halt_mark: int | None
    ) -> T:
        """Run ``body`` inside the lock this thread already holds (design §13, "Re-entry").

        A callback inside ``snap`` that moves the stage is part of the snap.
        It is refused while this thread's action waits for a motion, as
        another thread would be: pymmcore-plus emits ``propertyChanged``
        synchronously from ``setProperty``, so a UI handler that snaps runs
        inside the command of a turret change (#68). A halt since the call
        comes before that refusal, as in ``_contention`` (FM-64): the
        refusal is a ``SafetyRefusedError``, and an emergency stop pressed
        during the command must not be caught as one.

        With no record of this thread's, the lock was taken outside the
        ``Executor`` (a facade helper holding it for a sequence), or the
        previous holder has not cleared its record yet. The section then
        records itself, so that ``moving()`` names its motion and contenders
        are refused at once, and a contender that times out reads its time
        as a lower bound (#68).
        """
        record: _Holder | None = None
        try:
            with self._registry_lock:
                halted = self._halted_since(halt_mark)
                holder = self._holder
                if holder is None or holder.thread != threading.get_ident():
                    record = self._holder = _Holder(
                        description, time.monotonic(), external=True
                    )
                    waiting_for, outer = None, description
                else:
                    waiting_for, outer = holder.waiting_for, holder.description
            if halted:
                raise MicroscopeHaltedError()
            if waiting_for is not None:
                raise MotionInProgressError(
                    (waiting_for,),
                    f"`{outer}` is waiting for it, and this call runs inside it",
                )
            return body()
        finally:
            self._clear_holder(record)

    def _clear_holder(self, record: _Holder | None) -> None:
        """Forget ``record`` if it is still the holder: the lock may have changed hands."""
        with self._registry_lock:
            if record is not None and self._holder is record:
                self._holder = None

    def _contention(
        self, started: float, halt_mark: int | None, *, expired: bool
    ) -> None:
        """An action facing a lock held by another thread: halted, refused, waiting, or out of time.

        A halt since the call comes first (FM-64). Behind a holder waiting for
        a motion, the refusal would be a ``SafetyRefusedError``, which a tool
        may catch and carry on after, through the emergency stop. Behind a
        slow holder, the caller would wait ``lock_timeout_s`` for a stand the
        operator has stopped, then report a hung driver. The halt mark, not
        the flag, is compared, so a ``resume()`` since does not let it wait on.
        """
        with self._registry_lock:
            halted = self._halted_since(halt_mark)
            holder = None if self._holder is None else replace(self._holder)
        if halted:
            raise MicroscopeHaltedError()
        if holder is not None and holder.waiting_for is not None:
            raise MotionInProgressError(
                (holder.waiting_for,), f"`{holder.description}` is waiting for it"
            )
        if not expired:
            return
        now = time.monotonic()
        if holder is None:
            # Taken outside the Executor: nothing recorded when, so this
            # caller's own wait is all that is known, and it is a lower bound.
            raise MicroscopeBusyError("an unknown caller", now - started, at_least=True)
        raise MicroscopeBusyError(
            holder.description, now - holder.since, at_least=holder.external
        )

    def _set_waiting(self, name: str | None) -> str | None:
        """Record what the holder waits for; return what it waited for before."""
        with self._registry_lock:
            holder = self._holder
            if holder is None:
                return None
            previous, holder.waiting_for = holder.waiting_for, name
            return previous

    # --- actions -----------------------------------------------------------

    def do(
        self,
        description: str,
        step: Step[T] | Callable[[], Step[T]],
        *,
        motion: Motion | None = None,
        timeout_s: float | Callable[[], float] | None = None,
        overridden_by: SafeCall | None = None,
    ) -> T:
        """Perform a mutation as one lock section; in dry-run, log it and skip it.

        Under the lock and in this order (design §13): the halt check, the
        guard, ``step`` (a callable is built now, so a relative move reads its
        anchor here), the timeout, the generation and halt checks, the INFO
        line, the same two checks again (the line may have blocked on a
        console), the command, for a ``motion`` the wait, and the readback.

        Args:
            description: Names the action for ``MicroscopeBusyError`` and
                ``MotionInProgressError`` while it holds the lock.
            step: What to send and read back.
            motion: The device the command sets moving, if any; the action
                waits for it before reading back.
            timeout_s: The wait's deadline, or a callable that resolves it (the
                core timeout); required with ``motion``.
            overridden_by: The safe call that wins over this action (the close
                of the shutter it opens); not with ``motion``, whose stop is
                the one that wins.

        Raises:
            MicroscopeHaltedError: The microscope is halted, or was halted
                since this action was called, even if ``resume()`` came
                since: it starts nothing.
            MotionInProgressError: A device is still moving, or the lock holder
                is waiting for one (this thread's own action, for a callback
                that runs inside its command).
            MotionStoppedError: A stop for ``motion``'s device was called after
                this action: before the command (not sent), or during the
                command or the wait (the stop is sent again after the command),
                including a move still busy at its deadline after that stop.
            HardwareError: ``overridden_by`` was called after this action: it
                was not sent, or it was and the safe call was sent again.
            DeviceTimeoutError: Still busy at the deadline, and not stopped by
                a caller; the stop was sent, or the message says why not.
            MicroscopeBusyError: The lock was not free within ``lock_timeout_s``.
        """
        if motion is not None and timeout_s is None:
            raise ValueError("an action with a motion needs timeout_s")
        if motion is not None and overridden_by is not None:
            raise ValueError("a motion is overridden by its own stop, not a SafeCall")
        limit: float | Callable[[], float] = 0.0 if timeout_s is None else timeout_s
        # What a refusal raises, in a list the ``finally`` at the end empties:
        # ``body`` and ``last_check`` close over it, and the exception raised
        # through them has their frames on its traceback, so a name here would
        # be exception -> traceback -> frame -> cell -> exception, a cycle that
        # keeps the core until the cyclic collector (#148, FM-92). Not a ``del``
        # of the closure's variable: ruff then reads its uses as undefined.
        cancelled: list[HardwareError]
        if motion is not None:
            key: str | None = motion.device
            cancelled = [
                MotionStoppedError(motion.name, "it was stopped before it started")
            ]
        elif overridden_by is not None:
            key = overridden_by.device
            cancelled = [
                HardwareError(
                    f"`{description}` was not sent: `{overridden_by.log}` was "
                    f"requested after it was called; call it again if it is still "
                    f"wanted"
                )
            ]
        else:
            key, cancelled = None, [HardwareError(description)]  # never raised
        # Recorded before waiting for the lock: a stop (or a close) or a halt
        # pressed while this call waits for it cancels the call. Nested in a
        # compound, the compound's call is this action's: a stop pressed while
        # the compound waited for the lock, or ran an earlier nested action,
        # cancels this one too (m2 §3.7).
        called = self._compound_called()
        if called is None:
            generation = self._generation(key)
            halt_mark = self._halt_mark()
        else:
            generation = 0 if key is None else called.generations.get(key, 0)
            halt_mark = called.halt_mark

        def body() -> T:
            self._refuse_if_halted(halt_mark)
            self._guard()
            prepared = step() if callable(step) else step
            limit_s = 0.0
            if motion is not None and not self._dry_run:
                limit_s = _resolve_timeout(limit)
            self._refuse_if_cancelled(key, generation, halt_mark, cancelled[0])
            if self._dry_run:
                self._log(logging.INFO, "[dry-run] %s", prepared.log)
                return prepared.dry_result
            self._log(logging.INFO, "%s", prepared.log)

            def last_check() -> None:
                # FM-66: the halt or a stop may have landed while the line
                # above was written; the check that matters is the last one.
                # Its caller writes the "not sent" line (#80).
                self._refuse_if_cancelled(key, generation, halt_mark, cancelled[0])

            if motion is not None:
                return self._move(
                    prepared, motion, generation, halt_mark, limit_s, last_check
                )
            try:
                last_check()
            except HardwareError:
                self._log(logging.WARNING, "%s: not sent", prepared.log)
                raise
            if overridden_by is not None:
                return self._send_overridable(
                    description, prepared, overridden_by, generation, halt_mark
                )
            prepared.send()
            return prepared.readback()

        try:
            return self._section(description, body, halt_mark)
        finally:
            # Safe: ``body`` and ``last_check`` ran inside ``_section``.
            cancelled.clear()

    def _send_overridable(
        self,
        description: str,
        step: Step[T],
        call: SafeCall,
        generation: int,
        halt_mark: int | None,
    ) -> T:
        """The command and readback of an action ``call`` wins over, under the lock.

        ``call`` (the close) does not wait for the lock, so it may have reached
        the device before this command (the open) did. If it was called during
        the command, it is sent again after it, whether the command returned or
        raised, and the action raises: the shutter never ends open after a
        close that reported success (design §13). It raises
        ``MicroscopeHaltedError`` if the stand was halted since the action was
        called, as ``do()`` documents, even if ``resume()`` came since: the
        halt mark decides, not the flag (#80).
        """
        resent = False
        try:
            step.send()
            if self._generation(call.device) != generation:
                error = self._send_safe(
                    call.send, f"{call.log} resent after `{step.log}`"
                )
                resent = True
                self._refuse_if_halted(halt_mark)
                outcome = (
                    "it was sent again after it"
                    if error is None
                    else f"sending it again failed ({error!r}), so check the device"
                )
                raise HardwareError(
                    f"`{description}`: `{call.log}` was requested while it was "
                    f"being sent, and {outcome}; call it again if it is still "
                    f"wanted"
                )
            return step.readback()
        except BaseException:
            if not resent and self._generation(call.device) != generation:
                self._send_safe(call.send, f"{call.log} resent after `{step.log}`")
            raise

    def _move(
        self,
        step: Step[T],
        motion: Motion,
        generation: int,
        halt_mark: int | None,
        limit_s: float,
        last_check: Callable[[], None],
    ) -> T:
        """The command, the wait and the readback of a motion, under the lock.

        One ``try`` covers all three (design §13): nothing unprotected runs
        between the command returning and the wait, so a Ctrl-C, a command
        that raises or an unreadable busy state anywhere before the device is
        seen idle gives up on the motion, which sends the stop. Once the device
        is idle there is nothing left to stop, and before the command there is
        nothing to stop either.

        The holder waits for the motion from just before the command, which
        can block for the traverse or run a callback, until the device reads
        idle or the action gives up on it. From then on the readback is an
        ordinary lock holder, unless the step's landing has a wait: a caller
        that saw the stage idle and acts next waits for the lock instead of
        being refused (#68). With a wait, the holder keeps waiting for the
        motion through the idle read and the end read, to the end of the wait
        (``_landed`` restores it, m2 §16.8 D19), so that no moment has
        ``moving()`` read ``()`` for a caller that is refused at its next poll
        of the lock once the wait begins. A give-up clears
        "waiting for" as soon as the motion is registered, before the stop
        and its log line, so a contender waits for the lock and meets the
        guard (#101). ``last_check`` runs after "waiting for" is recorded, so
        nothing lies between it and the command (FM-66). When it refuses,
        "waiting for" is cleared before the "not sent" line: that line can
        block on a console (FM-62), and meanwhile ``moving()`` would name,
        and contenders be refused for, a motion never commanded (#80).

        The readback of a step that carries a ``Landing`` is compared with its
        target and, where the profile says how long, read again (m2 §16). That
        runs after the generation check and inside the same ``try`` with
        ``idle`` up, so a Ctrl-C during it sends no stop: the move has ended.
        """
        deadline = time.monotonic() + limit_s
        sending = idle = gave_up = False
        previous: str | None = None

        def registered() -> None:
            # Run by the give-up right after it registered the motion. The flag
            # goes up here, not before the give-up: a Ctrl-C that cuts the give-up
            # before the motion is registered leaves nothing for ``close()`` to
            # retry, so the `except` below must give up again, as it always did.
            # Once the motion is registered, ``close()`` is the retry, and a
            # second give-up from here would run under the hazard that cut the
            # first (m2 §11.11 E3, FM-168).
            nonlocal gave_up
            gave_up = True
            self._set_waiting(previous)

        try:
            previous = self._set_waiting(motion.name)
            try:
                last_check()
            except HardwareError:
                self._set_waiting(previous)
                self._log(logging.WARNING, "%s: not sent", step.log)
                raise
            sending = True  # from here on the command may reach the device
            step.send()
            if (
                self._generation(motion.device) != generation
                and motion.stop is not None
            ):
                # The stop did not wait for the lock and may have reached the
                # device before this command did (FM-18).
                self._send_safe(
                    motion.stop, f"{motion.name}: stop resent after the command"
                )
            idle = self._poll_until_idle(motion, deadline)
            if not idle:
                try:
                    outcome, _ = self._give_up(
                        motion, f"{limit_s:g} s timeout", registered=registered
                    )
                except BaseException as cut:
                    # A Ctrl-C that cut the stop (or its line): it may not have
                    # got through, and the motion is registered, so it is not
                    # given up on again below; ``close()`` sends the stop once
                    # more. Without the note the Ctrl-C line would say that no
                    # move was under way. A cut before the registration is not
                    # noted: the `except` below gives up, and notes what that did.
                    if gave_up:
                        note_stop(cut, StopNote(motion.name, StopOutcome.interrupted))
                    raise
                if self._generation(motion.device) != generation:
                    # The caller asked for the stop: the move ended as stopped,
                    # and the timeout is no reason to raise device_timeout_ms.
                    # A declared refusal never says "it was stopped" (FM-117).
                    stopped = (
                        f"{_STOPPED_DECLARED};"
                        if motion.stop_refused
                        else "it was stopped, but"
                    )
                    raise MotionStoppedError(
                        motion.name,
                        f"{stopped} it still read busy at the move's {limit_s:g} s "
                        f"timeout, and on the timeout {outcome}",
                    )
                raise DeviceTimeoutError(
                    f"{motion.name} is still busy after {limit_s:g} s; {outcome}. "
                    f"If the move is legitimately long, raise [micromanager] "
                    f"device_timeout_ms in the profile; otherwise check the "
                    f"device and its cabling."
                )
            landing = step.landing
            if landing is None or landing.wait_s is None:
                self._set_waiting(previous)
            # With a wait, the holder still waits for the motion: ``_landed``
            # gives it back once its end read lies on target, or at the end of
            # the wait, and the ``finally`` below on any error (m2 §16.8 D19).
            if self._generation(motion.device) != generation:
                # The caller asked for a stop, so the plan's next step must not
                # run (M1 §13), even where the device refuses it and the move
                # may have gone all the way (m2 §11.4).
                if motion.stop_refused:
                    raise MotionStoppedError(motion.name, _STOPPED_DECLARED)
                raise MotionStoppedError(motion.name)
            return self._landed(step, motion, generation, halt_mark, previous)
        except BaseException as exc:
            if sending and not (idle or gave_up):
                try:
                    _, stopped = self._give_up(
                        motion, type(exc).__name__, registered=registered
                    )
                except BaseException as cut:
                    # A second Ctrl-C inside the stop: its stop may not have
                    # reached the device. Noted on the new exception, whose
                    # context is ``exc`` (m2 §11.4); the try covers the call's own
                    # set-up too, and no further stop is sent (§11.11 E3).
                    note_stop(cut, StopNote(motion.name, StopOutcome.interrupted))
                    raise
                # Only once the give-up has returned: a note never says
                # "accepted" for a stop that was not sent.
                note_stop(exc, StopNote(motion.name, stopped))
            raise
        finally:
            self._set_waiting(previous)

    def _refuse_if_stopped_while_read_again(
        self, motion: Motion, generation: int, distance: float
    ) -> None:
        """Raise ``MotionStoppedError`` when ``motion``'s device was stopped since the action was called (D4).

        Called between two reads of a move's end read and once the wait has
        ended, whatever ended it (m2 §16.8 D17). A declared refusal never says "it was
        stopped" (FM-117): the drive may still be on its way to the target it
        is being read for. ``distance`` is the last read kept, from the target.
        """
        if self._generation(motion.device) == generation:
            return
        if motion.stop_refused:
            raise MotionStoppedError(
                motion.name,
                f"{_STOPPED_DECLARED}; its end read, read again, lay "
                f"{distance:.3g} µm from its target",
            )
        raise MotionStoppedError(
            motion.name,
            f"it was stopped while its end read was read again, "
            f"{distance:.3g} µm from its target",
        )

    def _landed(
        self,
        step: Step[T],
        motion: Motion,
        generation: int,
        halt_mark: int | None,
        previous: str | None,
    ) -> T:
        """The readback of a move that ended, compared with its target (m2 §16 D1-D4).

        The call returned and the device read idle, which proves nothing about
        where a Z drive stands: Ti2-E session 8 read 8 µm from the target at the
        end of 19 moves of 163, and smc said nothing (FM-195). A step with no
        ``Landing`` returns its readback unchanged. With one, a read within
        ``SEGMENT_END_TOLERANCE_UM`` is the answer and logs nothing. A read
        beyond it is read again every ``POLL_INTERVAL_S`` for up to the
        landing's ``wait_s`` from the first read, never sending anything (D2);
        between two reads a halt or a stop since the action was called ends the
        wait (D4). A read still beyond the tolerance is returned, after a WARNING
        for the last or only segment (D3); an intermediate segment's own check
        raises, with the read this returns.

        A read again that fails (an ``Exception``) ends the wait too, and the
        read returned is the last one that worked, the first or a later one
        (m2 §16.7 D12, amending D2-D4): the move had ended and its end was read,
        so a failure of a read that only informs the WARNING is not the move's
        error, and under an engaged autofocus the relock then runs with that
        read. So does a read again that is no number (m2 §16.8 D18): a NaN or an
        infinity is never kept, as it was never a distance, and the relock is
        never given it. The WARNING says the read again failed or read no
        number, and why; an intermediate segment has its own WARNING for it
        before its check refuses. The first end read, before any wait, is the
        move's own and raises as it did, and a ``KeyboardInterrupt`` passes.

        A halt or a stop that came while the last read again was blocked ends the
        move as halted or stopped, whatever that read gave and whatever ended the
        wait: the loop's own check runs before a read, so it is run once more
        after the wait, before any line is logged (m2 §16.8 D17, FM-64). A move
        read once has no wait and is not checked again after its readback.

        The holder waits for the motion from the command (m2 §16.8 D19) when the
        landing has a wait: another caller is refused at once, naming it, and
        ``moving()`` names it, through the end read and the wait; STOP and the
        safe calls go through. ``previous`` is what it waited for before the
        command, given back when the end read lies on target and when the wait
        ends, before anything is logged (FM-62); ``_move`` gives it back on an
        error.

        Raises:
            MicroscopeHaltedError: Halted since the action was called, during
                the wait.
            MotionStoppedError: The device was stopped since then, during the wait.
        """
        read = step.readback()
        landing = step.landing
        if landing is None:
            return read
        target = landing.target
        where = landing.position(read)
        distance = math.dist(where, target)
        if distance <= SEGMENT_END_TOLERANCE_UM:
            self._set_waiting(previous)
            return read
        first = where
        wait_s = landing.wait_s
        unusable: str | None = None
        unusable_after_s = 0.0
        landed_after_s: float | None = None
        if wait_s is not None:
            started = time.monotonic()
            # The holder has waited for the motion since the command (m2 §16.8
            # D19): a contender is refused at once, naming it, never left to time
            # out on the lock and be told that the driver may be hung, and
            # ``moving()`` names the motion. Given back whatever ends the wait: a
            # halt, a stop, a Ctrl-C. Nothing is logged inside it: a line can
            # block on a console (FM-62), and from the end of the wait the holder
            # is an ordinary one, whom a caller waits behind.
            try:
                while time.monotonic() - started < wait_s:
                    time.sleep(POLL_INTERVAL_S)
                    self._refuse_if_halted(halt_mark)
                    self._refuse_if_stopped_while_read_again(
                        motion, generation, distance
                    )
                    try:
                        read_again = step.readback()
                        where_again = landing.position(read_again)
                    except Exception as exc:
                        # The move had ended and was read once: a read that only
                        # informs the WARNING must not turn it into a failed move
                        # (m2 §16.7 D12), which would skip the autofocus relock.
                        # The last read that worked stays, as the cause stays text
                        # (FM-98); nothing is given up on, the drive read idle.
                        unusable = f"failed ({_named(exc)})"
                        # At least one poll, whatever a coarse clock measured (FM-197).
                        unusable_after_s = max(
                            time.monotonic() - started, POLL_INTERVAL_S
                        )
                        break
                    if not all(math.isfinite(v) for v in where_again):
                        # A NaN or an infinity is no distance and never on target:
                        # kept, it would run the wait to its end and be returned,
                        # and given to the autofocus relock as Z (m2 §16.8 D18,
                        # FM-104). The last read kept stays, as for a failed read.
                        unusable = f"read no number ({_coords(where_again)} µm)"
                        unusable_after_s = max(
                            time.monotonic() - started, POLL_INTERVAL_S
                        )
                        break
                    read, where = read_again, where_again
                    distance = math.dist(where, target)
                    if distance <= SEGMENT_END_TOLERANCE_UM:
                        # A read that was repeated is a wait of at least one poll,
                        # whatever a coarse clock measured (FM-197).
                        landed_after_s = max(
                            time.monotonic() - started, POLL_INTERVAL_S
                        )
                        break
            finally:
                self._set_waiting(previous)
            # The read that blocked may have lasted while a halt or a stop came,
            # and the loop's own check does not run after it: whether that read
            # landed, stayed off, failed or was no number, or the wait ran out on
            # it, a stop ends the move as it does between two reads (D4), never a
            # move that returns as if it were not pressed, with a scan's next
            # step sent after it (FM-64). Before any line: a move that ends
            # stopped or halted writes neither the INFO of a late landing nor the
            # WARNING of a read that stayed off (m2 §16.8 D17).
            self._refuse_if_halted(halt_mark)
            self._refuse_if_stopped_while_read_again(motion, generation, distance)
        if landed_after_s is not None:
            self._log(
                logging.INFO,
                "`%s`: %s read %s µm at its end and %s µm, on its target, "
                "%.2f s later ([safety] z_landing_wait_s)",
                step.log,
                motion.name,
                _coords(first),
                _coords(where),
                landed_after_s,
            )
            return read
        if unusable is not None and not landing.say_off:
            # An intermediate segment: the check after it refuses, with its own
            # text, on the read this returns; this line says why the wait ended.
            self._log(
                logging.WARNING,
                "`%s`: %s: a read again of its end %.2f s later %s",
                step.log,
                motion.name,
                unusable_after_s,
                unusable,
            )
        if landing.say_off:
            if unusable is not None:
                later = f", and a read again {unusable_after_s:.2f} s later {unusable}"
            else:
                later = "" if wait_s is None else f", and still {wait_s:g} s later"
            self._log(
                logging.WARNING,
                "`%s`: %s read %s µm at its end, %s µm from its target %s µm, beyond "
                "%g µm%s; the drive may have stopped elsewhere or read wrong (m2 "
                "§16): read Z again before relying on it",
                step.log,
                motion.name,
                _coords(where),
                f"{distance:.3g}",
                _coords(target),
                SEGMENT_END_TOLERANCE_UM,
                later,
            )
        return read

    def acquire(self, description: str, action: Callable[[], T]) -> T:
        """Perform an acquisition (``snap``) as one lock section; it runs in dry-run too.

        A frame taken during a move is a wrong result, not a skipped mutation:
        it is refused while halted or while anything moves, in dry-run too.

        Raises:
            MicroscopeHaltedError: The microscope is halted, or was halted
                since this call, even if ``resume()`` came since.
            MotionInProgressError: A device is still moving, or the lock holder
                is waiting for one (this thread's own action, for a callback
                that runs inside its command).
            MicroscopeBusyError: The lock was not free within ``lock_timeout_s``.
        """
        return self._exclusive(description, action, self._halt_mark())

    def compound(self, description: str, run: Callable[[], T]) -> T:
        """Run several nested actions as one lock section (m2 §3.7).

        A Z move under an autofocus suspends it, moves and engages it again:
        three actions that no other thread may come between, since another
        caller's move after the suspend would run with PFS off and one before
        the relock would be undone by it. Under the lock, the halt check and
        the guard run once, as for ``acquire``, then ``run()``. Each nested
        ``do`` re-enters the lock and runs its own halt check, guard, dry-run
        handling and motion wait (design §13, "Re-entry"), so ``compound``
        itself sends nothing and runs in dry-run too. While a nested motion
        is waited for, other callers are refused at once, naming it.

        The stop generations and the halt mark are recorded here, when the
        compound is called, before it waits for the lock, and its nested
        actions compare against them: a ``ZStage.stop()`` pressed while the
        Z move waits for the lock cancels the move, as it does without an
        autofocus (design §13), and a ``disengage()`` during the move cancels
        the relock, as a close cancels an open. A compound nested in another
        keeps the outer one's record.

        Nest only between actions: a nested action inside a motion's command
        is still refused (``_nested``).

        Raises:
            MicroscopeHaltedError: The microscope is halted, or was halted
                since this call, even if ``resume()`` came since.
            MotionInProgressError: A device is still moving, or the lock holder
                is waiting for one.
            MicroscopeBusyError: The lock was not free within ``lock_timeout_s``.
        """
        with self._registry_lock:
            # One C call each: a stop that re-enters cannot break the copy (FM-70).
            called = _Called(
                dict(self._generations),
                None if self._halted else self._halt_epoch,
            )

        def run_inside() -> T:
            previous = self._enter_compound(called)
            try:
                return run()
            finally:
                self._leave_compound(previous)

        return self._exclusive(description, run_inside, called.halt_mark)

    def segmented(
        self,
        description: str,
        plan: Callable[[], SegmentPlan[T]],
        *,
        motion: Motion,
        timeout_s: float | Callable[[], float],
    ) -> T:
        """A move sent in segments, on a stand whose stop the device refuses (m2 §11.12).

        On such a stand a sent move runs to its target (m2 §11.1), so a long
        one is cut: each segment is a nested ``do()`` of one ``compound``, and a
        stop, a halt or a Ctrl-C leaves the segments after the current one
        unsent (D4). The compound records the stop generations and the halt
        mark when it is called, so a stop at any time since cancels the next
        segment before it is sent; nested in another compound (the Z
        interlock's), it keeps the outer one's record.

        ``plan`` is built inside the lock section, so the start it reads is
        where the stage is when the first segment goes (D2). One segment is
        one ``do()`` with the plan's own line, as a move without segments. With
        more, each segment's readback must lie within
        ``SEGMENT_END_TOLERANCE_UM`` of its target before the next is sent
        (D3): the call returning and the device reading idle do not prove that
        a move has ended on every stand (FM-195). The last segment has no such
        refusal, as a move without segments has none: a step that carries a
        ``Landing`` warns when its end read is off (m2 §16 D3), and an
        intermediate segment's read is read again first, up to the landing's
        wait, before the check refuses.

        Every exception that leaves while a segment is unsent carries the note
        ``rest_not_sent`` (D4): the Ctrl-C line then says that the rest of the
        move was not sent. Nothing here sends a stop: a segment's own ``_move``
        gave up on it, once, if it had to (FM-70, FM-168).

        Raises:
            MotionStoppedError: A stop or a halt during a segment; with more
                than one, its detail names the segment and whether the rest
                was sent (D5).
            HardwareError: A segment did not land within the tolerance; the
                rest was not sent.
            Exception: Whatever a segment's ``do()`` raises, as for one move.
        """

        def run() -> T:
            built = plan()
            n = len(built.targets)
            if n == 1:
                return self.do(
                    description,
                    built.step(built.log, built.targets[0]),
                    motion=motion,
                    timeout_s=timeout_s,
                )
            k = 1
            # Up once the last segment's command is being sent: until then a
            # segment is left unsent, even with ``k == n`` (its INFO line, or a
            # stop that refuses it before it starts).
            last_sent = False

            def sending_last() -> None:
                nonlocal last_sent
                last_sent = True

            try:
                while True:
                    landed, waited_s = self._segment(
                        description,
                        built,
                        k,
                        motion,
                        timeout_s,
                        sending=sending_last if k == n else None,
                    )
                    if k == n:
                        return landed
                    self._check_landing(description, built, k, motion, landed, waited_s)
                    k += 1
            except BaseException as exc:
                # Only while a segment is left unsent: once the last is sent, or
                # with one segment, the move was sent whole (m2 §11.12 D4). The
                # note takes no lock and does no I/O (FM-70).
                if not last_sent:
                    note_stop(exc, StopNote(motion.name, StopOutcome.rest_not_sent))
                raise

        return self.compound(description, run)

    def _segment(
        self,
        description: str,
        plan: SegmentPlan[T],
        k: int,
        motion: Motion,
        timeout_s: float | Callable[[], float],
        *,
        sending: Callable[[], None] | None = None,
    ) -> tuple[T, float | None]:
        """Segment ``k`` of ``plan`` as one nested ``do()``; a stop names the segment (D5).

        ``sending`` is called right before the segment's command is sent, so
        that the caller knows whether it was left unsent. Returns the segment's
        readback and the wait its landing had (``None``: one read), which the
        check of an intermediate segment names (m2 §16 D3).
        """
        n = len(plan.targets)
        target = plan.targets[k - 1]
        line = f"{plan.log}, segment {k} of {n} to {line_coords_um(target)} µm"
        step = plan.step(line, target)
        waited_s = None if step.landing is None else step.landing.wait_s
        if k < n and step.landing is not None:
            # The check after this segment refuses, with its own text (D3): a
            # WARNING before it would say the same twice.
            step = replace(step, landing=replace(step.landing, say_off=False))
        if sending is not None:
            command = step.send

            def send() -> object:
                sending()
                return command()

            step = replace(step, send=send)
        try:
            landed = self.do(description, step, motion=motion, timeout_s=timeout_s)
            return landed, waited_s
        except MotionStoppedError as exc:
            rest = (
                f"; the profile cuts a move into segments of at most "
                f"{plan.max_segment_um:g} µm ([safety] {plan.key}), and the "
                f"segments after it were not sent"
                if k < n
                else ""
            )
            # No local holds the new error: `exc` is cleared as the clause ends,
            # so no frame on its traceback keeps it (FM-98).
            raise MotionStoppedError(
                exc.device, f"segment {k} of {n}: {exc.detail}{rest}"
            ) from exc

    def _check_landing(
        self,
        description: str,
        plan: SegmentPlan[T],
        k: int,
        motion: Motion,
        landed: T,
        waited_s: float | None,
    ) -> None:
        """Refuse to go on when segment ``k``'s readback is not at its target (D3).

        A stand whose call returns early with the device reading idle would
        otherwise have its next segment sent during the previous one, and a
        stop would bound nothing (FM-195). A readback that is not a number
        fails the check too: ``nan`` compares false against every bound.
        ``waited_s`` is the wait the segment's end read had (m2 §16 D2): the
        text then says how long after the call it was still off.
        """
        n = len(plan.targets)
        target = plan.targets[k - 1]
        read = plan.position(landed)
        distance = math.dist(read, target)
        if distance <= SEGMENT_END_TOLERANCE_UM:
            return
        when = "once" if waited_s is None else f"{waited_s:g} s after"
        raise HardwareError(
            f"`{description}`: segment {k} of {n} read {_coords(read)} µm {when} its "
            f"call had returned and {motion.name} read idle, {distance:.3g} µm from "
            f"its target {_coords(target)} µm, beyond "
            f"{SEGMENT_END_TOLERANCE_UM:g} µm; the stand may report a move as ended "
            f"before it has, so segments cannot bound its moves ([safety] "
            f"{plan.key}), and the rest of the move was not sent. Read the position "
            f"before the next move, and report it: {plan.key} may have to go (m2 "
            f"§11.12)"
        )

    def refuse_if_stopped(self, device: str, cancelled: HardwareError) -> None:
        """Inside a compound: refuse what comes next if ``device`` was stopped since it was called.

        For a backend that must decide before its first nested command: the
        Z interlock checks the drive before it suspends the autofocus, so a Z
        stop pressed while the move waited for the lock touches nothing. A
        halt since the call comes first (FM-64), as in every action. Outside
        a compound it does nothing: a plain action records its own call.

        Raises:
            MicroscopeHaltedError: Halted since the compound was called.
            HardwareError: ``cancelled``, when ``device``'s stop generation (a
                stop, or its safe call) moved since the compound was called.
        """
        called = self._compound_called()
        if called is None:
            return
        try:
            self._refuse_if_cancelled(
                device, called.generations.get(device, 0), called.halt_mark, cancelled
            )
        finally:
            # A parameter raised through this frame: exception -> traceback ->
            # frame -> local (#148, FM-92).
            del cancelled

    def give_up(self, motion: Motion, why: str) -> str:
        """Stop ``motion`` and keep it registered while it still moves; what happened.

        For a readback that finds the device moving again after its wait
        ended idle (an autofocus that lost its lock at once): the same
        give-up as at a deadline (FM-17), stop first, registered while it
        reads busy, then logged. It never raises on its own account.
        """
        text, _ = self._give_up(motion, why)
        return text

    @contextmanager
    def linked_stop(self, device: str, stop: Callable[[], None]) -> Iterator[StopLink]:
        """While the block runs, a ``stop()`` of ``device`` also calls ``stop``, first.

        For a compound that moves an axis through another device: an
        autofocus that engages again after a Z move, or follows its offset,
        drives Z, so the operator's Z stop must reach it (FM-88, FM-91, m2
        §3.4). ``stop`` runs on the stopping thread, without the microscope
        lock, before the device's own stop and inside one ``hold_log``, so
        every call is sent before any line (FM-62). One that raises does not
        keep the device's own stop from being sent; ``stop()`` raises it
        after. While halted, no link is called: the emergency stop sends
        every stop itself, in its own order (m2 §3.11).

        A stop of ``device`` that came before the block (while the compound
        waited for the lock, or during an earlier step) finds no link. The
        caller checks for it with ``refuse_if_stopped`` as the block's first
        statement: the link is in place by then, so no stop falls between
        the two. The yielded ``StopLink`` says, once the block is over,
        whether a stop reached it.

        The registration is inside the ``try``, so an interrupt before the
        block cannot leave the link behind. One in the ``finally`` can skip
        the removal, but not the clearing of ``live`` before it (as for
        ``hold_log``, FM-65): such a link is never called, and the next
        registration drops it.
        """
        link = StopLink(stop)
        try:
            with self._registry_lock:
                # One store of a new tuple (FM-70): see ``_links``.
                kept = tuple(s for s in self._links.get(device, ()) if s.live)
                self._links[device] = (*kept, link)
            yield link
        finally:
            link.live = False
            with self._registry_lock:
                left = tuple(
                    s for s in self._links.get(device, ()) if s.live and s is not link
                )
                if left:
                    self._links[device] = left
                else:
                    self._links.pop(device, None)

    def _compound_called(self) -> _Called | None:
        """What the compound this thread is inside recorded at its call; ``None`` outside one."""
        if not _lock_is_owned(self._lock):
            return None
        with self._registry_lock:
            holder = self._holder
            if holder is None or holder.thread != threading.get_ident():
                return None
            return holder.called

    def _enter_compound(self, called: _Called) -> _Called | None:
        """Make ``called`` this thread's compound record, unless an outer one has one."""
        with self._registry_lock:
            holder = self._holder
            if holder is None or holder.thread != threading.get_ident():
                return None
            previous = holder.called
            if previous is None:
                holder.called = called
            return previous

    def _leave_compound(self, previous: _Called | None) -> None:
        with self._registry_lock:
            holder = self._holder
            if holder is not None and holder.thread == threading.get_ident():
                holder.called = previous

    def _exclusive(
        self, description: str, run: Callable[[], T], halt_mark: int | None
    ) -> T:
        """``run()`` as one lock section, after the halt check and the guard; nothing skipped.

        The body of ``acquire`` (a frame, which dry-run does not skip) and of
        ``compound`` (whose nested actions handle dry-run themselves).
        ``halt_mark`` is what the caller recorded of the halt when it was
        called.
        """

        def body() -> T:
            self._refuse_if_halted(halt_mark)
            self._guard()
            self._refuse_if_halted(halt_mark)
            return run()

        return self._section(description, body, halt_mark)

    # --- reads ---------------------------------------------------------------

    def read(self, action: Callable[[], T]) -> T:
        """A read: never takes the lock, never refused, reaches the hardware in dry-run."""
        return action()

    def wait(self, motion: Motion, timeout_s: float | Callable[[], float]) -> None:
        """Block until ``motion``'s device reports idle; a read (design §13).

        It polls without the microscope lock, so it runs during another
        thread's action, while halted and in dry-run, and it never stops
        anything: a caller that stops waiting did not start the move and has
        no business ending it. Seeing the device idle drops its registration,
        if it outlived its action, so the next action runs.

        Raises:
            ValueError: ``timeout_s`` is negative or not finite.
            DeviceTimeoutError: Still busy at the deadline; nothing was stopped.
            Exception: Whatever reading the busy state raised.
        """
        limit_s = _resolve_timeout(timeout_s)
        deadline = time.monotonic() + limit_s
        while True:
            # Read before the poll, so that a registration made after the
            # device was seen idle (a newer give-up) is not the one dropped.
            registration = self._registered(motion.device)
            if not motion.is_busy():
                if registration is not None:
                    self._drop(motion.device, registration)
                return
            if time.monotonic() >= deadline:
                raise DeviceTimeoutError(
                    f"{motion.name} is still busy after {limit_s:g} s; `wait()` "
                    f"stops nothing, so it may still be moving. Stop it "
                    f"(`stop()`) if it should not be, or wait longer."
                )
            time.sleep(POLL_INTERVAL_S)

    def moving(self) -> tuple[str, ...]:
        """What moves: the motion an action is waiting for, then those that outlived theirs.

        It asks no device and never blocks.
        """
        with self._registry_lock:
            # One call: a stop that re-enters would break a comprehension
            # over the dict itself (FM-70).
            registrations = list(self._registry.values())
            waiting = None if self._holder is None else self._holder.waiting_for
        names = [r.motion.name for r in registrations]
        if waiting is not None and waiting not in names:
            names.insert(0, waiting)
        return tuple(names)

    # --- the safe calls ----------------------------------------------------

    def stop(self, motion: Motion) -> None:
        """Stop ``motion`` now, without the microscope lock; never refused (§13).

        The device's stop generation moves first, so every action on it that
        was called before raises ``MotionStoppedError``, even when the stop
        itself fails. The stop is sent before the log line. It runs in dry-run
        too: a stop cannot create motion. A motion that outlived its action
        is dropped once the stop is sent, unless the device still reads busy
        (it is moving); after a failed stop it stays, for the guard or for
        ``resume()``. What ``linked_stop`` links to the device is called
        first, then the device's own stop, then every line is written; while
        halted, nothing linked is called.

        A device the profile declares refuses its stop (``motion.stop_refused``)
        is still sent it: a firmware that accepts it then stops (m2 §11.2).
        Its refusal is then not a fault, and the error and the line say that a
        move under way runs to its target.

        Raises:
            HardwareError: The device cannot be stopped from smc.
            StopRefusedError: The device refused its stop, as the profile
                declares; chained from the device's own error.
            Exception: Whatever the device's stop raised, else whatever a
                linked call raised; a failed stop is a finding.
        """
        send = motion.stop
        if send is None:
            self._log(
                logging.WARNING,
                "%s: stop requested; it cannot be stopped from smc",
                motion.name,
            )
            raise HardwareError(
                f"{motion.name} cannot be stopped from smc; wait for it, or "
                f"check the stand and call `resume()`"
            )
        with self._registry_lock:
            # A stop that re-enters between the read and the write loses one
            # increment, which does no harm: the counter only has to differ
            # from what each action recorded, and no other thread can record
            # a value meanwhile, since this section holds the lock (FM-70).
            self._generations[motion.device] = (
                self._generations.get(motion.device, 0) + 1
            )
            linked = (
                ()
                if self._halted
                else tuple(s for s in self._links.get(motion.device, ()) if s.live)
            )
            for link in linked:
                # In the section that takes the snapshot: a block that reads
                # it after its link is removed cannot miss this stop.
                link.reached = True
        if linked:
            error = self.hold_log(lambda: self._stop_linked(motion, send, linked))
        else:
            error = self._send_stop(motion, send)
        if error is not None:
            try:
                raise error
            finally:
                # Exception -> traceback -> this frame -> this local: a cycle
                # that keeps the core until the cyclic collector (#148, FM-92).
                del error

    def _send_stop(self, motion: Motion, send: Callable[[], None]) -> Exception | None:
        """``motion``'s own stop, then its registration released; what it raised, if anything.

        A refusal the profile declares comes back as a ``StopRefusedError``
        chained from the device's error, so a linked call's failure, which
        ``_stop_linked`` returns after this one, keeps its own type.
        """
        error = self._send_safe(
            send,
            f"{motion.name}: stop",
            then=lambda failed: self._after_stop(motion, failed),
        )
        try:
            if error is None or not motion.stop_refused:
                return error
            return _declared_refusal(motion, error)
        finally:
            # A returned error reaches this frame through its traceback's
            # `f_back` (`_send_safe`'s frame), and the refusal reaches the
            # error through its cause (#163, FM-98).
            del error

    def _after_stop(self, motion: Motion, failed: bool) -> str:
        """The registry update after ``motion``'s own stop, and the note for its line."""
        if not failed:
            return self._release_after_stop(motion)
        return _DECLARED_LINE_NOTE if motion.stop_refused else ""

    def _stop_linked(
        self,
        motion: Motion,
        send: Callable[[], None],
        linked: tuple[StopLink, ...],
    ) -> Exception | None:
        """The linked calls, then ``motion``'s own stop, past any failure of theirs.

        An interrupt (a second Ctrl-C) in a linked call does not skip the
        device's own stop: it is re-raised once that stop is sent.
        """
        failure: Exception | None = None
        interrupted: BaseException | None = None
        error: Exception | None = None
        for link in linked:
            try:
                link.stop()
            except Exception as exc:
                failure = failure or exc
            except BaseException as exc:
                interrupted = interrupted or exc
        try:
            error = self._send_stop(motion, send)
            if interrupted is not None:
                raise interrupted
            if isinstance(error, StopRefusedError) and failure is not None:
                if isinstance(failure, StopRefusedError):
                    # Two refusals say nothing is broken, and the caller must
                    # hear of both: the link's alone left Z's own out (#224).
                    return _merged_refusal(failure, error)
                # A declared refusal is no fault, and a link that failed (PFS
                # still on, so still driving Z) is: the caller hears of it.
                return failure
            return error or failure
        finally:
            # Both were caught in this frame, so each is a cycle: exception ->
            # traceback -> this frame -> this local (#148, FM-92). The device's
            # own stop error reaches it through `_send_safe`'s `f_back` (#163).
            del interrupted, failure, error

    def safe(self, call: SafeCall, readback: Callable[[], T]) -> T:
        """Send ``call`` (closing a shutter) now, then read back; design §13.

        It never takes the microscope lock and is never refused, halted or
        not, so the light can always be cut. It runs in dry-run too. The
        device's generation moves first, so an action ``call`` wins over that
        was called before this (opening that shutter) is cancelled, or, if it
        is being sent, followed by ``call`` again. The call comes before the
        log line, as for a stop.

        Raises:
            Exception: Whatever the call raised; a failed close is a finding.
        """
        with self._registry_lock:
            # A re-entering call may lose one increment, harmlessly: see stop().
            self._generations[call.device] = self._generations.get(call.device, 0) + 1
        error = self._send_safe(call.send, call.log, level=logging.INFO)
        if error is not None:
            try:
                raise error
            finally:
                # The cycle of stop(): exception -> traceback -> frame -> local (#148, FM-92).
                del error
        return readback()

    def halt(self) -> None:
        """Refuse every action until ``resume()``; reads and the safe calls still run.

        An action already called and waiting for the lock is refused too,
        within one lock poll and even once resumed. The flag is set before
        the line is written. Inside ``hold_log``, as in the emergency stop,
        the line is written only once the stops that follow have been sent.
        """
        with self._registry_lock:
            self._halted = True
            # A re-entering halt may lose one increment, harmlessly: see stop().
            self._halt_epoch += 1
        self._log(logging.WARNING, "microscope: halted")

    def resume(self) -> None:
        """Clear the halt and drop every motion that outlived its action; starts nothing.

        It is the operator's way out after checking the stand (design §13): a
        ``State`` device that cannot be stopped, a stage that keeps answering
        busy, or one whose busy state cannot be read would otherwise refuse
        every action for good. An action called before it, while halted or
        before the halt, and still waiting for the lock, is refused: only a
        call made after ``resume()`` runs (#68).
        """
        with self._registry_lock:
            self._halted = False
            # A snapshot taken in one call, then cleared: a stop that
            # re-enters cannot break the iteration (FM-70).
            dropped = list(self._registry.values())
            self._registry.clear()
        self._log(logging.WARNING, "microscope: resumed")
        for name in [r.motion.name for r in dropped]:
            self._log(
                logging.WARNING,
                "%s: no longer tracked as moving (resume); check it before "
                "moving it again",
                name,
            )

    def hold_log(self, run: Callable[[], T]) -> T:
        """Run ``run``, keeping back every line this thread writes here until it has ended.

        Several stops in a row (the emergency stop, ``close()`` when something
        moves) are all sent before the first of their lines, the halt's
        included (FM-62, design §13). Otherwise a blocked console (a QuickEdit
        selection on Windows) holds the Z stop behind the XY stop's line, and
        a second Ctrl-C there skips it. A blocked console or a second Ctrl-C
        can then delay or cut these lines, never a stop that comes after
        them. The lines are written in the order they were logged, once
        ``run`` has returned or raised.

        Only this thread's lines are kept: another thread's stop is not held
        up by them. Nested in another ``hold_log`` on this thread, it leaves
        the writing to the outer one.

        The hold starts with the first statement inside the ``try`` and ends
        with the first statement of the ``finally``, before any line is
        written (as for a lock, FM-65): an interrupt while the lines are
        written may cut the rest, but never leaves the thread holding. A
        written record carries the time and caller of its writing, a few
        milliseconds after its stop.
        """
        if self._held.lines is not None:
            return run()
        lines: list[tuple[int, str, tuple[object, ...]]] = []
        try:
            self._held.lines = lines
            return run()
        finally:
            self._held.lines = None
            self._write_held(lines)

    def _write_held(self, lines: list[tuple[int, str, tuple[object, ...]]]) -> None:
        """Write the lines ``hold_log`` kept, in order, and leave the list empty.

        The held arguments are text: a failed stop's error is held as its
        ``repr`` (#166), since the list is a local of ``hold_log``, whose
        frame is on that error's traceback: error -> traceback -> frame ->
        list -> record -> error would be a cycle that keeps the core until
        the cyclic collector (#148, FM-92). The list is still emptied, in a
        ``finally``, so that an interrupt that cuts the writing leaves none
        behind: a line's arguments could still hold an object a caller
        passed.
        """
        try:
            for level, msg, args in lines:
                self._logger.log(level, msg, *args)
        finally:
            lines.clear()

    # --- helpers -----------------------------------------------------------

    def _generation(self, device: str | None) -> int:
        if device is None:
            return 0
        with self._registry_lock:
            return self._generations.get(device, 0)

    def _halt_mark(self) -> int | None:
        """What an action records of the halt when it is called; ``None`` if halted then."""
        with self._registry_lock:
            return None if self._halted else self._halt_epoch

    def _halted_since(self, mark: int | None) -> bool:
        """Whether the stand is halted, or was halted after ``mark`` was taken. Registry lock held."""
        return self._halted or mark is None or self._halt_epoch != mark

    def _refuse_if_halted(self, mark: int | None) -> None:
        with self._registry_lock:
            halted = self._halted_since(mark)
        if halted:
            raise MicroscopeHaltedError()

    def _refuse_if_cancelled(
        self,
        device: str | None,
        generation: int,
        halt_mark: int | None,
        cancelled: HardwareError,
    ) -> None:
        """The checks before a command: a halt, then a stop or close, since the call."""
        with self._registry_lock:
            halted = self._halted_since(halt_mark)
            moved = (
                device is not None and self._generations.get(device, 0) != generation
            )
        if halted:
            raise MicroscopeHaltedError()
        if moved:
            try:
                raise cancelled
            finally:
                # A parameter raised through this frame: exception -> traceback
                # -> frame -> local (#148, FM-92).
                del cancelled

    def _poll_until_idle(self, motion: Motion, deadline: float) -> bool:
        """Poll ``motion`` until idle (``True``) or the deadline (``False``)."""
        while True:
            if not motion.is_busy():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(POLL_INTERVAL_S)

    def _guard(self) -> None:
        """Poll every motion that outlived its action, drop the idle ones, refuse the rest.

        Called under the microscope lock. An unreadable busy state counts as
        moving (unknown beats guessed); ``stop()`` or ``resume()`` releases it.
        """
        with self._registry_lock:
            registrations = list(self._registry.items())
        moving: list[str] = []
        details: list[str] = []
        for device, registration in registrations:
            motion = registration.motion
            try:
                busy = bool(motion.is_busy())
            except Exception as exc:
                moving.append(motion.name)
                details.append(
                    f"the busy state of `{motion.name}` could not be read ({exc!r}), "
                    f"so it counts as moving"
                )
                continue
            if busy:
                moving.append(motion.name)
            else:
                self._drop(device, registration)
        if moving:
            raise MotionInProgressError(tuple(moving), "; ".join(details))

    def _registered(self, device: str) -> _Registration | None:
        with self._registry_lock:
            return self._registry.get(device)

    def _drop(self, device: str, registration: _Registration) -> None:
        """Drop ``registration`` if it is still the device's; a newer one stays.

        A stop that re-enters between the check and the removal may have
        dropped it already (FM-70), so the removal tolerates its absence.
        """
        with self._registry_lock:
            if self._registry.get(device) is registration:
                self._registry.pop(device, None)

    def _keep_while_moving(self, motion: Motion, registration: _Registration) -> str:
        """Drop a give-up's ``registration`` if the device reads idle; return a log note.

        A busy state that cannot be read, or a check interrupted before it
        answers, keeps it: unknown counts as moving.
        """
        try:
            busy = bool(motion.is_busy())
        except Exception as exc:
            note = f"; its busy state cannot be read ({exc!r})"
        else:
            if not busy:
                self._drop(motion.device, registration)
                return ""
            note = "; it still reads busy"
        return f"{note}, so it counts as moving until it is idle"

    def _give_up_note(
        self, motion: Motion, registration: _Registration, failed: bool
    ) -> str:
        """The note on a give-up's line: the declaration of a failed stop, then the busy note.

        The CLI line says that a move on a declared role runs to its target,
        so the log must not name the failure alone (#224). The registration
        is checked in every case: ``_keep_while_moving`` drops it once the
        device reads idle, and the line is written whatever it answers.
        """
        declared = _DECLARED_LINE_NOTE if failed and motion.stop_refused else ""
        return declared + self._keep_while_moving(motion, registration)

    def _track(self, motion: Motion) -> _Registration:
        registration = _Registration(motion)
        with self._registry_lock:
            self._registry[motion.device] = registration
        return registration

    def _release_after_stop(self, motion: Motion) -> str:
        """After a sent stop: drop the device's registration unless it still reads busy."""
        registration = self._registered(motion.device)
        if registration is None:
            return ""
        try:
            busy = bool(motion.is_busy())
        except Exception as exc:
            # FM-19: an unreadable device must not lock the stand for good.
            self._drop(motion.device, registration)
            return (
                f"; its busy state cannot be read ({exc!r}), so it is no longer "
                f"tracked as moving: check the device before moving it again"
            )
        if busy:
            return "; it still reads busy, so it stays tracked as moving"
        self._drop(motion.device, registration)
        return ""

    def _give_up(
        self,
        motion: Motion,
        why: str,
        *,
        registered: Callable[[], object] | None = None,
    ) -> tuple[str, StopOutcome]:
        """Stop a motion its action stops watching, keep it registered while it moves, then log.

        The motion is registered before the stop is sent, since unknown counts
        as moving, and dropped only once the device reads idle: a second
        Ctrl-C inside the stop call then leaves the stand refusing actions,
        not free with a moving stage (#68). A give-up does not advance the
        stop generation: it cancels nobody else's action (design §13). It
        never raises on its own account, so a failed stop never masks the
        failure that caused the give-up. Returns what happened, for the error
        message, and the stop's outcome, for the note ``_move`` leaves on
        the exception that ended the wait (m2 §11.4). A refusal the profile
        declares says that the move runs to its target, not that the stop
        failed.

        ``registered`` runs right after the registration, before the stop, the
        busy check and the log line. The holder uses it to stop waiting for
        the motion: the registry now carries it, so a contender waits for the
        lock and meets the guard, instead of being refused or let through
        depending on how long the stop and a log handler take (m1 §13, #101).
        """
        registration = self._track(motion)
        if registered is not None:
            registered()
        send = motion.stop
        if send is None:
            note = self._keep_while_moving(motion, registration)
            self._log(
                logging.WARNING,
                "%s: gave up after %s; it cannot be stopped from smc%s",
                motion.name,
                why,
                note,
            )
            return (
                "it cannot be stopped from smc, so it may still be moving",
                StopOutcome.impossible,
            )
        error = self._send_safe(
            send,
            f"{motion.name}: stop after {why}",
            then=lambda failed: self._give_up_note(motion, registration, failed),
        )
        try:
            if error is None:
                return "the stop was sent", StopOutcome.accepted
            if motion.stop_refused:
                return _GAVE_UP_DECLARED, StopOutcome.refused
            return (
                f"the stop failed ({error!r}), so it may still be moving",
                StopOutcome.failed,
            )
        finally:
            # A returned error reaches this frame through its traceback's
            # `f_back` (`_send_safe`'s frame): exception -> traceback -> frame
            # -> local (#163, FM-98).
            del error

    def _send_safe(
        self,
        send: Callable[[], object],
        what: str,
        *,
        then: Callable[[bool], str] | None = None,
        level: int = logging.WARNING,
    ) -> Exception | None:
        """Send a safe call, update the registry (``then``), and only then log (FM-62).

        Every stop and every close goes through here (``stop()``, a give-up,
        the resend after a command, ``safe()``), so the order lives in one
        place: a blocked console or a second Ctrl-C can delay or cut the log
        line, never the call or the registry update. ``then`` is told whether
        the call failed and returns a note for the log line; a failure is
        logged at WARNING whatever ``level``. Returns what the call raised, if
        anything; it never raises it. A call interrupted before it returned (a
        second Ctrl-C) is logged as such, since it may not have got through,
        and the interrupt goes on.
        """
        error: Exception | None = None
        try:
            send()
        except Exception as exc:
            error = exc
        except BaseException:
            self._log(
                logging.WARNING,
                "%s was interrupted before it returned, so it may not have "
                "reached the device",
                what,
            )
            raise
        note = ""
        try:
            if then is not None:
                note = then(error is not None)
        finally:
            # Written even when ``then`` was interrupted (a Ctrl-C in its busy
            # check): the call was sent, and the log must say so.
            if error is None:
                self._log(level, "%s%s", what, note)
            else:
                # `%s` of the text, not `%r` of the error: a record that keeps
                # the error keeps its traceback (FM-92); the line is the same.
                self._log(
                    logging.WARNING, "%s failed (%s)%s", what, _repr_of(error), note
                )
        try:
            return error
        finally:
            # Caught in this frame, so exception -> traceback -> this frame ->
            # this local is a cycle; the caller has the exception now (#148, FM-92).
            del error

    def _log(self, level: int, msg: str, *args: object) -> None:
        """Write a line now, or keep it for the ``hold_log`` this thread is inside.

        Every line the ``Executor`` writes goes through here, so a hold
        cannot miss one. Written now, the record names the caller, as a
        direct call would.
        """
        held = self._held.lines
        if held is None:
            self._logger.log(level, msg, *args, stacklevel=2)
        else:
            held.append((level, msg, args))


def _declared_refusal(motion: Motion, error: Exception) -> StopRefusedError:
    """The ``StopRefusedError`` of ``motion``, caused by the device's own ``error``.

    Built here, not in ``_send_stop``: this frame is on no traceback, so the
    refusal it holds makes no cycle (FM-98).
    """
    refused = StopRefusedError((motion.name,))
    refused.__cause__ = error
    return refused


def _merged_refusal(link: StopRefusedError, own: StopRefusedError) -> StopRefusedError:
    """One ``StopRefusedError`` for a linked call and a device that both refused.

    Names in the order the stops were sent, the link's first, each once, with
    the default message. Its cause is the device's own refusal's, the error of
    the device the caller asked to stop (m2 §11.11 E1). A module function, like
    ``_declared_refusal``: no frame that is on a traceback holds an error
    (FM-98).
    """
    merged = StopRefusedError(tuple(dict.fromkeys((*link.refused, *own.refused))))
    merged.__cause__ = own.__cause__
    return merged


def _repr_of(error: BaseException) -> str:
    """``repr(error)`` for a log line; the type's name when the repr itself fails.

    The line used to hand the error to ``logging``, which swallows a formatting
    failure; formatted here, a failing ``__repr__`` would replace the stop's own
    error, which ``_send_safe`` never raises (#166).
    """
    try:
        return repr(error)
    except Exception:
        return f"<{type(error).__name__}: its repr failed>"


def _resolve_timeout(timeout_s: float | Callable[[], float]) -> float:
    value = float(timeout_s() if callable(timeout_s) else timeout_s)
    if not math.isfinite(value) or value < 0:
        # nan would make the deadline comparison always false: an endless wait.
        raise ValueError(f"timeout_s must be finite and >= 0, got {value!r}")
    return value
