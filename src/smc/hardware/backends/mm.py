"""Micro-Manager implementations of the capabilities (design §6).

Each class wraps one device label of a ``CMMCorePlus`` and nothing else: it
does not choose the device (roles do, #6) and does not own the core (the
facade does, #8). Every action goes through the microscope's ``Executor``,
so all of them share one lock and honour dry-run.

Hardware behaviour encoded here:

* **Explicit labels.** Stage and shutter calls pass the device label to
  MMCore instead of relying on the core's "current" XY/focus/shutter slot, so
  a stand with several stages (the Ti2 has four ``XYStage`` devices, FM-13)
  moves the one the role names.
* **Readback.** A mutation returns what the device reports afterwards, not
  what was asked: stages round to their step size, cameras clamp exposure.
* **One lock section per action** (design §13). A move checks, commands,
  waits and reads back while it holds the microscope lock, so its target
  and its readback are its own; there is no ``wait=False``. Reads (``wait()``
  included), ``stop()`` and closing a shutter skip the lock: MMCore
  serialises calls to one adapter, so they are safe during a move, and a
  stop gets through a plate traverse. A move's deadline is the core
  timeout, which the facade raises to 60 s because a plate traverse
  outlasts MMCore's 5 s default (FM-10); a move that gives up stops the
  stage first (FM-17).
* **A device fault is a ``HardwareError``** (#93, FM-79). MMCore raises a bare
  ``RuntimeError`` for it; each class reaches the core through
  ``as_hardware_errors``, which names the role and the call. A
  ``HardwareError`` raised inside a core call (a halt, a refusal) and any
  exception that is not a ``RuntimeError`` pass untouched. What
  ``Microscope.__init__`` reads from the core is not translated.
* **Pixel size is measured or unknown.** MMCore's calibrated value when it
  has one, else the profile's value for the current objective, else ``0.0``.
* **Dry-run reads real state.** Safety checks and the position a relative
  move starts from use live reads; only the mutation is skipped.
* **Moving Z switches PFS off** on the Nikon stands (micro-manager #1815,
  FM-12). On a stand with an autofocus, a Z move suspends it, moves and
  engages it again, as one compound that no other action can come between
  (m2 §3.4), and engages it again only after a move that completed (FM-88).
  The operator's Z stop wins over the relock: while PFS locks again, or a
  locked ``focus_by_um`` moves its offset, ``ZStage.stop()`` switches it off
  first, since PFS searching or following its offset drives Z.
* **The continuous-focus calls act on a core slot** (FM-87): they take no
  label, so every call first checks that the AutoFocus slot still names the
  autofocus role, as the camera calls do for the camera slot.
"""

from __future__ import annotations

import functools
import logging
import math
import os
import secrets
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager, suppress
from dataclasses import dataclass
from types import MappingProxyType, TracebackType
from typing import (
    TYPE_CHECKING,
    Any,
    Generic,
    Literal,
    NamedTuple,
    NoReturn,
    Protocol,
    TypeVar,
    cast,
    runtime_checkable,
)

from smc.hardware.capabilities import (
    XY,
    ChannelPreset,
    FocusReference,
    FocusStabilized,
    FocusStep,
    Limits,
    PropertyInfo,
)
from smc.hardware.channels import (
    check_preset_name,
    check_value,
    forbidden_settings,
    python_shutter_setting,
    replace_preset,
    setting_matches,
)
from smc.hardware.errors import (
    AutofocusExcursionError,
    AutofocusLostError,
    AutofocusUnsupportedError,
    CapabilityMissingError,
    DeviceTimeoutError,
    HardwareError,
    MicroscopeHaltedError,
    MotionStoppedError,
    SafetyRefusedError,
    TurnZNotRestoredError,
)
from smc.hardware.offset_law import (
    SeedOutcome,
    agreed_z_um,
    place_constant_um,
    seed_offset,
)
from smc.hardware.profile import (
    MAX_Z_OFFSET_UM,
    TURN_Z_STEP_TOLERANCE_UM,
    OffsetLaw,
    TurnZStep,
)
from smc.hardware.roles import Role, device_type_name
from smc.hardware.safety import (
    POLL_INTERVAL_S,
    Landing,
    Motion,
    SafeCall,
    SegmentPlan,
    Step,
    StopLink,
    ZFrame,
    _named,
    line_coords_um,
    segment_targets_um,
)

if TYPE_CHECKING:
    from pathlib import Path

    import numpy as np
    from pymmcore_plus import CMMCorePlus

    from smc.hardware.capabilities import (
        Autofocus,
        Condenser,
        LightSource,
        ObjectiveOffset,
        ZStage,
    )
    from smc.hardware.safety import Executor, Safety

__all__ = [
    "DEFAULT_LOCK_TIMEOUT_S",
    "FRESH_READ_WINDOW_S",
    "INTENSITY_HINTS",
    "MAX_LOCK_TIMEOUT_S",
    "TURN_Z_SETTLE_S",
    "TURN_Z_STILL_UM",
    "Z_FRAME_ABSOLUTE",
    "Z_FRAME_ADVICE_PROPERTY",
    "Z_FRAME_PROPERTY",
    "Z_ORIGIN_PROPERTY",
    "Z_STOP_OUTCOME_WAIT_S",
    "MMAutofocus",
    "MMCamera",
    "MMChannels",
    "MMCondenser",
    "MMLightSource",
    "MMObjectiveTurret",
    "MMProperties",
    "MMShutter",
    "MMXYStage",
    "MMZStage",
    "ZInterlock",
    "as_hardware_errors",
    "autofocus_offset_motion",
    "read_z_frame",
]

#: How long a lock is waited for when the profile sets no ``[autofocus]
#: lock_timeout_s``. It is nikon-control's figure, never measured, so it is
#: labelled as assumed wherever it shows (m2 §3.2). Read at call time.
DEFAULT_LOCK_TIMEOUT_S = 5.0
#: How long a call that a Z stop reached waits for that stop's switch-off to
#: return before it reports (FM-97, m2 §3.3.1). Assumed: MMCore's default
#: device timeout, never measured on a PFS. Read at call time, so that a test
#: can shorten it.
Z_STOP_OUTCOME_WAIT_S = 5.0
#: The longest lock wait ``engage`` accepts: the wait holds the microscope
#: lock, so every other action waits behind it (FM-32).
MAX_LOCK_TIMEOUT_S = 600.0
#: The longest settle window ``[autofocus] settle_s`` may set (m2 §12.3): it
#: holds the microscope lock, as the lock wait does.
_MAX_SETTLE_S = 60.0

#: The note a message carries when the lock wait is the default.
_ASSUMED_TIMEOUT = " (assumed: the profile sets no [autofocus] lock_timeout_s)"
_NO_FACTORS: Mapping[str, float] = MappingProxyType({})
_NO_LAWS: Mapping[str, OffsetLaw] = MappingProxyType({})
#: The pause between the three Z reads under the first of two locks, whose
#: median gives this place's constant: chosen, not measured (m2 §12.14 D30).
#: Read at call time, so that a test can shorten it.
_CONSTANT_READ_GAP_S = 0.1
#: How many Z reads under the first of two locks must agree (m2 §12.14 D30).
_CONSTANT_READS = 3

logger = logging.getLogger("smc.hardware.backends.mm")

#: What a device fault advises, unless a known answer names its cause better.
_DEVICE_HINT = "check the device: power, cable, another program holding it"

#: What the operator does when the gate could not close the shutter it opened
#: (m4 §13.2 D3, §14.3 D8). ``smc light off`` and the page's *Light off* close
#: every shutter a snap may open, the TL shutter the slot may hold included, and
#: say which did not close; one that still does not is closed from the stand's
#: own software. Before #1013 this said that ``smc light off`` reached the
#: light-source role only, which sent the operator past the device that was lit.
_STILL_LIT_ADVICE = (
    "Look at the stand: `smc light off` or the page's Light off closes every "
    "shutter a snap may open and says which did not close; close one that did "
    "not from the stand's own software. This process's exit handler, where the "
    "stand has one, tries to darken it once more"
)

#: The Ti2-E nosepiece's answer with an objective not seated (session 3, #406).
_BETWEEN_POSITIONS = "Cannot get current position label"

#: The advice for that answer. Session 3 (#406): the 10x was left between two
#: positions, and "power, cable" sent the operator to the wrong place; seating it
#: from the stand then finished the interrupted turn, whose restore raised Z from
#: 485 to 3657 µm by itself. The restore goes back to the height before the turn,
#: so lowering Z first would not stop it: the clearance is what protects a plate.
_TURRET_HINT = (
    "the turret is likely between two positions: seat an objective from the "
    "stand (if it is seated, check the device: power, cable, another program "
    "holding it). Seating it may finish an interrupted turn and raise Z by "
    "itself to its height before that turn: check the clearance under the "
    "objective, or take the plate off, first"
)


class _FaultTranslator:
    """Forwards every call to the core; a ``RuntimeError`` becomes a ``HardwareError``.

    Stateless and lock-free on purpose: a stop runs through it from a signal
    handler (FM-70), so it adds nothing to ``__getattr__``. ``stop_refused``
    is fixed at construction, from the profile: a ``stop`` that faults on a
    role the profile declares to refuse it is no broken device, so its message
    carries no hint to look at the cable (#545).
    """

    __slots__ = ("_core", "_role", "_stop_refused")

    def __init__(
        self, core: CMMCorePlus, role: str, *, stop_refused: bool = False
    ) -> None:
        self._core = core
        self._role = role
        self._stop_refused = stop_refused

    def __getattr__(self, name: str) -> Any:
        # copy and pickle probe dunders on a wrapper whose slots are not filled
        # yet, and ``hasattr(x, "__len__")`` must not find one.
        if name.startswith("__"):
            raise AttributeError(name)
        attr = getattr(self._core, name)
        if not callable(attr):
            return attr

        @functools.wraps(attr)
        def call(*args: Any, **kwargs: Any) -> Any:
            try:
                return attr(*args, **kwargs)
            except HardwareError:
                # First: HardwareError is a RuntimeError (FM-79), and a callback
                # inside a command may raise the halt or a refusal.
                raise
            except RuntimeError as exc:
                raise HardwareError(self._message(name, args, kwargs, exc)) from exc

        return call

    def _message(
        self, name: str, args: tuple[Any, ...], kwargs: dict[str, Any], exc: Exception
    ) -> str:
        shown = ", ".join(
            [*map(repr, args), *(f"{k}={v!r}" for k, v in kwargs.items())]
        )
        text = _named(exc)
        between = (
            self._role == Role.objective_turret.value and _BETWEEN_POSITIONS in text
        )
        hint = _TURRET_HINT if between else _DEVICE_HINT
        message = f"{self._role}: {name}({shown}) failed ({text})"
        # A refusal the profile declares is expected, and "power, cable" sent
        # the operator to a cable for it (Ti2-E session 5, #545; the same hint
        # misled for a turret in session 3, #406). The stop's own line carries
        # the declaration; any other call on the role keeps its hint.
        if not (self._stop_refused and name == "stop"):
            message += f"; {hint}"
        # An adapter's bytes may not be UTF-8 (FM-05): one lone surrogate and
        # the message can be neither logged nor serialised.
        return message.encode("utf-8", "replace").decode("utf-8")


def as_hardware_errors(
    core: CMMCorePlus, role: str, *, stop_refused: bool = False
) -> CMMCorePlus:
    """``core``, with a device fault raised as a ``HardwareError`` naming ``role`` and the call.

    MMCore reports a fault (a serial timeout, a camera that does not answer, an
    unplugged cable) as a bare ``RuntimeError``, which the CLI can only call a
    bug. ``HardwareError`` is itself a ``RuntimeError``, so it, and every
    other exception, passes untouched (design §2, §6; FM-79). The cast keeps
    mypy checking every call on the core; the proxy is stateless and holds no
    lock, so a stop can run through it from a signal handler (FM-70).

    ``stop_refused`` is the profile's declaration for ``role`` (``[safety]
    stop_refused_by``): the message of a failed ``stop`` then drops the advice
    to check the device, which is for a fault and not for an expected refusal.
    """
    return cast("CMMCorePlus", _FaultTranslator(core, role, stop_refused=stop_refused))


def _motion(
    core: CMMCorePlus,
    label: str,
    name: str,
    *,
    stoppable: bool,
    stop_refused: bool = False,
) -> Motion:
    def stop() -> None:
        core.stop(label)

    return Motion(
        device=label,
        name=name,
        is_busy=lambda: bool(core.deviceBusy(label)),
        stop=stop if stoppable else None,
        stop_refused=stop_refused,
    )


def autofocus_offset_motion(
    core: CMMCorePlus, label: str, *, stop_refused: bool = False
) -> Motion:
    """The ``autofocus_offset`` device's move, as the ``Executor`` sees it (m2 §3.6).

    One definition for ``MMAutofocus``, which waits for it, and for the
    emergency stop, which stops that device by its role (m2 §3.11): the same
    key, so that the stop cancels the move under way, and the same name in
    the lines. Both pass the profile's declaration (``stop_refused``, m2
    §11.4), so both build the same ``Motion``.
    """
    role = Role.autofocus_offset.value
    return _motion(
        as_hardware_errors(core, role, stop_refused=stop_refused),
        label,
        f"{role} {label}",
        stoppable=True,
        stop_refused=stop_refused,
    )


def _core_timeout(core: CMMCorePlus) -> Callable[[], float]:
    """The core timeout in seconds, resolved inside the action (design §2, §13)."""
    return lambda: core.getTimeoutMs() / 1000.0


def _finite_start(name: str, start: tuple[float, ...]) -> tuple[float, ...]:
    """The position a move is cut from, or a ``HardwareError`` before anything is sent.

    A stage that reads ``nan`` gives no line to cut along, and a guess would
    send segments nobody planned (m2 §11.12 D2: the start is read, never
    assumed).
    """
    if not all(math.isfinite(value) for value in start):
        shown = start[0] if len(start) == 1 else start
        raise HardwareError(
            f"{name} read its position as {shown} µm, not a finite position, so the "
            f"move cannot be cut into segments; nothing was sent. Read the "
            f"position, and check the device: power, cable, another program "
            f"holding it"
        )
    return start


#: How long a readback that is not what was set is read again before it is
#: believed (m2 §8.11 D1). Assumed: the Ti2-E's DiaLamp read the previous
#: value 9 ms after a set and the new one 0.3 s after, and nothing longer
#: was measured. The visit that measures the lag may set another value.
FRESH_READ_WINDOW_S = 1.0

T = TypeVar("T")


@dataclass(frozen=True)
class _Reread(Generic[T]):
    """What ``_reread`` found: the last read, whether it was fresh, how long it took."""

    value: T
    fresh: bool
    waited_s: float


def _reread(read: Callable[[], T], is_fresh: Callable[[T], bool]) -> _Reread[T]:
    """Read until ``is_fresh`` accepts a read, or ``FRESH_READ_WINDOW_S`` has passed (FM-188).

    A device may answer a read right after a set with the value it held
    before (the Ti2-E's DiaLamp did, 9 ms after a set), so a readback that
    stands for what the device now holds is read again, every
    ``POLL_INTERVAL_S``, before it is believed. A read that is fresh at once
    costs one read and no sleep. At the end of the window the last read is
    returned with ``fresh`` false, never the first. The window is read at the
    call, so that a test can shorten it, and a read that raises propagates.
    It logs nothing: its callers do, so that a caller that already warns at
    the bound does not warn twice.
    """
    window_s = FRESH_READ_WINDOW_S
    started = time.monotonic()
    value = read()
    if is_fresh(value):
        return _Reread(value, True, 0.0)
    while True:
        waited_s = time.monotonic() - started
        if waited_s >= window_s:
            return _Reread(value, False, waited_s)
        time.sleep(POLL_INTERVAL_S)
        value = read()
        if is_fresh(value):
            # At least the sleep that came before this read: on Windows below
            # Python 3.13 ``time.monotonic()`` ticks every 15.6 ms, so two
            # reads 10 ms apart can measure 0.0, and a caller that tells a read
            # that waited (INFO) from one that did not would lose the line.
            return _Reread(
                value, True, max(time.monotonic() - started, POLL_INTERVAL_S)
            )


def _reads_as_set(value: float, read: float) -> bool:
    """Whether ``read`` is ``value`` as a device may format it back (m2 §8.11 D1).

    The demo reads four decimals (``'50.0000'``) and MMCore writes a double
    with six, so a readback needs a tolerance of that order: the absolute one
    covers small values, where a relative one is nothing.
    """
    return math.isclose(read, value, rel_tol=1e-6, abs_tol=1e-4)


class MMXYStage:
    """``XYStage`` over one Micro-Manager XY stage device."""

    def __init__(
        self, core: CMMCorePlus, label: str, executor: Executor, safety: Safety
    ) -> None:
        refused = Role.xy_stage.value in safety.stop_refused_by
        self._core = as_hardware_errors(core, Role.xy_stage.value, stop_refused=refused)
        self._label = label
        self._executor = executor
        self._safety = safety
        # From the proxied core: a busy poll or a stop that faults is a
        # HardwareError too, and the Executor treats it as a failed wait (FM-19).
        self._motion = _motion(
            self._core,
            label,
            f"xy_stage {label}",
            stoppable=True,
            stop_refused=refused,
        )

    def _read_position(self) -> XY:
        return XY(
            float(self._core.getXPosition(self._label)),
            float(self._core.getYPosition(self._label)),
        )

    def position_um(self) -> XY:
        """Where the stage reports it is."""
        return self._executor.read(self._read_position)

    def _step(self, log: str, x_um: float, y_um: float) -> Step[XY]:
        return Step(
            log=log,
            send=lambda: self._core.setXYPosition(self._label, x_um, y_um),
            readback=self._read_position,
            dry_result=XY(x_um, y_um),
        )

    def _move(self, description: str, step: Callable[[], Step[XY]]) -> XY:
        return self._executor.do(
            description, step, motion=self._motion, timeout_s=_core_timeout(self._core)
        )

    def _segmented(self, description: str, plan: Callable[[], SegmentPlan[XY]]) -> XY:
        return self._executor.segmented(
            description, plan, motion=self._motion, timeout_s=_core_timeout(self._core)
        )

    def _plan(
        self, log: str, start: XY, x_um: float, y_um: float, cap: float
    ) -> SegmentPlan[XY]:
        """The move from ``start`` to ``(x_um, y_um)``, cut at ``cap`` (m2 §11.12.5)."""
        here = _finite_start(self._motion.name, (start.x_um, start.y_um))
        return SegmentPlan(
            log=log,
            targets=segment_targets_um(here, (x_um, y_um), cap, key="max_segment_um"),
            step=lambda line, end: self._step(line, end[0], end[1]),
            position=lambda xy: (xy.x_um, xy.y_um),
            key="max_segment_um",
            max_segment_um=cap,
        )

    def move_to_um(self, x_um: float, y_um: float) -> XY:
        """Move to an absolute position (soft limits apply, no jog guard).

        Returns where the stage landed, once it reports idle (§13). A UI that
        must stay responsive moves from a worker thread: reads and ``stop()``
        never wait for the microscope lock. With ``[safety] max_segment_um``
        set, a longer move is sent in segments, cut from the position read
        inside the action (m2 §11.12).
        """
        x_um, y_um = float(x_um), float(y_um)
        self._safety.check_xy_target_um(x_um, y_um)
        description = f"xy_stage: move_to {line_coords_um((x_um, y_um))} µm"
        cap = self._safety.max_segment_um
        if cap is None:
            return self._move(description, lambda: self._step(description, x_um, y_um))
        return self._segmented(
            description,
            lambda: self._plan(description, self._read_position(), x_um, y_um, cap),
        )

    def move_by_um(self, dx_um: float, dy_um: float, *, force: bool = False) -> XY:
        """Move relative to the live position; jog-guarded unless ``force``.

        The target is computed from a position read inside the action, after
        the guard, and moved to absolutely: the soft-limit check sees the real
        destination, and no other caller can move the stage in between. With
        ``[safety] max_segment_um`` set, the jog guard still sees the whole
        offset, and a longer move is cut from that same read (m2 §11.12).
        """
        dx_um, dy_um = float(dx_um), float(dy_um)
        self._safety.check_jog_um(dx_um, dy_um, force=force)
        description = f"xy_stage: move_by {line_coords_um((dx_um, dy_um))} µm"

        def target() -> tuple[XY, str, float, float]:
            here = self._read_position()
            x_um, y_um = here.x_um + dx_um, here.y_um + dy_um
            self._safety.check_xy_target_um(x_um, y_um)
            log = f"{description} to {line_coords_um((x_um, y_um))} µm"
            return here, log, x_um, y_um

        cap = self._safety.max_segment_um
        if cap is None:

            def relative() -> Step[XY]:
                _, log, x_um, y_um = target()
                return self._step(log, x_um, y_um)

            return self._move(description, relative)

        def plan() -> SegmentPlan[XY]:
            here, log, x_um, y_um = target()
            return self._plan(log, here, x_um, y_um, cap)

        return self._segmented(description, plan)

    def wait(self, timeout_s: float | None = None) -> None:
        """Block until idle; ``DeviceTimeoutError`` after ``timeout_s`` (default: core timeout).

        A read (§13): it never takes the microscope lock and never stops the
        stage, so it can watch a move made by another thread, or by hand.
        """
        self._executor.wait(
            self._motion, _core_timeout(self._core) if timeout_s is None else timeout_s
        )

    def is_busy(self) -> bool:
        """Whether the stage reports it is still moving."""
        return self._executor.read(lambda: bool(self._core.deviceBusy(self._label)))

    def stop(self) -> None:
        """Stop the stage now, without waiting for the microscope lock (§13)."""
        self._executor.stop(self._motion)

    def limits_um(self) -> tuple[Limits, Limits] | None:
        """The configured soft limits as ``(x, y)``; ``None`` when none are configured."""
        limits = self._safety.xy_soft_limits_um
        if limits is None:
            return None
        (x_low, x_high), (y_low, y_high) = limits
        return (Limits(x_low, x_high), Limits(y_low, y_high))


@runtime_checkable
class ZInterlock(Protocol):
    """What ``MMZStage`` needs of an autofocus to move Z under it (m2 §3.4); internal.

    ``MMAutofocus`` and ``MMFocusStabilizer`` implement it; the facade
    interlocks any autofocus that does, whatever its class (m4 §11.7), so it
    is checked at run time. Both calls run only inside the Z move's
    compound, so no other action comes between the suspend, the move and
    the relock. ``str()`` of an interlock names it in the Z stage's log lines
    (``autofocus PFS``).
    """

    def suspend(self, reason: str) -> bool:
        """Switch it off if it is engaged; ``True``: it was engaged and is now off."""
        ...

    def relock(self, reason: str, *, z_um: float | None) -> None:
        """Engage it with the profile's timeout; no lock: ``AutofocusLostError``."""
        ...


#: The focus device's property that says the frame of its Z (m4 §15.2 D3);
#: a device without it declares none, and its Z is taken as absolute.
Z_FRAME_PROPERTY = "Frame"
#: The one ``Frame`` value the layer reads as absolute; any other is in doubt.
Z_FRAME_ABSOLUTE = "absolute"
#: Where the stand's own display reads 0, in the drive's frame, in µm.
Z_ORIGIN_PROPERTY = "MeasurementOrigin-um"
#: What to do while the frame is in doubt, as the device words it.
Z_FRAME_ADVICE_PROPERTY = "FrameAdvice"


def read_z_frame(core: CMMCorePlus, label: str) -> ZFrame | None:
    """The frame the focus device ``label`` declares for its Z, read live (m4 §15.2 D3).

    By property name, never by vendor: a future bridge that declares
    ``Frame`` gets the same guard, and no plugin names the Zeiss. ``None``
    when the device declares no frame. A ``Frame`` read that raises is in
    doubt with its cause (unknown beats guessed, FM-19), logged at DEBUG
    only: the refusal carries it. The origin is ``None`` when it is absent,
    its read raises or it is not finite; unicore returns a float and FakeCore
    a str, so it goes through ``float()``. The advice is ``""`` when absent or
    its read raises.
    """
    if not core.hasProperty(label, Z_FRAME_PROPERTY):
        return None
    origin_um: float | None = None
    try:
        if core.hasProperty(label, Z_ORIGIN_PROPERTY):
            origin_um = float(core.getProperty(label, Z_ORIGIN_PROPERTY))
    except Exception as exc:
        logger.debug("%s: %s could not be read: %s", label, Z_ORIGIN_PROPERTY, exc)
        origin_um = None
    if origin_um is not None and not math.isfinite(origin_um):
        origin_um = None
    advice = ""
    try:
        if core.hasProperty(label, Z_FRAME_ADVICE_PROPERTY):
            advice = str(core.getProperty(label, Z_FRAME_ADVICE_PROPERTY))
    except Exception as exc:
        logger.debug(
            "%s: %s could not be read: %s", label, Z_FRAME_ADVICE_PROPERTY, exc
        )
        advice = ""
    try:
        value = str(core.getProperty(label, Z_FRAME_PROPERTY))
    except Exception as exc:
        logger.debug("%s: %s could not be read: %s", label, Z_FRAME_PROPERTY, exc)
        return ZFrame(
            absolute=False,
            origin_um=origin_um,
            cause=(
                f"{label}: its frame could not be read: {type(exc).__name__}: {exc}"
            ),
            advice=advice,
        )
    if value == Z_FRAME_ABSOLUTE:
        return ZFrame(absolute=True, origin_um=origin_um, cause="", advice=advice)
    return ZFrame(
        absolute=False,
        origin_um=origin_um,
        cause=f"{label} reports {Z_FRAME_PROPERTY} = {value!r}",
        advice=advice,
    )


