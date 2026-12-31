"""The ``Microscope`` facade: one stand, its roles, its capabilities (design §7, §13).

This is what tools and user interfaces hold. It opens one core from a
profile, decides which device fills each role, and hands out capabilities
that all share one ``Executor`` (one lock, one dry-run flag, one halt) and
one ``Safety`` built from the profile. A tool never builds a backend class
itself, so it cannot end up with a stage that skips the guards or a second
lock that lets two actions interleave.

Hardware behaviour encoded here:

* **The core timeout comes from the profile** (FM-10): MMCore's 5 s default
  is shorter than a plate traverse, and a move gives up at the core timeout.
  The lock timeout follows it (FM-15), so a caller behind a hung ``snap``
  fails with a diagnosis after the same bound.
* **Every role warning is logged** (FM-13): a stand where several devices
  share a type is where a wrong pick hides, and a ``.cfg`` that names a TIRF
  positioner as the XY stage is corrected with a warning, not in silence.
* **An assumed Z jog limit is logged** (#84): a profile that sets no
  ``[safety] max_z_jog_um`` gets ``DEFAULT_MAX_Z_JOG_UM``, and one WARNING at
  open says the number is a default and not the stand's, when a focus drive
  is present.
* **One connection per stand.** Nikon and Zeiss stands accept one client at
  a time, so ``close()`` unloads every device, a failed ``open()`` releases
  the core it opened, and closing twice is harmless.
* **The emergency stop halts first and logs last** (§13): ``stop()``
  refuses every new action before it sends the stops, so a plugin loop
  cannot start its next move between the stop of one stage and the next.
  Its lines, the halt's included, are written once every stop is sent, so
  a blocked console (a QuickEdit selection on Windows) cannot hold the Z
  stop behind the line of the XY stop (FM-62). **The autofocus is switched
  off before the stages** (m2 §3.11): a Z stop sent while PFS still drives Z
  can be overridden by its next correction. Its offset device is stopped
  right after, by its role: it is a stage the layer moves.
* **The core's AutoFocus slot follows the role** (FM-87): the
  continuous-focus calls act on the slot's device, so when the role names
  another one, the slot is pointed at it once, here.
"""

from __future__ import annotations

import functools
import logging
import math
import sys
import threading
import time
import weakref
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, TypeVar, cast

from smc.hardware.backends.mm import (
    Z_FRAME_PROPERTY,
    MMAutofocus,
    MMCamera,
    MMChannels,
    MMCondenser,
    MMLightSource,
    MMObjectiveTurret,
    MMProperties,
    MMShutter,
    MMXYStage,
    MMZStage,
    ZInterlock,
    as_hardware_errors,
    autofocus_offset_motion,
    read_z_frame,
)
from smc.hardware.backends.mm_stabilizer import MMFocusStabilizer
from smc.hardware.capabilities import (
    XY,
    Autofocus,
    Camera,
    Channels,
    Condenser,
    LightSource,
    ObjectiveTurret,
    Properties,
    Shutter,
    XYStage,
    ZStage,
)
from smc.hardware.channels import choose_group, gate_shutter_name
from smc.hardware.core import (
    close_core,
    declares_mtb_devices,
    detach_callbacks,
    open_core,
)
from smc.hardware.errors import (
    CapabilityMissingError,
    CoreError,
    HardwareError,
    MicroscopeBusyError,
    StopNote,
    StopOutcome,
    StopRefusedError,
    join_names,
    note_stop,
    stop_notes,
)
from smc.hardware.profile import Profile, RoughSection
from smc.hardware.roles import (
    DeviceInfo,
    Role,
    RoleMap,
    core_roles,
    device_type_name,
    devices_from_core,
)
from smc.hardware.roles import resolve as resolve_roles
from smc.hardware.safety import (
    DEFAULT_MAX_Z_JOG_UM,
    Executor,
    SafeCall,
    Safety,
    ZFrame,
    _named,
)

if TYPE_CHECKING:
    from pymmcore_plus import CMMCorePlus

__all__ = [
    "CAPABILITY_ROLES",
    "GateShuttersClosed",
    "Microscope",
    "MicroscopeState",
    "autofocus_known",
    "describe_autofocus",
]

log = logging.getLogger("smc.hardware.microscope")

T = TypeVar("T")
R = TypeVar("R")

#: The roles each capability needs, in the order ``available()`` lists them.
#: ``Properties`` needs none: it reaches every loaded device. ``Channels``
#: needs none either, but a config group named for channels (m2 §8.5).
CAPABILITY_ROLES: dict[type, tuple[Role, ...]] = {
    XYStage: (Role.xy_stage,),
    ZStage: (Role.focus,),
    Camera: (Role.camera,),
    Shutter: (Role.shutter,),
    Autofocus: (Role.autofocus,),
    ObjectiveTurret: (Role.objective_turret,),
    Condenser: (Role.condenser,),
    LightSource: (Role.light_source,),
    Channels: (),
    Properties: (),
}

#: Why ``require(Channels)`` fails on a stand with no channel group.
_NO_CHANNEL_GROUP = (
    "no config group is named for channels; name one in the profile's [channels] group"
)

#: What the emergency stop reaches, in the order it stops them: the
#: autofocus first, switched off, then the offset device it follows, then
#: the stages (m2 §3.11). The offset device fills a role but is no
#: capability (``None``): it is stopped by its role's label.
_STOPPED: tuple[tuple[type | None, Role], ...] = (
    (Autofocus, Role.autofocus),
    (None, Role.autofocus_offset),
    (XYStage, Role.xy_stage),
    (ZStage, Role.focus),
)

#: How the backends name each stopped stage's motion (``"z Z"``), for the
#: emergency stop's and ``close()``'s messages: the same names as their lines.
_STOP_NAMES: dict[Role, str] = {
    Role.xy_stage: "xy_stage",
    Role.focus: "z",
    Role.autofocus_offset: "autofocus_offset",
}


@dataclass
class _Stops:
    """What ``_stop_stages`` did, as text: no exception, so no traceback (FM-98).

    ``done``: ``autofocus <label> off`` and each stop the device took;
    ``refused``: each refusal the profile declares; ``failed``: each failure,
    with its error's ``repr`` (m2 §11.5).
    """

    done: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    #: The roles whose own stop raised a declared refusal, for the clause on
    #: moves cut into segments (m2 §11.12 D5).
    refused_roles: list[Role] = field(default_factory=list)


@dataclass(frozen=True)
class GateShuttersClosed:
    """What :meth:`Microscope.close_gate_shutters` did, as text (m4 §14.2 D3, FM-98).

    ``closed``: the names (``gate_shutter_name``) of the devices that read
    closed after their close. ``failed``: ``(name, cause)`` for each close that
    raised or whose readback still read open (``cause``: ``still reads open``),
    and ``("the stand's shutters", cause)`` when the devices could not be
    listed. Truthy when either holds anything; a stand with no Python shutter
    gets the empty result, and nothing about it changes.
    """

    closed: tuple[str, ...] = ()
    failed: tuple[tuple[str, str], ...] = ()

    def __bool__(self) -> bool:
        return bool(self.closed or self.failed)


def _one_line_cause(failure: BaseException) -> str:
    """``failure``'s message on one line: it goes into a sentence the page shows."""
    return " ".join(_named(failure).split())


def _note_still_moving(exc: BaseException | None, tracked: tuple[str, ...]) -> None:
    """Note on ``exc`` each motion in ``tracked`` that its own notes do not name.

    A Ctrl-C in a call that sends no move of its own (``wait()`` on a stage an
    earlier give-up left tracked) carries no note, and the Ctrl-C line would say
    that no move was under way while the stage travels (m2 §11.11 E6). A
    motion whose give-up already left a note is not noted again, and a name is
    noted once. A module function: it holds ``exc`` only as a parameter and
    raises nothing, so no frame on a traceback keeps an exception (FM-98).
    """
    if exc is None or not tracked:
        return
    noted = {note.motion for note in stop_notes(exc)}
    for name in tracked:
        if name not in noted:
            noted.add(name)
            note_stop(exc, StopNote(name, StopOutcome.still_moving))


#: The MTB session's module, named once: ``_hand_over_mtb_settings`` reads it
#: from ``sys.modules`` without importing it.
_MTB_SESSION = "smc.hardware.backends.zeiss_mtb.session"

#: The stand whose ``[fake_mtb]`` block holds the process's MTB session, ``None``
#: while none does (#902): its name, and a weak reference to the block's stack.
#: The name says *who* holds the session when an open is refused, and tells a held
#: fake from a real login or a test's block; the weak reference ties "held" to the
#: block itself, since a facade dropped without ``close()`` releases the session
#: when the collector frees its stack (measured) and no flag set by ``close()``
#: would be cleared then. It holds nothing alive (FM-92). Read through
#: ``_held_by``; set and cleared under ``_stand_in_lock``, so that the late clear
#: of one stand's close cannot erase the holder of the stand opened since.
_stand_in_holder: tuple[str, weakref.ReferenceType[ExitStack]] | None = None
_stand_in_lock = threading.Lock()


def _held_by() -> str | None:
    """The name of the stand whose ``[fake_mtb]`` block holds the MTB session now, else ``None``."""
    holder = _stand_in_holder
    if holder is None:
        return None
    name, stack = holder
    return name if stack() is not None else None


def _hand_over_mtb_settings(profile: Profile) -> None:
    """Give the MTB session the profile's ``[zeiss] mtb_api_dll`` and ``mtb_runtime_config`` before the ``.cfg`` loads (#873, #878).

    unicore initialises the Python devices while the ``.cfg`` loads, and the
    first one logs in to MTB, so the DLL, and the .NET runtime pythonnet loads
    for it, must be set by then. A profile without the keys sets the defaults
    back, but only in a process that has imported the Zeiss session already
    (an earlier Zeiss profile, whose open failed before the login): a Nikon
    profile imports nothing of zeiss_mtb. A ``[fake_mtb]`` profile sets nothing:
    it loads no DLL, and the defaults it would "set back" would be logged as a
    refused change of a DLL a failed real login had loaded (FM-315, #902).
    """
    if profile.fake_mtb is not None:
        return
    dll = profile.mtb_api_dll()
    runtime_config = profile.mtb_runtime_config()
    if dll is None and runtime_config is None and _MTB_SESSION not in sys.modules:
        return
    from smc.hardware.backends.zeiss_mtb import session as mtb_session

    mtb_session.set_api_dll(dll)
    mtb_session.set_runtime_config(runtime_config)


def _mtb_unreachable_diagnosis() -> str | None:
    """The one line that names why every MTB device failed to log in, when MTB's server accepted no client; else ``None`` (#967).

    Read after a load failed, from the session module only if this process
    imported it: a Nikon stand's failed load must not import the Zeiss backend.
    The session clears it by the read, so a later failed load of another cause
    never carries it.
    """
    module = sys.modules.get(_MTB_SESSION)
    if module is None:
        return None
    diagnosis: str | None = module.take_unreachable_diagnosis()
    return diagnosis


def _refuse_a_fake_served_as_a_real_mtb(profile: Profile) -> None:
    """Refuse, before anything is loaded, a profile that names an MTB while a ``[fake_mtb]`` stand holds the session (#902).

    The Python devices of the next stand log in to whatever ``session.shared()``
    holds, and a ``[fake_mtb]`` facade that was never closed leaves its fake
    there: a real Zeiss profile opened next would run on the fake, and its DLL
    and runtime keys would only be a warning. A profile names an MTB when it
    sets ``[zeiss] mtb_api_dll`` or ``mtb_runtime_config``, or when its ``.cfg``
    has a Python device of the MTB package. A test's own ``use_api_factory``
    block is not a held stand and is left alone (``zeiss_fake_microscope``).

    Raises:
        CoreError: A ``[fake_mtb]`` stand is open and this profile names an MTB.
    """
    holder = _held_by()
    if holder is None or profile.fake_mtb is not None:
        return
    name = profile.microscope.name
    zeiss = profile.zeiss
    names_an_mtb = bool(zeiss.mtb_api_dll or zeiss.mtb_runtime_config)
    if not names_an_mtb:
        config = profile.config_path()
        if config is not None:
            try:
                names_an_mtb = declares_mtb_devices(config)
            except FileNotFoundError:
                # `open_core` reports "configuration not found", and nothing can be served.
                return
            except OSError as exc:
                # A .cfg that exists and cannot be read now (a scanner or a sync client holds
                # it for a moment) must not pass the guard: `open_core` may read it a moment
                # later and serve the fake to a stand that names an MTB.
                raise CoreError(
                    f"{name}: cannot open: {config} cannot be read to tell whether it "
                    f"names an MTB ({exc}), and the fake MTB of the stand {holder!r}, "
                    f"which is open, holds this process's MTB session. Close {holder!r} "
                    f"first, or try again"
                ) from exc
    if names_an_mtb:
        raise CoreError(
            f"{name}: cannot open: this profile names an MTB, and the fake MTB of "
            f"the stand {holder!r}, which is open, holds this process's MTB "
            f"session: the fake would be served as this stand's MTB. Close "
            f"{holder!r} first, or open this stand in another process"
        )


def _enter_stand_in(profile: Profile) -> ExitStack | None:
    """Serve a ``[fake_mtb]`` profile's Python devices with a ``FakeMTB``, until the stack is closed (m1 §8).

    ``None`` for every other stand, which imports nothing of ``smc.testing``
    (the module is imported inside the branch, as ``[sample]``'s is). Entered
    before the ``.cfg`` loads, since unicore initialises the Python devices,
    and the first one logs in, while it loads. The stack is the facade's to
    close, or ``open``'s when the open fails: nothing it holds refers to a
    facade (FM-92).

    A profile with a ``[rough]`` table over its ``[fake_mtb]`` is the rough
    demo-zeiss stand (m1 §8, "The rough demo-zeiss stand", D16): the fake is
    ``smc.testing.rough_stand.rough_mtb_session``'s, which switches the Zeiss's
    behaviours that are knobs on (a login that hangs on a counted open, the
    frame of Z in doubt), and releases a hung login when the stack is closed.
    Imported inside the branch, so that a ``[fake_mtb]`` stand with no
    ``[rough]`` never loads it.

    Raises:
        CoreError: Another MTB session (a fake stand already open, which the
            message names, or a Zeiss login, or a test's block) holds the
            process; nothing was entered, nothing was loaded.
        ProfileError: ``[rough] off`` names no entry of the Zeiss's catalogue,
            or one that is a key of the file, or ``plate`` is above 1; nothing
            was entered.
    """
    global _stand_in_holder
    if profile.fake_mtb is None:
        return None
    from smc.hardware.backends.zeiss_mtb.api import MTBSessionError

    name = profile.microscope.name
    stack = ExitStack()
    try:
        if profile.rough is not None:
            from smc.testing.rough_stand import rough_mtb_session

            stack.enter_context(rough_mtb_session(profile))
        else:
            from smc.testing.fake_mtb import fake_mtb_session

            stack.enter_context(fake_mtb_session(profile.fake_mtb))
    except MTBSessionError as exc:
        # `smc` prints a HardwareError as its own line; a bare MTBSessionError read
        # "unexpected ... file an issue" (#902). The original is the cause.
        holder = _held_by()
        if holder is not None:
            who = (
                f"the stand {holder!r} is open and holds this process's one MTB "
                f"session with its own fake; close it first, or open this stand "
                f"in another process"
            )
        else:
            who = (
                "this process already holds an MTB session, and no [fake_mtb] "
                "stand holds it: a Zeiss stand's login, which lasts until the "
                "process ends, or a test's fake block; open this stand in "
                "another process"
            )
        raise CoreError(f"{name}: cannot open: {who}") from exc
    with _stand_in_lock:
        _stand_in_holder = (name, weakref.ref(stack))
    return stack


def _leave_stand_in(stack: ExitStack, name: str) -> None:
    """Close ``stack``, the fake MTB's block; a failure is logged, never raised over the error that ended the stand (FM-49).

    Text, never the error: its traceback would hold what the frames hold, the
    core and the facade included (FM-92, FM-98). A ``KeyboardInterrupt`` is not
    caught: the operator's second Ctrl-C ends the close. The block's exit
    forgets the session whatever it raises, so the holder is forgotten with it,
    unless a stand opened since has taken the name over (it is this stack's only).
    """
    global _stand_in_holder
    try:
        stack.close()
    except Exception as exc:
        log.error(
            "%s: leaving the fake MTB failed (%s); a later stand of this process "
            "may be refused its MTB session",
            name,
            repr(exc),
        )
    finally:
        with _stand_in_lock:
            holder = _stand_in_holder
            if holder is not None and holder[1]() is stack:
                _stand_in_holder = None


@dataclass
class MicroscopeState:
    """A snapshot of the stand, as tolerant as a status bar must be.

    A field is ``None`` when its capability is missing or its read failed;
    ``errors`` says which failed and why (``"z: RuntimeError: ..."``), so one
    unplugged device never hides the others.
    """

    xy: XY | None = None
    z_um: float | None = None
    exposure_ms: float | None = None
    image_shape: tuple[int, int] | None = None
    pixel_size_um: float | None = None
    shutter_open: bool | None = None
    autofocus_engaged: bool | None = None
    autofocus_locked: bool | None = None
    #: In the offset device's own units ([autofocus] offset_unit).
    autofocus_offset_native: float | None = None
    objective: str | None = None
    #: The condenser's position label (m2 §14.6).
    condenser: str | None = None
    #: ``None`` also when the stand matches no preset of the channel group.
    channel: str | None = None
    #: In the light source's own units.
    light_intensity_native: float | None = None
    moving: tuple[str, ...] = ()
    halted: bool = False
    roles: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