class MMZStage:
    """``ZStage`` over one Micro-Manager stage (focus) device.

    With an autofocus (``autofocus`` returns its interlock), a move runs as
    one compound: the guards, the suspend, the move and, only once the move
    has returned normally, the relock (m2 §3.4). The interlock is asked for at
    each move, never cached: the facade builds the autofocus lazily, and an
    autofocus overridden since is no longer interlocked.
    """

    def __init__(
        self,
        core: CMMCorePlus,
        label: str,
        executor: Executor,
        safety: Safety,
        *,
        autofocus: Callable[[], ZInterlock | None] = lambda: None,
    ) -> None:
        refused = Role.focus.value in safety.stop_refused_by
        self._core = as_hardware_errors(core, Role.focus.value, stop_refused=refused)
        self._label = label
        self._executor = executor
        self._safety = safety
        self._motion = _motion(
            self._core,
            label,
            f"z {label}",
            stoppable=True,
            stop_refused=refused,
        )
        self._autofocus = autofocus

    def _read_position(self) -> float:
        return float(self._core.getPosition(self._label))

    def position_um(self) -> float:
        """Where the drive reports it is."""
        return self._executor.read(self._read_position)

    def _step(self, log: str, z_um: float) -> Step[float]:
        # The end read is compared with the target, and read again for the
        # profile's wait where it says one (m2 §16): the wait is read here, at
        # each move, never cached.
        return Step(
            log=log,
            send=lambda: self._core.setPosition(self._label, z_um),
            readback=self._read_position,
            dry_result=z_um,
            landing=Landing((z_um,), lambda z: (z,), self._safety.z_landing_wait_s),
        )

    def _move(
        self, description: str, step: Step[float] | Callable[[], Step[float]]
    ) -> float:
        return self._executor.do(
            description, step, motion=self._motion, timeout_s=_core_timeout(self._core)
        )

    def move_to_um(self, z_um: float, *, keep_autofocus: bool = True) -> float:
        """Move to an absolute position (soft limits apply).

        Returns where the drive landed, once it reports idle (§13), as for
        ``XYStage.move_to_um``. Under an engaged autofocus, the readback is
        the one taken before the relock: once it holds focus again, the drive
        reads where the autofocus holds it. Refused while the drive declares
        the frame of its Z in doubt, whatever the caller computed the target
        from: a jog is ``move_by_um`` (m4 §15.2 D5).
        """
        z_um = float(z_um)
        self._safety.check_z_absolute_target_um(z_um)
        description = f"z: move_to {line_coords_um((z_um,))} µm"
        return self._interlocked(
            description,
            lambda: self._step(description, z_um),
            lambda cap: self._plan(description, self._read_position(), z_um, cap),
            keep_autofocus,
        )

    def move_by_um(
        self, dz_um: float, *, force: bool = False, keep_autofocus: bool = True
    ) -> float:
        """Move relative to the live position; jog-guarded unless ``force``.

        The anchor is read inside the action, as for ``XYStage.move_by_um``.
        ``force`` passes the jog guard only: the soft limits apply to the
        target, read inside the action, and cannot be forced. Under an
        autofocus, the anchor is read before the suspend and the move sent is
        absolute, so a drive that settles after PFS lets go cannot shift it.
        While the drive declares the frame of its Z in doubt, a jog stays
        allowed within the jog limit, its target is not compared with the soft
        limits (they are written in the other frame), and its line says so
        when limits are declared (m4 §15.2 D5).
        """
        dz_um = float(dz_um)
        self._safety.check_z_jog_um(dz_um, force=force)
        base = f"z: move_by {line_coords_um((dz_um,))} µm"
        unjudged = ""
        if self._safety.declared_z_soft_limits_um is not None:
            frame = self._safety.read_z_frame()
            if frame is not None and not frame.absolute:
                unjudged = (
                    "; the frame of Z is in doubt: the soft limits are not compared"
                )
        description = f"{base}{unjudged}"

        def target() -> tuple[float, str, float]:
            here = self._read_position()
            z_um = here + dz_um
            if unjudged or self._safety.declared_z_soft_limits_um is None:
                self._safety.check_z_target_um(z_um)
            else:
                # The line said the limits judge it: a frame that reads in doubt
                # now (a read that failed in between) refuses the jog rather than
                # sending it unjudged under a line that says otherwise (FM-155).
                self._safety.check_z_jog_target_um(z_um, dz_um)
            return here, f"{base} to {line_coords_um((z_um,))} µm{unjudged}", z_um

        def relative() -> Step[float]:
            _, log, z_um = target()
            return self._step(log, z_um)

        def plan(cap: float) -> SegmentPlan[float]:
            here, log, z_um = target()
            return self._plan(log, here, z_um, cap)

        return self._interlocked(description, relative, plan, keep_autofocus)

    def _plan(
        self, log: str, start: float, z_um: float, cap: float
    ) -> SegmentPlan[float]:
        """The move from ``start`` to ``z_um``, cut at ``cap`` (m2 §11.12.5)."""
        here = _finite_start(self._motion.name, (start,))
        return SegmentPlan(
            log=log,
            targets=segment_targets_um(here, (z_um,), cap, key="max_z_segment_um"),
            step=lambda line, end: self._step(line, end[0]),
            position=lambda z: (z,),
            key="max_z_segment_um",
            max_segment_um=cap,
        )

    def _segmented(
        self, description: str, plan: Callable[[], SegmentPlan[float]]
    ) -> float:
        return self._executor.segmented(
            description, plan, motion=self._motion, timeout_s=_core_timeout(self._core)
        )

    def _interlocked(
        self,
        description: str,
        step: Callable[[], Step[float]],
        plan: Callable[[float], SegmentPlan[float]],
        keep_autofocus: bool,
    ) -> float:
        """The move, inside the autofocus's suspend and relock when there is one (m2 §3.4).

        Without an autofocus it is M1's move: no compound, no extra read. With
        one, ``step`` runs inside the compound before the suspend, so a target
        the soft limits refuse never touches the autofocus. The relock runs
        only when the move returned: after a stop, a halt, a timeout, a fault
        or a Ctrl-C, engaging PFS would move Z after the operator's stop
        (FM-88), so it stays off and a WARNING says so.

        With ``[safety] max_z_segment_um`` set, ``plan`` takes ``step``'s place
        and the move is sent in segments (m2 §11.12.5): under an autofocus, the
        plan is built where the step was, before the suspend, and the relock
        runs once, after the last segment, with its readback.
        """
        cap = self._safety.max_z_segment_um
        interlock = self._autofocus()
        if interlock is None:
            if cap is None:
                return self._move(description, step)
            return self._segmented(description, lambda: plan(cap))

        def run() -> float:
            move: Callable[[], float]
            if cap is None:
                move = functools.partial(self._move, description, step())
            else:
                built = plan(cap)
                move = functools.partial(self._segmented, description, lambda: built)
            # A Z stop pressed while this move waited for the lock cancels it
            # before the autofocus is touched (design §13, m2 §3.7).
            self._executor.refuse_if_stopped(
                self._label,
                MotionStoppedError(
                    self._motion.name, "it was stopped before it started"
                ),
            )
            was_on = interlock.suspend(description)
            try:
                landed = move()
            except BaseException as exc:
                if was_on:
                    logger.warning(
                        "%s: left off, because %s did not complete (%s)",
                        interlock,
                        description,
                        type(exc).__name__,
                    )
                raise
            if was_on:
                if keep_autofocus:
                    interlock.relock(description, z_um=landed)
                else:
                    logger.info("%s: left off (keep_autofocus=False)", interlock)
            return landed

        return self._executor.compound(description, run)

    def wait(self, timeout_s: float | None = None) -> None:
        """Block until idle; ``DeviceTimeoutError`` after ``timeout_s`` (default: core timeout).

        Same contract as ``XYStage.wait``.
        """
        self._executor.wait(
            self._motion, _core_timeout(self._core) if timeout_s is None else timeout_s
        )

    def is_busy(self) -> bool:
        """Whether the drive reports it is still moving."""
        return self._executor.read(lambda: bool(self._core.deviceBusy(self._label)))

    def stop(self) -> None:
        """Stop the drive now, without waiting for the microscope lock (§13).

        While PFS can drive Z because of an action, this switches the
        autofocus off first, and stops its offset device while that moves
        (m2 §3.3.1, ``MMAutofocus._ended_by_a_z_stop``): the relock after a
        Z move, a locked ``focus_by_um``, a direct ``engage()``, and a direct
        ``set_offset_native`` or ``offset_by_native`` with it on. Otherwise
        it leaves the autofocus alone: PFS holding focus is not a motion, and
        with it off, an offset move moves no Z.
        """
        self._executor.stop(self._motion)

    def limits_um(self) -> Limits | None:
        """The soft limits in force; ``None`` when none are configured or the frame is in doubt."""
        limits = self._safety.z_soft_limits_um
        return None if limits is None else Limits(*limits)


def _checked_lock_timeout(timeout_s: float, name: str) -> float:
    """A lock wait in (0, ``MAX_LOCK_TIMEOUT_S``] s, or ``ValueError`` before anything is sent.

    The wait holds the microscope lock: ``nan`` would never end, nor ``inf``,
    and an hour would block every other action for that long (FM-32).
    """
    value = float(timeout_s)
    if not (math.isfinite(value) and 0 < value <= MAX_LOCK_TIMEOUT_S):
        raise ValueError(
            f"{name} must be finite and in (0, {MAX_LOCK_TIMEOUT_S:g}] s, got "
            f"{timeout_s!r}"
        )
    return value


def _yes_no(value: bool | None) -> str:
    return "unknown" if value is None else ("yes" if value else "no")


def _joined(items: Sequence[str]) -> str:
    """``A``, ``A and B``, ``A, B and C``: a list for a sentence."""
    if len(items) <= 1:
        return "".join(items)
    return f"{', '.join(items[:-1])} and {items[-1]}"


def _check_autofocus_slot(core: CMMCorePlus, label: str) -> None:
    """Refuse unless the core's AutoFocus slot names ``label`` (FM-87).

    MMCore's continuous-focus calls take no label: they act on the slot's
    device, so a slot that something moved would switch another device.
    """
    current = core.getAutoFocusDevice()
    if current != label:
        raise HardwareError(
            f"autofocus {label!r} is not the device the core's AutoFocus "
            f"slot names ({current!r}), and the continuous-focus calls act on "
            f"the slot's device; something changed the slot after the stand "
            f"was opened. Open it again, or set Core-AutoFocus in the "
            f"configuration and the autofocus role under [roles.assign] to the "
            f"same device."
        )


def _send_continuous_focus_off(core: CMMCorePlus, label: str) -> None:
    """Switch the autofocus off, after the slot check; the switch-off's ``SafeCall`` sends it.

    A function of the core and the label, not a method: the ``SafeCall`` is
    stored on the ``MMAutofocus``, and one that held ``self._send_off`` would
    be a reference cycle through the core (#142).
    """
    _check_autofocus_slot(core, label)
    core.enableContinuousFocus(False)


@dataclass(frozen=True, slots=True)
class _Lock:
    """How a lock wait ended: locked, or not, with what the stand said of its range."""

    locked: bool
    in_range: bool | None = None


#: How a lock wait's readback found the autofocus once the wait ended idle.
_AfterWait = Literal["locked", "switched itself off", "lost the lock at once"]


@dataclass
class _ZStop:
    """What the operator's Z stop did to a compound of the autofocus.

    Written by the stopping thread and read by the compound's, one
    attribute at a time, which the GIL keeps whole.
    """

    #: The compound's link to the focus drive's stop (``Executor.linked_stop``).
    link: StopLink | None = None
    #: The offset move is about to be sent or under way: the Z stop stops
    #: the offset device too, which also cancels a move not sent yet.
    offset_pending: bool = False
    #: What the Z stop's switch-off raised: it may still be on. An interrupt
    #: counts, since whether the switch-off went out is then unknown.
    switch_off_failure: BaseException | None = None
    #: Set by the stopping thread once its switch-off has returned or raised:
    #: the link is marked reached before the switch-off is sent (FM-97). A
    #: plain store, not an ``Event``: setting one takes a lock, which a
    #: second stop re-entering that thread would wait on for ever (FM-70).
    finished: bool = False
    #: Set by the compound once it reads no more; the last of the two threads
    #: to finish clears ``switch_off_failure``. The failure's traceback holds
    #: the stopping thread's frames, which hold this object: kept, it would
    #: keep the autofocus and the core until the cyclic collector (FM-92,
    #: FM-98). The compound sets this, then clears; the stopping thread sets
    #: the failure, then ``finished``, then reads this. Plain stores (FM-70).
    closed: bool = False

    @property
    def fired(self) -> bool:
        """Whether a Z stop reached the link: set as that stop took its snapshot."""
        return self.link is not None and self.link.reached


class _LostLockError(DeviceTimeoutError):
    """Given up on once its wait ended, and it could not be switched off.

    It locked and lost the lock at once, or the Z guard ended the wait (m2
    §12.4). A ``DeviceTimeoutError`` for every caller; its own class only so
    that ``engage`` does not take it for its lock wait's deadline.
    """


class _EngageRefusedError(SafetyRefusedError):
    """The engage check refused before the switch-on (m2 §12.4); never forceable.

    Its own class so that a relock can turn it into ``AutofocusLostError``,
    with ``detail``, the reason after "not engaged: ", in that message.
    """

    def __init__(self, detail: str, label: str) -> None:
        self.detail = detail
        self.label = label
        super().__init__(f"autofocus {label}: not engaged: {detail}")

    def __reduce__(self) -> tuple[type[_EngageRefusedError], tuple[str, str]]:
        return (type(self), (self.detail, self.label))


@dataclass(frozen=True)
class _Seed:
    """A first lock seeded from an offset law: what its INFO line says (m2 §12.14 D25).

    ``offset`` is the offset read back after the seed's write (or found already
    set at it): the engage check compares the offset it reads with it.

    ``probe``: the first of two locks, aimed ``probe_below_um`` under (m2
    §12.14.4 D29); once locked, Z read under it gives this place's constant.
    ``constant_um``: the second seed, aimed from that constant (D31, D34).
    """

    objective: str
    offset: float
    z_eye_um: float
    target_um: float
    below_um: float
    measured: str
    probe: bool = False
    constant_um: float | None = None


class _EngageGuard:
    """The Z guard and the settle window around one engage (m2 §12.2 D2, D3).

    Polled as the lock wait's ``Motion.is_busy``, in the action's thread and
    under the microscope lock. Each poll reads engaged, locked and Z: busy
    while it searches or settles. Z outside the soft limits or the band, or
    a Z read that fails, ends the wait at once (idle), and the outcome is kept
    as text, never as an exception (FM-98): the readback gives up on the
    motion, which switches it off, then raises. From then on a poll reads
    only whether it is on, so that a switch-off that failed keeps the motion
    registered (FM-127).

    The band is ``[min(z_start, z_held) - E, max(z_start, z_held) + E]``: a
    relock brings Z back to where PFS held it, so the way back is inside it.
    A first lock from the offset's floor (m2 §12.10 D5) has a band open on
    ``open_side``, the side away from the sample: the floor's plane lies
    there, and a drop to it is what was asked; only Z toward the sample is
    bounded, by ``rise_um`` (``[safety] first_lock_max_rise_um``, ``R``) or,
    unset, by ``E``, and the soft limits still bound both sides. Any rise means
    the floor's plane was not below where Z started, so ``R`` is the noise of a
    Z read, not the shape of a plate (m2 §12.11 D8). ``engage()`` builds this
    band at a floor already seen locked, too, while the autofocus is off: a
    floor seen in one well names a plane anywhere in the next (D9).
    The window is settled once every Z read of the last ``settle_s`` lies
    within ``tolerance_um`` of each other, still locked; a lock lost meanwhile
    starts it again at the next locked read.

    It limits a jump, it does not prevent one: Z is read every
    ``POLL_INTERVAL_S`` plus the read's own time, and run 1's jump took less
    than 100 ms (#205).
    """

    def __init__(
        self,
        autofocus: MMAutofocus,
        focus: ZStage,
        *,
        z_start_um: float,
        z_held_um: float | None,
        limits_um: tuple[float, float] | None,
        excursion_um: float | None,
        settle_s: float,
        tolerance_um: float,
        limit_s: float,
        open_side: Literal["below", "above"] | None = None,
        rise_um: float | None = None,
    ) -> None:
        self._autofocus = autofocus
        self._focus = focus
        self.z_start_um = z_start_um
        self._limits = limits_um
        self._excursion_um = excursion_um
        #: The side a first lock leaves unbounded; ``None``: not a first lock.
        self.open_side = open_side
        #: A first lock's bound toward the sample, when the profile sets one.
        self._rise_um = rise_um
        # The one bound of a first lock's bounded side: R, else E (m2 §12.11 D8).
        bound = rise_um if rise_um is not None else excursion_um
        self._band: tuple[float, float] | None = None
        if bound is not None and open_side == "below":
            self._band = (-math.inf, z_start_um + bound)
        elif bound is not None and open_side == "above":
            self._band = (z_start_um - bound, math.inf)
        elif excursion_um is not None:
            held = z_start_um if z_held_um is None else z_held_um
            self._band = (
                min(z_start_um, held) - excursion_um,
                max(z_start_um, held) + excursion_um,
            )
        self._settle_s = settle_s
        self._tolerance_um = tolerance_um
        #: The (objective, offset) it engages at, on a declared stand: what a
        #: trip forgets.
        self.seen: tuple[str | None, float] | None = None
        #: The objective whose offset law seeded this first lock; ``None``: not
        #: seeded (m2 §12.14 D25). A trip marks it (D24).
        self.seeded_by: str | None = None
        #: The place's constant a second seed was aimed from (m2 §12.14.4 D34);
        #: ``None``: not a second seed. Its trip names the constant, not the law.
        self.constant_um: float | None = None
        #: Why Z tripped it, and the read that did; or why Z could not be read.
        self.why = ""
        self.tripped_z_um: float | None = None
        self.failure = ""
        #: The lock wait's deadline, taken before the switch-on, so never after
        #: the ``Executor``'s: from then on the wait is over, and a poll is a
        #: give-up's busy check, which reports only whether it is on (FM-133).
        self._deadline = time.monotonic() + limit_s
        #: The last poll read locked but not settled, and how far Z moved then.
        self.settling = False
        self.spread_um = 0.0
        self._window: list[tuple[float, float]] = []
        self._since = 0.0

    @property
    def ended(self) -> bool:
        """Whether it ended the wait: Z out of bounds, or unreadable."""
        return bool(self.why or self.failure)

    @property
    def given_up_for(self) -> str:
        """The give-up's reason, for its log line."""
        return "a Z read that failed" if self.failure else "Z out of its bound"

    @property
    def first_lock(self) -> bool:
        """Whether it guards a first lock from the offset's floor (m2 §12.10)."""
        return self.open_side is not None

    @property
    def toward_sample(self) -> bool:
        """Whether the read that tripped it lies on the bounded side of ``z_start``.

        A first lock's trip there means the floor's plane was not away from
        the sample; on the open side, only a soft limit can trip it, and the
        floor's plane lies past it (m2 §12.10.5).
        """
        z_um = self.tripped_z_um
        if z_um is None or self.open_side is None:
            return False
        if self.open_side == "below":
            return z_um > self.z_start_um
        return z_um < self.z_start_um

    def what_happened(self) -> str:
        """The first clause of the error (m2 §12.5, §12.10.5, §12.14 D25, D34)."""
        if self.seeded_by is not None and self.constant_um is not None:
            engaged = "engaged at the second seed, from this place's constant"
        elif self.seeded_by is not None:
            engaged = "engaged at the offset law's seed"
        elif self.first_lock:
            engaged = "engaged from the offset's floor"
        else:
            engaged = "engaged"
        if self.tripped_z_um is None:
            return f"Z could not be read while it {engaged} ({self.failure})"
        return (
            f"Z went from {self.z_start_um:.2f} µm to {self.tripped_z_um:.2f} µm "
            f"while it {engaged}, {self.why}"
        )

    def is_busy(self) -> bool:
        autofocus = self._autofocus
        engaged = autofocus._read_engaged()
        if self.ended or time.monotonic() >= self._deadline:
            # The wait is over: a poll now is a give-up's busy check, or a
            # later action's guard. On, it may move Z, so it counts as moving
            # whatever Z reads (FM-127, FM-133); a Z read here only names what
            # happened.
            if not self.ended:
                self._read_z()
            return engaged
        locked = engaged and autofocus._read_locked(record=False)
        z_um = self._read_z()
        if z_um is None or not engaged:
            return False
        if not locked:
            self._window = []
            self.settling = False
            return True
        if self._settle_s <= 0:
            return False
        now = time.monotonic()
        if not self._window:
            self._since = now
        # The newest read older than the window stays in it: after a poll
        # late by more than settle_s, the new Z is still compared with one
        # from before the gap, never with itself alone.
        cut = now - self._settle_s
        older = [read for read in self._window if read[0] < cut]
        window = [*older[-1:], *(read for read in self._window if read[0] >= cut)]
        window.append((now, z_um))
        self._window = window
        values = [z for _, z in window]
        self.spread_um = max(values) - min(values)
        if now - self._since >= self._settle_s and self.spread_um <= self._tolerance_um:
            self.settling = False
            return False
        self.settling = True
        return True

    def _read_z(self) -> float | None:
        """Z, or ``None`` once it ended the wait: a failed read, or Z out of bounds."""
        try:
            z_um = float(self._focus.position_um())
        except Exception as exc:
            self.failure = _named(exc)
            return None
        limits, band = self._limits, self._band
        if limits is not None and not limits[0] <= z_um <= limits[1]:
            self.why = f"outside the soft limits [{limits[0]:g}, {limits[1]:g}] µm"
        elif band is not None and not band[0] <= z_um <= band[1]:
            where = (
                "toward the sample" if self.first_lock else "beyond where it started"
            )
            # The key in force (m2 §12.11 D10): R bounds a first lock when set.
            rise = self._rise_um if self.first_lock else None
            self.why = (
                f"more than [safety] max_engage_excursion_um ({self._excursion_um:g} "
                f"µm) {where}"
                if rise is None
                else f"more than [safety] first_lock_max_rise_um ({rise:g} µm) {where}"
            )
        else:
            return z_um
        self.tripped_z_um = z_um
        return None


class _EndedByAZStop:
    """Inside a compound: from here on, the operator's Z stop wins (FM-88; review of #140).

    While the block runs, a ``ZStage.stop()`` switches the autofocus off,
    and stops the offset device while its move is pending or under way,
    before Z's own stop (``Executor.linked_stop``): PFS locking again, or
    following its offset, drives Z after the operator stopped it. The
    block then ends with ``MotionStoppedError`` and the "left off"
    WARNING, whatever it was doing; a stop that lands once it has locked
    switches it off as well, and is reported the same way. A Z stop that
    came since the compound was called, before this block, cancels it
    with nothing sent. ``suspended`` says the autofocus is off already
    (the relock), so that it is then left off, with the WARNING, as after
    a halt that refuses the relock before it sends anything; otherwise
    (a locked ``focus_by_um``, a direct ``engage()`` or offset move, m2
    §3.3.1) it was not touched, so a Z stop before the block leaves it as
    it was and claims nothing. ``offset_pending`` is
    set before the link is, so that no Z stop falls between the two;
    the caller clears it once the offset move has returned.

    Once the block has ended, a call that a Z stop reached waits for
    that stop's switch-off to return, at most ``Z_STOP_OUTCOME_WAIT_S``,
    still under the microscope lock, in short sleeps that a Ctrl-C
    interrupts (FM-97, FM-83). The link is marked reached before the
    stopping thread sends the switch-off, so a block that its lock or its
    landed move ended meanwhile would otherwise report "left off" while
    the switch-off is still on its way, and may yet fail. A block that a
    halt or a Ctrl-C ended does not wait: it goes on at once, with what
    is known by then. Nor does one that comes during the wait: a halt is
    read from the stand's halted state at each poll, since the Z stop has
    already ended the block with a plain ``MotionStoppedError`` by the time
    the emergency stop comes (the call then reports the switch-off as not
    returned yet, and cannot know whether the halt's own worked); a Ctrl-C
    is decided as one that ended the block, so that its WARNING is logged
    (#166). When the switch-off failed, or had not returned in time, it may
    still be on: no "left off" is claimed, the "may still move Z" WARNING
    is logged, and the call raises ``MotionStoppedError`` naming Z and
    the failure, chained from whatever ended the block (m2 §3.3.1).
    Three endings go on as they are: a ``DeviceTimeoutError`` (a give-up
    whose own error says it may still move Z, with its motion still
    registered), a halt and an interrupt.

    While halted, the emergency stop switches the autofocus off and stops
    the offset device itself, in its own order (m2 §3.11): the Z stop
    then reaches no link, and the block ends on what the halt did.
    Without a focus drive of this module, no Z stop is linked.

    A class, not a ``@contextmanager`` generator: a generator that raises a
    different exception from the one thrown into it keeps contextlib's
    frame, and through it the autofocus and the core, in a reference cycle
    on Python 3.11+ (#163, FM-92, FM-98). For the same reason it keeps no
    exception on ``self``, and every frame that raises an exception it holds
    in a local deletes that local first.
    """

    def __init__(
        self,
        autofocus: MMAutofocus,
        description: str,
        *,
        suspended: bool,
        offset_pending: bool,
    ) -> None:
        self._autofocus = autofocus
        self._description = description
        self._suspended = suspended
        self._stopped = _ZStop(offset_pending=offset_pending)
        self._name = ""
        self._link: AbstractContextManager[StopLink] | None = None

    def __enter__(self) -> _ZStop:
        autofocus, stopped = self._autofocus, self._stopped
        key = autofocus._focus_key()
        if key is None:
            return stopped
        self._name = f"z {key}"
        before = MotionStoppedError(self._name, "it was stopped before it started")
        link = self._link = autofocus._executor.linked_stop(
            key, lambda: autofocus._on_z_stop(stopped)
        )
        try:
            stopped.link = link.__enter__()
            autofocus._executor.refuse_if_stopped(key, before)
        except BaseException as exc:
            # ``__exit__`` does not run when ``__enter__`` raises: the refusal
            # (this check, or a halt, #141) ends the block here. The link is
            # left in every case, as a ``with`` statement would: an interrupt
            # once its entry has returned would otherwise leave it live; one
            # whose own entry failed is gone, and leaving it does nothing.
            self._link = None
            try:
                self._end(link, exc, refused=exc is before)
            finally:
                self._close()
            raise
        finally:
            # Raised through this frame, it is on its own traceback (FM-98).
            del before
        return stopped

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        # Never swallows: the block's exception goes on, or another is raised.
        link, self._link = self._link, None
        if link is None:
            return
        try:
            self._end(link, exc, refused=False)
        finally:
            self._close()

    def _end(
        self,
        link: AbstractContextManager[StopLink],
        exc: BaseException | None,
        *,
        refused: bool,
    ) -> None:
        """Leave the link, then decide; returns when the block's ending goes on as it is."""
        try:
            if exc is None:
                link.__exit__(None, None, None)
            else:
                tb = exc.__traceback__
                try:
                    link.__exit__(type(exc), exc, tb)
                finally:
                    # Python 3.10's contextlib leaves its own frames on the
                    # traceback of the exception it re-raised, and its frame
                    # holds that exception: a cycle (FM-98). 3.11+ restores
                    # the traceback itself; a ``with`` statement did too.
                    exc.__traceback__ = tb
        except BaseException as raised:
            # An interrupt in the link's own exit ends the block in place of
            # ``exc``, as the generator's outer ``try`` caught it.
            self._decide(raised, refused=False)
            raise
        self._decide(exc, refused=refused)

    def _decide(self, exc: BaseException | None, *, refused: bool) -> None:
        """The decision table (m2 §3.3.1); returns when the block's ending goes on as it is."""
        autofocus, stopped = self._autofocus, self._stopped
        name, description = self._name, self._description
        failure: BaseException | None = None
        error: MotionStoppedError | None = None
        try:
            if exc is not None:
                # Suspended, a refusal before the engage was sent (the check
                # on entry, or a halt, #141) leaves it off as surely as a Z
                # stop does.
                refused = refused or isinstance(exc, MicroscopeHaltedError)
                if not (stopped.fired or (self._suspended and refused)):
                    return
                # A halt and a Ctrl-C go on at once: they wait for no outcome.
                urgent = isinstance(exc, MicroscopeHaltedError) or not isinstance(
                    exc, Exception
                )
                failure = self._outcome(wait=not urgent) if stopped.fired else None
                if failure is not None:
                    autofocus._log_not_switched_off(description, failure)
                    if urgent or isinstance(exc, DeviceTimeoutError):
                        return
                    error = autofocus._not_switched_off(name, description, failure)
                    raise error from exc
                if urgent:
                    autofocus._log_left_off(description, exc)
                    return  # a halt stays a halt, a Ctrl-C a Ctrl-C
                error = autofocus._z_stopped(name, description)
                autofocus._log_left_off(description, error)
                raise error from exc
            if stopped.fired:
                # It locked, then the stop switched it off: not a success.
                failure = self._outcome(wait=True)
                if failure is not None:
                    autofocus._log_not_switched_off(description, failure)
                    error = autofocus._not_switched_off(name, description, failure)
                    raise error from failure
                error = autofocus._z_stopped(name, description)
                autofocus._log_left_off(description, error)
                raise error
        finally:
            # `error` is raised through this frame: kept here, it would be on
            # its own traceback (FM-98). `failure`, chained to it, goes with it.
            del failure, error

    def _outcome(self, *, wait: bool) -> BaseException | None:
        """The Z stop's switch-off outcome; a Ctrl-C in the wait is decided as one that ended the block.

        The wait is the one place where a Ctrl-C can come after the block
        ended, and the exception would otherwise leave before any WARNING
        said that the switch-off had not returned (#166). The nested decision
        sees an interrupt: no wait, the WARNING of what is known, and it
        returns; the interrupt goes on. Python deletes ``interrupt`` at the
        end of the clause, on the bare ``raise`` too: bound to no other
        local (FM-98).
        """
        try:
            return self._autofocus._z_stop_failure(self._stopped, wait=wait)
        except BaseException as interrupt:
            self._decide(interrupt, refused=False)
            raise

    def _close(self) -> None:
        """The compound reads no more: drop what would keep the core in a cycle.

        The link's callback holds ``stopped``, and ``stopped`` held the link:
        a cycle that kept this autofocus and the core alive until the cyclic
        collector (FM-92). The callback never reads ``link``, a stop that is
        still on its way needs only ``stopped``, and nothing reads ``fired``
        after this. The switch-off's failure is cleared after ``closed`` is
        set, so that whichever thread finishes last clears it (``_ZStop``).
        """
        stopped = self._stopped
        stopped.link = None
        stopped.closed = True
        stopped.switch_off_failure = None


class MMAutofocus:
    """``Autofocus`` over the core's continuous-focus API (m2 §3.2 to §3.6); the ``ZInterlock``.

    Hardware behaviour encoded here:

    * **The slot, not the label** (FM-87). ``enableContinuousFocus``,
      ``isContinuousFocus*`` and ``get``/``setAutoFocusOffset`` act on the
      device the core's AutoFocus slot names. Every call that reaches them
      first checks that the slot still names ``label``, and refuses otherwise.
    * **The lock wait is a motion** (m2 §3.3): until it locks, PFS searches
      and may move Z, so no other action may run, a Ctrl-C or a fault gives
      up on it, and giving up switches it off (FM-17). Once locked, its
      corrections are not a motion: the stand would otherwise refuse every
      action while PFS holds focus.
    * **The offset is in the device's own units** and is never converted
      implicitly. With an ``autofocus_offset`` device (the Ti2-E's
      ``PFSOffset``) it is that stage's position; else the autofocus device's
      own (the demo's). ``setAutoFocusOffset`` is never used when an offset
      device is resolved: pymmcore-plus redirects it to the offset stage for
      ``NikonTI`` only, not for ``NikonTi2`` (m2 §1).
    * **Engaging can drive Z to the stored offset's plane** (the Ti2-E, #205):
      +235 µm past the soft limit in under 100 ms, with ``locked`` already
      ``True``. On a stand that declares it, the layer engages only at an
      offset it has seen locked; on every stand it reads Z while it engages
      and switches the autofocus off once Z leaves its bound, and ``True``
      waits for Z to settle when ``settle_s`` is set (m2 §12).
    """

    def __init__(
        self,
        core: CMMCorePlus,
        label: str,
        executor: Executor,
        safety: Safety,
        *,
        offset_label: str | None,
        offset_unit: str = "",
        lock_timeout_s: float | None = None,
        offset_per_um: Mapping[str, float] = _NO_FACTORS,
        in_range_property: str = "",
        in_range_values: Sequence[str] = (),
        objective_label: Callable[[], str | None] = lambda: None,
        focus: Callable[[], ZStage | None] = lambda: None,
        engage_drives_z_to_offset: bool = False,
        settle_s: float = 0.0,
        settle_tolerance_um: float = 0.5,
        offset_laws: Mapping[str, OffsetLaw] = _NO_LAWS,
    ) -> None:
        if lock_timeout_s is not None:
            lock_timeout_s = _checked_lock_timeout(lock_timeout_s, "lock_timeout_s")
        # As the profile validates them (m2 §12.3), for code that builds this.
        settle_s = float(settle_s)
        if not (math.isfinite(settle_s) and 0 <= settle_s <= _MAX_SETTLE_S):
            raise ValueError(
                f"settle_s must be finite and in [0, {_MAX_SETTLE_S:g}] s, got "
                f"{settle_s!r}"
            )
        bound = (
            float(DEFAULT_LOCK_TIMEOUT_S) if lock_timeout_s is None else lock_timeout_s
        )
        if settle_s >= bound:
            raise ValueError(
                f"settle_s must be below the lock timeout ({bound:g} s), which bounds "
                f"the lock and the settling together; got {settle_s!r}"
            )
        settle_tolerance_um = float(settle_tolerance_um)
        if not (math.isfinite(settle_tolerance_um) and settle_tolerance_um > 0):
            raise ValueError(
                f"settle_tolerance_um must be finite and > 0, got "
                f"{settle_tolerance_um!r}"
            )
        for objective, factor in offset_per_um.items():
            # A zero factor would make focus_by_um a move of nothing, reported
            # as done; the profile refuses it too, but code may build this.
            if not (math.isfinite(factor) and factor != 0):
                raise ValueError(
                    f"offset_per_um for objective {objective!r} must be finite and "
                    f"non-zero, got {factor!r}"
                )
        # Rebound: the switch-off below captures the proxied core, and a
        # switch-off that faults must be translated as well (as MMShutter).
        # The offset device's proxy wraps the raw core: wrapping the autofocus
        # proxy would name every offset fault "autofocus".
        self._offset_core = as_hardware_errors(core, Role.autofocus_offset.value)
        offset_motion = (
            None
            if offset_label is None
            else autofocus_offset_motion(
                core,
                offset_label,
                stop_refused=Role.autofocus_offset.value in safety.stop_refused_by,
            )
        )
        core = self._core = as_hardware_errors(core, Role.autofocus.value)
        self._label = label
        self._executor = executor
        self._safety = safety
        self._offset_label = offset_label
        self._offset_unit = offset_unit
        self._lock_timeout_s = lock_timeout_s
        self._offset_per_um = dict(offset_per_um)
        self._in_range_property = in_range_property
        self._in_range_values = tuple(in_range_values)
        self._objective_label = objective_label
        self._focus = focus
        self._declared = bool(engage_drives_z_to_offset)
        self._settle_s = settle_s
        self._settle_tolerance_um = settle_tolerance_um
        #: Per objective label (``None`` without a turret): the offsets read
        #: locked since this was built (m2 §12.2 D1). Recorded on a declared
        #: stand only, and replaced whole at each change: one store, no lock
        #: (FM-70).
        self._seen: dict[str | None, frozenset[float]] = {}
        #: Per objective label: the offset law a first lock there is seeded from
        #: (m2 §12.14 D20); none: the floor's first lock, as before.
        self._offset_laws = dict(offset_laws)
        #: Per objective label: the last seed written and not yet read locked,
        #: the *pending seed* (m2 §12.14 D24). An engage at it with the
        #: autofocus off is a first lock again. Replaced whole, as ``_seen``
        #: (FM-70); dropped by ``_record_seen`` once a lock is read at it.
        self._seeds: dict[str | None, float] = {}
        #: The objectives where a seeded first lock tripped its guard since this
        #: was built: their first locks go from the floor (D24). Replaced whole.
        self._seed_tripped: frozenset[str | None] = frozenset()
        #: Whether the last lock read could not read its offset or objective:
        #: ``state()`` makes that read for every frame of a live view, so the
        #: line is written when it starts to fail, not on every call (FM-178).
        #: A plain flag, like ``_seen``: no lock (FM-70).
        self._seen_unreadable = False
        #: Where Z was when ``suspend()`` found it locked, for the relock that
        #: follows in the same compound (the band, m2 §12.2 D2).
        self._z_held: float | None = None
        # Not `self._send_off`: a bound method stored on self is a cycle that
        # keeps the core alive until the cyclic collector (#142).
        self._off = SafeCall(
            device=label,
            log="autofocus: disengage",
            send=functools.partial(_send_continuous_focus_off, core, label),
        )
        if offset_motion is not None:
            self._offset_motion = offset_motion
        else:
            # The autofocus device's own offset: no stop of its own (m2 §3.6).
            self._offset_motion = Motion(
                device=label,
                name=f"autofocus {label} offset",
                is_busy=lambda: bool(core.deviceBusy(label)),
                stop=None,
            )

    def __str__(self) -> str:
        """How the Z stage's log lines name it (``ZInterlock``)."""
        return f"autofocus {self._label}"

    # --- the slot and the reads ----------------------------------------------

    def _check_slot(self) -> None:
        _check_autofocus_slot(self._core, self._label)

    def _read_engaged(self) -> bool:
        self._check_slot()
        return bool(self._core.isContinuousFocusEnabled())

    def _read_locked(self, *, record: bool = True) -> bool:
        """The one place a lock is read; on a declared stand, a lock read makes its offset seen.

        m2 §12.2 D1: every read the layer makes that finds it locked counts,
        so the operator's lock taken at the stand is seen at the first
        ``is_locked()``. ``record=False`` is the guard's poll only: it engaged
        a seen offset, and two more reads per poll would slow its Z reads.
        """
        self._check_slot()
        locked = bool(self._core.isContinuousFocusLocked())
        if locked and record and self._declared:
            self._record_seen()
        return locked

    def _record_seen(self) -> None:
        """Add the offset now set, with the objective now in place, to the seen offsets.

        A failure of either read records nothing: the absence of a seen
        offset is the safe side (m2 §12.4). Compared as read back, exactly:
        one readback of a device against another.
        """
        try:
            objective = self._objective_label()
            offset = self._read_offset()
        except Exception as exc:
            # Once per failure (FM-178), as the facade logs its own read of the
            # same offset.
            starts = not self._seen_unreadable
            self._seen_unreadable = True
            if starts:
                # Text, never the error: a record that keeps it keeps its
                # traceback (FM-92).
                logger.debug(
                    "autofocus %s: read locked, but its offset or objective could "
                    "not be read (%s); not recorded as seen",
                    self._label,
                    _named(exc),
                )
            return
        self._seen_unreadable = False
        seen = self._seen
        known = seen.get(objective, frozenset())
        if offset not in known:
            self._seen = {**seen, objective: known | {offset}}
        seeds = self._seeds
        if objective in seeds and seeds[objective] == offset:
            # A seed read locked is an offset seen like any other: an engage at
            # it is no longer a first lock (m2 §12.14 D24).
            self._seeds = {
                key: value for key, value in seeds.items() if key != objective
            }

    def _forget(self, objective: str | None, offset: float) -> None:
        """Drop ``offset`` from the seen offsets of ``objective``: it drove Z out of bounds."""
        seen = self._seen
        self._seen = {**seen, objective: seen.get(objective, frozenset()) - {offset}}

    def _searching(self) -> bool:
        """The lock wait's busy state: on, and not holding focus yet."""
        return self._read_engaged() and not self._read_locked()

    def _read_in_range(self) -> bool | None:
        if not self._in_range_property:
            return None
        value = str(self._core.getProperty(self._label, self._in_range_property))
        return value in self._in_range_values

    def _in_range_for_message(self) -> bool | None:
        """``is_in_range()`` for a message: a failed read is unknown here, never an error."""
        try:
            return self._read_in_range()
        except Exception as exc:
            # Text, never the error: a record that keeps it keeps its traceback (FM-92).
            logger.debug(
                "autofocus %s: in-range read failed (%s)", self._label, _named(exc)
            )
            return None

    def _read_offset(self) -> float:
        if self._offset_label is not None:
            return float(self._offset_core.getPosition(self._offset_label))
        self._check_slot()
        return float(self._core.getAutoFocusOffset())

    def _unit(self) -> str:
        return self._offset_unit or "device units"

    def _unit_suffix(self) -> str:
        """`` PFSOffset units`` after an offset in a message; nothing when unknown."""
        return f" {self._offset_unit}" if self._offset_unit else ""

    def can_engage(self) -> bool:
        """``True``: PFS holds focus continuously; a kind, so no device read (m4 §11.9)."""
        return True

    def is_engaged(self) -> bool:
        """Whether continuous focus is switched on (``isContinuousFocusEnabled``)."""
        return self._executor.read(self._read_engaged)

    def is_locked(self) -> bool:
        """The device's lock flag (``isContinuousFocusLocked``); not settled (m2 §12).

        On a declared stand, a ``True`` read makes the offset now set a seen
        one with the objective now in place: the operator's lock, taken at
        the stand, is seen here.
        """
        return self._executor.read(self._read_locked)

    def is_in_range(self) -> bool | None:
        """Whether the profile's in-range property reads one of its in-range values.

        ``None`` without that profile entry: the layer never guesses which
        property or value means "in range".
        """
        return self._executor.read(self._read_in_range)

    def offset_native(self) -> float:
        """The offset device's position, else the autofocus device's own offset."""
        return self._executor.read(self._read_offset)

    def offset_unit(self) -> str:
        """The profile's ``[autofocus] offset_unit``; ``""``: unknown."""
        return self._offset_unit

    def offset_limits_native(self) -> tuple[float, float] | None:
        """The profile's ``[safety] autofocus_offset_soft_limits``, or ``None``."""
        return self._safety.autofocus_offset_soft_limits

    # --- switching ---------------------------------------------------------

    def _send_on(self) -> None:
        self._check_slot()
        self._core.enableContinuousFocus(True)

    def _send_off(self) -> None:
        _send_continuous_focus_off(self._core, self._label)

    def _lock_timeout(self, timeout_s: float | None) -> tuple[float, bool]:
        """The lock wait's limit, and whether it is the assumed default.

        It bounds the settle window too (m2 §12.2 D3): a limit not above
        ``settle_s`` could never end settled, so it is a ``ValueError``
        before anything is sent.
        """
        if timeout_s is not None:
            limit, assumed = _checked_lock_timeout(timeout_s, "timeout_s"), False
        elif self._lock_timeout_s is not None:
            limit, assumed = self._lock_timeout_s, False
        else:
            # The module's value at call time, so that a test can shorten it.
            limit, assumed = float(DEFAULT_LOCK_TIMEOUT_S), True
        if self._settle_s > 0 and limit <= self._settle_s:
            raise ValueError(
                f"the lock timeout ({limit:g} s{_ASSUMED_TIMEOUT if assumed else ''}) "
                f"must be above [autofocus] settle_s ({self._settle_s:g} s), since it "
                f"bounds the settling too"
            )
        return limit, assumed

    def engage(
        self, timeout_s: float | None = None, *, first_lock: bool = True
    ) -> bool:
        """Switch continuous focus on and wait for the lock; ``False``: no lock, and it is off.

        The wait is a motion (m2 §3.3): another thread's action is refused at
        once while it lasts, and ``disengage()`` cancels it with
        ``MotionStoppedError``. With no lock by ``timeout_s`` (default: the
        profile's ``lock_timeout_s``, else ``DEFAULT_LOCK_TIMEOUT_S``,
        assumed), the wait gives up like a move, which switches it off, and a
        WARNING names the timeout and the range. ``nikon-control`` left PFS
        on after a failed lock; one left searching can move Z with no action
        holding the lock, so here ``False`` always means "off". In dry-run it
        returns ``True``, the commanded outcome, and sends nothing.

        PFS searching drives Z, so the operator's ``ZStage.stop()`` ends the
        wait too (m2 §3.3.1): it switches the autofocus off before Z's stop,
        and the call raises. A Z stop is never a ``False``: that would read
        as "no lock found", not "stopped".

        ``True`` means locked and settled (m2 §12.2 D3): with ``settle_s`` >
        0, the wait goes on until Z has been still that long, within the same
        ``timeout_s``. Before the switch-on, Z outside the soft limits refuses
        it, and on a stand that declares ``engage_drives_z_to_offset`` so does
        an offset not seen locked with this objective (D1). While it waits, Z
        out of the soft limits or the band switches it off (D2).

        One exception to D1, here and not in the relocks: a *first lock from
        below* (m2 §12.10 D4). An offset at or below the floor (the lower
        bound of ``[safety] autofocus_offset_soft_limits``), with the
        autofocus off, engages when the profile also gives
        ``max_engage_excursion_um`` and ``z_away_from_sample`` and there is a
        focus drive to read: under lock a larger offset gives a larger Z, so
        the floor's plane lies away from a sample focused by eye. Its band is
        open on that side and bounds Z toward the sample only (D5), by
        ``[safety] first_lock_max_rise_um`` when set, else by
        ``max_engage_excursion_um`` (§12.11 D8). It is a first lock whether or
        not the floor was seen locked: one floor named planes 104 µm apart in
        two wells (§12.11 D9).

        With an offset law for the objective in place (m2 §12.14), that first
        lock is *seeded*: before the switch-on, with the autofocus off, the
        offset is set to the one whose plane the law puts ``below_um`` under
        the Z read now (Z by eye), which moves no Z, and the lock lands near
        it instead of at the floor's plane. The band and ``R`` are the first
        lock's. A seed not yet read locked (the *pending seed*) is a first
        lock again at the next ``engage()``; a seeded lock whose guard trips
        makes every later first lock at that objective go from the floor,
        which is written first when the offset is still the pending seed. A
        Z outside the law's range, or a seed outside the offset's soft
        limits, takes the floor too, with a WARNING that says why.

        A law with ``probe_below_um`` makes that seeded first lock two (m2
        §12.14.4): the first is aimed ``probe_below_um`` under Z by eye, Z read
        three times under it gives this place's constant, then, switched off
        and with Z back at Z by eye, the second is aimed ``below_um`` under
        from that constant. When the reads disagree or the second seed is
        refused, the first lock holds and ``True`` is returned with a WARNING;
        a fault or a stop between the two is raised as it comes, off, with
        the first seed pending again. Each of the two locks has the whole
        ``timeout_s``, so such a call can hold the microscope lock for about
        twice ``timeout_s``, plus the reads and the return move (§12.14.6
        D37): bounded still (FM-32), and a first lock that came late does not
        leave the second less than ``settle_s``.

        ``first_lock=False`` takes neither exception (m2 §12.15 D27): the
        seed step is not run (so neither is a second lock), the check is the
        relocks' (D1), and an offset at or below the floor is refused before
        anything else, seen or not, on or off (switched off first when it
        reads on). The recipe's map step means "lock again where the operator
        locked", and on 2026-12-09 a first lock from the floor took Z 1.19 mm
        under the cells instead. In a dry run with the autofocus off the offset
        is not refused there (m2 §12.15 D35): no lock is made by hand to repeat,
        so it returns ``True`` and one INFO line names what a real run would
        refuse for. The default ``first_lock=True`` refuses in a dry run as it
        does at the stand.

        Raises:
            ValueError: ``timeout_s`` is not finite or not in (0, 600] s, or
                not above ``settle_s``; nothing was sent.
            SafetyRefusedError: Z is outside the soft limits, or the offset was
                not seen locked on a declared stand and is not a first lock
                (switched off first if it was on), or, at the floor, it was on
                and searching, whether or not the floor was seen (switched off
                first; §12.11 D9); nothing else was sent. The
                message says how to lock it from below, or what the profile
                lacks for it. Or, at a floor seen locked, its state could not
                be read, which decides the band (§12.11 D9); nothing was sent.
                Not forceable.
            AutofocusExcursionError: Z left its bound while it engaged; it was
                switched off, and its offset is no longer a seen one. During a
                first lock: Z went toward the sample by more than
                ``first_lock_max_rise_um`` (else ``max_engage_excursion_um``),
                and the message says the floor's plane lies above the focus at
                this place; or Z went past a soft limit.
            DeviceTimeoutError: No lock, and it could not be switched off (or
                still reads on); or Z left its bound and it could not be
                switched off. The wait stays registered as a motion, so the
                stand refuses actions until ``stop()`` or ``resume()``.
            MotionStoppedError: ``disengage()`` or a stop cancelled the wait;
                a ``ZStage.stop()`` left it off (named ``z <label>``), or
                could not switch it off, or not in time, and then says it may
                still move Z; or it cancelled the call before anything was
                sent.
            MicroscopeHaltedError: The stand was halted, before anything was
                sent or during the reads between two locks (m2 §12.14.6 D36):
                never a ``False``, which would read as a lock that was lost.
            HardwareError: Its state could not be read once the wait ended, or
                Z could not be read while the guard needed it. It was given up
                on as at the deadline: switched off, or still registered as a
                motion if that failed too. Or the Microscope it belongs to no
                longer exists (FM-92); nothing was read or sent.
        """
        limit_s, assumed = self._lock_timeout(timeout_s)
        description = "autofocus: engage"

        def run() -> bool:
            with self._ended_by_a_z_stop(description, suspended=False):
                # A relock only never seeds: the seed is a first lock's (D27).
                seeded = self._seed_first_lock(description) if first_lock else None
                locked = self._engage(
                    description,
                    limit_s,
                    assumed,
                    first_lock=first_lock,
                    seeded=seeded,
                    relock_only=not first_lock,
                ).locked
                if not locked or seeded is None or not seeded.probe:
                    return locked
                # The first of two locks has read the place: the second lock
                # (m2 §12.14.4 D31), inside the same compound and Z-stop link.
                return self._second_lock(description, limit_s, assumed, seeded)

        # Its own compound, so that the link and the check for a Z stop made
        # while it waited for the lock have a record to compare against.
        return self._executor.compound(description, run)

    def _engage(
        self,
        description: str,
        limit_s: float,
        assumed: bool,
        *,
        z_held: float | None = None,
        first_lock: bool = False,
        seeded: _Seed | None = None,
        relock_only: bool = False,
    ) -> _Lock:
        """``engage``'s action, also run nested by the relocks; how the wait ended.

        Its step runs the engage check before the switch-on (m2 §12.4), and
        the wait polls the Z guard when there is one: ``z_held`` is where PFS
        held Z before a relock's Z move, which widens the band. Only
        ``engage()`` passes ``first_lock``: a relock brings Z back to where
        PFS held it, so an unseen offset there is a lost lock (m2 §12.10 D4).
        Only ``engage()`` passes ``seeded`` too: the relocks never seed (m2
        §12.14 D22). Only ``engage(first_lock=False)`` passes ``relock_only``,
        which refuses the floor too (m2 §12.15 D27); the relocks of
        ``suspend()``/``resume()`` keep their own rule.
        """
        label = self._label
        switch_off_failures: list[Exception] = []
        guard: _EngageGuard | None = None

        def is_busy() -> bool:
            return self._searching() if guard is None else guard.is_busy()

        def switch_off() -> None:
            # The lock wait's stop: kept, so that a failure can be named.
            try:
                self._send_off()
            except Exception as exc:
                switch_off_failures.append(exc)
                raise

        def after_wait() -> _AfterWait:
            # The wait ended idle: locked, or no longer on, or the guard ended it.
            if guard is not None and guard.ended:
                self._executor.give_up(motion, guard.given_up_for)
                self._guard_ended(guard, switch_off_failures)
            try:
                if self._read_locked():
                    return "locked"
                engaged = self._read_engaged()
            except Exception:
                # Unknown counts as searching (FM-19): left on, it could move
                # Z with no action holding the lock. Given up on as at a
                # deadline, then the read's failure is raised (#141).
                self._executor.give_up(motion, "a state unreadable after the wait")
                raise
            if not engaged:
                return "switched itself off"
            # It locked, then lost the lock before this read: left on, it would
            # search, and move Z, with no action holding the lock. Given up on
            # as at a deadline: switched off, and registered while it searches.
            outcome = self._executor.give_up(motion, "a lock lost at once")
            if switch_off_failures:
                raise _LostLockError(
                    f"autofocus {label}: it locked, then lost the lock at once, and "
                    f"it could not be switched off ({outcome}); it may still move "
                    f"Z: stop() and check the stand, then resume()"
                ) from switch_off_failures[0]
            return "lost the lock at once"

        def step() -> Step[_AfterWait]:
            nonlocal guard
            self._check_slot()  # in dry-run too
            # In dry-run too.
            guard, send = self._check_engage(
                z_held,
                limit_s,
                first_lock=first_lock,
                seeded=seeded,
                relock_only=relock_only,
            )
            return Step(
                log=description,
                send=send,
                readback=after_wait,
                dry_result="locked",
            )

        motion = Motion(
            device=label,
            name=f"autofocus {label}",
            is_busy=is_busy,
            stop=switch_off,
        )
        try:
            ended = self._executor.do(
                description, step, motion=motion, timeout_s=limit_s
            )
        except _LostLockError:
            raise
        except DeviceTimeoutError as exc:
            # Otherwise only the lock wait raises this here: the Executor gave
            # up at the deadline and sent the stop, which switches it off. Its
            # busy check after the stop may still have read Z out of bounds.
            if guard is not None and guard.ended:
                self._guard_ended(guard, switch_off_failures)
            return self._no_lock(limit_s, assumed, exc, switch_off_failures, guard)
        finally:
            # A failure's traceback holds `switch_off`'s frame, whose closure
            # holds this list: emptied on every exit, the normal return too
            # (a Z stop's safe call ends the wait through `switch_off`), once
            # read (#163, FM-98). Nothing calls the motion's stop after this.
            switch_off_failures.clear()
        if ended == "locked":
            return _Lock(True)
        in_range = self._in_range_for_message()
        how = (
            "switched itself off before it locked"
            if ended == "switched itself off"
            else "lost the lock at once, so it was switched off"
        )
        logger.warning("autofocus %s: %s (in range: %s)", label, how, _yes_no(in_range))
        return _Lock(False, in_range)

    def _no_lock(
        self,
        limit_s: float,
        assumed: bool,
        timeout: DeviceTimeoutError,
        switch_off_failures: list[Exception],
        guard: _EngageGuard | None = None,
    ) -> _Lock:
        """After the lock wait gave up: ``False`` if it is off, else the timeout, re-raised.

        A lock that had come but not settled is named as such (m2 §12.2 D3):
        "no lock" would send the operator looking for the sample.
        """
        label = self._label
        try:
            still_on = self._read_engaged()
        except Exception as exc:
            outcome = f"its state cannot be read: {exc}"
        else:
            if not still_on and not switch_off_failures:
                in_range = self._in_range_for_message()
                if guard is not None and guard.settling:
                    logger.warning(
                        "autofocus %s: locked, but Z did not settle within %g s (it "
                        "moved %.2f µm in the last %g s); switched off",
                        label,
                        limit_s,
                        guard.spread_um,
                        self._settle_s,
                    )
                else:
                    logger.warning(
                        "autofocus %s: no lock within %g s%s; in range: %s; switched "
                        "off",
                        label,
                        limit_s,
                        _ASSUMED_TIMEOUT if assumed else "",
                        _yes_no(in_range),
                    )
                return _Lock(False, in_range)
            outcome = (
                f"the switch-off failed: {switch_off_failures[0]}"
                if switch_off_failures
                else "it still reads on"
            )
        raise DeviceTimeoutError(
            f"autofocus {label}: no lock within {limit_s:g} s, and it could not be "
            f"switched off ({outcome}); it may still move Z: stop() and check the "
            f"stand, then resume()"
        ) from timeout

    # --- the engage check and the guard (m2 §12) -------------------------------

    def _guards_z(self, z_limits: tuple[float, float] | None) -> bool:
        """Whether an engage has a bound to read Z against: a soft limit, a band or a window."""
        return (
            z_limits is not None
            or self._safety.max_engage_excursion_um is not None
            or self._settle_s > 0
        )

    def _new_guard(
        self,
        focus: ZStage | None,
        z_start: float | None,
        z_held: float | None,
        limit_s: float,
        *,
        z_limits: tuple[float, float] | None,
        seen: tuple[str | None, float] | None = None,
        open_side: Literal["below", "above"] | None = None,
        seeded_by: str | None = None,
        constant_um: float | None = None,
    ) -> _EngageGuard | None:
        """The engage's guard, or ``None`` when Z was not read: no drive, or no bound.

        Built once per engage, after the checks that may refuse it and before
        the switch-on, which keeps its lock deadline before the ``Executor``'s
        (FM-133). ``z_limits`` are the Z soft limits the engage was checked
        against, never read again here: the property reads the stand, and a
        second read could take from the guard the limits that allowed a first
        lock (m4 §15.4 D15).
        """
        if focus is None or z_start is None:
            return None
        guard = _EngageGuard(
            self,
            focus,
            z_start_um=z_start,
            z_held_um=z_held,
            limits_um=z_limits,
            excursion_um=self._safety.max_engage_excursion_um,
            settle_s=self._settle_s,
            tolerance_um=self._settle_tolerance_um,
            limit_s=limit_s,
            open_side=open_side,
            # Only a first lock's band takes R (m2 §12.11 D8).
            rise_um=(
                self._safety.first_lock_max_rise_um if open_side is not None else None
            ),
        )
        guard.seen = seen
        guard.seeded_by = seeded_by
        guard.constant_um = constant_um
        return guard

    def _check_engage(
        self,
        z_held: float | None,
        limit_s: float,
        *,
        first_lock: bool = False,
        seeded: _Seed | None = None,
        relock_only: bool = False,
    ) -> tuple[_EngageGuard | None, Callable[[], None]]:
        """Refuse an engage before the switch-on; its guard and its switch-on (m2 §12.4).

        Under the lock, inside the action's step, in dry-run too, as the
        implied-Z check is (FM-90). First Z against the soft limits: the guard
        could not tell a jump from where Z already is. Then, on a stand that
        declares that engaging drives Z to the offset's plane, the offset now
        set must be one seen locked with this objective; a failed read there
        propagates with nothing sent, since it decides whether Z moves
        (FM-19). Neither refusal can be forced: a forced engage of an unknown
        offset at 40x is the crash itself (m2 §12.2 D1).

        With ``first_lock`` (``engage()`` only), an offset at or below the
        floor engages as a first lock from below (m2 §12.10 D4), under a band
        open away from the sample (D5), when nothing it needs is missing and
        the autofocus reads off: ``z_start`` must be where the operator
        focused, not where a search has already taken Z. That holds whether or
        not the floor was seen locked (m2 §12.11 D9): a floor seen in one well
        says nothing of its plane in the next. A seen floor with the autofocus
        locked, or the conditions missing, is D1's seen offset; on and not
        locked, at a floor seen or not, it is switched off and refused, since
        searching it would drive Z to the floor's plane at this place (§12.11 D9,
        #421). Where the one-sided band would be built, a factor for the
        objective whose sign puts the floor's plane toward the sample refuses
        it (m2 §12.12 D12). Otherwise the refusal
        says how to lock from below, or what the profile lacks for it; it
        never names the stand's own controls, whose button jumped at an unseen
        offset (#331).

        The guard is built once, at the return that takes it: one-sided for a
        first lock, symmetric otherwise. The switch-on of a first lock first
        logs what Z may do.

        ``seeded`` is the seed ``engage()`` just wrote, or found set, with the
        autofocus off (m2 §12.14 D22): an offset that reads as it, with the same
        objective, takes the first lock's branch as the floor does, everything
        in it unchanged but the line before the switch-on and the guard's texts.
        A pending seed found with the autofocus on comes with no ``seeded``: it
        is refused, switched off first, as any unseen offset is.

        With ``relock_only`` (``engage(first_lock=False)`` only, m2 §12.15
        D27), an offset at or below the floor is refused before every other
        branch, seen or not, on or off (switched off first when it reads on,
        unknown counting as on, FM-19): such an engage repeats the operator's
        lock, and a floor seen locked at one place says nothing of its plane
        at another (§12.11 D9). Otherwise it is D1's check, with no first lock.

        One exception to the two refusals of an offset (m2 §12.15 D35): with
        ``relock_only``, in a dry run and the autofocus reading off, neither is
        raised (``_would_repeat_a_lock``), since no dry run makes a lock to
        repeat. All else stays: Z outside the soft limits, a failed read of the
        objective or the offset, and an autofocus that reads on or cannot be read.

        The Z soft limits are read once, here, and every check of this engage
        and its guard use that value (m4 §15.4 D15).
        """
        label = self._label
        focus = self._focus()
        z_limits = self._safety.z_soft_limits_um
        z_start: float | None = None
        if focus is None:
            logger.warning(
                "autofocus %s: no focus drive to read, so Z is not guarded while it "
                "engages (m2 §12)",
                label,
            )
        elif self._guards_z(z_limits):
            z_start = float(focus.position_um())
            if z_limits is not None and not z_limits[0] <= z_start <= z_limits[1]:
                raise _EngageRefusedError(
                    f"Z is at {z_start:.2f} µm, outside the soft limits "
                    f"[{z_limits[0]:g}, {z_limits[1]:g}] µm",
                    label=label,
                )
        if not self._declared:
            guard = self._new_guard(focus, z_start, z_held, limit_s, z_limits=z_limits)
            return guard, self._send_on
        locked = self._read_locked()  # the operator's lock, if it holds now, is seen
        objective = self._objective_label()
        offset = self._read_offset()
        seen = self._seen.get(objective, frozenset())
        offset_limits = self._safety.autofocus_offset_soft_limits
        missing = self._first_lock_missing(focus, z_limits)
        unit = self._unit_suffix()
        on: bool | None = None
        searching_at_the_floor = False
        is_seed = seeded is not None and (seeded.objective, seeded.offset) == (
            objective,
            offset,
        )
        if relock_only and offset_limits is not None and offset <= offset_limits[0]:
            # Seen or not: the operator's lock at the floor here would be a
            # first lock's plane, which this engage never takes (m2 §12.15 D27).
            on = self._engaged_for_the_check()
            reason = (
                f"at the offset's floor ({offset:g}{unit}), and this engage only "
                f"repeats a lock: a lock seen at the floor at one place says nothing "
                f"of its plane at another (m2 §12.11 D9)"
            )
            if self._executor.dry_run and not on:
                return self._would_repeat_a_lock(
                    focus, z_start, limit_s, reason, z_limits
                )
            self._refuse_engage(
                reason,
                on,
                missing,
                offset_limits,
                unit,
                locked=locked,
                relock_only=True,
            )
        if (
            first_lock
            and offset_limits is not None
            and (offset <= offset_limits[0] or is_seed)
        ):
            # At or below the floor, engage() is a first lock whether or not the
            # floor was seen locked (m2 §12.11 D9): one floor named planes 104 µm
            # apart in two wells (F11), and the floor is set at each new place.
            # At a seen floor, an unknown state counted as on would take D1's
            # band (±E): there the read decides how far Z may rise, so it is
            # refused with nothing sent (FM-19; adversarial review of #402).
            try:
                on = self._engaged_for_the_check(
                    propagate=offset in seen and not missing
                )
            except Exception as exc:
                # At a seed, the seed step has written the offset (with the
                # autofocus off, which moves no Z): the text says so (FM-155).
                # A second seed names the constant it was aimed from, not the
                # law (m2 §12.14.6 D38).
                here = f"({offset:g}{unit})"
                if seeded is None or not is_seed:
                    at, sent = f"the offset's floor {here}", "so nothing was sent"
                elif seeded.constant_um is None:
                    at, sent = (
                        f"the offset law's seed {here}",
                        "so it was not switched on",
                    )
                else:
                    at, sent = (
                        f"the second seed, from this place's constant {here}",
                        "so it was not switched on",
                    )
                raise _EngageRefusedError(
                    f"its state could not be read ({_named(exc)}); at {at}, "
                    f"whether it is off decides how far Z "
                    f"may move toward the sample (m2 §12.11 D9), {sent}",
                    label=label,
                ) from exc
            excursion = self._safety.max_engage_excursion_um
            if (
                not missing
                and not on
                # Always, once nothing is missing (a focus drive, E, so Z was
                # read): for the type checker.
                and focus is not None
                and z_start is not None
                and excursion is not None
            ):
                direction = self._safety.z_away_from_sample
                self._check_the_factors_sign(objective, direction)
                rise = self._safety.first_lock_max_rise_um
                anchor = z_start
                if seeded is not None and is_seed:
                    # The band of a seeded lock is anchored on Z by eye too: a
                    # return whose read is late toward the sample would move R's
                    # bound with it (m2 §12.14.4 D31). For a first seed the two
                    # are the same read.
                    anchor = (
                        min(z_start, seeded.z_eye_um)
                        if direction == "decreasing"
                        else max(z_start, seeded.z_eye_um)
                    )
                guard = self._new_guard(
                    focus,
                    anchor,
                    None,
                    limit_s,
                    z_limits=z_limits,
                    seen=(objective, offset),
                    open_side="below" if direction == "decreasing" else "above",
                    seeded_by=seeded.objective
                    if seeded is not None and is_seed
                    else None,
                    constant_um=seeded.constant_um
                    if seeded is not None and is_seed
                    else None,
                )
                # The bound toward the sample: R if set, else E (m2 §12.11 D8).
                bound_um = excursion if rise is None else rise
                if seeded is not None and is_seed and seeded.constant_um is not None:
                    return guard, functools.partial(
                        self._send_on_for_a_second_lock, offset, bound_um, seeded
                    )
                if seeded is not None and is_seed:
                    return guard, functools.partial(
                        self._send_on_for_a_seeded_first_lock, offset, bound_um, seeded
                    )
                return guard, functools.partial(
                    self._send_on_for_a_first_lock, offset, bound_um
                )
            # On and not locked: searching, so it would drive Z to the floor's plane
            # at this place the moment it found the reference, and D1's band (±E)
            # bounds that by 50 µm while one floor's planes were 104 µm apart. Seen
            # or not, it is switched off and refused below (D9, amended by #421). A
            # lock reached between the two reads counts as searching: the safe side.
            searching_at_the_floor = not missing and on and not locked
        if offset in seen and not searching_at_the_floor:
            guard = self._new_guard(
                focus,
                z_start,
                z_held,
                limit_s,
                z_limits=z_limits,
                seen=(objective, offset),
            )
            return guard, self._send_on
        if on is None:
            on = self._engaged_for_the_check()
        if offset in seen:
            # Only reached searching at the floor: the floor *was* seen, and the
            # message must not say otherwise.
            reason = (
                f"at the offset's floor ({offset:g}{unit}), a lock seen at one place "
                f"says nothing of the floor's plane at another (m2 §12.11 D9)"
            )
        else:
            with_objective = (
                "" if objective is None else f" with objective {objective!r}"
            )
            known = ", ".join(f"{value:g}" for value in sorted(seen)) or "none"
            # The offsets seen locked live in this ``MMAutofocus`` (m2 §12.2 D1), so a
            # lock that a page or another command read can never count here: the clause
            # says so, so that a checklist does not plan a console engage after a lock
            # the page read (#546, m5 §20 D5; F10 of Ti2-E session 5).
            reason = (
                f"on this stand engaging drives Z to the plane the offset names "
                f"([autofocus] engage_drives_z_to_offset, m2 §12), and offset "
                f"{offset:g}{unit} has not been seen locked{with_objective} since the "
                f"stand was opened (seen: {known}); each smc command and each Connect "
                f"of the page opens the stand anew, so a lock read by another one "
                f"does not count"
            )
        if relock_only and self._executor.dry_run and not on:
            return self._would_repeat_a_lock(focus, z_start, limit_s, reason, z_limits)
        self._refuse_engage(
            reason, on, missing, offset_limits, unit, relock_only=relock_only
        )

    def _would_repeat_a_lock(
        self,
        focus: ZStage | None,
        z_start: float | None,
        limit_s: float,
        reason: str,
        z_limits: tuple[float, float] | None,
    ) -> tuple[_EngageGuard | None, Callable[[], None]]:
        """A dry run's engage that only repeats a lock, the autofocus off: not refused (m2 §12.15 D35).

        ``engage(first_lock=False)`` repeats a lock the operator made and a dry run
        makes none, so the refusal of its offset said nothing of the stand and ended
        every dry run of ``plate-to-nis`` at the map's step on a stand that declares
        ``engage_drives_z_to_offset``, as the Ti2-E does (#1132). The line names what
        a real run would refuse for. The guard and the switch-on go unused: the
        ``Executor`` sends nothing in a dry run, and answers the commanded outcome.
        """
        logger.info(
            "[dry-run] autofocus %s: no lock made by hand to repeat: %s; a real run is "
            "refused here without one",
            self._label,
            reason,
        )
        guard = self._new_guard(focus, z_start, None, limit_s, z_limits=z_limits)
        return guard, self._send_on

    def _refuse_engage(
        self,
        reason: str,
        on: bool,
        missing: list[str],
        offset_limits: tuple[float, float] | None,
        unit: str,
        *,
        locked: bool = False,
        relock_only: bool = False,
    ) -> NoReturn:
        """The engage check's refusal: switched off first when it reads on, then D1's advice.

        One tail for every refusal of an offset (m2 §12.2 D1, §12.11 D9,
        §12.15 D27), so that each says the same advice and switches a
        searching autofocus off the same way before it raises.

        ``locked`` and ``relock_only`` are ``engage(first_lock=False)``'s only
        (m2 §12.15.5 D39): a lock found held at the floor is said to be one,
        not a search, and the advice ends with where the knob must take the
        offset, since an operator who locks from the floor and leaves the knob
        alone would meet this same refusal at the next press.
        """
        label = self._label
        was = "on and locked" if locked else "on and searching"
        if on:
            try:
                self._executor.safe(self._off, lambda: None)
            except Exception as exc:
                # Not the bare switch-off fault: it would drop why it was being
                # switched off, and that it may now drive Z (FM-127).
                raise HardwareError(
                    f"autofocus {label}: not engaged: {reason}; it was {was}, and "
                    f"it could not be switched off ({_named(exc)}); it may still move "
                    f"Z: stop() and check the stand, then resume()"
                ) from exc
        switched = f"; it was {was}, so it was switched off" if on else ""
        if missing or offset_limits is None:
            advice = (
                f"A first lock from below (m2 §12.10) needs {_joined(missing)}, which "
                f"this stand does not have; until then smc engages only at an offset "
                f"it has read locked"
            )
        else:
            advice = (
                f"Lock it from below (m2 §12.10): with {label} off, focus on the "
                f"sample by eye, set the offset to its floor "
                f"({offset_limits[0]:g}{unit}), engage, then turn the knob with "
                f"{label} on until the sample is sharp; smc then reads the lock"
            )
            if relock_only:
                advice += ", and repeats it only at an offset above the floor"
        raise _EngageRefusedError(f"{reason}{switched}. {advice}", label=label)

    def _engaged_for_the_check(self, *, propagate: bool = False) -> bool:
        """Whether it reads on, for the engage check; unknown counts as on (FM-19).

        Left searching, it would drive Z to the offset's plane the moment it
        found the reference, and a first lock's ``z_start`` would not be where
        the operator focused. With ``propagate``, a failed read is raised
        instead: where "on" would loosen the band, unknown is not on either,
        and the caller refuses.
        """
        try:
            return self._read_engaged()
        except Exception as exc:
            if propagate:
                raise
            logger.debug(
                "autofocus %s: its state could not be read (%s); counted as on",
                self._label,
                _named(exc),
            )
            return True

    def _first_lock_missing(
        self, focus: ZStage | None, z_limits: tuple[float, float] | None
    ) -> list[str]:
        """What a first lock from below needs and this stand lacks, in the decided order.

        Each is what lets the guard bound the case where the floor's plane is
        not away from the sample (m2 §12.10 D4): the floor itself, a Z to read,
        a band toward the sample, and which side that is. Then the Z soft
        limits (m2 §12.12 D11): the band is open away from the sample, so only
        they bound Z there, and they bound a series of retries toward it. Last,
        so that each text with one condition missing stays as it was.

        ``z_limits`` are those in force, as the caller read them. Limits the
        profile declares and that are not in force are named so: the profile
        has nothing to add (m4 §15.4 D12, FM-155).
        """
        safety = self._safety
        z_limits_needed = "[safety] z_soft_limits_um"
        if safety.declared_z_soft_limits_um is not None:
            z_limits_needed += " in force (the frame of Z is in doubt)"
        needs = (
            (
                safety.autofocus_offset_soft_limits is None,
                "[safety] autofocus_offset_soft_limits",
            ),
            (focus is None, "a focus drive to read"),
            (
                safety.max_engage_excursion_um is None,
                "[safety] max_engage_excursion_um",
            ),
            (safety.z_away_from_sample is None, "[safety] z_away_from_sample"),
            (z_limits is None, z_limits_needed),
        )
        return [name for lacking, name in needs if lacking]

    def _check_the_factors_sign(
        self, objective: str | None, direction: str | None
    ) -> None:
        """Refuse a first lock whose factor puts the floor's plane toward the sample (m2 §12.12 D12).

        The floor's plane lies away from the sample iff a larger offset gives a
        larger Z on a ``"decreasing"`` stand, or a smaller Z on an
        ``"increasing"`` one. A measured factor that says the opposite means
        every attempt would rise toward the sample by R and trip. With no
        factor for the objective in place, nothing changes: a first lock is how
        an objective is locked before its factor is measured. The profile
        refuses a zero factor, so the sign is never zero here.

        A stand with no objective turret has no factor either (the profile
        keys them by the turret's labels), so the check does not apply and
        nothing is logged: nothing is unknown there (m2 §12.12 D12). A turret
        that cannot be read is not that case: the read raised before this call.

        The closing clause of the refusal says what is refused and nothing of
        what is allowed: the floor may have been read locked, and D9 makes the
        engage a first lock all the same (m2 §12.12 D12, amended by #487).
        """
        factor = None if objective is None else self._offset_per_um.get(objective)
        if factor is None or (factor > 0) == (direction == "decreasing"):
            return
        larger = "larger" if factor > 0 else "smaller"
        raise _EngageRefusedError(
            f"a first lock from the offset's floor (m2 §12.10) needs the lowest "
            f"offset to name the plane farthest from the sample, but "
            f"[autofocus.offset_per_um] for objective {objective!r} ({factor:g}) "
            f"says a larger offset gives a {larger} Z and [safety] "
            f'z_away_from_sample is "{direction}", so the floor\'s plane lies toward '
            f"the sample (m2 §12.12 D12). One of the two is wrong for this stand: "
            f"check both at the stand; until then smc takes no first lock from the "
            f"offset's floor",
            label=self._label,
        )

    def _send_on_for_a_first_lock(self, offset: float, bound_um: float) -> None:
        """The switch-on of a first lock, after the line that says what Z may do.

        ``bound_um`` is the bound in force toward the sample: R if set, else E
        (m2 §12.11 D8).
        """
        logger.info(
            "autofocus %s: a first lock from the offset's floor (%s%s, m2 §12.10): Z "
            "may move away from the sample, and at most %s µm toward it",
            self._label,
            f"{offset:g}",
            self._unit_suffix(),
            f"{bound_um:g}",
        )
        self._send_on()

    def _send_on_for_a_seeded_first_lock(
        self, offset: float, bound_um: float, seed: _Seed
    ) -> None:
        """The switch-on of a seeded first lock, after its line in place of the floor's (m2 §12.14 D25).

        The words for where the seed's plane lies follow the direction (m2
        §12.12 D15): under Z by eye on a ``"decreasing"`` stand, over it on an
        ``"increasing"`` one; both are away from the sample. The first of two
        locks says so (m2 §12.14.4 D29).
        """
        side = "under" if self._safety.z_away_from_sample == "decreasing" else "over"
        logger.info(
            "autofocus %s: a first lock seeded from the offset law of %r (%s): offset "
            "%s%s for Z %.2f µm, %s µm %s Z %.2f µm%s; Z may move away from the sample, "
            "and at most %s µm toward it",
            self._label,
            seed.objective,
            seed.measured,
            f"{offset:g}",
            self._unit_suffix(),
            seed.target_um,
            f"{seed.below_um:g}",
            side,
            seed.z_eye_um,
            ", the first of two locks" if seed.probe else "",
            f"{bound_um:g}",
        )
        self._send_on()

    def _send_on_for_a_second_lock(
        self, offset: float, bound_um: float, seed: _Seed
    ) -> None:
        """The switch-on of the second of two locks, after its line (m2 §12.14.4 D34).

        It names the place's constant the seed was aimed from, not the law:
        that constant is what this lock tests.
        """
        side = "under" if self._safety.z_away_from_sample == "decreasing" else "over"
        logger.info(
            "autofocus %s: a second lock from this place's constant (%.2f µm): offset "
            "%s%s for Z %.2f µm, %s µm %s Z %.2f µm; Z may move away from the sample, "
            "and at most %s µm toward it",
            self._label,
            seed.constant_um,
            f"{offset:g}",
            self._unit_suffix(),
            seed.target_um,
            f"{seed.below_um:g}",
            side,
            seed.z_eye_um,
            f"{bound_um:g}",
        )
        self._send_on()

    def _seed_first_lock(self, description: str) -> _Seed | None:
        """Seed a first lock from the objective's offset law, before the engage check (m2 §12.14 D22).

        Run by ``engage()`` only, inside its compound and under its lock, with
        no lock of its own (FM-70). It does anything only where ``engage()``
        would take a first lock: a declared stand that lacks nothing a first
        lock needs, the autofocus off, and the offset at or below the floor or
        at the pending seed. Otherwise it returns ``None`` and the engage check
        decides as before; a read that fails here returns ``None`` too, and the
        check reads again and decides (FM-19).

        With a law for the objective in place and a seed (``seed_offset``), the
        seed is written unless the offset already reads it: with the
        autofocus off the write moves no Z (m2 §4.5), and D6 lets it through.
        A factor whose sign contradicts the direction refuses first, with
        nothing written (m2 §12.12 D12). In dry run the write sends nothing, so
        nothing is recorded and the check takes the floor's first lock (D22).
        With a law and no seed, a WARNING says why, and the pending seed, if
        that is the offset, is replaced by the floor first (D24): the floor's
        first lock is the one that needs no law. A write that fails is raised
        with nothing switched on and nothing recorded (D26).

        Z is read once here: PFS off, the write moves no Z, so the check's own
        read is the same Z by eye (D23). A Z outside the soft limits seeds
        nothing, so that the check's refusal comes with nothing written. Two
        guards beyond D21 (the adversarial review of #925): a seed whose plane,
        by the law, lies past the Z soft limits is not written (FM-90), and a
        seed that does not read back as written is not taken as one (FM-119).

        With ``probe_below_um`` in the law, the seed is aimed that far under Z
        by eye instead (m2 §12.14.4 D29), and the ``_Seed`` says it is the
        first of two locks: the law's constant moved by -66 to +57 µm from
        plate to plate, and at 80 µm under every plate seen still lands away
        from the sample. Everything else here is the same for it.
        """
        safety = self._safety
        limits = safety.autofocus_offset_soft_limits
        direction = safety.z_away_from_sample
        # No law, no read: a stand without one reads and sends what it did before.
        if not self._offset_laws or not self._declared:
            return None
        if limits is None or direction is None:
            return None
        focus = self._focus()
        # Read once for the whole seed (m4 §15.4 D15).
        z_limits = safety.z_soft_limits_um
        if focus is None or self._first_lock_missing(focus, z_limits):
            return None
        try:
            objective = self._objective_label()
            law = None if objective is None else self._offset_laws.get(objective)
            if objective is None or law is None:
                return None
            offset = self._read_offset()
            pending = objective in self._seeds and self._seeds[objective] == offset
            if not (offset <= limits[0] or pending) or self._read_engaged():
                return None
        except Exception as exc:
            logger.debug(
                "autofocus %s: a read before %s failed (%s); the engage check decides",
                self._label,
                description,
                _named(exc),
            )
            return None
        floor = limits[0]
        z_eye = float(focus.position_um())
        if z_limits is not None and not z_limits[0] <= z_eye <= z_limits[1]:
            return None  # the check refuses it, with nothing written
        if objective in self._seed_tripped:
            why = (
                "a seeded first lock at this objective tripped its guard since the "
                "stand was opened"
            )
        else:
            # A law with probe_below_um takes two locks: this first one is aimed
            # that far under, and reads the place's constant (m2 §12.14.4 D29).
            probe = law.probe_below_um
            outcome = seed_offset(
                law, z_eye, away=direction, limits=limits, below_um=probe
            )
            seed = outcome.offset
            target = outcome.target_um
            past = None if seed is None else self._plane_past_z_limits(target, z_limits)
            if past is not None:
                # The seed's plane, by the law, past a Z soft limit: no seed is
                # sent toward a plane no Z move may reach (FM-90).
                seed = None
                outcome = SeedOutcome(
                    None,
                    target,
                    f"the law puts the seed's plane at Z {target:.2f} µm, outside the "
                    f"Z soft limits [{past[0]:g}, {past[1]:g}] µm",
                )
            if seed is not None:
                self._check_the_factors_sign(objective, direction)
                readback = (
                    offset
                    if seed == offset
                    else self._set_offset(self._describe_move_to(seed), seed)
                )
                if self._executor.dry_run:
                    return None
                if readback != seed:
                    # A write the device ignored or clamped: the lock would not
                    # go from the seed, so it is not labelled or guarded as one
                    # (FM-119). The check decides on what the offset reads.
                    logger.warning(
                        "autofocus %s: the offset law's seed %s%s for objective %r "
                        "read back %s; the first lock is not seeded",
                        self._label,
                        f"{seed:g}",
                        self._unit_suffix(),
                        objective,
                        f"{readback:g}",
                    )
                    return None
                self._seeds = {**self._seeds, objective: readback}
                return _Seed(
                    objective=objective,
                    offset=readback,
                    z_eye_um=z_eye,
                    target_um=outcome.target_um,
                    below_um=law.below_um if probe is None else probe,
                    measured=law.measured,
                    probe=probe is not None,
                )
            why = outcome.why
        logger.warning(
            "autofocus %s: the first lock is not seeded from the offset law of %r: %s; "
            "it goes from the floor (%s%s), and Z drops to the floor's plane",
            self._label,
            objective,
            why,
            f"{floor:g}",
            self._unit_suffix(),
        )
        if offset > floor:
            # The pending seed: written while off, it moves no Z (D24).
            self._set_offset(self._describe_move_to(floor), floor)
        return None

    @staticmethod
    def _plane_past_z_limits(
        target_um: float, z_limits: tuple[float, float] | None
    ) -> tuple[float, float] | None:
        """The Z soft limits when a seed's plane lies past them; ``None``: inside, or none set.

        The one check for both seeds of a first lock (FM-90): no seed is sent
        toward a plane no Z move may reach. ``z_limits`` are the caller's one
        read of them (m4 §15.4 D15).
        """
        if z_limits is not None and not z_limits[0] <= target_um <= z_limits[1]:
            return z_limits
        return None

    def _second_lock(
        self, description: str, limit_s: float, assumed: bool, probe: _Seed
    ) -> bool:
        """The second of two locks, once the first one locked at ``probe`` (m2 §12.14.4 D30 to D33).

        Inside ``engage()``'s compound, under its lock and its Z-stop link. Z
        is read three times under the first lock; their median, when they
        agree, gives this place's constant, and the second seed is aimed
        ``below_um`` under the same Z by eye from it: the law's constant moved
        by -66 to +57 µm from plate to plate, its slope by about 4 µm (#1047).

        No second lock (D32) when the reads disagree or one fails, or the
        second seed is refused: the first lock holds, a WARNING says why, and
        ``True`` is returned with nothing more sent. Otherwise, in order (D31):
        the first seed is pending again, so that a failure from here on leaves
        an engage at it a first lock (D24); the autofocus is switched off as a
        bare step, with no lock read that would record the pending seed as
        seen; Z goes back to Z by eye with every guard of a Z move; the second
        seed is written with the autofocus off and becomes the pending seed;
        then the first lock's branch, with the band anchored on Z by eye.

        A fault or a stop of the switch-off, the return or the write is
        raised as it comes, with nothing relocked (D33, FM-88). So is a halt
        pressed during the reads (§12.14.6 D36): the emergency stop switched
        the autofocus off, and read as a lost lock it would be answered
        ``False`` with "engage again", which the halt refuses (FM-64).

        Beyond the plan (adversarial review): once the Z reads are taken, the
        first lock is read again, with its objective and offset. A lock lost,
        a turn at the stand or a state that cannot be read takes no second
        lock and claims no first one: switched off, nothing moved, ``False``.
        """
        objective = probe.objective
        law = self._offset_laws[objective]
        safety = self._safety
        limits = safety.autofocus_offset_soft_limits
        direction = safety.z_away_from_sample
        focus = self._focus()
        if focus is None or limits is None or direction is None:
            # The first lock needed all three; for the type checker.
            return True
        reads: list[float] = []
        unread = ""
        try:
            for index in range(_CONSTANT_READS):
                if index:
                    time.sleep(float(_CONSTANT_READ_GAP_S))
                reads.append(float(focus.position_um()))
        except Exception as exc:
            unread = f"Z could not be read under the lock ({_named(exc)})"
        self._raise_a_halt(probe)
        # Read once the Z reads are taken, before anything is decided or sent:
        # the first lock, on the objective and at the offset it was taken at.
        # A lock lost meanwhile, or a turn at the stand, would otherwise have
        # "the first lock holds" said of a PFS that searches, or Z sent toward
        # the sample with another objective in place (adversarial review).
        lost = self._first_lock_lost(probe)
        if lost:
            # Pressed while the lock itself was read: the same halt.
            self._raise_a_halt(probe)
            return self._no_first_lock_left(probe, lost)
        if unread:
            self._no_second_lock(probe, unread)
            return True
        z_lock_um = agreed_z_um(reads, self._settle_tolerance_um)
        if z_lock_um is None:
            listed = ", ".join(f"{read:.2f}" for read in reads[:-1])
            listed = f"{listed} and {reads[-1]:.2f}"
            if not all(math.isfinite(read) for read in reads):
                # A read that is no number is no read (FM-104).
                why = f"Z could not be read under the lock (it read {listed} µm)"
            else:
                why = (
                    f"Z read {listed} µm under the lock, more than [autofocus] "
                    f"settle_tolerance_um ({self._settle_tolerance_um:g} µm) apart"
                )
            self._no_second_lock(probe, why)
            return True
        constant_um = place_constant_um(law, z_lock_um, probe.offset)
        outcome = seed_offset(
            law, probe.z_eye_um, away=direction, limits=limits, intercept_um=constant_um
        )
        seed = outcome.offset
        why = outcome.why
        z_limits = safety.z_soft_limits_um
        past = (
            None
            if seed is None
            else self._plane_past_z_limits(outcome.target_um, z_limits)
        )
        if past is not None:
            seed = None
            why = (
                f"the seed's plane lies at Z {outcome.target_um:.2f} µm, outside the Z "
                f"soft limits [{past[0]:g}, {past[1]:g}] µm"
            )
        if seed is None:
            self._no_second_lock(
                probe, f"with this place's constant ({constant_um:.2f} µm), {why}"
            )
            return True
        logger.info(
            "autofocus %s: the first lock reads Z %.2f µm at offset %s%s (%d reads "
            "within %.2f µm): here the law's constant is %.2f µm, not %.2f µm (%s µm); "
            "off, and Z back to %.2f µm for the second lock",
            self._label,
            z_lock_um,
            f"{probe.offset:g}",
            self._unit_suffix(),
            len(reads),
            max(reads) - min(reads),
            constant_um,
            law.intercept_um,
            f"{constant_um - law.intercept_um:+.2f}",
            probe.z_eye_um,
        )
        self._pending_again(probe)
        try:
            self._executor.do(
                "autofocus: off for the second lock (m2 §12.14 D31)",
                Step(
                    log="autofocus: disengage for the second lock (m2 §12.14 D31)",
                    send=self._send_off,
                    readback=lambda: None,
                    dry_result=None,
                ),
            )
        except (MicroscopeHaltedError, MotionStoppedError, SafetyRefusedError):
            raise
        except HardwareError as exc:
            # The device's own fault text says nothing of the state it left: a
            # PFS still on and locked may drive Z (FM-127, FM-155; D33).
            raise HardwareError(
                f"autofocus {self._label}: it could not be switched off for the "
                f"second lock ({_named(exc)}); it may still be on and move Z: stop() "
                f"and check the stand, then resume()"
            ) from exc
        focus.move_to_um(probe.z_eye_um, keep_autofocus=False)
        readback = self._set_offset(self._describe_move_to(seed), seed)
        if readback != seed:
            # A write the device ignored or clamped (FM-119): not labelled or
            # guarded as a seed; the check decides on what the offset reads.
            logger.warning(
                "autofocus %s: the second seed %s%s for objective %r read back %s; "
                "the second lock is not seeded",
                self._label,
                f"{seed:g}",
                self._unit_suffix(),
                objective,
                f"{readback:g}",
            )
            return self._engage(
                description, limit_s, assumed, first_lock=True, seeded=None
            ).locked
        self._seeds = {**self._seeds, objective: readback}
        second = _Seed(
            objective=objective,
            offset=readback,
            z_eye_um=probe.z_eye_um,
            target_um=outcome.target_um,
            below_um=law.below_um,
            measured=law.measured,
            constant_um=constant_um,
        )
        lock = self._engage(
            description, limit_s, assumed, first_lock=True, seeded=second
        )
        if lock.locked:
            try:
                z_um = float(focus.position_um())
            except Exception as exc:
                logger.debug(
                    "autofocus %s: Z could not be read under the second lock (%s)",
                    self._label,
                    _named(exc),
                )
            else:
                under_um = probe.z_eye_um - z_um
                logger.info(
                    "autofocus %s: the second lock reads Z %.2f µm, %.2f µm %s Z %.2f µm",
                    self._label,
                    z_um,
                    abs(under_um),
                    "under" if under_um >= 0 else "over",
                    probe.z_eye_um,
                )
        return lock.locked

    def _raise_a_halt(self, probe: _Seed) -> None:
        """A stand halted between two locks: the first seed pending, and raised (m2 §12.14.6 D36).

        Nothing more is sent: the emergency stop has switched the autofocus off.
        After ``resume()``, the next press takes a first lock from Z then (D24).
        """
        if self._executor.halted:
            self._pending_again(probe)
            raise MicroscopeHaltedError

    def _pending_again(self, probe: _Seed) -> None:
        """The first seed pending again, and no longer an offset seen like any other (m2 §12.14.4 D31.1).

        Before anything of the second lock is sent: a failure from here on
        leaves an engage at it a first lock (D24). It is forgotten as seen too,
        so that a fallback engage at it, after a second write the device
        ignored (FM-119), is refused instead of engaged under D1's band at a
        plane 23 to 146 µm from Z by eye (adversarial review).
        """
        self._seeds = {**self._seeds, probe.objective: probe.offset}
        self._forget(probe.objective, probe.offset)

    def _first_lock_lost(self, probe: _Seed) -> str:
        """Why the first of two locks no longer holds where it was taken; ``""``: it holds.

        Read with ``record=False``: a lock read here would record nothing new.
        A read that fails counts as lost: unknown is not locked (FM-19).
        """
        try:
            locked = self._read_engaged() and self._read_locked(record=False)
            objective = self._objective_label()
            offset = self._read_offset()
        except Exception as exc:
            return f"its state could not be read ({_named(exc)})"
        if objective != probe.objective:
            return (
                f"the objective in place is now {objective!r}, not {probe.objective!r}"
            )
        if offset != probe.offset:
            return (
                f"the offset reads {offset:g}{self._unit_suffix()}, not "
                f"{probe.offset:g}"
            )
        if not locked:
            return "it no longer reads locked"
        return ""

    def _no_first_lock_left(self, probe: _Seed, lost: str) -> bool:
        """The first lock was lost before the second: switched off, nothing moved, ``False``.

        ``False`` is ``engage()``'s "no lock, and it is off". The first seed is
        pending again, so that the next press is a first lock (D24). A
        switch-off that fails says it may still move Z (FM-127).
        """
        self._pending_again(probe)
        try:
            self._executor.safe(self._off, lambda: None)
        except Exception as exc:
            raise HardwareError(
                f"autofocus {self._label}: the second lock is not taken: {lost}, "
                f"and it could not be switched off ({_named(exc)}); it may still move "
                f"Z: stop() and check the stand, then resume()"
            ) from exc
        logger.warning(
            "autofocus %s: the second lock is not taken: %s; switched off, and Z was "
            "not moved: engage again",
            self._label,
            lost,
        )
        return False

    def _no_second_lock(self, probe: _Seed, why: str) -> None:
        """D32's WARNING: the first of two locks holds, and the knob finishes (m2 §12.14.4)."""
        side = "under" if self._safety.z_away_from_sample == "decreasing" else "over"
        logger.warning(
            "autofocus %s: the second lock is not taken: %s; the first lock holds at "
            "offset %s%s, %s µm %s Z %.2f µm by the law's aim: finish with the knob",
            self._label,
            why,
            f"{probe.offset:g}",
            self._unit_suffix(),
            f"{probe.below_um:g}",
            side,
            probe.z_eye_um,
        )

    def _guard_ended(
        self, guard: _EngageGuard, switch_off_failures: list[Exception]
    ) -> NoReturn:
        """After the guard ended the wait and it was given up on: forget, warn, raise (m2 §12.4).

        The order is decided: the switch-off (the give-up, done by the
        caller), the offset forgotten, the WARNING, the error. A switch-off
        that failed never reads "switched off" (FM-127): it may still move Z,
        and the motion stays registered, as for a lock lost at once.
        """
        label = self._label
        if guard.seen is not None:
            self._forget(*guard.seen)
        if guard.seeded_by is not None and guard.tripped_z_um is not None:
            # The law missed by more than the guard allows at this place: it
            # would miss again at the next press, so that one goes from the
            # floor (m2 §12.14 D24). A Z read that failed says nothing of the law.
            self._seed_tripped = self._seed_tripped | {guard.seeded_by}
        what = guard.what_happened()
        if switch_off_failures:
            raise _LostLockError(
                f"autofocus {label}: {what}, and it could not be switched off (the "
                f"switch-off failed: {_named(switch_off_failures[0])}); it may still "
                f"move Z: stop() and check the stand, then resume()"
            ) from switch_off_failures[0]
        z_um = guard.tripped_z_um
        if z_um is None:
            logger.warning(
                "autofocus %s: switched off: Z could not be read while it engaged (%s)",
                label,
                guard.failure,
            )
            raise HardwareError(
                f"autofocus {label}: {what}; it was switched off, since unread it "
                f"could drive Z past any bound (m2 §12)"
            )
        logger.warning(
            "autofocus %s: switched off: Z left its bound while it engaged (%.2f µm)",
            label,
            z_um,
        )
        guards = (
            f"The guard reads Z every {POLL_INTERVAL_S * 1000:g} ms: it stops {label} "
            f"once a jump is read, it does not prevent one"
        )
        if guard.seeded_by is not None and guard.toward_sample:
            # The seed's plane lay above Z by eye by more than R: the law's
            # error here, not the operator's focus (m2 §12.14 D23, D25).
            not_past = "not below" if guard.open_side == "below" else "not above"
            rise = self._safety.first_lock_max_rise_um
            bound = (
                f"[safety] max_engage_excursion_um "
                f"({self._safety.max_engage_excursion_um:g} µm)"
                if rise is None
                else f"[safety] first_lock_max_rise_um ({rise:g} µm)"
            )
            if guard.constant_um is not None:
                # The second of two locks: the place's constant missed, not the
                # law, and the text must not name the law (m2 §12.14.4 D34).
                raise AutofocusExcursionError(
                    f"autofocus {label}: {what}; it was switched off. The second "
                    f"seed's plane is {not_past} where Z started: this place's "
                    f"constant, read under the first lock ({guard.constant_um:.2f} "
                    f"µm), misses by more than {bound} here. Engage again: the next "
                    f"first lock at this objective goes from the floor (m2 §12.14 "
                    f"D24). {guards}",
                    guard.z_start_um,
                    z_um,
                )
            raise AutofocusExcursionError(
                f"autofocus {label}: {what}; it was switched off. The seed's plane is "
                f"{not_past} where Z started: the offset law of "
                f"{guard.seeded_by!r} misses by more than {bound} here. Engage again: "
                f"the next first lock at this objective goes from the floor (m2 "
                f"§12.14 D24). {guards}",
                guard.z_start_um,
                z_um,
            )
        if guard.first_lock and guard.toward_sample:
            # The floor's plane was not away from the sample (m2 §12.10.5): the
            # operator had not focused first, or here the floor's plane lies
            # on the sample's side of the focus. It names the place, not the
            # objective, which locked from the same floor in the next well (m2
            # §12.11 D10). Its words follow the direction (m2 §12.12 D15).
            if guard.open_side == "below":
                not_past, lies, names = "not below", "lies above", "names a lower one"
            else:
                not_past, lies, names = "not above", "lies below", "names a higher one"
            raise AutofocusExcursionError(
                f"autofocus {label}: {what}; it was switched off. The floor's plane "
                f"is {not_past} where Z started: focus on the sample by eye before a "
                f"first lock; if Z was already there, the floor's plane {lies} "
                f"the focus at this place (m2 §12.11), and no offset smc may set "
                f"{names}: do not engage {label} here with this objective. "
                f"{guards}",
                guard.z_start_um,
                z_um,
            )
        if guard.first_lock:
            raise AutofocusExcursionError(
                f"autofocus {label}: {what}; it was switched off. "
                f"{self._past_the_soft_limit_advice(guard)}. {guards}",
                guard.z_start_um,
                z_um,
            )
        again = (
            f"; on this stand, lock {label} on the sample at the stand before "
            f"engaging again"
            if self._declared
            else ""
        )
        raise AutofocusExcursionError(
            f"autofocus {label}: {what}; it was switched off. The guard reads Z every "
            f"{POLL_INTERVAL_S * 1000:g} ms: it stops {label} once a jump is read, it "
            f"does not prevent one. Check the sample and the objective{again}",
            guard.z_start_um,
            z_um,
        )

    def _past_the_soft_limit_advice(self, guard: _EngageGuard) -> str:
        """What to change after a first lock went past the Z soft limit, away from the sample.

        At the floor, raising it brings the plane closer (m2 §12.10.7). From an
        offset below the floor, raising the floor cannot help: the offset
        itself is the one to set (m2 §12.12 D14). The offset is the one the
        guard engaged at; the floor is the profile's. From a seed, neither: the
        law is wrong at this place, and the next press goes from the floor (m2
        §12.14 D24, D25). From a second seed, the place's constant is, not the
        law it corrected (§12.14.6 D38).
        """
        if guard.seeded_by is not None and guard.constant_um is not None:
            return (
                f"The second seed's plane lies past the Z soft limits, away from the "
                f"sample: this place's constant, read under the first lock "
                f"({guard.constant_um:.2f} µm), is wrong here. Engage again: the next "
                f"first lock at this objective goes from the floor (m2 §12.14 D24)"
            )
        if guard.seeded_by is not None:
            return (
                f"The seed's plane lies past the Z soft limits, away from the sample: "
                f"the offset law of {guard.seeded_by!r} is wrong here. Engage again: "
                f"the next first lock at this objective goes from the floor (m2 "
                f"§12.14 D24)"
            )
        offset = None if guard.seen is None else guard.seen[1]
        limits = self._safety.autofocus_offset_soft_limits
        if offset is not None and limits is not None and offset < limits[0]:
            unit = self._unit_suffix()
            return (
                f"The offset ({offset:g}{unit}) is below its floor "
                f"({limits[0]:g}{unit}), and its plane lies past the Z soft limits, "
                f"away from the sample: set the offset to its floor and engage again "
                f"(m2 §12.12 D14)"
            )
        return (
            "The floor's plane lies past the Z soft limits, away from the sample: "
            "raise the floor ([safety] autofocus_offset_soft_limits) by steps until "
            "a first lock stays inside them (m2 §12.10.7)"
        )

    def disengage(self) -> None:
        """Switch continuous focus off now: a safe call, like closing a shutter (m2 §3.2).

        It never takes the microscope lock and is never refused; it runs while
        halted and in dry-run, since switching off cannot create motion. An
        ``engage`` waiting for its lock is cancelled with ``MotionStoppedError``.

        Raises:
            HardwareError: The slot names another device, or the switch-off
                faulted; a failed switch-off is a finding.
        """
        self._executor.safe(self._off, lambda: None)

    # --- the Z interlock (ZInterlock) --------------------------------------

    def suspend(self, reason: str) -> bool:
        """Switch it off for ``reason`` (a Z move) if it is engaged; whether it was.

        A nested action of the move's compound: skipped in dry-run, unlike
        ``disengage()``, since the move it protects is skipped too. Before the
        switch-off, on a declared stand, it reads the lock, so that the
        operator's lock is seen before the move ends it; and with a band, it
        reads where PFS holds Z, for the relock that follows (m2 §12.4).
        """
        self._z_held = None
        if not self._read_engaged():
            return False
        excursion = self._safety.max_engage_excursion_um
        if (self._declared or excursion is not None) and self._read_locked():
            focus = self._focus()
            if excursion is not None and focus is not None:
                self._z_held = float(focus.position_um())
        description = f"autofocus: suspend for {reason}"
        self._executor.do(
            description,
            Step(
                log=description,
                send=self._send_off,
                readback=lambda: None,
                dry_result=None,
            ),
        )
        return True

    def relock(self, reason: str, *, z_um: float | None) -> None:
        """Engage it again after ``reason``, with the profile's timeout.

        The operator's Z stop wins over it (``_ended_by_a_z_stop``): PFS
        searching for its lock drives Z.

        It runs the engage check and the Z guard, as ``engage()`` does (m2
        §12.4), with the band widened to where PFS held Z before the move.

        Raises:
            AutofocusLostError: No lock, or the engage check refused it (an
                unseen offset on a declared stand): it is off, and Z is at
                ``z_um``.
            AutofocusExcursionError: Z left its bound while it engaged; it was
                switched off.
            MotionStoppedError: ``disengage()`` was called during ``reason``,
                or the focus drive was stopped since ``reason`` was called; it
                is left off, as a close wins over an open.
        """
        z_held, self._z_held = self._z_held, None
        where = "z: moved" if z_um is None else f"z: moved to {z_um:.2f} µm"
        refused = ""
        with self._ended_by_a_z_stop(reason, suspended=True) as stopped:
            self._refuse_relock_after_disengage(reason, stopped)
            limit_s, assumed = self._lock_timeout(None)
            try:
                ended = self._engage(
                    f"autofocus: engage after {reason}",
                    limit_s,
                    assumed,
                    z_held=z_held,
                )
            except _EngageRefusedError as exc:
                refused = exc.detail
                ended = _Lock(False)
        if refused:
            raise AutofocusLostError(
                f"{where}, but autofocus {self._label} was not engaged again: "
                f"{refused}; it is off, or move Z with keep_autofocus=False",
                z_um,
                self._in_range_for_message(),
            )
        if ended.locked:
            return
        raise AutofocusLostError(
            f"{where}, {self._not_locked_again(limit_s, assumed, ended)}, or move Z "
            f"with keep_autofocus=False",
            z_um,
            ended.in_range,
        )

    def _refuse_relock_after_disengage(self, reason: str, stopped: _ZStop) -> None:
        """No relock after a ``disengage()`` made since the compound was called.

        ``disengage()`` is a safe call: it wins over the actions called before
        it, as a close wins over an open (design §13). Engaging again after it
        would end with PFS on after a ``disengage()`` that reported success.
        The relock's own action would refuse too; this names the reason. A Z
        stop switches it off through the same key: its WARNING is
        ``_ended_by_a_z_stop``'s, not this one.
        """
        label = self._label
        try:
            self._executor.refuse_if_stopped(
                label,
                MotionStoppedError(
                    f"autofocus {label}",
                    f"disengage() was called during {reason}, so it was left off",
                ),
            )
        except MotionStoppedError:
            if not stopped.fired:
                logger.warning(
                    "autofocus %s: left off, because disengage() was called during %s",
                    label,
                    reason,
                )
            raise

    def _focus_key(self) -> str | None:
        """The focus drive's key in the ``Executor``, when it is this module's ``MMZStage``.

        A focus drive that ``Microscope.override`` replaced does not stop
        through this ``Executor``, so there is no stop of it to link.
        """
        focus = self._focus()
        return focus._label if isinstance(focus, MMZStage) else None

    def _ended_by_a_z_stop(
        self, description: str, *, suspended: bool, offset_pending: bool = False
    ) -> _EndedByAZStop:
        """Inside a compound: from here on, the operator's Z stop wins (``_EndedByAZStop``)."""
        return _EndedByAZStop(
            self, description, suspended=suspended, offset_pending=offset_pending
        )

    def _on_z_stop(self, stopped: _ZStop) -> None:
        """A ``ZStage.stop()`` during a compound of the autofocus; the stopping thread's.

        It is switched off first, then its offset device is stopped while its
        move is pending or under way, as the emergency stop orders them (m2
        §3.11): a stop of an offset move not sent yet cancels it. Without an
        offset device, the offset move is the autofocus device's own, keyed
        by its label: the switch-off cancels it. Each failure is raised to
        the stopping caller, the switch-off's first. ``finished`` is set as
        soon as the switch-off has returned or raised, before the offset
        stop: the compound reports the switch-off's outcome, and the offset
        stop's goes to the stopping caller. An interrupt in the switch-off
        is recorded as its failure, since whether it went out is then
        unknown, and is re-raised once the offset stop has been sent, as
        ``Executor._stop_linked`` does: the offset device, which PFS follows,
        is stopped past it (FM-62, #166). It takes no lock that a handler
        re-entering this thread could already hold (FM-70), and never the
        microscope lock: the compound waits for it while holding that lock.
        """
        failure: Exception | None = None
        interrupted: BaseException | None = None
        try:
            try:
                self._executor.safe(self._off, lambda: None)
            except Exception as exc:
                stopped.switch_off_failure = failure = exc
            except BaseException as exc:
                stopped.switch_off_failure = interrupted = exc
            finally:
                stopped.finished = True
                # The compound reads it no more: this thread finished last, so
                # it clears the failure, whose traceback holds this frame (#163).
                if stopped.closed:
                    stopped.switch_off_failure = None
            if self._offset_label is not None and stopped.offset_pending:
                try:
                    self._executor.stop(self._offset_motion)
                except Exception as exc:
                    failure = failure or exc
            if interrupted is not None:
                raise interrupted
            if failure is not None:
                raise failure
        finally:
            # Raised through this frame, they are on its own traceback (FM-98).
            del failure, interrupted

    def _z_stop_failure(self, stopped: _ZStop, *, wait: bool) -> BaseException | None:
        """What the Z stop's switch-off raised, once it has returned; waited for, bounded (FM-97).

        A switch-off that has not returned by ``Z_STOP_OUTCOME_WAIT_S`` counts
        as failed: it may never get through, and "left off" would then be a
        claim nobody checked. The wait polls in short sleeps, which a Ctrl-C
        interrupts on Windows too (FM-83). Without ``wait`` (a halt or an
        interrupt ended the call, and goes on at once), the outcome is what
        is known now. A halt that comes during the wait cuts it as well: the
        stand's halted state is read at each poll, because the Z stop has
        already ended the block with a plain ``MotionStoppedError`` by the
        time the emergency stop comes, and the halt switches PFS off itself
        (#166). The read takes no lock (FM-70).
        """
        wait_s = float(Z_STOP_OUTCOME_WAIT_S)  # at call time, so a test can shorten it
        deadline = time.monotonic() + (wait_s if wait else 0.0)
        while not stopped.finished:
            if not wait or self._executor.halted:
                return DeviceTimeoutError("its switch-off had not returned yet")
            if time.monotonic() >= deadline:
                return DeviceTimeoutError(
                    f"its switch-off had not returned after {wait_s:g} s"
                )
            time.sleep(POLL_INTERVAL_S)
        return stopped.switch_off_failure

    def _not_switched_off(
        self, name: str, description: str, failure: BaseException
    ) -> MotionStoppedError:
        return MotionStoppedError(
            name,
            f"it was stopped during {description}, but autofocus {self._label} "
            f"could not be switched off ({_named(failure)}); it may still move Z: "
            f"stop() and check the stand, then resume()",
        )

    def _z_stopped(self, name: str, description: str) -> MotionStoppedError:
        return MotionStoppedError(
            name,
            f"it was stopped during {description}, so autofocus {self._label} was "
            f"left off",
        )

    def _log_left_off(self, description: str, raised: BaseException) -> None:
        """The decided WARNING (m2 §3.4), naming what the caller gets."""
        logger.warning(
            "autofocus %s: left off, because %s did not complete (%s)",
            self._label,
            description,
            type(raised).__name__,
        )

    def _log_not_switched_off(self, description: str, failure: BaseException) -> None:
        logger.warning(
            "autofocus %s: the Z stop during %s could not switch it off (%s); it "
            "may still move Z",
            self._label,
            description,
            _named(failure),
        )

    def _not_locked_again(self, limit_s: float, assumed: bool, ended: _Lock) -> str:
        return (
            f"but autofocus {self._label} did not lock again within {limit_s:g} s"
            f"{_ASSUMED_TIMEOUT if assumed else ''} and is off (in range: "
            f"{_yes_no(ended.in_range)}); engage it (engage()) once the sample is "
            f"in range"
        )

    # --- the offset --------------------------------------------------------

    def _offset_step(self, log: str, value: float) -> Step[float]:
        if self._offset_label is not None:
            label = self._offset_label

            def send() -> None:
                self._offset_core.setPosition(label, value)

        else:
            # Built under the lock, just before the command: in dry-run too.
            self._check_slot()

            def send() -> None:
                self._core.setAutoFocusOffset(value)

        return Step(log=log, send=send, readback=self._read_offset, dry_result=value)

    def _offset_move(self, description: str, step: Callable[[], Step[float]]) -> float:
        timed = self._core if self._offset_label is None else self._offset_core
        return self._executor.do(
            description,
            step,
            motion=self._offset_motion,
            timeout_s=_core_timeout(timed),
        )

    def _refuse_offset_move_under_autofocus(self) -> None:
        """On a declared stand, refuse an offset move while on, unless locked with a factor (m2 §12.10 D6).

        On and searching, a new offset is an engage at an unseen offset by
        another route: PFS drives Z to its plane the moment it finds the
        reference. Locked with no factor, the Z it implies is unknown. Off, the
        offset moves no Z (m2 §4.5), and the write is free. A read that fails
        refuses with its cause: unknown counts as on (FM-19). Inside the
        action's step, before anything is sent, in dry-run too (FM-90).
        """
        if not self._declared:
            return
        label = self._label
        self._check_slot()  # a slot naming another device refuses as such (FM-87)
        try:
            if not self._read_engaged():
                return
            locked = self._read_locked()
            objective = self._objective_label() if locked else None
        except Exception as exc:
            state = f"of unknown state ({_named(exc)})"
        else:
            if not locked:
                state = "on and not locked"
            elif objective is None:
                state = (
                    "locked, with no [autofocus.offset_per_um] factor, since no "
                    "objective turret is resolved"
                )
            elif objective not in self._offset_per_um:
                state = (
                    f"locked, with no [autofocus.offset_per_um] factor for objective "
                    f"{objective!r}"
                )
            else:
                return
        raise SafetyRefusedError(
            f"autofocus {label}: offset not moved: it is {state}, and on this stand "
            f"it drives Z to the plane the offset names (m2 §12.10). Switch it off "
            f"to set the offset (that moves no Z), or turn the knob while it is locked"
        )

    def _check_implied_z(self, target: float, current: float | None = None) -> None:
        """While locked, refuse an offset ``target`` that would drive Z past its soft limits (FM-90).

        Locked, the autofocus follows its offset and drives Z by ``(target -
        current) / factor`` µm, with the profile's measured factor for the
        current objective: that Z gets ``check_z_target_um``'s refusal, which
        no Z move may pass even forced (the review of #140). Without a factor,
        an objective turret or a focus drive, nothing converts the change, so
        the offset's own guards are the only bound: unknown, not guessed. Not
        locked, the offset moves no Z. Run inside the action, before anything
        is sent, and in dry-run too. ``current`` is read here when not given.
        """
        if self._safety.z_soft_limits_um is None:
            return
        focus = self._focus()
        if focus is None or not self._read_locked():
            return
        objective = self._objective_label()
        factor = None if objective is None else self._offset_per_um.get(objective)
        if factor is None:
            return
        here = self._read_offset() if current is None else current
        self._safety.check_z_target_um(focus.position_um() + (target - here) / factor)

    def set_offset_native(self, value: float) -> float:
        """Move the offset to ``value``, in its own units; return the readback.

        Waited for like a stage move. Not jog-guarded, as an absolute Z move is
        not; the soft limits apply and cannot be forced. With the autofocus
        locked, it follows the new offset, which moves Z: with a factor for
        the current objective, the Z it implies is held to the Z soft limits
        (``_check_implied_z``); without one, only the offset's own guards
        bound it. With it on, a ``ZStage.stop()`` ends the move too
        (``_linked_offset_move``).

        On a stand that declares ``engage_drives_z_to_offset``, it is refused
        while the autofocus is on, unless it is locked and the profile has a
        factor for the current objective (m2 §12.10 D6): off, the write is free.

        Raises:
            SafetyRefusedError: Outside the offset's soft limits, or, locked,
                past the Z soft limits; or, on a declared stand, on and not
                locked, locked with no factor, or of unknown state; nothing was
                sent. Not forceable.
            MotionStoppedError: The offset device was stopped; or, with the
                autofocus on, ``ZStage.stop()`` was called (named ``z
                <label>``): during the move, it was switched off and the
                offset device stopped; while the call waited for the
                microscope lock, nothing was sent and it was left as it was.
                When the Z stop's switch-off failed or had not returned, the
                error says it may still move Z.
            HardwareError: The Microscope it belongs to no longer exists
                (FM-92), or the core's AutoFocus slot names another device
                (FM-87); nothing was read or sent.
        """
        value = float(value)
        # Before the compound: a refused change takes no lock and reads nothing.
        self._safety.check_offset_target_native(value)
        description = self._describe_move_to(value)
        return self._linked_offset_move(
            description, lambda: self._set_offset(description, value)
        )

    def offset_by_native(self, delta: float, *, force: bool = False) -> float:
        """Move the offset by ``delta`` from where it is read inside the action.

        Jog-guarded unless ``force``; with no limit in the profile, any non-zero
        ``delta`` needs ``force`` (m2 §3.2). The target is checked against the
        soft limits, which cannot be forced, and, locked, the Z it implies
        against the Z soft limits, as for ``set_offset_native``. With the
        autofocus on, a ``ZStage.stop()`` ends the move too, as for
        ``set_offset_native``. On a declared stand, D6 refuses it as it does
        ``set_offset_native`` (m2 §12.10).

        Raises:
            SafetyRefusedError: The jog is too large (forceable); the target
                is outside the offset's soft limits or, locked, past the Z soft
                limits, or D6 refuses it (not forceable); nothing was sent.
            MotionStoppedError: As for ``set_offset_native``.
            HardwareError: As for ``set_offset_native``.
        """
        delta = float(delta)
        self._safety.check_offset_jog_native(delta, force=force)
        description = self._describe_move_by(delta)
        return self._linked_offset_move(
            description,
            lambda: self._offset_by(description, delta, check_autofocus=True),
        )

    def _describe_move_to(self, value: float) -> str:
        return f"autofocus_offset: move_to {value} {self._unit()}"

    def _describe_move_by(self, delta: float) -> str:
        return f"autofocus_offset: move_by {delta} {self._unit()}"

    def _set_offset(self, description: str, value: float) -> float:
        """``set_offset_native``'s action, not linked to the Z stop; its caller guarded ``value``."""

        def step() -> Step[float]:
            self._refuse_offset_move_under_autofocus()
            self._check_implied_z(value)
            return self._offset_step(description, value)

        return self._offset_move(description, step)

    def _offset_by(
        self, description: str, delta: float, *, check_autofocus: bool = False
    ) -> float:
        """``offset_by_native``'s action, not linked: ``focus_by_um`` holds its own link.

        A second link, nested in ``focus_by_um``'s, would send the switch-off
        and the offset device's stop twice on one Z stop. Its caller ran the
        jog guard; the target's guards run here, on the anchor read inside
        the action. ``check_autofocus`` (``offset_by_native`` only) adds D6's
        refusal (m2 §12.10): ``focus_by_um`` has read locked and found a
        factor already.
        """
        unit = self._unit()

        def relative() -> Step[float]:
            here = self._read_offset()
            value = here + delta
            self._safety.check_offset_target_native(value)
            if check_autofocus:
                self._refuse_offset_move_under_autofocus()
            self._check_implied_z(value, here)
            return self._offset_step(
                f"autofocus_offset: move_by {delta} {unit} to {value} {unit}", value
            )

        return self._offset_move(description, relative)

    def _linked_offset_move(self, description: str, move: Callable[[], float]) -> float:
        """``move``, as one compound, ended by a ``ZStage.stop()`` while PFS is on (m2 §3.3.1).

        On, PFS follows its offset, locked or still searching, and drives Z:
        the operator's Z stop switches it off and stops the offset device. Off,
        the offset moves a lens and no Z (assumed until the PFS session, m2 §4
        item 5), so the Z stop leaves the move alone and nothing claims PFS
        was "left off". The state is read under the microscope lock, where no
        other action can switch PFS on before the move. The focus drive is
        looked up first: without one of this module there is no stop to
        link, so no state is read, and a ``Microscope`` that no longer
        exists refuses the move whatever PFS's state (FM-92).
        """

        def run() -> float:
            if self._focus_key() is None:
                return move()
            if not self._engaged_or_unknown(description):
                return move()
            with self._ended_by_a_z_stop(
                description, suspended=False, offset_pending=True
            ) as stopped:
                landed = move()
                stopped.offset_pending = False
                return landed

        return self._executor.compound(description, run)

    def _engaged_or_unknown(self, description: str) -> bool:
        """Whether it is on before ``description``; a failed read counts as on (FM-19).

        The slot is checked first and refuses (FM-87): a slot that names
        another device is a configuration error, not a transient read
        failure. Only a failed ``isContinuousFocusEnabled()`` is counted as
        on, and labelled as assumed at WARNING. The policy differs from
        ``focus_by_um``'s and ``suspend``'s, which let the same failed read
        raise (m2 §3.3.1): they choose by it what moves (Z or the offset;
        whether PFS is engaged again after a Z move, which drives Z), so a
        guess either way can move the wrong axis. The offset move does the
        same thing whatever the read says; the read only decides whether
        the operator's Z stop also reaches it, and counted as on, the worst
        outcome is a switch-off nobody needed after a stop was asked for.
        """
        self._check_slot()
        try:
            return bool(self._core.isContinuousFocusEnabled())
        except HardwareError as exc:
            logger.warning(
                "autofocus %s: its state could not be read before %s (%s); counted "
                "as on, so a Z stop during it switches it off",
                self._label,
                description,
                # Not the exception: a kept record would keep its traceback,
                # and through it the core (FM-92).
                _named(exc),
            )
            return True

    # --- focus_by_um -------------------------------------------------------

    def focus_by_um(self, dz_um: float, *, force: bool = False) -> FocusStep:
        """Change focus by ``dz_um`` µm through whatever holds focus now (m2 §3.5).

        One compound. Z's jog guard applies to ``dz_um`` first. Off: a Z move,
        with the autofocus left off. On but not locked: refused. Locked: the
        change goes to the offset, since a Z move would be undone by the
        relock, converted by the profile's factor for the current objective,
        then the lock is waited for again. The unit is always µm: where no
        measured factor exists the call refuses rather than guesses, and
        ``offset_by_native()`` remains for a tool that works in the device's
        units.

        Raises:
            SafetyRefusedError: The jog is too large (forceable); on but not
                locked, or locked with no factor or no objective turret (not
                forceable); the offset's own guards.
            CapabilityMissingError: Off, and the stand has no focus drive.
            AutofocusLostError: The offset moved, but no lock came again.
            MotionStoppedError: Locked, and ``ZStage.stop()`` was called
                during the offset move or the relock: it was switched off, and
                the offset device stopped if it was moving. Before either of
                them, nothing was sent.
        """
        dz_um = float(dz_um)
        self._safety.check_z_jog_um(dz_um, force=force)
        description = f"autofocus: focus_by {dz_um} µm"
        return self._executor.compound(
            description, lambda: self._focus_by(description, dz_um, force)
        )

    def _focus_by(self, description: str, dz_um: float, force: bool) -> FocusStep:
        if not self._read_engaged():
            focus = self._focus()
            if focus is None:
                raise CapabilityMissingError("ZStage", Role.focus)
            landed = focus.move_by_um(dz_um, force=force, keep_autofocus=False)
            return FocusStep("z", landed, None)
        if not self._read_locked():
            raise SafetyRefusedError(
                f"autofocus {self._label} is on but not locked (in range: "
                f"{_yes_no(self._in_range_for_message())}); wait for the lock "
                f"(engage()), or disengage() it to focus with Z"
            )
        factor = self._factor()
        focus = self._focus()
        if focus is not None and self._safety.z_soft_limits_um is not None:
            # PFS follows the offset and drives Z by about dz_um: the Z soft
            # limits, which no Z move may pass even forced, bound it too.
            self._safety.check_z_target_um(focus.position_um() + dz_um)
        delta = dz_um * factor
        # Before the link: a refused jog never touches the Z stop's link.
        self._safety.check_offset_jog_native(delta, force=force)
        with self._ended_by_a_z_stop(
            description, suspended=False, offset_pending=True
        ) as stopped:
            offset = self._offset_by(self._describe_move_by(delta), delta)
            stopped.offset_pending = False
            self._refuse_relock_after_disengage(description, stopped)
            limit_s, assumed = self._lock_timeout(None)
            refused = ""
            try:
                ended = self._engage(
                    f"autofocus: engage after {description}", limit_s, assumed
                )
            except _EngageRefusedError as exc:
                refused = exc.detail
                ended = _Lock(False)
        if refused:
            raise AutofocusLostError(
                f"{Role.autofocus_offset.value}: moved to {offset} {self._unit()}, "
                f"but autofocus {self._label} was not engaged again: {refused}; it "
                f"is off, and while it is off, focus_by_um() moves Z",
                self._z_or_none(),
                self._in_range_for_message(),
            )
        if not ended.locked:
            raise AutofocusLostError(
                f"{Role.autofocus_offset.value}: moved to {offset} {self._unit()}, "
                f"{self._not_locked_again(limit_s, assumed, ended)}; while it is "
                f"off, focus_by_um() moves Z",
                self._z_or_none(),
                ended.in_range,
            )
        if focus is None:
            return FocusStep("offset", None, offset)
        try:
            z_um = focus.position_um()
        except HardwareError as exc:
            # The change was made and locked: a caller that took this for a
            # failure and tried again would apply it twice.
            raise HardwareError(
                f"{description}: the offset moved to {offset} {self._unit()} and "
                f"autofocus {self._label} locked again, but Z could not be read "
                f"afterwards ({exc}); the change is done, do not repeat it"
            ) from exc
        return FocusStep("offset", z_um, offset)

    def _factor(self) -> float:
        """The profile's measured offset change per µm for the current objective, or a refusal."""
        objective = self._objective_label()
        locked = (
            f"autofocus {self._label} is locked, so focus_by_um() would move its "
            f"offset, but"
        )
        # On a declared stand, offset_by_native() is refused there too (m2
        # §12.10 D6): the knob, under the operator's eyes, is the way.
        instead = (
            "or turn the knob while it is locked (m2 §12.10)"
            if self._declared
            else "or use offset_by_native() in the offset's own units"
        )
        if objective is None:
            raise SafetyRefusedError(
                f"{locked} no objective turret is resolved, so no [autofocus] "
                f"offset_per_um factor can be chosen; assign the objective_turret "
                f"role under [roles.assign], {instead}"
            )
        factor = self._offset_per_um.get(objective)
        if factor is None:
            raise SafetyRefusedError(
                f"{locked} the profile has no [autofocus] offset_per_um factor for "
                f"objective {objective!r}; measure it with the autofocus locked and "
                f"add it, {instead}"
            )
        return factor

    def _z_or_none(self) -> float | None:
        """The focus drive's position for an error being raised: ``None`` if none, or unreadable."""
        focus = self._focus()
        if focus is None:
            return None
        try:
            return focus.position_um()
        except Exception as exc:
            logger.debug("autofocus %s: Z read failed (%s)", self._label, _named(exc))
            return None

    # --- the one-shot mode, which this autofocus has not (m4 §11.5) ----------

    def _one_shot_refused(self, call: str) -> AutofocusUnsupportedError:
        return AutofocusUnsupportedError(
            f"autofocus {self._label}: {call} is not supported: it holds focus "
            f"continuously, as PFS does: engage(); nothing was sent"
        )

    def learn_reference(self) -> FocusReference:
        """Refused: it holds focus continuously, and learns no reference (m4 §11.5).

        Raises:
            AutofocusUnsupportedError: Always, before anything is sent.
        """
        raise self._one_shot_refused("learn_reference()")

    def stabilize_now(self, reference: FocusReference | None = None) -> FocusStabilized:
        """Refused: it holds focus continuously, not one shot at a time (m4 §11.5).

        Raises:
            AutofocusUnsupportedError: Always, before anything is sent.
        """
        raise self._one_shot_refused("stabilize_now()")