class Microscope:
    """One stand: its profile, its roles, and the capabilities that fill them.

    Build it with :meth:`open` (from a profile) or :meth:`from_core` (tests,
    fakes). Capabilities are built once, on first request, and cached, so
    every caller of ``require(XYStage)`` shares one stage and one lock.

    :meth:`offline` builds the other kind: a facade with **no core and no
    device**, for a plugin that never drives the stand, run on a copied run
    folder (algorithms §4.2). It has no capability (``has`` is false, ``get``
    gives ``None``, ``require`` says no stand is open), reads nothing, and
    closes with nothing to unload; a stand's facade is unchanged.
    ``is_offline`` tells the two apart.

    ``core`` stays public for the CLI and the tests; a plugin that touches it
    bypasses every guard and fails review (design §12).
    """

    profile: Profile
    roles: RoleMap
    devices: list[DeviceInfo]

    def __init__(
        self, core: CMMCorePlus | None, profile: Profile, *, dry_run: bool = False
    ) -> None:
        """Wire a core that is already loaded; prefer :meth:`open` or :meth:`from_core`.

        ``core=None`` is the offline facade (:meth:`offline`): no timeout is
        set, no device is read and no role is resolved, since there is no stand.
        """
        self._core: CMMCorePlus | None = core
        self.profile = profile
        self._opened_utc = datetime.now(timezone.utc)
        #: Where the operator showed smc the plate on this connection (``place_plate_um``).
        self._placed_um: tuple[float, float] | None = None
        #: That place put aside, judged wrong (``withdraw_plate_place``).
        self._withdrawn_um: tuple[float, float] | None = None
        timeout_ms = profile.micromanager.device_timeout_ms
        if core is None:
            self.devices = []
            self.roles = resolve_roles([])
        else:
            # FM-10: a move's deadline is the core timeout, resolved per action.
            core.setTimeoutMs(timeout_ms)
            self.devices = devices_from_core(core)
            self.roles = resolve_roles(
                self.devices,
                core_roles=core_roles(core),
                overrides=profile.roles.assign,
                exclusions=profile.roles.exclude,
            )
            for warning in self.roles.warnings:
                log.warning("%s", warning)
            self._point_autofocus_slot()
            if (
                profile.condenser.for_objective
                and self.roles.get(Role.condenser) is None
            ):
                # Once, here, not at every turn (m2 §14.2 D8): the turn goes on
                # without the condenser, and the operator must know it will not
                # follow.
                log.warning(
                    "profile %r maps objectives to condenser positions ([condenser] "
                    "for_objective), but no device fills the condenser role: the "
                    "condenser will not follow the objective; name it in "
                    "[roles.assign] condenser",
                    profile.microscope.name,
                )
            self._check_objective_labels()
        safety = profile.safety
        # Only a stand that has a focus drive has a Z jog to guard; the
        # profile cannot know that at load time, so the warning waits for the
        # roles. The number in force is DEFAULT_MAX_Z_JOG_UM, not the stand's.
        if safety.max_z_jog_um is None and self.roles.get(Role.focus) is not None:
            log.warning(
                "profile %r sets no [safety] max_z_jog_um; Z jogs above %s µm "
                "are refused unless forced (assumed default)",
                profile.microscope.name,
                DEFAULT_MAX_Z_JOG_UM,
            )
        # The focus drive's frame is read by property name at each check
        # (m4 §15.2 D3, D4); offline or without a focus there is none to read.
        # A loaded device's properties do not change, so a focus that declares
        # no frame is known here, once: a later fault of its drive is then a
        # fault of the move, never a "frame in doubt" (adversarial review of
        # #968). A focus that cannot say whether it declares one is read at
        # each check, and reads in doubt (FM-19).
        focus_label = self.roles.get(Role.focus)
        z_frame: Callable[[], ZFrame | None] | None = None
        if core is not None and focus_label is not None:
            try:
                declares = bool(core.hasProperty(focus_label, Z_FRAME_PROPERTY))
            except Exception as exc:
                log.warning(
                    "focus %r: whether it declares the frame of its Z could not be "
                    "read (%s); absolute Z moves are refused while it cannot",
                    focus_label,
                    exc,
                )
                declares = True
            if declares:
                z_frame = functools.partial(read_z_frame, core, focus_label)
        self._safety = Safety(
            max_jog_um=safety.max_jog_um,
            max_z_jog_um=safety.max_z_jog_um,
            z_soft_limits_um=safety.z_soft_limits_um,
            xy_soft_limits_um=safety.xy_soft_limits_um,
            max_autofocus_offset_jog=safety.max_autofocus_offset_jog,
            autofocus_offset_soft_limits=safety.autofocus_offset_soft_limits,
            offset_unit=profile.autofocus.offset_unit,
            stop_refused_by=frozenset(role.value for role in safety.stop_refused_by),
            max_engage_excursion_um=safety.max_engage_excursion_um,
            z_away_from_sample=safety.z_away_from_sample,
            first_lock_max_rise_um=safety.first_lock_max_rise_um,
            max_segment_um=safety.max_segment_um,
            max_z_segment_um=safety.max_z_segment_um,
            z_landing_wait_s=safety.z_landing_wait_s,
            z_frame=z_frame,
        )
        self._lock = threading.RLock()
        # FM-15: waiting for the lock is bounded like a device call.
        self._lock_timeout_s = timeout_ms / 1000
        self._executor = Executor(
            dry_run=dry_run,
            lock=self._lock,
            logger=log,
            lock_timeout_s=self._lock_timeout_s,
        )
        self._capabilities: dict[type, object] = {}
        # Re-entrant: the emergency stop takes it from inside a lookup (FM-70).
        self._capabilities_lock = threading.RLock()
        #: The channel group, chosen once (``_channel_group``): a stand without
        #: one would otherwise log the same warning at every ``state()``.
        self._channels_group: tuple[str | None] | None = None
        #: The reads of ``state()`` that failed on its previous call: a failure
        #: is logged when it starts, not on every call (``_log_failed_reads``).
        self._failed_reads: frozenset[str] = frozenset()
        self._closed = False
        self._unload_error: str | None = None
        #: The fake MTB's block of a ``[fake_mtb]`` stand, set by ``open`` once the
        #: facade is built and closed by ``close()``; ``None`` on every other stand,
        #: and on one ``from_core`` built (m1 §8). Nothing it holds refers to the
        #: facade (FM-92).
        self._stand_in: ExitStack | None = None

    @property
    def core(self) -> CMMCorePlus:
        """The Micro-Manager core this facade owns (the CLI and the tests read it).

        A property, so that the offline facade, which has none, says so
        instead of handing out ``None`` for a caller to call a method on. It
        holds the core and nothing refers back, so it adds no cycle (FM-92).

        Raises:
            HardwareError: This is an offline facade (:meth:`offline`).
        """
        if self._core is None:
            raise HardwareError("no stand is open (offline run): there is no core")
        return self._core

    @property
    def is_offline(self) -> bool:
        """Whether this facade has no stand: it was built by :meth:`offline`."""
        return self._core is None

    @property
    def unload_error(self) -> str | None:
        """Why the last unload failed, or ``None``: the stand may still be held.

        ``close()`` logs an ``unloadAllDevices`` that raises and returns, with
        the facade closed, so a second ``close()`` is a no-op and could not
        say it again. A caller that must tell the operator whether the stand is
        free (the plate page's Disconnect, m5 §7.2) reads it after ``close()``.
        ``close()`` does not raise for it, so no command's exit code changes (m1
        §7). It is the ``repr`` of the error, text and never the error: a
        traceback would keep the facade alive (FM-92).
        """
        return self._unload_error

    @classmethod
    def open(
        cls, profile: Profile | str | Path = "demo", *, dry_run: bool = False
    ) -> Microscope:
        """Load a profile, open its Micro-Manager configuration, resolve the roles.

        ``"demo"`` needs no file: :meth:`Profile.load` falls back to
        :meth:`Profile.demo`.

        A profile with a ``[fake_mtb]`` table is served by a ``FakeMTB`` from
        before the ``.cfg`` loads until :meth:`close` (m1 §8, "The Zeiss-like
        demo stand"); an open that fails leaves it, after the core is closed when
        the facade is what failed.

        A profile with a ``[rough]`` table and no ``[fake_mtb]`` is the demo-sample
        stand that misbehaves like the Ti2-E (m1 §8, "The rough demo-sample stand"): no
        device adapter is loaded, the core is a ``FakeCore`` copy of the demo's
        with the catalogue's misbehaviours on (``smc.testing.rough_stand``,
        imported inside the branch), a new one at each open, and ``from_core``
        takes it from there, with the profile whose ``[sample]`` has the keys the
        catalogue sets (a depth of field per objective, m1 §8 D10), so that
        :attr:`profile` states the sample the camera renders. A failure of that
        merge or of ``from_core`` closes the core as any core.

        A profile with a ``[rough]`` table over a ``[fake_mtb]`` is the rough
        demo-zeiss stand (m1 §8, "The rough demo-zeiss stand", D16): the
        ``.cfg`` loads as for every ``[fake_mtb]`` stand, over a ``FakeMTB`` that
        ``rough_mtb_session`` made misbehave (``_enter_stand_in``), and the
        stand's profile is the one loaded, as written: its two entries that are
        keys of the file are what the page and the facade both read.

        Raises:
            ProfileError: The profile cannot be found or does not validate, or a
                ``[rough] off`` names a misbehaviour the catalogue does not
                have (or one the Zeiss's catalogue has as a key of the file), or
                ``[rough] plate`` is beyond the catalogue's plates.
            CoreError: The configuration cannot be loaded; or the process's one
                MTB session is held and this open would share it wrongly:
                the profile has a ``[fake_mtb]`` table and another stand (or a
                test) holds the session, or it names an MTB while a
                ``[fake_mtb]`` stand holds it (the fake would be served as the
                stand's MTB). The message names the stand that holds it;
                nothing was loaded (#902).
        """
        loaded = profile if isinstance(profile, Profile) else Profile.load(profile)
        _refuse_a_fake_served_as_a_real_mtb(loaded)
        _hand_over_mtb_settings(loaded)
        stand_in = _enter_stand_in(loaded)
        try:
            # What the stand has: the profile as written, except on the Ti2's rough stand,
            # whose ``[sample]`` gains the keys the catalogue sets (m1 §8 D10). The Zeiss's
            # rough stand (a ``[rough]`` over a ``[fake_mtb]``) loads its ``.cfg`` as every
            # ``[fake_mtb]`` stand does, over the fake ``_enter_stand_in`` served.
            stand = loaded
            if loaded.rough is not None and loaded.fake_mtb is None:
                core, stand = cls._rough_stand(loaded, loaded.rough)
            else:
                try:
                    core = open_core(
                        loaded.config_path(),
                        adapter_search_paths=loaded.adapter_search_dirs(),
                    )
                except CoreError as exc:
                    diagnosis = _mtb_unreachable_diagnosis()
                    if diagnosis is None:
                        raise
                    raise CoreError(f"{exc}; {diagnosis}") from exc
            try:
                microscope = cls.from_core(core, stand, dry_run=dry_run)
            except BaseException:
                # One connection per stand: a half-built facade must not keep it.
                close_core(core)
                raise
        except BaseException:
            # After the core is closed, when ``from_core`` is what failed: the Python
            # devices logged in to the fake, which is logged out last. (A core that
            # ``open_core`` could not load is left to ``open_core``, as on every stand.)
            # The open's own error is the one raised.
            if stand_in is not None:
                _leave_stand_in(stand_in, loaded.microscope.name)
            raise
        microscope._stand_in = stand_in
        log.info(
            "%s: opened, %d devices%s",
            loaded.microscope.name,
            len(microscope.devices),
            " (dry-run)" if dry_run else "",
        )
        return microscope

    @staticmethod
    def _rough_stand(
        loaded: Profile, section: RoughSection
    ) -> tuple[CMMCorePlus, Profile]:
        """The core and the profile of a ``[rough]`` stand: ``FakeCore``'s demo copy with the misbehaviours on, and the ``[sample]`` it has.

        Built in place of ``open_core``, so that the stand opens where
        Micro-Manager is not installed. ``smc.testing`` is imported here and
        nowhere else in this module's open path, as the sample's is, so that no
        other stand loads it. The cast is the one ``smc.testing.fixtures`` makes:
        the layer calls the subset of MMCore that ``FakeCore`` implements.

        The profile returned is ``loaded`` with the ``[sample]`` keys of every
        entry that is on merged in (``rough_profile``, m1 §8 D10), so that
        ``Microscope.profile.sample`` is the sample the camera renders: a depth of
        field that the camera applies and the profile does not state would read as
        a file that has none. A failure of that merge closes the core that was just
        built, as a failure of ``from_core`` does (FM-49); a second error in that
        cleanup is logged and never raised over the first.

        Raises:
            ProfileError: ``[rough] off`` names no misbehaviour of the catalogue,
                ``[rough] plate`` is beyond the catalogue's, or the merged
                ``[sample]`` does not validate; nothing is left open.
        """
        from smc.testing.rough_stand import (
            CATALOGUES,
            PLATES,
            rough_core,
            rough_profile,
        )

        fake = rough_core(section)
        core = cast("CMMCorePlus", fake)
        try:
            stand = rough_profile(loaded)
        except BaseException:
            try:
                close_core(core)
            except Exception as exc:
                log.warning(
                    "%s: closing the rough stand's core after its [sample] failed to "
                    "merge also failed (%s)",
                    loaded.microscope.name,
                    exc,
                )
            raise
        on = [
            entry.name
            for entry in CATALOGUES[section.like]
            if entry.name not in section.off
        ]
        plate = PLATES[section.like][section.plate - 1]
        log.info(
            "%s: rough stand: FakeCore's demo devices, no adapter loaded; "
            "plate %d (%s, %+g µm); on: %s",
            loaded.microscope.name,
            section.plate,
            plate.name,
            plate.shift_um,
            ", ".join(on) or "none",
        )
        return core, stand

    @classmethod
    def offline(cls, profile: Profile) -> Microscope:
        """A facade with no core and no device, under ``profile``: no stand is open.

        For a plugin that never drives the stand, run on a run folder copied
        to a machine with no Micro-Manager (algorithms §4). It has no
        capability, so a move fails before it starts, by construction; it
        never calls ``open_core`` and never imports ``pymmcore_plus``. ``profile``
        is the one the run document recorded: the plugins read from it what
        no stand is needed to give (the pixel size of each objective).
        """
        return cls(None, profile)

    @classmethod
    def from_core(
        cls, core: CMMCorePlus, profile: Profile, *, dry_run: bool = False
    ) -> Microscope:
        """Wrap a core that is already loaded (tests, a ``FakeCore``); ``open`` minus loading.

        The facade then owns the core: :meth:`close` unloads its devices.

        A profile with a ``[sample]`` table is the demo stand whose camera
        images a synthetic plate: it is installed here, from the profile, so
        ``open``, the CLI, the page and a notebook all get it (m1 §8, "The
        demo-sample stand"). The module that does it is imported inside this
        call, so that no other stand ever loads it.

        A profile with a ``[replay]`` table is the demo stand whose camera serves
        the frames of recorded runs (m1 §8, "The replay stand"): the set is
        loaded, the turret is given the recorded objectives' labels before the
        facade resolves its roles, and the camera is installed once it exists.
        Imported inside the branch, like the sample's.

        A profile with a ``[rough]`` table is a ``[sample]`` stand here, and
        nothing more: the core is the caller's. :meth:`open` is what builds the
        ``FakeCore`` with the Ti2-E's misbehaviours on and hands it to this call,
        with the profile whose ``[sample]`` the catalogue completed (m1 §8, "The
        rough demo-sample stand", D10), so a test that passes a core of its own
        gets that core and the profile's ``[sample]`` as written, as for every
        stand. The Zeiss's rough stand (a ``[rough]`` over a ``[fake_mtb]``) is
        the same: its fake MTB is ``open``'s, and the core the caller's.

        Raises:
            ProfileError: The profile has a ``[sample]`` or a ``[replay]`` and the
                stand's camera is not the demo's, or a recording cannot be
                replayed; the core is closed (before the facade exists) or the
                facade is (after).
        """
        if profile.replay is not None:
            return cls._from_core_replaying(core, profile, dry_run=dry_run)
        if profile.sample is not None and profile.sample.condenser:
            # Before the facade resolves its roles, so the condenser fills one
            # (m2 §14.7). It loads a device and moves nothing, so it runs in dry
            # run too; the core is not the facade's yet, so ``open`` closes it.
            from smc.testing.demo_condenser import load_demo_condenser

            load_demo_condenser(core, profile.sample.condenser)
        microscope = cls(core, profile, dry_run=dry_run)
        if profile.sample is not None:
            from smc.testing.sample_stand import install_sample

            try:
                install_sample(microscope, profile.sample)
            except BaseException:
                # The facade owns the core now, and the caller never gets it to
                # close. A close that fails too must not replace the refusal the
                # operator needs (FM-49): it is logged, and the refusal is raised.
                try:
                    microscope.close()
                except Exception as exc:
                    log.warning(
                        "%s: closing after the failed [sample] install also "
                        "failed (%s)",
                        profile.microscope.name,
                        exc,
                    )
                raise
        return microscope

    @classmethod
    def _from_core_replaying(
        cls, core: CMMCorePlus, profile: Profile, *, dry_run: bool
    ) -> Microscope:
        """``from_core`` for a profile with a ``[replay]``: load the set, label the turret, build, install.

        The set and the turret come first because the roles are resolved from the
        labels the turret has when the facade is built. A refusal before the facade
        exists closes the core (the facade owns it from here on, and the caller
        never gets it back to close); one after closes the facade. A close that
        fails too must not replace the refusal the operator needs (FM-49): it is
        logged, and the refusal is raised.
        """
        from smc.testing.replay_stand import (
            install_replay,
            label_turret,
            load_replay_set,
        )

        name = profile.microscope.name
        try:
            replay = load_replay_set(profile)
            label_turret(core, list(replay.objectives))
        except BaseException:
            try:
                close_core(core)
            except Exception as exc:
                log.warning(
                    "%s: closing after the failed [replay] load also failed (%s)",
                    name,
                    exc,
                )
            raise
        microscope = cls(core, profile, dry_run=dry_run)
        try:
            install_replay(microscope, replay)
        except BaseException:
            try:
                microscope.close()
            except Exception as exc:
                log.warning(
                    "%s: closing after the failed [replay] install also failed (%s)",
                    name,
                    exc,
                )
            raise
        return microscope

    @property
    def dry_run(self) -> bool:
        """Whether mutations are logged and skipped; fixed when the facade is built."""
        return self._executor.dry_run

    def z_frame(self) -> ZFrame | None:
        """The frame the focus drive declares for its Z, read live (m4 §15.2 D7).

        ``None`` on every stand whose focus declares none (its Z is taken as
        absolute), offline, or without a focus. Never raises: a read that
        fails is a frame in doubt naming the failure.
        """
        return self._safety.read_z_frame()

    def check_z_target_um(self, z_um: float) -> None:
        """Raise what ``ZStage.move_to_um(z_um)`` would raise now, and send nothing (m4 §15.4 D10).

        For a plugin whose move has a part before Z: it asks here, so that a Z
        the layer would refuse does not leave XY moved. It is a question, not
        the guard: ``move_to_um`` still judges the move when it is sent.

        Raises:
            SafetyRefusedError: The frame of Z is in doubt, or the target is
                outside the soft limits or not finite; never forceable.
        """
        self._safety.check_z_absolute_target_um(float(z_um))

    def z_limits_lacking(self) -> str:
        """Why ``ZStage.limits_um()`` is ``None``, for a refusal's text (m4 §15.4 D12).

        The profile sets none, or it does and the frame of Z is in doubt: the
        two ask different things of the operator.
        """
        return self._safety.z_limits_lacking()

    # --- where the plate lies ------------------------------------------------

    @property
    def opened_utc(self) -> datetime:
        """When this facade was built: what was measured before it may be in another XY frame.

        A power-on ends the connection (assumed, timelapse §4.5 D57), so a stand whose XY
        restarts then has kept its frame since this moment and no longer.
        """
        return self._opened_utc

    def place_plate_um(self, x_um: float, y_um: float) -> None:
        """Keep the centre of the plate's grid of wells found on this connection, stage XY in µm (D57).

        In memory and nowhere else: a place written to a file would be read after a power-on
        that moved it, and nothing would say so (#1038). It moves nothing. A place put
        aside before (``withdraw_plate_place``) is forgotten.

        Raises:
            ValueError: A coordinate is not a finite number.
        """
        if not (math.isfinite(x_um) and math.isfinite(y_um)):
            raise ValueError(
                f"the plate's place must be two finite numbers of µm, got ({x_um}, {y_um})"
            )
        self._placed_um = (float(x_um), float(y_um))
        self._withdrawn_um = None

    def withdraw_plate_place(self) -> None:
        """Put the place found aside: it was judged wrong, so nothing may drive from it (timelapse §4.5.5 D73).

        ``plate_centre_um`` is then what the profile says, ``None`` on a stand whose XY
        restarts. Nothing to put aside, and nothing happens.
        """
        if self._placed_um is not None:
            self._withdrawn_um, self._placed_um = self._placed_um, None

    def restore_plate_place(self) -> bool:
        """Give back the place ``withdraw_plate_place`` put aside: the operator says it was right (D73).

        Returns:
            Whether a place was given back: whoever asked for it for one measure puts it aside
            again when that measure ends with no verdict (D89). Nothing was put aside, and
            nothing happens.
        """
        if self._withdrawn_um is None:
            return False
        self._placed_um, self._withdrawn_um = self._withdrawn_um, None
        return True

    @property
    def plate_was_shown(self) -> bool:
        """Whether ``plate_centre_um`` is a place found on this connection, and not the profile's (D78).

        What a line that says where an estimate comes from asks: the well the operator
        showed, or the stand's holder. No device is read.
        """
        return self._placed_um is not None

    @property
    def plate_centre_um(self) -> tuple[float, float] | None:
        """The centre of the plate's grid of wells: the place found, else the profile's fixed one (D57).

        An estimate, never a registration. No device is read.
        """
        if self._placed_um is not None:
            return self._placed_um
        return self.profile.holder.fixed_centre_um

    # --- capabilities ------------------------------------------------------

    def has(self, capability: type[T]) -> bool:
        """Whether a device fills every role ``capability`` needs (or it was overridden)."""
        return self._lookup(capability) is not None

    def get(self, capability: type[T]) -> T | None:
        """The capability, built once and cached; ``None`` when no device fills its role."""
        return cast("T | None", self._lookup(capability))

    def require(self, capability: type[T]) -> T:
        """The capability, or an error that names the missing role and what is available.

        Raises:
            CapabilityMissingError: No loaded device fills the role; the
                message points at ``[roles.assign]`` in the profile. On an
                offline facade, every capability, ``Channels`` included.
        """
        if self._core is None:
            # Before the Channels branch, which asks the core for its groups.
            raise CapabilityMissingError(
                capability.__name__, None, hint="no stand is open (offline run)"
            )
        found = self._lookup(capability)
        if found is None and capability is Channels:
            raise CapabilityMissingError(
                "Channels",
                None,
                tuple(
                    str(g)
                    for g in as_hardware_errors(
                        self.core, "channels"
                    ).getAvailableConfigGroups()
                ),
                hint=_NO_CHANNEL_GROUP,
            )
        if found is None:
            missing = next(
                (
                    r
                    for r in CAPABILITY_ROLES.get(capability, ())
                    if r not in self.roles.assigned
                ),
                None,
            )
            raise CapabilityMissingError(
                capability.__name__,
                missing,
                tuple(role.value for role in self.roles.assigned),
            )
        return cast("T", found)

    def available(self) -> list[type]:
        """The capabilities this stand offers, in ``CAPABILITY_ROLES`` order, then overrides."""
        known = [cap for cap in CAPABILITY_ROLES if self._lookup(cap) is not None]
        with self._capabilities_lock:
            extra = [cap for cap in self._capabilities if cap not in CAPABILITY_ROLES]
        return known + extra

    def override(self, capability: type[T], implementation: T) -> None:
        """Replace a capability for the rest of this facade's life; a testing hook.

        The synthetic camera (#10) goes in through here. The implementation
        bypasses the ``Executor``, so it takes no lock and ignores dry-run
        and the halt unless it implements them itself.

        Raises:
            TypeError: ``implementation`` lacks a method of the capability's
                Protocol, which would otherwise surface at the first call.
            HardwareError: This is an offline facade: nothing runs on it that
                an override could stand in for.
        """
        if self._core is None:
            raise HardwareError(
                "no stand is open (offline run): there is nothing to override"
            )
        if capability in CAPABILITY_ROLES and not isinstance(
            implementation, capability
        ):
            raise TypeError(
                f"{type(implementation).__name__} does not implement "
                f"{capability.__name__}: it lacks one of its methods"
            )
        with self._capabilities_lock:
            self._capabilities[capability] = implementation
        log.info(
            "%s: overridden by %s", capability.__name__, type(implementation).__name__
        )
        if capability is Autofocus and not isinstance(implementation, ZInterlock):
            # The interlock holds only an autofocus that is a ZInterlock
            # (_interlock): a Z move on a Nikon stand now leaves PFS off, or
            # fights it.
            log.warning(
                "Autofocus overridden: Z moves no longer suspend and re-engage it"
            )

    def _lookup(self, capability: type) -> object | None:
        """The cached capability, built on first request; ``None`` when a role is unfilled.

        The untyped core of ``has``/``get``/``require`` and of the stop path,
        which iterates plain ``type`` keys; the public methods cast.

        The cache lock is re-entrant: a Ctrl-C handler that calls ``stop()``
        or ``close()`` can run on a thread that is inside this method, and
        the stop path looks the stages up here (FM-70). Such a handler may
        also build the capability this call is building; the first one cached
        is kept, so a facade never hands out two stages.

        An offline facade has none: ``None`` before the cache is looked at.
        """
        if self._core is None:
            return None
        with self._capabilities_lock:
            found = self._capabilities.get(capability)
            if found is None:
                built = self._build(capability)
                if built is not None:
                    found = self._capabilities.setdefault(capability, built)
            return found

    def _build(self, capability: type) -> object | None:
        """The Micro-Manager implementation of ``capability``; no device is contacted."""
        get = self.roles.get
        core, executor, safety = self.core, self._executor, self._safety
        # The capabilities look their siblings up through the facade, and the
        # facade holds them: a strong reference back would be a cycle that
        # keeps the core alive until the cyclic collector (#142).
        owner = weakref.ref(self)
        if capability is Properties:
            return MMProperties(core, executor)
        if capability is XYStage and (label := get(Role.xy_stage)) is not None:
            return MMXYStage(core, label, executor, safety)
        if capability is ZStage and (label := get(Role.focus)) is not None:
            return MMZStage(
                core,
                label,
                executor,
                safety,
                autofocus=lambda: _owned(owner, "ZStage")._interlock(),
            )
        if capability is Shutter and (label := get(Role.shutter)) is not None:
            return MMShutter(core, label, executor)
        if capability is Camera and (label := get(Role.camera)) is not None:
            return MMCamera(
                core,
                label,
                executor,
                self.profile.camera.pixel_size_um,
                self._objective_label(),
            )
        if capability is Autofocus and (label := get(Role.autofocus)) is not None:
            if self._is_generic(label):
                # A one-shot focus stabilizer (DF2): its device type decides,
                # never a profile key (m4 §11.7, ADR-0007).
                return MMFocusStabilizer(
                    core,
                    label,
                    executor,
                    safety,
                    objective_label=self._objective_label(),
                    focus=lambda: cast(
                        "ZStage | None", _owned(owner, "Autofocus")._lookup(ZStage)
                    ),
                )
            af = self.profile.autofocus
            return MMAutofocus(
                core,
                label,
                executor,
                safety,
                offset_label=get(Role.autofocus_offset),
                offset_unit=af.offset_unit,
                lock_timeout_s=af.lock_timeout_s,
                offset_per_um=af.offset_per_um,
                in_range_property=af.in_range_property,
                in_range_values=af.in_range_values,
                objective_label=self._objective_label(),
                # Lazy: the focus drive is looked up at the call, never here.
                focus=lambda: cast(
                    "ZStage | None", _owned(owner, "Autofocus")._lookup(ZStage)
                ),
                engage_drives_z_to_offset=af.engage_drives_z_to_offset,
                settle_s=af.settle_s,
                settle_tolerance_um=af.settle_tolerance_um,
                offset_laws=af.offset_law,
            )
        if (
            capability is ObjectiveTurret
            and (label := get(Role.objective_turret)) is not None
        ):
            return MMObjectiveTurret(
                core,
                label,
                executor,
                requires_confirm=self.profile.safety.turret_requires_confirm,
                pixel_sizes_um=self.profile.camera.pixel_size_um,
                # The profile's section, not this facade's: it reads nothing from
                # the stand and holds no reference back (FM-92, m2 §13.4).
                offset_of=self.profile.objectives.offset,
                # The same for the height a turn lowers Z to (m2 §15.5): a plain
                # number and a bound method of the section, never of this facade.
                turn_z_um=self.profile.safety.turret_turn_z_um,
                turn_z_for=self.profile.safety.turn_z_for,
                # The same for the stand's steps per pair of objectives (m2 §16 D7).
                turn_z_step=self.profile.safety.turn_z_step,
                # The frame of Z, read live (m4 §15.2 D5): the turn's height is
                # written in the absolute frame. Safety holds the core, never this
                # facade (FM-92).
                z_frame=self._safety.read_z_frame,
                autofocus=lambda: cast(
                    "Autofocus | None",
                    _owned(owner, "ObjectiveTurret")._lookup(Autofocus),
                ),
                # Lazy, like the autofocus: a turn moves Z on the Ti2-E and reads
                # it around the turn (m2 §8.11 D2); a facade that is gone raises.
                z_stage=lambda: cast(
                    "ZStage | None",
                    _owned(owner, "ObjectiveTurret")._lookup(ZStage),
                ),
                # Lazy, like the autofocus: the condenser follows the objective
                # (m2 §14.5), looked up at each turn through the weak reference.
                condenser=lambda: cast(
                    "Condenser | None",
                    _owned(owner, "ObjectiveTurret")._lookup(Condenser),
                ),
            )
        if capability is Condenser and (label := get(Role.condenser)) is not None:
            return MMCondenser(
                core,
                label,
                executor,
                for_objective=self.profile.condenser.for_objective,
            )
        if capability is LightSource and (label := get(Role.light_source)) is not None:
            return MMLightSource(
                core,
                label,
                executor,
                intensity_property=self.profile.light_source.intensity_property,
            )
        if capability is Channels and (group := self._channel_group()) is not None:
            return MMChannels(
                core,
                group,
                executor,
                objective_turret=get(Role.objective_turret),
                exclude=self.profile.channels.exclude,
                config_path=self.profile.config_path(),
                light=lambda: cast(
                    "LightSource | None",
                    _owned(owner, "Channels")._lookup(LightSource),
                ),
            )
        return None

    def _channel_group(self) -> str | None:
        """The config group of ``Channels`` (m2 §8.5), chosen once; ``None``: no group.

        The choice and its warnings are kept: ``state()`` looks ``Channels`` up
        at every call, and a stand with two channel groups would log the same
        warning each time. A read that fails is raised, and the choice is made
        again at the next lookup.
        """
        if self._channels_group is None:
            core = as_hardware_errors(self.core, "channels")
            group, warnings = choose_group(
                [str(g) for g in core.getAvailableConfigGroups()],
                core_group=str(core.getChannelGroup()),
                profile_group=self.profile.channels.group,
            )
            for warning in warnings:
                log.warning("%s", warning)
            self._channels_group = (group,)
        return self._channels_group[0]

    def _interlock(self) -> ZInterlock | None:
        """The autofocus a Z move suspends and engages again; ``None`` when there is none.

        Asked by the Z stage at each move, so neither build calls the other.
        Any autofocus that is a ``ZInterlock`` is interlocked, whatever its
        class (m4 §11.7): ``MMAutofocus`` (PFS) and ``MMFocusStabilizer``
        (DF2), or an override that implements both calls. One that does not
        is not: a test double without them cannot be trusted to hold Z. The
        cache lock it takes is re-entrant, since this runs during a Z move,
        where a Ctrl-C handler may land (FM-70).
        """
        found = self._lookup(Autofocus)
        return found if isinstance(found, ZInterlock) else None

    def _is_generic(self, label: str) -> bool:
        """Whether ``label`` is a Generic device: a one-shot focus stabilizer as the autofocus.

        Read from the inventory taken when the facade was built
        (``self.devices``), not from the core again: the build of a capability
        contacts nothing, so a device that faults, or a stand closed since, does
        not make a status read fail here.
        """
        return any(
            device.label == label and device.type == "Generic"
            for device in self.devices
        )

    def _point_autofocus_slot(self) -> None:
        """Point the core's AutoFocus slot at the ``autofocus`` role, once, at construction.

        MMCore's continuous-focus calls take no label: they act on the slot's
        device (FM-87). The role's order of authority (the profile, then the
        slot, then the heuristics, ADR-0003) decides which device that is, so
        a ``[roles.assign]`` or a configuration without ``Core,AutoFocus``
        would otherwise switch one device while the layer reports another.
        A slot that cannot take the device (a role assigned to a device of
        another type) is a WARNING, not a failed open: every autofocus call
        then refuses, naming both, and so does every Z move, which must know
        whether the autofocus is engaged before it moves.

        A Generic device (a focus stabilizer, m4 §11.7) is left alone: the
        slot refuses one (``ValueError``, measured on 0.18.1), and
        ``MMFocusStabilizer`` makes no continuous-focus call.
        """
        label = self.roles.get(Role.autofocus)
        if label is None or self._is_generic(label):
            return
        current = self.core.getAutoFocusDevice()
        if current == label:
            return
        try:
            self.core.setAutoFocusDevice(label)
        except Exception as exc:
            # Text, never the error: its traceback holds the core (FM-92).
            log.warning(
                "autofocus: the core's AutoFocus slot names %r and cannot be pointed "
                "at %r (%s); every autofocus call and every Z move will be "
                "refused. Fix the autofocus role under [roles.assign]",
                current,
                label,
                str(exc),
            )
            return
        log.info(
            "autofocus: the core's AutoFocus slot now names %r (was %r), as the "
            "roles say",
            label,
            current,
        )

    def _check_objective_labels(self) -> None:
        """WARN, once at open, of a label of ``[safety.turn_z_step_um]`` the turret does not have.

        A misspelt objective (``'2-Plan Fluor 10X'`` for the turret's
        ``'2-Plan Fluor 10x'``) is a pair with no band: an INFO line at each
        turn and the guard silently off (m2 §16.7 D14, #877). The profile
        cannot know the turret's labels at load, so they are read here, once,
        straight from the core and never at a turn; a stand with no turret, or a
        profile with no bands, reads nothing. A label that is missing is a
        WARNING and the facade opens (a failure is a finding), and so is a read
        that fails, with its cause as text (FM-92, FM-98).

        This is the one place where a profile's objective labels are compared
        with the turret's at open: the condenser map's ``for_objective`` keys
        are to be added here (#755).
        """
        bands = self.profile.safety.turn_z_step_um
        turret = self.roles.get(Role.objective_turret)
        if not bands or turret is None:
            return
        name = self.profile.microscope.name
        try:
            labels = [str(text) for text in self.core.getStateLabels(turret)]
        except Exception as exc:
            # Text, never the error: its traceback holds the core (FM-92).
            log.warning(
                "profile %r: the labels of [safety.turn_z_step_um] were not checked: "
                "objective turret %r's labels could not be read (%s)",
                name,
                turret,
                _named(exc),
            )
            return
        # Each from-label, then its to-labels, in the table's order, each once.
        named: list[str] = []
        for from_label, targets in bands.items():
            for label in (from_label, *targets):
                if label not in labels and label not in named:
                    named.append(label)
        if not named:
            return
        log.warning(
            "profile %r: [safety.turn_z_step_um] names %s, which objective turret %r "
            "does not have: a turn from or to it is never checked against a band; "
            "its labels are: %s",
            name,
            ", ".join(repr(label) for label in named),
            turret,
            ", ".join(repr(label) for label in labels),
        )

    def _objective_label(self) -> Callable[[], str | None]:
        """The current objective's name, for the profile's pixel-size map."""
        turret = self.roles.get(Role.objective_turret)
        if turret is None:
            return lambda: None
        core = as_hardware_errors(self.core, Role.objective_turret.value)
        return lambda: str(core.getStateLabel(turret))

    # --- state -------------------------------------------------------------

    def state(self) -> MicroscopeState:
        """Read everything a status line shows; a failed read is an entry in ``errors``.

        A read, like every capability read (§13): it takes no lock, so it
        runs during a move, while halted and in dry-run.
        """
        state = MicroscopeState(
            roles={role.value: label for role, label in self.roles.assigned.items()}
        )
        errors = state.errors
        failed: dict[str, str] = {}
        xy = cast("XYStage | None", self._lookup(XYStage))
        if xy is not None:
            state.xy = _read("xy", xy.position_um, errors, failed)
        z = cast("ZStage | None", self._lookup(ZStage))
        if z is not None:
            state.z_um = _read("z", z.position_um, errors, failed)
        camera = cast("Camera | None", self._lookup(Camera))
        if camera is not None:
            state.exposure_ms = _read("exposure", camera.exposure_ms, errors, failed)
            state.image_shape = _read("image_shape", camera.image_shape, errors, failed)
            state.pixel_size_um = _read(
                "pixel_size", camera.pixel_size_um, errors, failed
            )
        shutter = cast("Shutter | None", self._lookup(Shutter))
        if shutter is not None:
            state.shutter_open = _read("shutter", shutter.is_open, errors, failed)
        autofocus = cast("Autofocus | None", self._lookup(Autofocus))
        if autofocus is not None:
            state.autofocus_engaged = _read(
                "autofocus",
                autofocus.is_engaged,
                errors,
                failed,
                key="autofocus.engaged",
            )
            state.autofocus_locked = _read(
                "autofocus",
                autofocus.is_locked,
                errors,
                failed,
                key="autofocus.locked",
            )
            state.autofocus_offset_native = _read(
                "autofocus",
                autofocus.offset_native,
                errors,
                failed,
                key="autofocus.offset",
            )
        turret = cast("ObjectiveTurret | None", self._lookup(ObjectiveTurret))
        if turret is not None:
            state.objective = _read("objective", turret.current, errors, failed)
        condenser = cast("Condenser | None", self._lookup(Condenser))
        if condenser is not None:
            state.condenser = _read("condenser", condenser.current, errors, failed)
        channels = _read("channel", lambda: self._lookup(Channels), errors, failed)
        if channels is not None:
            state.channel = _read(
                "channel",
                cast("Channels", channels).current,
                errors,
                failed,
                key="channel.current",
            )
        light = cast("LightSource | None", self._lookup(LightSource))
        if light is not None:
            state.light_intensity_native = _read(
                "light", light.intensity_native, errors, failed
            )
        # Read after the devices: "moving" and "halted" are then at least as
        # recent as the positions shown next to them.
        state.moving = self._executor.moving()
        state.halted = self._executor.halted
        self._log_failed_reads(failed)
        return state

    def _log_failed_reads(self, failed: dict[str, str]) -> None:
        """Write the line of each read that was not failing on the previous call.

        The live worker reads :meth:`state` for every frame and every open tab's
        tick reads it once a second, so a line for every failed read on every
        call is ten lines a second to a console that may block (FM-62, FM-148).
        The line is the only record of *when* a read began to fail, so it is
        kept once per failure; the status line (``errors``) shows the present.
        Not keyed on the text: a timeout's text carries a duration, and every
        call would be a new failure.

        No lock: ``state()`` takes none (§13), and one here would be FM-70 if a
        handler ever read the state. The memory is rebound whole, once; two
        threads at the same moment cost a repeated or a missed line, never a
        wrong state.
        """
        started = [
            line for key, line in failed.items() if key not in self._failed_reads
        ]
        self._failed_reads = frozenset(failed)
        for line in started:
            log.debug("%s", line)

    def describe(self) -> str:
        """One status line: ``XY (x, y) µm | Z z µm | exposure ms | shutter open | autofocus off``.

        A capability the stand lacks is left out; one whose read failed shows
        ``?``. ``| moving: …`` and ``| HALTED`` are added when they apply. An
        offline facade says so, whatever the halt.
        """
        if self._core is None:
            return "offline (no stand is open)"
        state = self.state()
        parts: list[str] = []
        if self._lookup(XYStage) is not None:
            parts.append(
                "XY ?"
                if state.xy is None
                else f"XY ({state.xy.x_um:.1f}, {state.xy.y_um:.1f}) µm"
            )
        if self._lookup(ZStage) is not None:
            parts.append("Z ?" if state.z_um is None else f"Z {state.z_um:.2f} µm")
        if self._lookup(Camera) is not None:
            parts.append(
                "exposure ?"
                if state.exposure_ms is None
                else f"{state.exposure_ms:g} ms"
            )
        if self._lookup(Shutter) is not None:
            if state.shutter_open is None:
                parts.append("shutter ?")
            else:
                parts.append("shutter open" if state.shutter_open else "shutter closed")
        if self._lookup(Autofocus) is not None:
            parts.append(describe_autofocus(state))
        if state.moving:
            parts.append("moving: " + ", ".join(state.moving))
        if state.halted:
            parts.append("HALTED")
        return " | ".join(parts) or "no stage, camera or shutter"

    # --- stop, resume, close -----------------------------------------------

    def stop(self) -> None:
        """The stand's emergency stop: halt, switch the autofocus off, stop every stage (§13).

        The halt comes first, so no action starts once the stops are under
        way. The autofocus is switched off before the stages, because a Z
        stop sent while PFS still drives Z can be overridden by its next
        correction (m2 §3.11), and its ``autofocus_offset`` device is stopped
        right after it; every one of them is stopped even when an earlier
        one fails. The stops never wait for the microscope lock, so
        they get through a move that holds it. Its log lines come after the
        last stop, ``microscope: halted`` first, then one per stop: a blocked
        console delays the lines, never a stop (FM-62). Every action then
        raises ``MicroscopeHaltedError`` until :meth:`resume`; reads, closing
        a shutter and switching the autofocus off still run.

        A stage the profile declares refuses its stop (``[safety]
        stop_refused_by``) is still sent it; its refusal is no failure, but
        the error says that a move under way runs to its target (m2 §11.5).

        Raises:
            StopRefusedError: Only declared refusals: the message says what the
                stop did and which stages run on; the microscope stays halted.
            HardwareError: One or more stages, the autofocus or its offset
                device did not take the stop; the message names each, and any
                declared refusal, and the microscope stays halted.
        """
        stops = self._executor.hold_log(self._halt_then_stop_stages)
        ending = (
            "The microscope stays halted: stop the stage at the stand if it still "
            "moves, then call `resume()`"
        )
        segmented = self._segmented_clause(stops.refused_roles)
        if stops.failed:
            refused = (
                f"; {join_names(stops.refused)} refused the stop, as the profile "
                f"declares ([safety] stop_refused_by), so a move under way runs to "
                f"its target{segmented}"
                if stops.refused
                else ""
            )
            raise HardwareError(
                f"the emergency stop failed for {'; '.join(stops.failed)}"
                f"{refused}. {ending}"
            )
        if stops.refused:
            # The autofocus entries of `done`: "autofocus PFS off". The offset
            # device's name starts "autofocus_offset", not "autofocus ".
            off = [done for done in stops.done if done.startswith("autofocus ")]
            switched = f" and switched {join_names(off)}" if off else ""
            raise StopRefusedError(
                tuple(stops.refused),
                f"the emergency stop halted the microscope{switched}, but "
                f"{join_names(stops.refused)} refused the stop, as the profile "
                f"declares ([safety] stop_refused_by): a move under way runs to "
                f"its target{segmented}. The microscope stays halted: stop the "
                f"stage with the stand's own controls if it must not finish its "
                f"move, then call `resume()`",
            )

    def _segmented_clause(self, refused: list[Role]) -> str:
        """The emergency stop's clause for a refused role whose moves are cut (m2 §11.12 D5).

        A halt refuses the next segment, so such a move ends with its current
        one, not at its target: the operator is told which keys make it so.
        """
        safety = self.profile.safety
        keys = [
            key
            for key, role, cap in (
                ("max_segment_um", Role.xy_stage, safety.max_segment_um),
                ("max_z_segment_um", Role.focus, safety.max_z_segment_um),
            )
            if cap is not None and role in refused
        ]
        if not keys:
            return ""
        return (
            f"; a move cut into segments ([safety] {join_names(keys)}) ends with its "
            f"current segment, since the halt refuses the next"
        )

    def resume(self) -> None:
        """Clear the halt and forget every motion still tracked; starts nothing (§13)."""
        self._executor.resume()

    def close_gate_shutters(self, *, besides: Role | None = None) -> GateShuttersClosed:
        """Close every shutter a snap may open, and say which did and which did not (m4 §14.2).

        The snap's gate opens a Python shutter that MMCore cannot (m4 §13.2), so
        the light a Zeiss snap leaves on is on a device the ``light_source``
        role does not name: the TL shutter, whenever a channel put it in the
        slot. *Light off* and STOP closed the role they knew and not the device
        the last action opened. The set is read from the stand at each call,
        not from a record of what the gate opened: it then covers a close that
        failed in an earlier snap, a slot that moved since, and a process that
        was killed (D1).

        ``besides`` is the role whose device the caller closes through its own
        capability. Each close is a safe call (M1 §13): it never waits for the
        microscope lock, runs while halted and in dry run, and wins over an open
        of the same device that races it. **Every close is sent before any name
        is built** (FM-62): the cut comes first, and the preset read that names
        the devices never stops one; the closes' own lines are written once all
        are sent (``hold_log``). Each is tried whatever the others do
        (FM-49); a failure is kept as text, never as an exception in a local
        (FM-98).

        **It does wait for a Python shutter's own device lock**, which unicore
        takes in ``setShutterOpen`` and in ``getShutterOpen`` and a snap's open
        holds for as long as it lasts (10 s for a Colibri LED until #969): a
        close sent during that open returns when the open has (5.5 s measured
        on ``FakeMTB`` for a 3 s open). A caller that must not wait for it runs
        this on a thread of its own and joins with a bound: the page's STOP
        does (``StandSession.stop()``, m4 §14.3 D6), before it sends the stops.

        Never raises for a device that does not close, nor for a list or a preset
        that cannot be read: those are findings in the result. A
        ``KeyboardInterrupt`` is raised. A core that cannot say which of its
        devices are Python ones (the Ti2-E, the Ti-E, the ``demo`` stands) and
        an offline facade have none, and are sent nothing.
        """
        if self._core is None:
            return GateShuttersClosed()
        core = as_hardware_errors(self._core, Role.shutter.value)
        try:
            labels = self._gate_shutter_labels(core, besides)
        except Exception as exc:
            return GateShuttersClosed(
                failed=(("the stand's shutters", _one_line_cause(exc)),)
            )
        if not labels:
            return GateShuttersClosed()
        # All the closes go out before the first of their lines is written, as the
        # stops of ``stop()`` do (FM-62): a console that blocks on a line (a
        # QuickEdit selection on Windows) must not hold the next shutter open.
        outcomes = self._executor.hold_log(
            lambda: [
                (label, self._close_one_gate_shutter(core, label)) for label in labels
            ]
        )
        # Every close is sent: the names come now, and a preset that cannot be
        # read leaves the roles and the labels to name them (D4).
        slots = self._channel_shutter_slots(core)
        roles = self.roles.assigned
        closed: list[str] = []
        failed: list[tuple[str, str]] = []
        for label, cause in outcomes:
            name = gate_shutter_name(label, roles, slots)
            if cause is None:
                closed.append(name)
            else:
                failed.append((name, cause))
        return GateShuttersClosed(closed=tuple(closed), failed=tuple(failed))

    def gate_shutter_names(self) -> tuple[str, ...]:
        """The names (m4 §14.2 D4) of the shutters ``close_gate_shutters`` would close, sending nothing; empty when there are none or they cannot be listed.

        For the page's STOP, which says which closes are still waiting when its
        bound ran out (§14.3 D6): the names are built after that, and read the
        core's lists only (no device lock, no microscope lock), so they come
        while a shutter's open still holds its own. A list that cannot be read
        is one WARNING and an empty answer: the note then says ``the shutters a
        snap may open``. Never raises an ``Exception``.
        """
        if self._core is None:
            return ()
        core = as_hardware_errors(self._core, Role.shutter.value)
        try:
            labels = self._gate_shutter_labels(core, None)
        except Exception as exc:
            log.warning(
                "the shutters a snap may open could not be listed (%s)",
                _one_line_cause(exc),
            )
            return ()
        if not labels:
            return ()
        slots = self._channel_shutter_slots(core)
        roles = self.roles.assigned
        return tuple(gate_shutter_name(label, roles, slots) for label in labels)

    def _gate_shutter_labels(
        self, core: CMMCorePlus, besides: Role | None
    ) -> list[str]:
        """The labels of the loaded ``Shutter`` devices that the core reads as Python devices, in its order, but the one that fills ``besides`` (m4 §14.2 D1).

        Empty for a core that cannot say which of its devices are Python ones.
        Raises what the core raises: each caller says in its own words that it
        could not list them.
        """
        is_python = getattr(core, "isPyDevice", None)
        if is_python is None:
            return []
        skipped = self.roles.get(besides) if besides is not None else None
        return [
            label
            for label in map(str, core.getLoadedDevices())
            if label != skipped
            and device_type_name(core.getDeviceType(label)) == "Shutter"
            and is_python(label)
        ]

    def _close_one_gate_shutter(self, core: CMMCorePlus, label: str) -> str | None:
        """Close ``label`` as a safe call and read it back; ``None`` when it reads closed, else why not.

        Text and no exception, so that no traceback outlives the call in a local
        of the caller (FM-98); an exception that is not an ``Exception`` goes on.
        """
        call = SafeCall(
            device=label,
            log=f"shutter: close {label}",
            send=lambda: core.setShutterOpen(label, False),
        )
        try:
            still_open = self._executor.safe(
                call, lambda: bool(core.getShutterOpen(label))
            )
        except Exception as exc:
            return _one_line_cause(exc)
        return "still reads open" if still_open else None

    def _channel_shutter_slots(self, core: CMMCorePlus) -> dict[str, str]:
        """Each channel preset's ``Core,Shutter`` value, in the group's preset order; empty when it cannot be read.

        A name is never a reason not to close, so a failure here is one WARNING
        and an empty map. It takes no lock: ``_channel_group`` does not, and the
        reads are the core's own (FM-70).
        """
        slots: dict[str, str] = {}
        try:
            group = self._channel_group()
            if group is None:
                return slots
            for preset in map(str, core.getAvailableConfigs(group)):
                for device, prop, value in core.getConfigData(group, preset):
                    if device == "Core" and prop == "Shutter" and value:
                        slots[preset] = str(value)
                        break
        except Exception as exc:
            log.warning(
                "the shutters' channels could not be read (%s); they are named by "
                "role or label",
                _named(exc),
            )
            return {}
        return slots

    def close(self) -> None:
        """Stop what still moves, then unload every device; safe to call twice.

        The stand accepts one connection at a time, so the devices are
        released here. A stop that fails is logged and does not keep the
        stand connected. Unloading waits for the microscope lock, so it never
        pulls a device from under an action in another thread; that wait is
        bounded like any action's. Once unloaded, the core's notification relay
        is detached, which waits for the notification being delivered (and has
        no limit of its own): the core is then never freed inside its own
        callback (``detach_callbacks``, #311).

        A Ctrl-C handler calls :meth:`stop`, not this: landing inside one of
        the ``Executor``'s registry sections, ``close()`` would wait for the
        microscope lock while the interrupted frame holds the registry lock,
        and every other thread's stop would wait with it, up to the lock
        timeout (#76).

        Raises:
            MicroscopeBusyError: Another call held the microscope lock past
                the lock timeout (a hung driver); nothing was unloaded, and
                ``close()`` may be called again.
            HardwareError: ``close()`` was called from inside an action of
                this thread (a Ctrl-C handler that runs during a move, a
                callback inside a snap). Every stage was sent its stop if
                anything moved (the WARNING line says what each stop did),
                but nothing was unloaded: the action still uses the devices.
                Call ``close()`` again once it has returned.

        An offline facade has no device to unload, so it is only marked
        closed: no unload, no ``detach_callbacks``, nothing logged.
        """
        if self._closed:
            return
        if self._core is None:
            self._closed = True
            return
        if _owns(self._lock):
            self._stop_if_moving()
            raise HardwareError(
                "close() was called from inside an action on this thread, which "
                "still uses the devices; every stage was sent its stop if anything "
                "moved (the WARNING line says what each stop did), and nothing was "
                "unloaded. Call close() again once the action has returned (after "
                "the `with` block, or in a `finally`)"
            )
        acquired = stopped = False
        # Nothing between acquire() and the try (FM-65); the finally also asks
        # the lock, in case an interrupt landed before `acquired` was set.
        try:
            acquired = self._lock.acquire(blocking=False)
            if not acquired:
                # Another thread's action holds the lock. If it is waiting for
                # a motion, the stop ends it; otherwise close would wait for
                # the whole traverse.
                started = time.monotonic()
                stopped = self._stop_if_moving()
                acquired = self._lock.acquire(timeout=self._lock_timeout_s)
                if not acquired:
                    # Only this wait is known, not when the holder started.
                    raise MicroscopeBusyError(
                        "another call", time.monotonic() - started, at_least=True
                    )
            if not stopped:
                self._stop_if_moving()
            try:
                try:
                    self.core.unloadAllDevices()
                except Exception as exc:
                    # Text, never the error: its traceback holds the facade (FM-92).
                    self._unload_error = repr(exc)
                    log.error(
                        "%s: unloading the devices failed (%s); the stand may "
                        "still be connected, so restart the program before "
                        "another one connects to it",
                        self.profile.microscope.name,
                        repr(exc),
                    )
            finally:
                # After the unload, which queues notifications of its own: waits
                # for the one in flight, so the core is never freed inside a
                # callback (#311). In a `finally`, because a second Ctrl-C inside
                # the unload is not an Exception and would skip it (FM-49). Under
                # the lock, so "closed" still means released; no smc handler
                # takes the lock, so the wait cannot deadlock on it.
                try:
                    detach_callbacks(self.core)
                finally:
                    # A `[fake_mtb]` stand's fake logs out last, once its devices
                    # are unloaded, and in its own `finally` so that a Ctrl-C in
                    # the detach still logs it out (FM-49, FM-179): a later stand
                    # of the process would be refused its MTB session.
                    self._leave_stand_in()
            self._closed = True
        finally:
            if acquired or _owns(self._lock):
                self._lock.release()
        log.info("%s: closed", self.profile.microscope.name)

    def _leave_stand_in(self) -> None:
        """Log the fake MTB out, once: a ``[fake_mtb]`` stand's block, ``None`` on every other."""
        stand_in, self._stand_in = self._stand_in, None
        if stand_in is not None:
            _leave_stand_in(stand_in, self.profile.microscope.name)

    def __enter__(self) -> Microscope:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Release the stand; a Ctrl-C leaving the block is noted with what is still tracked.

        What the registry tracks is read before ``close()``, which sends the
        stops and may drop a motion that reads idle, and noted in a ``finally``
        after it, so a ``close()`` that raises loses no note. Only for a
        ``KeyboardInterrupt``: it is the one error whose line reads the notes
        (m2 §11.11 E6). Nothing is kept on ``self``, no other lock is taken
        and nothing is written (FM-70). The read is inside its own ``try``
        whose ``finally`` is ``close()``: a second Ctrl-C in the read loses the
        note, never the release.
        """
        tracked: tuple[str, ...] = ()
        try:
            try:
                if isinstance(exc, KeyboardInterrupt):
                    tracked = self._executor.moving()
            finally:
                self.close()
        finally:
            _note_still_moving(exc, tracked)

    def _stop_if_moving(self) -> bool:
        """For ``close()``: stop every stage if anything still moves; whether it did.

        A failed stop is logged, never raised: the devices are unloaded
        anyway, and a stop that did not take is a finding for the log. Every
        stop is sent before any line, the stops' own included (FM-62).

        The line says what each stop did, never "stopped" by default (#206,
        FM-117): a stage that refused its stop runs to its target. Unloading
        does not wait for it: Ctrl-C must let smc exit, and the stand finishes
        the move on its own (m2 §11.5).
        """
        moving = self._executor.moving()
        if not moving:
            return False
        stops = self._executor.hold_log(self._stop_stages)
        outcome: list[str] = []
        if stops.done:
            outcome.append(f"stopped: {', '.join(stops.done)}")
        if stops.refused:
            outcome.append(
                f"refused, as the profile declares ([safety] stop_refused_by), so "
                f"a move under way runs to its target: {', '.join(stops.refused)}"
            )
        if stops.failed:
            outcome.append(f"not stopped: {len(stops.failed)} failed")
        # Logged after the stops were sent (FM-62).
        log.warning(
            "close: %s still moving; %s",
            ", ".join(moving),
            # A stand with no stage and no autofocus has nothing to stop.
            "; ".join(outcome) or "nothing to stop",
        )
        for failure in stops.failed:
            log.error("close: the stop failed for %s", failure)
        return True

    def _halt_then_stop_stages(self) -> _Stops:
        """Halt, then stop every stage: ``stop()`` runs both inside ``hold_log``.

        The halt is inside the hold too, so its line also waits for the last
        stop (§13, FM-62).
        """
        self._executor.halt()
        return self._stop_stages()

    def _stop_stages(self) -> _Stops:
        """Switch the autofocus off, stop its offset device, then each stage; what each did.

        The autofocus first (m2 §3.11): PFS still driving Z could override
        the Z stop with its next correction. Its offset device next: a move
        of it that ``moving()`` reports would otherwise hold the lock until
        its timeout (the review of #140). An interrupt (a second Ctrl-C)
        during one stop does not skip the next: it is re-raised once every
        one has had its stop. The lookup is inside the same guard, since it
        builds a capability nobody used yet. A refusal the profile declares
        is collected apart from the failures (m2 §11.5).
        """
        stops = _Stops()
        interrupted: BaseException | None = None
        for capability, role in _STOPPED:
            try:
                done = self._stop_one(capability, role)
            except StopRefusedError as exc:
                stops.refused_roles.append(role)
                # Once each, in order of first appearance: Z's stop reaches
                # the offset again through its link, and `refused` also names
                # the offset device's own (m2 §11.11 E1).
                for name in exc.refused:
                    if name not in stops.refused:
                        stops.refused.append(name)
            except Exception as exc:
                label = self.roles.get(role)
                kind = role.value if capability is None else capability.__name__
                stops.failed.append(f"{kind}{f' {label!r}' if label else ''} ({exc!r})")
            except BaseException as exc:
                interrupted = interrupted or exc
            else:
                if done is not None:
                    stops.done.append(done)
        try:
            if interrupted is not None:
                raise interrupted
            return stops
        finally:
            # Caught in this frame: exception -> traceback -> this frame -> this
            # local is a cycle that keeps the core until the cyclic collector
            # (#148, FM-92).
            del interrupted

    def _stop_one(self, capability: type | None, role: Role) -> str | None:
        """One entry of ``_STOPPED``: the autofocus switched off, a stage or the offset device stopped.

        The offset device is stopped by its role, whether or not the
        autofocus was built or overridden: its own stop, keyed by its label,
        is the one that cancels a move of it under way. Returns what was done
        (``autofocus PFS off``, or the motion's name), ``None`` when the stand
        has nothing in that role.
        """
        label = self.roles.get(role)
        if capability is None:
            if label is None:
                return None
            motion = autofocus_offset_motion(
                self.core,
                label,
                stop_refused=role.value in self._safety.stop_refused_by,
            )
            self._executor.stop(motion)
            return motion.name
        found = self._lookup(capability)
        if found is None:
            return None
        if capability is Autofocus:
            cast("Autofocus", found).disengage()
            return f"autofocus {label} off" if label else "autofocus off"
        cast("XYStage | ZStage", found).stop()
        name = _STOP_NAMES[role]
        return f"{name} {label}" if label else name


def _owns(lock: threading.RLock) -> bool:
    """Whether the calling thread holds ``lock`` (``RLock._is_owned``, as ``Condition`` uses)."""
    is_owned = getattr(lock, "_is_owned", None)
    return bool(is_owned()) if is_owned is not None else False


def _owned(owner: weakref.ref[Microscope], asked_by: str) -> Microscope:
    """The facade a capability looks its siblings up through; ``HardwareError`` once it is gone.

    ``None`` from those lookups means "this stand has no autofocus" or "no
    focus drive", so a facade that no longer exists must not read as that: a Z
    stage would then move with PFS locked and leave it off (FM-12), and a
    locked ``focus_by_um`` would skip the Z soft-limit check. It raises, and
    the Z stage asks first, before anything is sent. Called under the cache
    lock and from a Ctrl-C handler (FM-70): it takes no lock and does no I/O.

    A Z move that is under way when another thread drops the last reference
    to the facade reaches the relock with the owner gone and raises there,
    PFS off. That is not a supported way to hold a stand.
    """
    microscope = owner()
    if microscope is None:
        raise HardwareError(
            f"{asked_by} belongs to a Microscope that no longer exists, and looks up "
            f"its sibling capabilities (the Z interlock, the focus drive) through "
            f"it; keep the Microscope alive for as long as its capabilities are in use"
        )
    return microscope


def autofocus_known(state: MicroscopeState) -> bool:
    """Whether the state answers "is the autofocus on, and locked?"; ``False`` when a read it needs failed.

    ``engaged`` is always needed, ``locked`` only when it is engaged: an autofocus
    that reads off needs no lock. A caller that must decide (is it off? did the
    read fail?) asks this and the fields, never the words of
    :func:`describe_autofocus`, so rewording them cannot flip a decision (FM-155).
    """
    engaged = state.autofocus_engaged
    return engaged is not None and (not engaged or state.autofocus_locked is not None)


def describe_autofocus(state: MicroscopeState) -> str:
    """The status line's autofocus part; ``autofocus ?`` when :func:`autofocus_known` is false."""
    if not autofocus_known(state):
        return "autofocus ?"
    if not state.autofocus_engaged:
        return "autofocus off"
    return "autofocus locked" if state.autofocus_locked else "autofocus on, not locked"


def _read(
    name: str,
    read: Callable[[], R],
    errors: list[str],
    failed: dict[str, str],
    *,
    key: str | None = None,
) -> R | None:
    """``read()``, or ``None`` with ``"<name>: <error>"`` added to ``errors``.

    ``failed`` is filled for ``Microscope._log_failed_reads``: the line of the
    failure under ``key`` (the name, unless a sibling read shares it), as text,
    never the error: a record that keeps the error keeps its traceback (FM-92).
    The line is not written here: a read that keeps failing would be written on
    every call.
    """
    try:
        return read()
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        errors.append(f"{name}: {detail}")
        failed[key or name] = f"state: {name} read failed ({detail})"
        return None