def _magnification_factor(core: CMMCorePlus, for_what: str) -> float | None:
    """The core's magnification factor, or ``None`` (with a warning) if it is not usable.

    The factor is the product of every ``Magnifier`` device (the Ti2-E's
    intermediate-magnification lever is one; FM-13), and MMCore divides its own
    pixel size by it. It passes an invalid factor on (measured: 0, -1.5, NaN and
    infinity all come back as read, and the size reads infinity, -0.667, NaN and
    0.0), so a profile size divided by it would be wrong without a word: such a
    factor is unknown, like a bad profile entry. ``core`` should be the role's
    fault-translating core, so that a device that does not answer is a
    ``HardwareError`` naming the role (FM-79).
    """
    factor = float(core.getMagnificationFactor())
    if math.isfinite(factor) and factor > 0:
        return factor
    logger.warning(
        "the magnification factor (the product of the Magnifier devices) reads "
        "%r, not a positive number; reporting 0.0 (unknown) for %s",
        factor,
        for_what,
    )
    return None


class MMCamera:
    """``Camera`` over the core's current camera.

    MMCore's camera calls act on its *current* camera, not on a label.
    Switching cameras is not a capability in M1, so every call first checks
    that the current camera is still ``label`` and refuses otherwise, rather
    than silently snapping another camera.
    """

    def __init__(
        self,
        core: CMMCorePlus,
        label: str,
        executor: Executor,
        pixel_sizes_um: Mapping[str, float],
        objective_label: Callable[[], str | None],
    ) -> None:
        self._core = as_hardware_errors(core, Role.camera.value)
        # The gate's own proxy: a fault of the shutter reads ``shutter: ...``,
        # not ``camera: ...`` (m4 §13.2 D2).
        self._shutter_core = as_hardware_errors(core, Role.shutter.value)
        self._label = label
        self._executor = executor
        self._pixel_sizes_um = pixel_sizes_um
        self._objective_label = objective_label
        #: Whether the gate has said once what it costs (FM-178: later snaps
        #: log at DEBUG, since a live view snaps every frame).
        self._gate_announced = False

    def _check_current(self) -> None:
        current = self._core.getCameraDevice()
        if current != self._label:
            raise HardwareError(
                f"camera {self._label!r} is not the core's current camera "
                f"({current!r}); switching cameras is not supported in M1 — "
                f"set Core-Camera in the configuration or assign the camera "
                f"role in the profile under [roles.assign]."
            )

    def snap(self) -> np.ndarray:
        """One frame, exactly as MMCore returns it (no copy, no flip).

        An acquisition (§13): refused while halted or while a device the layer
        moved is still moving, because a frame taken mid-move is a wrong
        result.

        **A Python shutter is opened here, not by MMCore** (m4 §13.2). The
        core's auto-shutter lives in the C++ ``snapImage`` and reaches C++
        devices only: with the Zeiss stand's Colibri or TL shutter (Python
        devices of a ``UniMMCore``) in the shutter slot it opened nothing, and
        a snap with an LED chosen was as dark as with none (session 2, P2:
        mean 105.8 against 105.8). So when auto-shutter is on and the slot's
        device is a Python one, the snap opens it, exposes, and closes it in
        a ``finally``; a failure of any of the three is reported and hides
        none of the others (FM-49). A close that failed returns no frame: the
        caller was told the light may be on. The slot is read at each snap,
        since a channel changes it. Any other stand (a C++ shutter, auto-shutter
        off, a core that has no ``isPyDevice``) is sent nothing, as before.

        Unbounded (FM-15): ``snapImage`` has no timeout of its own, and a thread
        inside a driver call cannot be cancelled. It runs under the microscope
        lock, so a hung camera driver holds it; other actions then fail after
        the lock timeout with ``MicroscopeBusyError`` naming "camera: snap"
        instead of hanging, while reads, ``stop()`` and closing the shutter
        still get through.
        """

        def action() -> np.ndarray:
            self._check_current()
            label = self._python_shutter()
            if label is None:
                return self._expose()
            if self._executor.dry_run:
                self._say_gate(f"[dry-run] would open {label} for the exposure")
                return self._expose()
            self._say_gate(
                f"camera: snaps open {label} for each exposure: MMCore's "
                f"auto-shutter cannot reach a Python device"
            )
            return self._expose_lit(label)

        return self._executor.acquire("camera: snap", action)

    def _expose(self) -> np.ndarray:
        self._core.snapImage()
        return self._core.getImage()

    def _python_shutter(self) -> str | None:
        """The label the snap must open: the slot's, when it is a Python device and the core is to open it.

        Read at each snap (FM-180): a channel moves the slot. ``isPyDevice``
        exists on ``UniMMCore`` only, so a core without it gates nothing.
        """
        core = self._shutter_core
        is_python = getattr(core, "isPyDevice", None)
        if is_python is None or not core.getAutoShutter():
            return None
        label = str(core.getShutterDevice())
        if label and is_python(label):
            return label
        return None

    def _say_gate(self, text: str) -> None:
        """Once at INFO per camera object, then DEBUG: a live view snaps every frame (FM-178)."""
        level = logging.DEBUG if self._gate_announced else logging.INFO
        self._gate_announced = True
        logger.log(level, text)

    def _expose_lit(self, label: str) -> np.ndarray:
        """Open ``label``, expose, close it; no failure hides another (m4 §13.2 D3)."""
        try:
            self._shutter_core.setShutterOpen(label, True)
            frame = self._expose()
        except BaseException as exc:
            # A failed open of the Colibri has darkened it already and the TL
            # shutter's close is idempotent, so the close is always tried. An
            # interrupt (Ctrl-C during an LED's 10 s open) is no failure to
            # report on, but it must not leave the light on either.
            unclosed = self._close_python_shutter(label)
            if unclosed is not None and isinstance(exc, Exception):
                raise HardwareError(
                    f"{_named(exc)}; and closing {label} after it failed too "
                    f"({unclosed}): the light may still be on. {_STILL_LIT_ADVICE}"
                ) from exc
            raise
        unclosed = self._close_python_shutter(label)
        if unclosed is not None:
            raise HardwareError(
                f"shutter: closing {label!r} after the exposure failed "
                f"({unclosed}); the light may still be on, and the frame is "
                f"not returned. {_STILL_LIT_ADVICE}"
            )
        return frame

    def _close_python_shutter(self, label: str) -> str | None:
        """Close ``label``; the failure's text, after an ERROR line, or ``None`` when it closed.

        Returns text, not the exception, so that no traceback outlives the
        call in a local of the caller (a cycle through the core, FM-92). The
        words are those of the Zeiss session's exit darkeners (m4 §8), spelled
        here: a Nikon stand must not import that module. A second Ctrl-C
        during the close is logged the same way, then raised: the operator's
        interrupt is not turned into a failure to report, and the line that
        says the light may be on is written first (FM-49).
        """
        try:
            self._shutter_core.setShutterOpen(label, False)
        except BaseException as exc:
            cause = _named(exc)
            logger.error("LIGHT MAY STILL BE ON: %s: %s", label, cause)
            if not isinstance(exc, Exception):
                raise
            return cause
        return None

    def exposure_ms(self) -> float:
        """The current exposure time."""

        def action() -> float:
            self._check_current()
            return float(self._core.getExposure())

        return self._executor.read(action)

    def set_exposure_ms(self, value_ms: float) -> float:
        """Set the exposure; return the camera's readback (it may clamp).

        Raises:
            ValueError: ``value_ms`` is negative or not finite; it never reaches
                the driver, whose handling of such values is undefined.
        """
        value_ms = float(value_ms)
        if not math.isfinite(value_ms) or value_ms < 0:
            raise ValueError(f"exposure must be finite and >= 0 ms, got {value_ms!r}")
        description = f"camera: exposure {value_ms} ms"

        def step() -> Step[float]:
            # Checked inside the action, in dry-run too.
            self._check_current()
            return Step(
                log=description,
                send=lambda: self._core.setExposure(value_ms),
                readback=lambda: float(self._core.getExposure()),
                dry_result=value_ms,
            )

        return self._executor.do(description, step)

    def image_shape(self) -> tuple[int, int]:
        """``(height, width)`` of the frames ``snap`` returns."""

        def action() -> tuple[int, int]:
            self._check_current()
            return (int(self._core.getImageHeight()), int(self._core.getImageWidth()))

        return self._executor.read(action)

    def bit_depth(self) -> int:
        """Significant bits per pixel."""

        def action() -> int:
            self._check_current()
            return int(self._core.getImageBitDepth())

        return self._executor.read(action)

    def pixel_size_um(self) -> float:
        """MMCore's calibrated value, else the profile's for the objective, else ``0.0``.

        MMCore's value already includes binning and the magnification factor,
        so it is never divided again. The profile map is for binning 1 and a
        factor of 1.0 (m2 §8.10), so the fallback is multiplied by the current
        binning and divided by the factor. A binning that cannot be read, a
        factor that is not a positive number, or a map entry that is not a
        positive finite number, gives ``0.0`` (unknown) with a warning rather
        than a pixel size that looks measured but is wrong. A device that fails
        to answer raises, as every reader does (design §3); the facade's
        ``state()`` is the tolerant layer.
        """

        def action() -> float:
            # MMCore's value is for its current camera and binning; for another
            # camera it would be a measurement of the wrong device. It reads
            # infinity for a factor of 0, which is above 0 and not a size.
            self._check_current()
            measured = float(self._core.getPixelSizeUm())
            if math.isfinite(measured) and measured > 0:
                return measured
            objective = self._objective_label()
            if objective is None or objective not in self._pixel_sizes_um:
                return 0.0
            at_bin_1 = float(self._pixel_sizes_um[objective])
            if not (math.isfinite(at_bin_1) and at_bin_1 > 0):
                logger.warning(
                    "pixel size for objective %r in the profile is %r, not a "
                    "positive number; reporting 0.0 (unknown). Fix it under "
                    "[camera] pixel_size_um in the profile.",
                    objective,
                    at_bin_1,
                )
                return 0.0
            binning = self._binning()
            if binning is None:
                return 0.0
            factor = _magnification_factor(self._core, f"objective {objective!r}")
            if factor is None:
                return 0.0
            return at_bin_1 * binning / factor

        return self._executor.read(action)

    def _binning(self) -> int | None:
        """The camera's square binning factor, or ``None`` (with a warning) if unreadable.

        Adapters spell it ``"2"`` or ``"2x2"``; a non-square binning has no
        single pixel size and counts as unreadable.
        """
        raw = ""
        if self._core.hasProperty(self._label, "Binning"):
            raw = str(self._core.getProperty(self._label, "Binning"))
        parts = raw.lower().replace(" ", "").split("x")
        square = len(parts) <= 2 and len(set(parts)) == 1
        if square and parts[0].isdigit() and int(parts[0]) >= 1:
            return int(parts[0])
        logger.warning(
            "camera %r binning %r cannot be read as one integer factor; the "
            "profile pixel size cannot be scaled, reporting 0.0 (unknown).",
            self._label,
            raw,
        )
        return None


class MMShutter:
    """``Shutter`` over one Micro-Manager shutter device, plus the core's auto-shutter."""

    def __init__(self, core: CMMCorePlus, label: str, executor: Executor) -> None:
        # Rebound, not only stored: the close below captures ``core``, and a
        # close that faults must be translated as well.
        core = self._core = as_hardware_errors(core, Role.shutter.value)
        self._label = label
        self._executor = executor
        self._close = SafeCall(
            device=label,
            log="shutter: close",
            send=lambda: core.setShutterOpen(label, False),
        )

    def _read_open(self) -> bool:
        return bool(self._core.getShutterOpen(self._label))

    def is_open(self) -> bool:
        """Whether the shutter reports open."""
        return self._executor.read(self._read_open)

    def set_open(self, open_: bool) -> bool:
        """Open or close; return the readback.

        Closing is a safe call (§13): it never waits for the microscope lock
        and is never refused, halted, moving or in dry-run, so the light can
        always be cut. Opening is an action, and a close wins over it: a
        close requested while the open waits for the lock cancels it, and one
        requested while the open is being sent is sent again after it. The
        open then raises (``MicroscopeHaltedError`` if halted meanwhile), so
        the shutter never ends open after a close that reported success.
        """
        if not open_:
            return self._executor.safe(self._close, self._read_open)
        return self._executor.do(
            "shutter: open",
            Step(
                log="shutter: open",
                send=lambda: self._core.setShutterOpen(self._label, True),
                readback=self._read_open,
                dry_result=True,
            ),
            overridden_by=self._close,
        )

    def auto_shutter(self) -> bool:
        """Whether the core opens the shutter around each exposure."""
        return self._executor.read(lambda: bool(self._core.getAutoShutter()))

    def set_auto_shutter(self, on: bool) -> bool:
        """Switch auto-shutter; return the readback."""
        on = bool(on)
        description = f"shutter: auto_shutter {'on' if on else 'off'}"
        return self._executor.do(
            description,
            Step(
                log=description,
                send=lambda: self._core.setAutoShutter(on),
                readback=lambda: bool(self._core.getAutoShutter()),
                dry_result=on,
            ),
        )


#: How long Z must have been still before a turn is reported (m2 §8.11 D2).
#: Assumed: Z was at its place 0.02 s after a turn returned (session 2, reads
#: 10-50 ms apart); the stand returned Z after the call did. Read at the call.
TURN_Z_SETTLE_S = 0.1
#: How far two Z reads may differ and count as still. Chosen: Z read 561.48
#: then 561.44 µm at rest (session 2). Read at the call.
TURN_Z_STILL_UM = 0.5
#: The reason ``_settle_z`` returns for Z when the stand was halted, said of Z.
#: ``_lower`` and ``_bring_back`` compare it, so that a halt is read from what
#: the settle decided as well as from the flag, which a ``resume()`` clears (#908).
_GAVE_UP_HALTED = "was not waited for: the stand was halted"


def _um(value: float) -> str:
    """Two decimals; a drive that reads ``-0.0`` at the origin shows ``0.00``."""
    text = f"{value:.2f}"
    return "0.00" if text == "-0.00" else text


def _step_as_read(from_label: str, to_label: str, step_um: float) -> TurnZStep:
    """A turn's step with no band to check it against: the step read, as before (m2 §16 D7)."""
    return TurnZStep(step_um, None, False)


class MMObjectiveTurret:
    """``ObjectiveTurret`` over the ``objective_turret`` role's State device (m2 §8.3).

    Hardware behaviour encoded here:

    * **Confirmed turns** (FM-14). Turning the nosepiece can drive an
      objective into a loaded plate, so ``select`` refuses without
      ``confirm=True`` while the profile's ``[safety] turret_requires_confirm``
      is true, before it reads or sends anything, in dry-run too.
    * **The autofocus is switched off before a turn, and left off** (FM-88).
      A PFS that follows through a rotation drives Z while no action holds
      the lock, and the new objective's offset differs, so engaging it again
      could drive Z anywhere. The autofocus is looked up through the facade at
      each turn (FM-92), never stored.
    * **A turn moves Z on the Ti2-E, and the call returns before Z is where it
      goes** (m2 §8.9, §8.11 D2; session 2, #330). Z read 561.5 µm before a
      turn and 500.0 µm when it returned, then 570.22 µm. The turn reads Z
      before it and, once still, after it, and logs what the stand did; the
      layer corrects nothing. The focus drive is looked up through the facade
      at each turn, as the autofocus is, and both lookups come before the
      switch-off, so a facade that is gone raises with nothing sent.
    * **Re-read until fresh** (m2 §8.11 D3, FM-188): the label read back is
      read again until it is the label asked for, within a bound.
    * **A turret cannot be stopped** (a ``State`` device): one still busy at
      the deadline stays registered as moving until it reads idle or
      ``resume()`` is called.
    * **The condenser follows the objective** (m2 §14.5; session 6, #620
      F13). The Ti2-E's condenser module was turned by hand at every objective
      change; a turn that left it would put the 40x under a Ph1 annulus. The
      turn sets the profile's position for the objective read back, inside the
      same compound, after Z is still. Its position is checked before anything
      is sent, and a stand with no map turns, reads and logs as before.
    * **Z goes down before the turret swings, and back by the stand's own step
      after** (m2 §15; session 7, #737). Every turn of session 7 went through a
      console ``z move`` first, because nothing smc reads says how close an
      objective may come to a loaded plate while the turret swings. Where the
      profile sets ``[safety] turret_turn_z_um`` and Z lies nearer the sample,
      Z is lowered to it inside the compound; after the turn, once Z is still
      and the condenser has followed, it goes back to the Z before the turn
      plus the step the stand applied on this turn, so the guard never brings
      the new objective nearer the sample than the stand alone would have. Any
      failure on the way leaves Z low (FM-88) and says so.
    """

    def __init__(
        self,
        core: CMMCorePlus,
        label: str,
        executor: Executor,
        *,
        requires_confirm: bool,
        pixel_sizes_um: Mapping[str, float],
        offset_of: Callable[[str], ObjectiveOffset],
        turn_z_um: float | None = None,
        turn_z_for: Callable[[float], float | None] = lambda z_um: None,
        turn_z_step: Callable[[str, str, float], TurnZStep] = _step_as_read,
        z_frame: Callable[[], ZFrame | None] = lambda: None,
        autofocus: Callable[[], Autofocus | None] = lambda: None,
        z_stage: Callable[[], ZStage | None] = lambda: None,
        condenser: Callable[[], Condenser | None] = lambda: None,
    ) -> None:
        self._core = as_hardware_errors(core, Role.objective_turret.value)
        #: The frame of the focus's Z, read live at a turn that would lower Z.
        self._z_frame = z_frame
        self._label = label
        self._executor = executor
        self._requires_confirm = requires_confirm
        self._pixel_sizes_um = pixel_sizes_um
        # A bound method of the profile's section, never of this capability or
        # the facade (FM-92): it holds neither, so it cannot make a cycle
        # through the core.
        self._offset_of = offset_of
        # The same for the height a turn lowers Z to (m2 §15.5): the number for
        # the refusal and the dry-run line, the section's method for the rule.
        self._turn_z_um = turn_z_um
        self._turn_z_for = turn_z_for
        # And for the stand's steps per pair of objectives (m2 §16 D7): the
        # profile decides the step Z comes back by, the turret never does.
        self._turn_z_step = turn_z_step
        self._autofocus = autofocus
        self._z_stage = z_stage
        self._condenser = condenser
        self._motion = _motion(
            self._core, label, f"objective_turret {label}", stoppable=False
        )

    def _read_labels(self) -> list[str]:
        return [str(text) for text in self._core.getStateLabels(self._label)]

    def _read_current(self) -> str:
        return str(self._core.getStateLabel(self._label))

    def labels(self) -> list[str]:
        """Every position's label, in position order, as the configuration names them."""
        return self._executor.read(self._read_labels)

    def current(self) -> str:
        """The label of the objective in the light path (``getStateLabel``)."""
        return self._executor.read(self._read_current)

    def select(self, label: str, *, confirm: bool = False) -> str:
        """Turn the turret to ``label``; return the label it reads afterwards.

        In this order: the confirmation, before anything is read; the label,
        checked against ``labels()``; then one compound, which sends nothing
        when the turret is already at ``label``, switches an engaged autofocus
        off (a state that cannot be read counts as engaged, FM-19), and turns
        the turret, waiting for it like a move. The autofocus is never engaged
        again, and a WARNING says so. In dry-run the compound logs the turn
        and skips it, and switches nothing off.

        Raises:
            SafetyRefusedError: ``confirm`` is false while the profile requires
                it; nothing was read or sent.
            ValueError: ``label`` is not one of the turret's labels; nothing
                was sent.
            HardwareError: The autofocus could not be switched off, so the
                turret was not turned; or the turret faulted; or the
                Microscope it belongs to no longer exists (FM-92).
            DeviceTimeoutError: Still busy at the core timeout; it stays
                registered as moving until it reads idle or ``resume()``.
        """
        if self._requires_confirm and not confirm:
            raise SafetyRefusedError(
                f"turning the objective turret can drive an objective into a "
                f"loaded plate (objective_turret {self._label!r})",
                how_to_force="pass confirm=True once the stage is clear",
            )
        if not self._requires_confirm and not confirm:
            logger.info(
                "objective_turret: no confirmation required ([safety] "
                "turret_requires_confirm = false)"
            )
        labels = self.labels()
        if label not in labels:
            raise ValueError(
                f"objective_turret {self._label!r} has no position {label!r}; its "
                f"labels are: {', '.join(repr(text) for text in labels)}"
            )
        follow = self._condenser_to_follow(label, labels)
        description = f"objective_turret: select {label}"
        return self._executor.compound(
            description, lambda: self._turn_and_follow(description, label, follow)
        )

    def _condenser_to_follow(self, label: str, labels: Sequence[str]) -> _Follow | None:
        """The condenser and its position for ``label``, checked before anything is sent.

        ``None`` when the stand has no condenser or the profile maps none of
        this turret's objectives to a position (m2 §14.2 D8): the turn then
        reads, sends and logs what it did before. The map is read through
        ``for_objective`` over the turret's labels, which reads the profile
        only, so a stand with no map reads nothing more from the condenser. A
        mapped position the condenser does not have is refused here (D5): a
        typo in the profile must not leave the 40x in place under the wrong
        module. The lookup goes through the facade at each turn (FM-92), so a
        facade that is gone raises with nothing sent.
        """
        condenser = self._condenser()
        if condenser is None or all(
            condenser.for_objective(text) is None for text in labels
        ):
            return None
        wanted = condenser.for_objective(label)
        if wanted is not None:
            try:
                positions = condenser.labels()
            except HardwareError as exc:
                # The condenser's own text alone, under an objective command,
                # leaves the operator asking whether the nosepiece moved.
                raise HardwareError(
                    f"objective_turret: not turned to {label!r}: the condenser's "
                    f"positions could not be read ({_named(exc)}); nothing was sent"
                ) from exc
            if wanted not in positions:
                raise ValueError(
                    f"the profile's [condenser] for_objective gives {label!r} the "
                    f"position {wanted!r}, which condenser {_condenser_name(condenser)!r} "
                    f"does not have; its labels are: "
                    f"{', '.join(repr(text) for text in positions)}"
                )
        return _Follow(condenser, wanted)

    def _turn_and_follow(
        self, description: str, label: str, follow: _Follow | None
    ) -> str:
        """The compound: the turn, then the condenser it takes (m2 §14.5).

        The condenser follows the objective the turret reads back, never the
        label asked: a turret that did not reach it leaves the condenser where
        it is, and says so. Its turn is a compound nested in this one, so no
        other action comes between the two. A condenser that raises reaches
        the caller unchanged, after a WARNING that the objective did turn
        (D6); the line keeps the text, never the exception (FM-98).

        Then, only when the turn lowered Z, the move back (m2 §15.5 step 5),
        after the condenser: a condenser that raises leaves Z low, away from
        the sample, since a restore never runs after a failure (FM-88); a
        WARNING then says where Z was left, whatever ended the call.
        """
        landed, lowered = self._turn(description, label)
        try:
            if follow is not None:
                self._follow(follow, label, landed)
            if lowered is not None:
                self._bring_back(lowered, label, landed)
        except TurnZNotRestoredError:
            raise  # its own text says where Z is
        except BaseException as exc:
            if lowered is not None:
                _say_left_low(lowered.height, _named(exc))
            raise
        return landed

    def _follow(self, follow: _Follow, label: str, landed: str) -> None:
        """Set the condenser for the objective read back (m2 §14.5)."""
        if follow.wanted is None:
            logger.info(
                "condenser: the profile's [condenser] for_objective names no "
                "position for %r; it stays where it is",
                label,
            )
            return
        if landed != label:
            logger.warning(
                "condenser: not set: the objective reads %r, not %r", landed, label
            )
            return
        try:
            follow.condenser.select(follow.wanted)
        except BaseException as exc:
            logger.warning(
                "objective_turret: turned to %r; the condenser did not follow to %r "
                "(%s)",
                label,
                follow.wanted,
                _named(exc),
            )
            raise

    def _refuse_turn_in_doubt(self, label: str, ended: str) -> None:
        """Refuse a turn that has a height to lower Z to while the frame of Z is in doubt.

        The height is written in the absolute frame and Z is read in the
        power-on one: which side of it Z lies on is not known, and skipping the
        lowering could swing the turret with the objective near the plate (m4
        §15.2 D5, FM-361). ``ended`` says what was done before the refusal.
        """
        if self._turn_z_um is None:
            return
        frame = self._z_frame()
        if frame is None or frame.absolute:
            return
        raise HardwareError(
            f"objective_turret: not turned to {label!r}: the frame of Z is in "
            f"doubt ({frame.cause}), and the profile's [safety] "
            f"turret_turn_z_um lowers Z to {_um(self._turn_z_um)} µm first, a "
            f"height in the absolute frame; make this turn from the stand's "
            f"touch screen with nothing on the stage, then start smc again; "
            f"{ended}"
        )

    def _lower(
        self,
        zstage: ZStage,
        label: str,
        z_before: float | None,
        *,
        switched_off: bool,
    ) -> tuple[float, float, float] | None:
        """Lower Z to the profile's height before the turret swings (m2 §15.5 step 2).

        Returns ``(z_before, height, z_lowered)`` when Z was lowered,
        ``z_lowered`` being Z read once still after the move (m2 §16 D6), never
        the move's own end read: a drive that read 8 µm off at the end of a move
        would put the turn's measured step off by as much (#838). ``None`` when
        the profile sets no height or Z lies at or past it (a turn never moves
        Z toward the sample before the turret swings, D2). A Z that cannot be
        read refuses the turn (D6): whether it lies above the height is not
        known, and a move "down" to it could be a rise. A Z that reads as no
        number is refused the same way: ``turn_z_for`` could not say on which
        side it lies. So is a Z lowered that the settle gave up on (a halt
        excepted), whatever the reason (a read that failed, a read that was no
        number, the time bound): the refusal names the settle's own reason
        (``_Settled.gave_up``, m2 §16.7 D11), with a WARNING that Z was left low,
        as for a halt or a Ctrl-C in the settle (FM-88). A Z read that is no
        number never reaches here as a Z: the settle ends at it (D10, FM-104).
        Every refusal comes before the turn, so nothing turned; a halt or a stop
        during the lowering passes unchanged (FM-64), and any other failure of
        the move is said with its cause, raised outside the handler (FM-98).
        ``switched_off`` is whether the turn switched the autofocus off before
        this (``_switch_off_first``): each of the three refusals then ends by saying
        that it stays off, because "nothing turned" is true of the turret and reads
        as "nothing changed" to an operator whose lock was released (m2 §15.10 D11).
        """
        if self._turn_z_um is None:
            return None
        ended = "nothing turned"
        if switched_off:
            ended += ", and the autofocus, switched off for the turn, stays off"
        if z_before is None or not math.isfinite(z_before):
            raise HardwareError(
                f"objective_turret: not turned to {label!r}: Z could not be read "
                f"before the turn, and the profile's [safety] turret_turn_z_um "
                f"lowers it to {_um(self._turn_z_um)} µm first; {ended}"
            )
        # Asked again here: the turn asked before it switched the autofocus off,
        # and the frame can stop reading in between (m4 §15.4 D13).
        self._refuse_turn_in_doubt(label, ended)
        height = self._turn_z_for(z_before)
        if height is None:
            return None
        cause: str | None = None
        try:
            zstage.move_to_um(height, keep_autofocus=False)
        except (MicroscopeHaltedError, MotionStoppedError):
            raise
        except HardwareError as exc:
            cause = _named(exc)
        if cause is not None:
            raise HardwareError(
                f"objective_turret: not turned to {label!r}: Z could not be lowered "
                f"to {_um(height)} µm first ({cause}); {ended}"
            )
        logger.info(
            "objective_turret: Z lowered from %s to %s µm before the turn ([safety] "
            "turret_turn_z_um)",
            _um(z_before),
            _um(height),
        )
        try:
            settled = self._settle_z(zstage, after="the lowering")
        except BaseException as exc:
            # Z is already low and the autofocus is off: a Ctrl-C or a halt in the
            # settle must say where Z was left (FM-88).
            _say_left_low(height, _named(exc))
            raise
        if settled.z_um is None and (
            settled.gave_up == _GAVE_UP_HALTED or self._executor.halted
        ):
            # A halt ended the settle (FM-64): the halt is the caller's. Read from the
            # settle's reason first: a ``resume()`` between the settle and here (a
            # handler of its WARNING) clears the flag, and a halt that was pressed
            # would end as a refusal that says it was not waited for. The flag too:
            # a halt pressed during a first read that then failed ends the settle
            # for that failure, before its loop looks at the flag.
            _say_left_low(height, "the stand was halted")
            raise MicroscopeHaltedError
        if settled.z_um is None:
            _say_left_low(height, f"Z {settled.gave_up}")
            raise HardwareError(
                f"objective_turret: not turned to {label!r}: Z, lowered to "
                f"{_um(height)} µm, {settled.gave_up}; {ended}"
            )
        return z_before, height, settled.z_um

    def _bring_back(self, lowered: _Lowered, label: str, landed: str) -> None:
        """Bring Z back by the stand's own step after a turn that lowered it (m2 §15.5 step 5).

        The target is the Z before the turn plus what the stand did to Z on
        this turn, read from the lowered Z to the Z once still: where the
        stand alone would have put the new objective (D3), never nearer the
        sample. Both ends of that step are Z read once still (m2 §16 D6), and
        the profile checks it against the steps this pair of objectives was
        read to make (D7): a step more than 1 µm outside its band is replaced by
        the one farther from the sample, with a WARNING, so a read that lay 8 µm
        off never brings the new objective nearer the sample. A turret that
        reads another label leaves Z where the turn
        left it and says so (the caller already says ``although``); every
        other failure leaves Z low and raises ``TurnZNotRestoredError`` (D5),
        whose reason, for a Z the settle after the turn gave up on, is the
        settle's own: ``Z <reason> after the turn`` (m2 §16.7 D11). A halt or a
        stop during the move back passes unchanged (FM-64), with Z where the
        stop left it, under the target.
        """
        if landed != label:
            where = (
                "where the turn left it"
                if lowered.z_landed is None
                else f"at {_um(lowered.z_landed)} µm, where the turn left it"
            )
            logger.warning(
                "objective_turret: Z is left %s: the objective reads %r, not %r",
                where,
                landed,
                label,
            )
            return
        if lowered.z_landed is None and (
            lowered.landed_gave_up == _GAVE_UP_HALTED or self._executor.halted
        ):
            # A halt ended the settle (FM-64): the halt is the caller's to see, not
            # "Z could not be read". The settle's reason says so, and the flag when
            # the settle ended for a failed read first (see ``_lower``).
            raise MicroscopeHaltedError
        if lowered.z_landed is None:
            # The settle's own reason (m2 §16.7 D11): a read that failed, a read that
            # was no number (D10), or the bound; a halt was raised above.
            raise self._not_restored(
                lowered, landed, f"Z {lowered.landed_gave_up} after the turn", None
            )
        step_read = lowered.z_landed - lowered.z_lowered
        if not math.isfinite(step_read):
            # FM-104: a NaN compares false against the bound below. The settle no
            # longer returns one (D10); this stays as the second line.
            raise self._not_restored(
                lowered,
                landed,
                f"Z read no number around the turn, so the stand's step is {step_read}",
                lowered.z_landed,
            )
        if abs(step_read) > MAX_Z_OFFSET_UM:
            raise self._not_restored(
                lowered,
                landed,
                f"the stand moved Z by {step_read:+.2f} µm on the turn, more than an "
                f"objective's step ({MAX_Z_OFFSET_UM:g} µm)",
                lowered.z_landed,
            )
        chosen = self._turn_z_step(lowered.from_label, label, step_read)
        step = chosen.used_um
        if chosen.band_um is None:
            logger.info(
                "objective_turret: no band in [safety.turn_z_step_um] for %r -> %r: "
                "the step read, %+.2f µm, is used as read",
                lowered.from_label,
                label,
                step_read,
            )
        elif chosen.outside:
            logger.warning(
                "objective_turret: the stand's step on the turn from %r to %r read "
                "%+.2f µm (Z %s µm lowered, %s µm once still), more than %g µm outside "
                "its band [%g, %g] µm ([safety.turn_z_step_um]): Z is brought back by "
                "%+.2f µm, the farther from the sample (m2 §16); focus from there",
                lowered.from_label,
                label,
                step_read,
                _um(lowered.z_lowered),
                _um(lowered.z_landed),
                TURN_Z_STEP_TOLERANCE_UM,
                chosen.band_um[0],
                chosen.band_um[1],
                step,
            )
        target = lowered.z_before + step
        cause: str | None = None
        try:
            z_back = float(lowered.zstage.move_to_um(target, keep_autofocus=False))
        except (MicroscopeHaltedError, MotionStoppedError):
            raise
        except HardwareError as exc:
            cause = _named(exc)
        if cause is not None:
            raise self._not_restored(
                lowered,
                landed,
                f"the move to {_um(target)} µm failed: {cause}",
                self._z_read(lowered.zstage, say=False),
            )
        if step != step_read:
            logger.info(
                "objective_turret: Z brought back to %s µm: %s µm before the turn "
                "plus %+.2f µm, not the %+.2f µm read (m2 §16)",
                _um(z_back),
                _um(lowered.z_before),
                step,
                step_read,
            )
            return
        logger.info(
            "objective_turret: Z brought back to %s µm: %s µm before the turn plus "
            "the stand's own step of %+.2f µm",
            _um(z_back),
            _um(lowered.z_before),
            step,
        )

    @staticmethod
    def _not_restored(
        lowered: _Lowered, landed: str, reason: str, z_um: float | None
    ) -> TurnZNotRestoredError:
        """The error of a move back that did not run, with where Z is (m2 §15.5)."""
        where = "Z could not be read" if z_um is None else f"Z reads {_um(z_um)} µm"
        return TurnZNotRestoredError(
            f"objective_turret: turned to {landed!r}; Z was lowered to "
            f"{_um(lowered.height)} µm for the turn and not brought back ({reason}): "
            f"{where}, away from the sample; focus up from there",
            objective=landed,
            z_um=z_um,
        )

    def _turn(self, description: str, label: str) -> tuple[str, _Lowered | None]:
        """The turn: nothing if already there, else the switch-off, then the turn.

        The autofocus and the focus drive are both looked up first, so that a
        facade that is gone raises before anything is switched off or sent
        (FM-92). Then the switch-off, then, for a turn that is sent and a
        stand with a focus drive, Z before it; the turn; and the wait until Z
        is still (m2 §8.11 D2), which comes even when Z could not be read
        before the turn. The label read back is read again until it is
        ``label``, within ``FRESH_READ_WINDOW_S`` (D3): whether
        ``getStateLabel`` reads the new label at the return of a turn is not
        verified. A turret that stays where it was costs the window, and the
        result is the label it reads, so a caller says ``although`` as before
        (FM-155). A turn that raises logs nothing about Z and does not wait
        for it.

        Between the read of Z and the turn, the lowering (m2 §15.5 step 2);
        the result carries what the move back needs, ``None`` when Z was not
        lowered. The line about what the stand did then starts from the
        lowered Z.

        A turn that has a height is judged on the frame of Z before the
        switch-off, in dry run too (m4 §15.4 D13): a refused turn leaves the
        autofocus as it was, and a dry run says what the real one would.
        """
        from_label = self._read_current()
        if from_label == label:
            logger.info("objective_turret: already at %s", label)
            return label, None
        autofocus = self._autofocus()
        zstage = self._z_stage()
        if zstage is not None and self._turn_z_um is not None:
            self._refuse_turn_in_doubt(label, "nothing turned")
        switched_off = False
        if autofocus is not None and not self._executor.dry_run:
            switched_off = self._switch_off_first(autofocus, label)
        # Nothing turns in dry-run, so Z is not read around it.
        watched = None if self._executor.dry_run else zstage
        z_before = None if watched is None else self._z_read(watched)
        lowering = (
            None
            if watched is None
            else self._lower(watched, label, z_before, switched_off=switched_off)
        )
        if zstage is None and self._turn_z_um is not None:
            # The profile promises a guard the stand cannot give: say so rather
            # than turn as if it ran.
            logger.warning(
                "objective_turret: the profile's [safety] turret_turn_z_um is set, "
                "but the stand has no focus drive: Z is not lowered for the turn"
            )
        if (
            self._executor.dry_run
            and zstage is not None
            and self._turn_z_um is not None
        ):
            logger.info(
                "[dry-run] objective_turret: would lower Z to %s µm before the turn "
                "where it lies nearer the sample, and bring it back by the stand's "
                "own step after it",
                _um(self._turn_z_um),
            )
        core, turret = self._core, self._label
        # Filled by the readback, under the lock: how the re-read of the label
        # ended and every read it made. Empty in dry-run, which reads nothing.
        outcome: list[_Reread[str]] = []
        reads: list[str] = []

        def read() -> str:
            reads.append(self._read_current())
            return reads[-1]

        def readback() -> str:
            outcome.append(_reread(read, lambda seen: seen == label))
            return outcome[0].value

        try:
            landed = self._executor.do(
                description,
                Step(
                    log=description,
                    send=lambda: core.setStateLabel(turret, label),
                    readback=readback,
                    dry_result=label,
                ),
                motion=self._motion,
                timeout_s=_core_timeout(core),
            )
        except BaseException as exc:
            # No restore after a failure (FM-88); the operator must know Z is low.
            if lowering is not None:
                _say_left_low(lowering[1], _named(exc))
            raise
        if outcome and not outcome[0].fresh:
            logger.warning(
                "objective_turret %r: reads %r after %g s, although %r was set; the "
                "read may predate the turn, or the turret did not turn",
                turret,
                landed,
                FRESH_READ_WINDOW_S,
                label,
            )
        elif outcome and outcome[0].waited_s > 0:
            logger.info(
                "objective_turret %r: read %r right after the turn, then %r: a read "
                "right after a set may be the previous value (FM-188)",
                turret,
                reads[0],
                landed,
            )
        if watched is None:
            return landed, None
        if lowering is None:
            self._report_z(watched, label, z_before, turned=landed == label)
            return landed, None
        z_from, height, z_lowered = lowering
        settled = self._report_z(watched, label, z_lowered, turned=landed == label)
        return landed, _Lowered(
            watched,
            from_label,
            z_from,
            height,
            z_lowered,
            settled.z_um,
            settled.gave_up,
        )

    def _z_read(
        self, zstage: ZStage, *, say: bool = True, when: str = "around the turn"
    ) -> float | None:
        """Z now, or ``None`` (after a WARNING unless ``say`` is false): a read that informs a report fails no turn.

        The turn was sent, so a Z that cannot be read turns a done turn into
        an error for nobody's benefit. The cause goes into the line inside the
        ``except``, and nothing keeps the exception (FM-98). ``when`` says
        what the read belongs to in the WARNING.
        """
        try:
            return float(zstage.position_um())
        except Exception as exc:
            if say:
                logger.warning(
                    "objective_turret: Z could not be read %s (%s); the stand moves Z "
                    "during a turn (m2 §8.9)",
                    when,
                    _named(exc),
                )
            return None

    def _report_z(
        self, zstage: ZStage, label: str, z_before: float | None, *, turned: bool
    ) -> _Settled:
        """Wait until Z is still after the turn, say what the stand did to it, return Z.

        The wait comes whether or not Z could be read before the turn: it is
        for the next action, which must not start while the stand moves Z. A
        read that failed before the turn has said so (``z_before`` is
        ``None``), so a failure after it is not said again, and there is then
        no line about what the stand did. A read that was no number is not
        ``None`` (``_z_read`` returns it, and the settle tells a NaN from a
        failure through it): it is said here, in the words of the settle's own
        (m2 §16.7 D10), the settle's reads are still said, and there is no line
        either, since ``Z is nan µm, as before`` says nothing true of what the
        stand did (FM-104). Nor is there one when the label read
        back is not the label asked for: the WARNING of the re-read has said
        that, and "turned to" would contradict it (FM-155). What the settle
        returned is returned as it is, ``_Settled`` (no Z, with its reason,
        when it gave up), for the move back of a turn that lowered Z (m2 §15.5
        step 5, §16.7 D11).
        """
        if z_before is not None and not math.isfinite(z_before):
            logger.warning(
                "objective_turret: Z read no number (%s µm) around the turn",
                _um(z_before),
            )
        settled = self._settle_z(zstage, say_unreadable=z_before is not None)
        z_after = settled.z_um
        if (
            z_before is None
            or not math.isfinite(z_before)
            or z_after is None
            or not turned
        ):
            return settled
        if abs(z_after - z_before) > TURN_Z_STILL_UM:
            logger.info(
                "objective_turret: turned to %r; the stand moved Z from %s µm to %s µm "
                "(%+.2f µm)",
                label,
                _um(z_before),
                _um(z_after),
                z_after - z_before,
            )
        else:
            logger.info(
                "objective_turret: turned to %r; Z is %s µm, as before",
                label,
                _um(z_before),
            )
        return settled

    def _settle_z(
        self,
        zstage: ZStage,
        *,
        say_unreadable: bool = True,
        after: str = "the turn",
    ) -> _Settled:
        """Read Z every ``POLL_INTERVAL_S`` until it has been still for ``TURN_Z_SETTLE_S``.

        The call of a turn returned while Z read 500.0 µm and came back to its
        place within 0.02 s (m2 §8.9): one read at the return would report the
        stand's escape position as the result, and the next action would start
        while the stand still moves Z. Still means every read of a stretch
        lies within ``TURN_Z_STILL_UM`` of the stretch's first; a read outside
        it starts a new stretch there. The two constants are read at the call.

        A read that is no number is no read, the first of the settle included
        (m2 §16.7 D10, FM-104, FM-195): ``abs(nan - anchor) > still_um`` is
        false, so a NaN anchoring a stretch made every later read count as
        still (``nan, 10, 20, ...`` settled on 110.0 after 12 reads while Z
        moved 10 µm a read), and a NaN inside a stretch counted as still.

        Returns Z once settled, with no reason; else ``None`` for Z, with the
        reason said of Z (D11, ``_Settled.gave_up``) after a WARNING: a read
        failed (``could not be read once still``), a read was no number
        (``read no number``), the core timeout passed first (the bound, so that
        a Z that never stops cannot hold the lock for ever; the turn still
        returns its label) or the stand was halted. A read that fails or that
        is no number is said once: not when ``say_unreadable`` is false,
        because the read before the turn said it. The wait holds the
        microscope lock, so another action waits behind it; reads, STOP and the
        safe calls go through (FM-16). ``after`` names what the settle follows
        in the WARNINGs: ``the turn``, or ``the lowering`` (m2 §16 D6).
        """
        settle_s, still_um = TURN_Z_SETTLE_S, TURN_Z_STILL_UM
        bound_s = _core_timeout(self._core)()
        deadline = time.monotonic() + bound_s
        read_when = "around the turn" if after == "the turn" else f"after {after}"

        def read() -> _Settled:
            """One read of the settle: a number, or the reason it is none."""
            seen = self._z_read(zstage, say=say_unreadable, when=read_when)
            if seen is None:
                return _Settled(None, "could not be read once still")
            if not math.isfinite(seen):
                if say_unreadable:
                    logger.warning(
                        "objective_turret: Z read no number (%s µm) %s",
                        _um(seen),
                        read_when,
                    )
                return _Settled(None, "read no number")
            return _Settled(seen, None)

        first = read()
        if first.z_um is None:
            return first
        z = anchor_z = first.z_um
        anchor_t = now = time.monotonic()
        while now - anchor_t < settle_s:
            if self._executor.halted:
                logger.warning("objective_turret: Z %s", _GAVE_UP_HALTED)
                return _Settled(None, _GAVE_UP_HALTED)
            if now >= deadline:
                logger.warning(
                    "objective_turret: Z was still changing %g s after %s (%s µm "
                    "at the last read); the stand may still be moving it",
                    bound_s,
                    after,
                    _um(z),
                )
                return _Settled(None, f"was still changing at the {bound_s:g} s bound")
            time.sleep(POLL_INTERVAL_S)
            again = read()
            if again.z_um is None:
                return again
            z = again.z_um
            now = time.monotonic()
            if abs(z - anchor_z) > still_um:
                anchor_z, anchor_t = z, now
        return _Settled(z, None)

    def _switch_off_first(self, autofocus: Autofocus, label: str) -> bool:
        """Switch ``autofocus`` off if it is engaged, or if that cannot be read (FM-19).

        Returns whether it was switched off: ``True`` only once ``disengage()`` was sent,
        ``False`` for an autofocus that was not engaged. A refusal of the lowering that
        follows says so, because the lock the operator had is gone and the turret did
        not turn (m2 §15.10 D11).
        """
        name = autofocus._label if isinstance(autofocus, MMAutofocus) else "autofocus"
        try:
            engaged = autofocus.is_engaged()
        except Exception as exc:
            logger.warning(
                "objective_turret: autofocus %r: its state could not be read before "
                "the turret turns (%s); counted as engaged, so it is switched off",
                name,
                _named(exc),
            )
            engaged = True
        if not engaged:
            return False
        try:
            autofocus.disengage()
        except Exception as exc:
            raise HardwareError(
                f"objective_turret: not turned to {label!r}: autofocus {name!r} "
                f"could not be switched off first ({_named(exc)}); a turn under an "
                f"engaged autofocus drives Z"
            ) from exc
        logger.warning(
            "objective_turret: autofocus %r switched off before the turret turns; it "
            "is not engaged again (the new objective's offset is not known); "
            "engage() it once in focus",
            name,
        )
        return True

    def pixel_size_um(self, label: str | None = None) -> float:
        """The profile's ``[camera] pixel_size_um`` for ``label`` (default: the current one).

        The profile's size is for binning 1 and a magnification factor of 1.0,
        so it is divided by the core's factor (m2 §8.10, #167), for any label:
        the Ti2-E's intermediate-magnification lever does not depend on the
        objective. ``0.0`` (unknown, never guessed) when the profile has no
        size for ``label`` (the factor is not read then), or one that is not a
        positive number, or when the factor is not a positive number. A
        factor that cannot be read raises, as every reader does (design §3).
        """
        objective = self.current() if label is None else label
        size = self._pixel_sizes_um.get(objective)
        if size is None:
            return 0.0
        if not (math.isfinite(size) and size > 0):
            logger.warning(
                "pixel size for objective %r in the profile is %r, not a positive "
                "number; reporting 0.0 (unknown). Fix it under [camera] "
                "pixel_size_um in the profile.",
                objective,
                size,
            )
            return 0.0
        factor = self._executor.read(
            lambda: _magnification_factor(self._core, f"objective {objective!r}")
        )
        if factor is None:
            return 0.0
        return float(size) / factor

    def offset(self, label: str) -> ObjectiveOffset:
        """The profile's ``[objectives]`` offset of ``label`` from its reference (m2 §13.4).

        It reads the profile and nothing else: no lock, no executor, no core
        call, so it works while the microscope is halted, in a dry run and
        while the stand moves. Not measured is ``None``, never zero; the
        profile's offsets are for a magnifier lever at 1.0x (FM-103).
        """
        return self._offset_of(label)


@dataclass(frozen=True)
class _Follow:
    """The condenser a turn sets, and its position for the objective asked (m2 §14.5).

    ``wanted`` is ``None`` when the profile names no position for that
    objective: the condenser then stays where it is, and the turn says so.
    """

    condenser: Condenser
    wanted: str | None


class _Settled(NamedTuple):
    """What ``_settle_z`` gives: Z once still, or why there is none (m2 §16.7 D11).

    ``gave_up`` is said of Z, so a refusal reads ``Z <gave_up>``: ``could not
    be read once still``, ``read no number``, ``was still changing at the <b>
    s bound`` or ``was not waited for: the stand was halted``. It is ``None``
    exactly when ``z_um`` is a number.
    """

    z_um: float | None
    gave_up: str | None


@dataclass(frozen=True)
class _Lowered:
    """A turn that lowered Z, and what its move back needs (m2 §15.5).

    ``z_before`` is Z before the lowering, ``height`` the profile's,
    ``z_lowered`` Z read once still after the lowering (never the move's own
    end read, m2 §16 D6), ``z_landed`` Z once still after the turn (``None``:
    not read, read as no number, still changing at the bound, or halted) and
    ``landed_gave_up`` why, when it is ``None`` (the settle's own reason, m2
    §16.7 D11). ``from_label`` is the objective the turret read before the
    turn: the key of the profile's band for the step (D7). Held for the length
    of one compound, and holding the focus drive only, never the facade (FM-92).
    """

    zstage: ZStage
    from_label: str
    z_before: float
    height: float
    z_lowered: float
    z_landed: float | None
    landed_gave_up: str | None


def _say_left_low(height: float, cause: str) -> None:
    """WARNING that a turn which lowered Z ended early and left it low (m2 §15.2 D4).

    A restore never runs after a failure (FM-88), so Z stays at the height, or
    where a stop or the stand left it, away from the sample. The exception
    passes unchanged; this line is where the operator learns Z is low. Its
    cause is text, never the exception (FM-98).
    """
    logger.warning(
        "objective_turret: Z was lowered to %s µm for the turn and is left low, away "
        "from the sample (%s); focus up from there",
        _um(height),
        cause,
    )


def _condenser_name(condenser: Condenser) -> str:
    """The condenser's device label for a message, or ``condenser`` for an override."""
    return condenser._label if isinstance(condenser, MMCondenser) else "condenser"


class MMCondenser:
    """``Condenser`` over the ``condenser`` role's State device (m2 §14.4).

    Hardware behaviour encoded here:

    * **No confirmation** (m2 §14.2 D4). The Ti2-E's condenser sits above the
      plate at a 30 mm working distance and its turret turns inside the
      housing: it drives nothing towards the sample and moves no Z. Its turn
      is still an action: it takes the lock, is refused while something
      moves, and logs instead of sending in dry run.
    * **Re-read until fresh** (FM-188): how long a turn takes and whether
      ``getStateLabel`` reads the new label at the return are not measured on
      the Ti2-E (m2 §14.10), so the label read back is read again until it is
      the one asked for, within ``FRESH_READ_WINDOW_S``; a condenser that did
      not turn is said (FM-155).
    * **It cannot be stopped** (a ``State`` device): the emergency stop and
      ``close()`` send it nothing, and one still busy at the deadline stays
      registered as moving until it reads idle or ``resume()``.
    """

    def __init__(
        self,
        core: CMMCorePlus,
        label: str,
        executor: Executor,
        *,
        for_objective: Mapping[str, str],
    ) -> None:
        self._core = as_hardware_errors(core, Role.condenser.value)
        self._label = label
        self._executor = executor
        # The profile's own mapping: it holds no reference back to the facade
        # (FM-92), and the layer never writes it.
        self._for_objective = for_objective
        self._motion = _motion(self._core, label, f"condenser {label}", stoppable=False)

    def _read_labels(self) -> list[str]:
        return [str(text) for text in self._core.getStateLabels(self._label)]

    def _read_current(self) -> str:
        return str(self._core.getStateLabel(self._label))

    def labels(self) -> list[str]:
        """Every position's label, in position order, as the configuration names them."""
        return self._executor.read(self._read_labels)

    def current(self) -> str:
        """The label of the position in the light path (``getStateLabel``)."""
        return self._executor.read(self._read_current)

    def select(self, label: str) -> str:
        """Turn the condenser to ``label``; return the label it reads afterwards.

        The label is checked against ``labels()`` before anything is sent.
        Then one compound, which sends nothing when the condenser is already
        at ``label``, else turns it and waits for it like a move. A label read
        back that is still not ``label`` after ``FRESH_READ_WINDOW_S`` is a
        WARNING, and the read is returned, so a caller says ``although``.

        Raises:
            ValueError: ``label`` is not one of the condenser's labels; nothing
                was sent.
            HardwareError: The condenser faulted.
            DeviceTimeoutError: Still busy at the core timeout; it stays
                registered as moving until it reads idle or ``resume()``.
        """
        labels = self.labels()
        if label not in labels:
            raise ValueError(
                f"condenser {self._label!r} has no position {label!r}; its labels "
                f"are: {', '.join(repr(text) for text in labels)}"
            )
        description = f"condenser: select {label}"
        return self._executor.compound(
            description, lambda: self._turn(description, label)
        )

    def _turn(self, description: str, label: str) -> str:
        if self._read_current() == label:
            logger.info("condenser: already at %s", label)
            return label
        core, device = self._core, self._label
        # Filled by the readback, under the lock; empty in dry run.
        outcome: list[_Reread[str]] = []

        def readback() -> str:
            outcome.append(_reread(self._read_current, lambda seen: seen == label))
            return outcome[0].value

        landed = self._executor.do(
            description,
            Step(
                log=description,
                send=lambda: core.setStateLabel(device, label),
                readback=readback,
                dry_result=label,
            ),
            motion=self._motion,
            timeout_s=_core_timeout(core),
        )
        if outcome and not outcome[0].fresh:
            logger.warning(
                "condenser %r: reads %r after %g s, although %r was set; the read "
                "may predate the turn, or the condenser did not turn",
                device,
                landed,
                FRESH_READ_WINDOW_S,
                label,
            )
        return landed

    def for_objective(self, objective: str) -> str | None:
        """The profile's ``[condenser] for_objective`` position for ``objective``, or ``None``.

        It reads the profile and nothing else: no lock, no executor, no core
        call, so it works while halted, in a dry run and while the stand moves.
        """
        return self._for_objective.get(objective)


#: What a property that sets how bright is called, best first (m2 §8.4).
INTENSITY_HINTS = ("intensity", "brightness", "power", "level", "voltage")


def _normalised(text: str) -> str:
    """Lower-case, ``[a-z0-9]`` only, as role names are matched (design §4)."""
    return "".join(c for c in text.lower() if c.isascii() and c.isalnum())


def _property_info(core: CMMCorePlus, device: str, name: str) -> PropertyInfo:
    """One property with its constraints, read now."""
    has_limits = bool(core.hasPropertyLimits(device, name))
    return PropertyInfo(
        device=device,
        name=name,
        value=str(core.getProperty(device, name)),
        read_only=bool(core.isPropertyReadOnly(device, name)),
        allowed=tuple(str(v) for v in core.getAllowedPropertyValues(device, name)),
        lower=float(core.getPropertyLowerLimit(device, name)) if has_limits else None,
        upper=float(core.getPropertyUpperLimit(device, name)) if has_limits else None,
    )


def _is_shutter(core: CMMCorePlus, label: str) -> bool:
    return device_type_name(core.getDeviceType(label)) == "Shutter"


class MMLightSource:
    """``LightSource`` over the ``light_source`` role's device (m2 §8.4).

    Hardware behaviour encoded here:

    * **The knob is found, never assumed.** The profile's ``[light_source]
      intensity_property`` first, then the device's writable properties named
      like one (``INTENSITY_HINTS``). Only this device is searched: a camera's
      ``BeadBrightness`` is no lamp. The knob's *name* is kept once found; its
      value is read at every call.
    * **Native units, never clamped.** The Ti2-E's ``DiaLamp`` ``Intensity`` is
      a free number in units nobody measured; a value outside a property's
      limits is refused, since a clamp reads as success.
    * **On/off only for a ``Shutter`` device** (the ``DiaLamp``), with the
      kinds of call of ``MMShutter``: off is a safe call keyed by the label,
      so an off from this capability or a close from ``Shutter`` cancels an
      on from either. The demo's ``LED`` is a ``State`` device and has no
      switch that smc knows.
    """

    def __init__(
        self,
        core: CMMCorePlus,
        label: str,
        executor: Executor,
        *,
        intensity_property: str = "",
    ) -> None:
        # Rebound: the switch-off captures the proxied core (as MMShutter).
        core = self._core = as_hardware_errors(core, Role.light_source.value)
        self._label = label
        self._executor = executor
        self._intensity_property = intensity_property
        #: The knob, once resolved: ``(name,)`` or ``(None,)``; ``None`` until then.
        self._knob: tuple[str | None] | None = None
        self._off = SafeCall(
            device=label,
            log="light_source: off",
            send=lambda: core.setShutterOpen(label, False),
        )

    def device(self) -> str:
        """The light source's device label."""
        return self._label

    # --- the knob -------------------------------------------------------------

    def _knob_name(self) -> str | None:
        """The knob's property name, resolved on the first call and kept; ``None``: none."""
        if self._knob is None:
            self._knob = (self._resolve_knob(),)
        return self._knob[0]

    def _resolve_knob(self) -> str | None:
        core, label = self._core, self._label
        names = [str(n) for n in core.getDevicePropertyNames(label)]
        writable = [n for n in names if not core.isPropertyReadOnly(label, n)]
        wanted = self._intensity_property
        if wanted:
            if wanted in writable:
                return wanted
            logger.warning(
                "light_source %r has no writable property %r ([light_source] "
                "intensity_property in the profile); its writable properties are: "
                "%s. Searching by name instead",
                label,
                wanted,
                ", ".join(writable) or "none",
            )
        ranked: list[str] = []
        for hint in INTENSITY_HINTS:
            ranked += [
                n for n in writable if hint in _normalised(n) and n not in ranked
            ]
        with_limits = [n for n in ranked if core.hasPropertyLimits(label, n)]
        if with_limits:
            return with_limits[0]
        for name in ranked:
            if _finite_number(str(core.getProperty(label, name))) is not None:
                return name
        logger.info(
            "light_source %r: no intensity property (searched for %s); set "
            "[light_source] intensity_property if the device has one",
            label,
            ", ".join(INTENSITY_HINTS),
        )
        return None

    def _read_intensity(self, knob: str) -> float:
        value = str(self._core.getProperty(self._label, knob))
        number = _finite_number(value)
        if number is None:
            raise HardwareError(
                f"light_source {self._label!r}: {knob} reads {value!r}, which is not "
                f"a finite number; check the device, or set [light_source] "
                f"intensity_property in the profile"
            )
        return number

    def intensity_knob(self) -> PropertyInfo | None:
        """The property that sets how bright, read now; ``None``: none that smc knows."""

        def read() -> PropertyInfo | None:
            knob = self._knob_name()
            return (
                None if knob is None else _property_info(self._core, self._label, knob)
            )

        return self._executor.read(read)

    def intensity_native(self) -> float | None:
        """The knob's value in the device's own units; ``None`` without a knob.

        Raises:
            HardwareError: The value does not read as a finite number.
        """

        def read() -> float | None:
            knob = self._knob_name()
            return None if knob is None else self._read_intensity(knob)

        return self._executor.read(read)

    def set_intensity_native(self, value: float) -> float:
        """Set the knob to ``value``, in its own units; return the readback.

        The readback is read again until it is ``value`` (to the tolerance of
        a device's own formatting) or ``FRESH_READ_WINDOW_S`` has passed,
        since the Ti2-E's ``DiaLamp`` read its previous value 9 ms after a set
        (m2 §8.11 D1, FM-188). What is returned is the last read, as before: a
        caller that compares it with what it sent sees the doubt, and a WARNING
        says it. In dry-run nothing is read back.

        Raises, before anything is sent:
            HardwareError: The device has no knob that smc knows.
            ValueError: ``value`` is not finite, or lies outside the knob's
                limits; it is never clamped.
        """
        value = float(value)
        label = self._label
        knob = self._executor.read(self._knob_name)
        if knob is None:
            raise HardwareError(
                f"light_source {label!r} has no intensity property that smc knows; "
                f"set [light_source] intensity_property in the profile, or use "
                f"Properties"
            )
        if not math.isfinite(value):
            raise ValueError(
                f"light_source {label!r}: intensity must be finite, got {value!r}"
            )
        core = self._core
        if core.hasPropertyLimits(label, knob):
            low = float(core.getPropertyLowerLimit(label, knob))
            high = float(core.getPropertyUpperLimit(label, knob))
            if not low <= value <= high:
                raise ValueError(
                    f"light_source {label!r}: intensity {value:g} is outside {knob}'s "
                    f"limits [{low:g}, {high:g}]; it is never clamped"
                )
        description = f"light_source: intensity {value}"
        # Filled by the readback, under the lock: what the re-read found, and
        # every read it made. Empty in dry-run, which reads nothing back.
        outcome: list[_Reread[float]] = []
        reads: list[float] = []

        def read() -> float:
            reads.append(self._read_intensity(knob))
            return reads[-1]

        def readback() -> float:
            outcome.append(_reread(read, lambda seen: _reads_as_set(value, seen)))
            return outcome[0].value

        landed = self._executor.do(
            description,
            Step(
                log=description,
                send=lambda: core.setProperty(label, knob, value),
                readback=readback,
                dry_result=value,
            ),
        )
        if outcome and not outcome[0].fresh:
            logger.warning(
                "light_source %r: %s still reads %g after %g s, although %g was "
                "set; the read may predate the set, or the device did not take it",
                label,
                knob,
                landed,
                FRESH_READ_WINDOW_S,
                value,
            )
        elif outcome and outcome[0].waited_s > 0:
            logger.info(
                "light_source %r: %s read %g right after the set of %g, then %g: a "
                "read right after a set may be the previous value (FM-188)",
                label,
                knob,
                reads[0],
                value,
                landed,
            )
        return landed

    # --- on and off -----------------------------------------------------------

    def _no_switch(self) -> HardwareError:
        kind = device_type_name(self._core.getDeviceType(self._label))
        return HardwareError(
            f"light_source {self._label!r} (a {kind} device) has no on/off that smc "
            f"knows; switch the light with its shutter (Shutter)"
        )

    def _read_on(self) -> bool:
        return bool(self._core.getShutterOpen(self._label))

    def is_on(self) -> bool | None:
        """Whether a ``Shutter``-typed light source reads open; ``None`` for any other type."""

        def read() -> bool | None:
            return self._read_on() if _is_shutter(self._core, self._label) else None

        return self._executor.read(read)

    def set_on(self, on: bool) -> bool:
        """Switch a ``Shutter``-typed light source; return the readback.

        Off is a safe call (design §13): never refused, halted, moving or in
        dry-run. On is an action that an off wins over, as for
        ``Shutter.set_open``.

        Raises:
            HardwareError: The device is not a ``Shutter``; nothing was sent.
        """
        if not _is_shutter(self._core, self._label):
            raise self._no_switch()
        if not on:
            return self._executor.safe(self._off, self._read_on)
        core, label = self._core, self._label
        return self._executor.do(
            "light_source: on",
            Step(
                log="light_source: on",
                send=lambda: core.setShutterOpen(label, True),
                readback=self._read_on,
                dry_result=True,
            ),
            overridden_by=self._off,
        )


def _finite_number(text: str) -> float | None:
    """``text`` as a finite float, or ``None``: ``nan`` is no intensity."""
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _write_atomically(path: Path, data: bytes) -> None:
    """Replace ``path`` by ``data`` so that it is either the old file or the new one (FM-38).

    A temporary file in the same folder, created with ``O_EXCL`` and the mode
    a plain write gives (``0o666`` less the umask; ``mkstemp``'s 0600 would
    survive the rename), then ``os.replace``, in one ``try``: a Ctrl-C between
    two blocks would leave a file nothing names. On a failure the temporary
    file is removed, except when only the rename failed (Windows refuses to
    replace a file another program holds open): it then holds the whole new
    text, so it is kept and the error names it. Bytes in, bytes out, so the
    CRLF of a Windows ``.cfg`` is written as it was (FM-24).

    Raises:
        HardwareError: The file could not be written; it is as it was.
    """
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.smc-tmp")
    renaming = False
    try:
        fd = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
            0o666,
        )
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view) :]
            os.fsync(fd)
        finally:
            os.close(fd)
        renaming = True
        os.replace(temporary, path)
    except BaseException as exc:
        if renaming and isinstance(exc, OSError):
            raise HardwareError(
                f"channels: {path} could not be replaced ({exc.strerror or exc}); it "
                f"is as it was, and the new text is kept as {temporary}. Close any "
                f"program that holds {path.name} open, then capture again"
            ) from exc
        with suppress(OSError):
            temporary.unlink()
        if isinstance(exc, OSError):
            raise HardwareError(
                f"channels: {path} could not be written ({exc.strerror or exc}); it "
                f"is as it was"
            ) from exc
        raise


class MMChannels:
    """``Channels`` over one config group of the core (m2 §8.5).

    The pure rules are in ``smc.hardware.channels``; this class reads the
    stand and sends. Hardware behaviour encoded here:

    * **A preset is checked under the lock, at every select** (FM-43): a
      ``setConfig`` that would move a stage, an autofocus or the objective
      turret, or change a core slot, goes around their guards, so it is
      refused and cannot be forced. The settings are read in the step the
      action builds under the lock, so a preset redefined while the select
      waited is the one checked.
    * **One command moves several devices**, and no stop reaches a ``State``
      device: the motion has a key of its own, ``config group <group>``, and
      is busy while any of the preset's devices reads busy.
    * **``current()`` compares numbers as numbers**, not with
      ``getCurrentConfig``, which reads ``''`` once ``Exposure`` reads
      ``10.0000`` for a preset's ``10``.
    * **A capture writes the file first** (the record), as a text edit that
      keeps every other line, then deletes and redefines the preset in the
      running core, since ``defineConfig`` merges into an existing one and
      would keep stale settings (``nikon-control``'s capture did).
      ``saveSystemConfiguration`` is never called: it rewrites the whole file
      from the core's state, comments and the serial ports included.
    """

    def __init__(
        self,
        core: CMMCorePlus,
        group: str,
        executor: Executor,
        *,
        objective_turret: str | None,
        exclude: Sequence[str] = (),
        config_path: Path | None = None,
        light: Callable[[], LightSource | None] = lambda: None,
    ) -> None:
        self._core = as_hardware_errors(core, "channels")
        self._group = group
        self._executor = executor
        self._turret = objective_turret
        self._exclude = frozenset(exclude)
        self._config_path = config_path
        self._light = light

    def group(self) -> str:
        """The config group whose presets are the channels."""
        return self._group

    # --- reads ------------------------------------------------------------------

    def _names(self) -> list[str]:
        return [str(n) for n in self._core.getAvailableConfigs(self._group)]

    def _settings(self, name: str) -> tuple[tuple[str, str, str], ...]:
        return tuple(
            (str(device), str(prop), str(value))
            for device, prop, value in self._core.getConfigData(self._group, name)
        )

    def _read_setting(self, device: str, prop: str) -> str:
        """What the stand reads now for one setting; ``Core`` ones through the core's slots."""
        if device == "Core" and prop == "Shutter":
            return str(self._core.getShutterDevice())
        if device == "Core" and prop == "AutoShutter":
            return "1" if self._core.getAutoShutter() else "0"
        return str(self._core.getProperty(device, prop))

    def _mismatches(
        self, settings: Sequence[tuple[str, str, str]], *, first_only: bool = False
    ) -> list[str]:
        """Each setting that reads otherwise, as ``device,property: value read (expected)``."""
        found: list[str] = []
        for device, prop, expected in settings:
            read = self._read_setting(device, prop)
            if not setting_matches(expected, read):
                found.append(f"{device},{prop} reads {read!r} (preset: {expected!r})")
                if first_only:
                    break
        return found

    def _current(self) -> str | None:
        loaded = {str(label) for label in self._core.getLoadedDevices()}
        for name in self._names():
            settings = self._settings(name)
            # A preset that names a device that did not load matches nothing:
            # read, it would fail every current() and every state() (FM-19).
            if any(d != "Core" and d not in loaded for d, _, _ in settings):
                continue
            if not self._mismatches(settings, first_only=True):
                return name
        return None

    def _known(self, name: str) -> list[str]:
        names = self._names()
        if name not in names:
            raise ValueError(
                f"channels: group {self._group!r} has no preset {name!r}; its "
                f"presets are: {', '.join(repr(n) for n in names) or 'none'}"
            )
        return names

    def names(self) -> list[str]:
        """The group's presets as the core lists them; ``[]`` while the group does not exist."""
        return self._executor.read(self._names)

    def current(self) -> str | None:
        """The first preset, in ``names()`` order, whose every setting matches the stand.

        Numbers match as numbers (``10`` and ``10.0000``); ``Core,Shutter`` is
        compared with the core's shutter slot. ``None``: the stand matches no
        preset. A read that fails raises ``HardwareError``.
        """
        return self._executor.read(self._current)

    def preset(self, name: str) -> ChannelPreset:
        """One preset's settings, as the running core holds them.

        Raises:
            ValueError: ``name`` is not one of ``names()``.
        """

        def read() -> ChannelPreset:
            self._known(name)
            return ChannelPreset(self._group, name, self._settings(name))

        return self._executor.read(read)

    # --- select -----------------------------------------------------------------

    def _device_types(self) -> dict[str, str]:
        core = self._core
        return {
            str(label): device_type_name(core.getDeviceType(label))
            for label in core.getLoadedDevices()
            if label != "Core"
        }

    def select(self, name: str) -> str | None:
        """Apply preset ``name``; return the preset the stand matches afterwards.

        One action, waited for like a move until none of the preset's devices
        reads busy, with the core timeout as the deadline; it cannot be
        stopped. The preset is read and checked under the lock. The readback
        is ``name`` when every setting matches what the stand reads, else
        ``current()``, with a WARNING naming each setting that reads otherwise.
        The match is read again until nothing reads otherwise or
        ``FRESH_READ_WINDOW_S`` has passed, since a setting may read its
        previous value right after the select (m2 §8.11 D4, FM-188): a preset
        that sets a value the stand never reads as set pays the window, then
        the WARNING. In dry-run it returns ``name``, sends nothing and reads
        nothing back.

        A preset whose ``Core,Shutter`` names a Python device (the Zeiss
        stand's Colibri or TL shutter) is applied setting by setting, since
        ``setConfig`` refuses it (``_apply_each``, m4 §13.3); every other
        preset is one ``setConfig``.

        Raises:
            ValueError: ``name`` is not one of ``names()``; nothing was sent.
            SafetyRefusedError: The preset would move a stage, an autofocus
                or the objective turret, change a core slot, or set a device
                that is not loaded; not forceable, nothing was sent.
            DeviceTimeoutError: A device still read busy at the core timeout;
                the change stays registered as moving until it reads idle or
                ``resume()``.
        """
        # A read: an unknown name takes no lock and sends nothing.
        self._executor.read(lambda: self._known(name))
        group, core = self._group, self._core
        description = f"channels: select {group} {name}"
        # Filled by the step, under the lock: what the motion polls, what the
        # readback found otherwise, and how its re-read ended (empty in dry-run).
        devices: list[str] = []
        otherwise: list[str] = []
        outcome: list[_Reread[list[str]]] = []

        def step() -> Step[str | None]:
            settings = self._settings(name)
            reasons = forbidden_settings(
                settings,
                device_types=self._device_types(),
                objective_turret=self._turret,
            )
            if reasons:
                raise SafetyRefusedError(
                    f"channel {name!r} of group {group!r} is refused: "
                    f"{'; '.join(reasons)}. Edit the preset in the configuration, "
                    f"or move these through their capability (ZStage, XYStage, "
                    f"Autofocus, ObjectiveTurret)"
                )
            devices[:] = list(dict.fromkeys(d for d, _, _ in settings if d != "Core"))

            def readback() -> str | None:
                result = _reread(
                    lambda: self._mismatches(settings),
                    lambda mismatches: not mismatches,
                )
                outcome.append(result)
                otherwise[:] = result.value
                return name if not otherwise else self._current()

            def send() -> None:
                # ``isPyDevice`` is a ``UniMMCore`` call: any other core sends
                # the preset whole, as it always did (m4 §13.3 D7).
                is_python = getattr(core, "isPyDevice", None)
                if is_python is not None and python_shutter_setting(
                    settings, lambda label: bool(is_python(label))
                ):
                    self._apply_each(settings)
                else:
                    core.setConfig(group, name)

            return Step(
                log=description,
                send=send,
                readback=readback,
                dry_result=name,
            )

        motion = Motion(
            device=f"config group {group}",
            name=f"channels {group} {name}",
            is_busy=lambda: any(bool(core.deviceBusy(d)) for d in devices),
            stop=None,
        )
        landed = self._executor.do(
            description, step, motion=motion, timeout_s=_core_timeout(core)
        )
        if outcome and outcome[-1].fresh and outcome[-1].waited_s > 0:
            logger.info(
                "channels: %s %s: a setting read its previous value right after the "
                "select (FM-188)",
                group,
                name,
            )
        if landed != name:
            logger.warning(
                "channels: %s %s selected, but the stand reads otherwise: %s; it "
                "matches %s",
                group,
                name,
                "; ".join(otherwise),
                "no preset" if landed is None else repr(landed),
            )
        return landed

    def _apply_each(self, settings: Sequence[tuple[str, str, str]]) -> None:
        """Apply a preset setting by setting, in its order, as ``setConfig`` cannot (m4 §13.3 D7).

        ``UniMMCore.setConfig`` raises on a ``Core,Shutter`` that names a
        Python device, and leaves the preset's Python-device settings (the
        Colibri's LED, its cube) unapplied with it (§13.1 fact 2). The slot
        goes through ``setShutterDevice`` (``setProperty("Core", "Shutter")``
        works on pymmcore-plus 0.19 only), ``Core,AutoShutter`` through
        ``setAutoShutter``, every other setting through ``setProperty``. A
        setting that raises is tried once more after the others, as
        unicore's own loop does: a state device's label may need a property
        that a later setting sets. Those that still fail are named in one
        error with the ones that were applied (FM-49), so a half-applied
        channel is said to be one.

        Raises:
            HardwareError: One or more settings still failed after the second try.
        """
        core = self._core
        applied: list[str] = []
        pending = list(settings)
        failures: list[tuple[tuple[str, str, str], str]] = []
        for _attempt in range(2):
            failures = []
            for setting in pending:
                device, prop, value = setting
                try:
                    if (device, prop) == ("Core", "Shutter"):
                        core.setShutterDevice(value)
                    elif (device, prop) == ("Core", "AutoShutter"):
                        core.setAutoShutter(value not in ("0", ""))
                    else:
                        core.setProperty(device, prop, value)
                except Exception as exc:
                    failures.append((setting, _named(exc)))
                else:
                    applied.append(f"{device},{prop}")
            pending = [setting for setting, _ in failures]
            if not pending:
                return
        raise HardwareError(
            f"channels: {self._group}: {len(failures)} setting(s) of the preset "
            f"could not be applied one by one (it names a Python shutter, which "
            f"setConfig cannot apply): "
            + "; ".join(
                f"{device},{prop}={value!r}: {cause}"
                for (device, prop, value), cause in failures
            )
            + f". Applied: {', '.join(applied) or 'none'}. The stand holds part "
            f"of the preset: select a channel again once the cause is cleared"
        )

    # --- capture ----------------------------------------------------------------

    def _capture_settings(self) -> list[tuple[str, str, str]]:
        """What a capture records, in order: State labels, the light's knob, the shutter slot."""
        core = self._core
        settings: list[tuple[str, str, str]] = []
        for label in core.getLoadedDevices():
            if label == "Core" or label == self._turret or label in self._exclude:
                continue
            if device_type_name(core.getDeviceType(label)) != "State":
                continue
            if not core.hasProperty(label, "Label") or core.isPropertyReadOnly(
                label, "Label"
            ):
                continue
            settings.append((str(label), "Label", str(core.getStateLabel(label))))
        light = self._light()
        knob = None if light is None else light.intensity_knob()
        if knob is not None and knob.device not in self._exclude:
            settings.append((knob.device, knob.name, knob.value))
        shutter = str(core.getShutterDevice())
        if shutter:
            settings.append(("Core", "Shutter", shutter))
        return settings

    def capture(self, name: str) -> ChannelPreset:
        """Record the stand's illumination as preset ``name``, replacing one of that name.

        It records each ``State`` device's ``Label`` (not the objective
        turret's, not a ``[channels] exclude`` device's, not a read-only one),
        then the light source's knob, then the core's shutter: which light path
        and how bright, never whether the light is on, the exposure, or a
        stage. The profile's configuration file is written first, atomically
        and as UTF-8 with its line endings kept; then the running core
        (delete, then define). Without a file (the demo's configuration), the
        core only, and an INFO line says so. In dry-run nothing is written.

        Raises:
            ValueError: ``name`` cannot be written to a ``.cfg``.
            HardwareError: A value cannot be written to a ``.cfg``, nothing
                was found to capture, the file is not UTF-8 or cannot be
                written (both unchanged), or the core refused the preset after
                the file was written (the next open loads it from the file).
        """
        check_preset_name(name)
        group = self._group
        description = f"channels: capture {group} {name}"

        def step() -> Step[ChannelPreset]:
            settings = self._capture_settings()
            for setting in settings:
                check_value(*setting)
            if not settings:
                raise HardwareError(
                    f"channels: nothing to capture for {name!r}: no State device, "
                    f"light-source knob or shutter to record"
                )
            return Step(
                log=description,
                send=lambda: self._record(name, settings),
                readback=lambda: self._saved(name),
                dry_result=ChannelPreset(group, name, tuple(settings)),
            )

        return self._executor.do(description, step)

    def _saved(self, name: str) -> ChannelPreset:
        return ChannelPreset(
            self._group, name, self._settings(name), saved_to=self._config_path
        )

    def _record(self, name: str, settings: Sequence[tuple[str, str, str]]) -> None:
        """The capture's send: the file, then the core."""
        path = self._config_path
        if path is None:
            logger.info(
                "channels: %s not saved: the profile loads the demo configuration, "
                "which has no file",
                name,
            )
        else:
            self._write_file(path, name, settings)
        try:
            self._define(name, settings)
        except Exception as exc:
            if path is None:
                raise
            raise HardwareError(
                f"channels: {name!r} was written to {path}, but the running core did "
                f"not take it ({_named(exc)}), and may hold part of it; the file "
                f"holds the preset, and the next open loads it"
            ) from exc

    def _write_file(
        self, path: Path, name: str, settings: Sequence[tuple[str, str, str]]
    ) -> None:
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise HardwareError(
                f"channels: {path} could not be read ({exc.strerror or exc}); "
                f"nothing was written"
            ) from exc
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            line = raw.count(b"\n", 0, exc.start) + 1
            raise HardwareError(
                f"channels: {path} is not UTF-8 text (line {line}: {exc.reason}); "
                f"nothing was written. Save it as UTF-8, then capture again"
            ) from exc
        new = replace_preset(text, self._group, name, settings)
        _write_atomically(path, new.encode("utf-8"))

    def _define(self, name: str, settings: Sequence[tuple[str, str, str]]) -> None:
        group, core = self._group, self._core
        old: tuple[tuple[str, str, str], ...] = ()
        if name in self._names():
            old = self._settings(name)
            # defineConfig merges into an existing preset (m2 §8.1).
            core.deleteConfig(group, name)
        for device, prop, value in settings:
            core.defineConfig(group, name, device, prop, value)
        dropped = [s for s in old if s not in settings]
        if dropped:
            # A recapture records only what a channel is made of, so what the
            # preset held besides (shutter states, an exposure) is gone.
            added = [s for s in settings if s not in old]
            logger.warning(
                "channels: %s %s replaced; dropped: %s; added: %s",
                group,
                name,
                "; ".join(",".join(s) for s in dropped),
                "; ".join(",".join(s) for s in added) or "nothing",
            )


class MMProperties:
    """``Properties`` over every loaded device of a core."""

    def __init__(self, core: CMMCorePlus, executor: Executor) -> None:
        # The one class with no role: the message names "properties".
        self._core = as_hardware_errors(core, "properties")
        self._executor = executor

    def devices(self) -> list[str]:
        """Loaded device labels, without the ``Core`` pseudo-device."""
        return self._executor.read(
            lambda: [d for d in self._core.getLoadedDevices() if d != "Core"]
        )

    def describe(self, device: str) -> list[PropertyInfo]:
        """Every property of one device, with its constraints."""
        return self._executor.read(
            lambda: [
                _property_info(self._core, device, n)
                for n in self._core.getDevicePropertyNames(device)
            ]
        )

    def get(self, device: str, name: str) -> str:
        """One property value, as the adapter reports it."""
        return self._executor.read(lambda: str(self._core.getProperty(device, name)))

    def set(self, device: str, name: str, value: str | float | int) -> str:
        """Set one property; return the readback.

        On a ``State`` device (a turret, a filter wheel, a light path) the set
        can start a movement, so it is a motion (§13): it waits inside the
        action for the device to report idle before reading back, with the
        core timeout as the deadline. Such a device cannot be stopped from
        smc, so one still busy at the deadline refuses every action until it
        reports idle or the operator calls ``resume()``. A property of a stage
        is not a motion: moving a stage through ``Properties`` bypasses every
        guard.

        Raises:
            HardwareError: The property is read-only (checked before the call,
                so dry-run refuses it too).
        """
        if self._core.isPropertyReadOnly(device, name):
            raise HardwareError(
                f"{device}.{name} is read-only; it reports state, it cannot be "
                f"set. See `describe({device!r})` for the settable properties."
            )
        description = f"property: {device}.{name}={value}"
        motion = self._motion_for(device)
        return self._executor.do(
            description,
            Step(
                log=description,
                send=lambda: self._core.setProperty(device, name, value),
                readback=lambda: str(self._core.getProperty(device, name)),
                dry_result=str(value),
            ),
            motion=motion,
            timeout_s=_core_timeout(self._core),
        )

    def _motion_for(self, device: str) -> Motion | None:
        """The ``Motion`` a set on ``device`` starts, or ``None`` if it moves nothing we track."""
        from pymmcore_plus import DeviceType

        try:
            kind = DeviceType(self._core.getDeviceType(device))
        except ValueError:
            return None  # a type this pymmcore-plus does not know
        if kind != DeviceType.State:
            return None
        return _motion(self._core, device, device, stoppable=False)
