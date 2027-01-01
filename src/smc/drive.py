"""The drive actions, written once for the command line and the page (m5 §6.1, ADR-0006).

Principle 5 of ADR-0006: nothing exists only in the UI. ``smc stage jog`` and
the page's ``→`` are the same call, so each action is here, and both the CLI
and the plate page's controller call it. Each one is ``require`` and **one**
capability call, through the facade's guards (the jog limit, the Z↔autofocus
interlock, the turret's confirmation, dry run); nothing here adds or skips a
guard, and the stand is reached only through ``smc.hardware``. One exception: a
turn given a ceiling may add one move of Z down to it, where the profile puts
the new objective's glass plane under the registration's focus (m2 §15.2 D7);
downward only, so always away from the sample.

Every text is read back from the stand after the call, never built from what was
asked (FM-155, FM-167): a turret that stops short of its label, an autofocus that
does not lock and a light whose readback disagrees say so, with ``reached`` false.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from smc.hardware.capabilities import (
    XY,
    Autofocus,
    Condenser,
    LightSource,
    ObjectiveTurret,
    XYStage,
    ZStage,
)
from smc.hardware.errors import (
    AutofocusUnsupportedError,
    HardwareError,
    MicroscopeHaltedError,
    MotionStoppedError,
    TurnZNotRestoredError,
)
from smc.hardware.microscope import (
    CAPABILITY_ROLES,
    autofocus_known,
    describe_autofocus,
)
from smc.hardware.safety import SEGMENT_END_TOLERANCE_UM, ZFrame
from smc.recipes.needs import StandSide

if TYPE_CHECKING:
    from smc.hardware.microscope import Microscope
    from smc.hardware.profile import Profile
    from smc.plugins.objectives import TurnCeiling

__all__ = [
    "ENGAGE_ONE_SHOT",
    "ONE_SHOT_AUTOFOCUS",
    "AutofocusReading",
    "DriveResult",
    "disengage_autofocus",
    "engage_autofocus",
    "jog_xy",
    "jog_z",
    "move_xy",
    "move_z",
    "offset_at_its_floor",
    "read_autofocus",
    "read_autofocus_offset",
    "read_in_range",
    "recipe_stand_side",
    "set_autofocus_offset",
    "set_condenser",
    "set_objective",
    "switch_light",
    "um_text",
    "xy_text",
    "z_frame_text",
    "z_text",
]

logger = logging.getLogger("smc.drive")

#: Why there is nothing to switch on, on an autofocus that holds focus one shot at
#: a time (DF2, ``Autofocus.can_engage()`` ``False``, m4 §11.9 D4): the reason the
#: page gives for its disabled *Autofocus on*, and the first words of the CLI's.
ONE_SHOT_AUTOFOCUS = (
    "the autofocus holds focus one shot at a time, so there is nothing to switch on"
)

#: What ``smc autofocus engage`` says on such a stand, and what the page's outcome
#: carries after ``autofocus engage: `` when a click gets past the disabled button.
#: At most 200 characters: the recipe's timeline cuts a long text (FM-205), and a
#: test holds it. It says what to use instead, since smc has no command for the
#: one shot yet (#559).
ENGAGE_ONE_SHOT = (
    f"{ONE_SHOT_AUTOFOCUS}; nothing was sent. smc has no command for its one shot "
    f"yet: focus with smc z move, or by hand"
)

#: What a switch-off says in dry run: the facade sends it all the same (design §13),
#: and the operator must not believe the stand was left as it was.
_OFF_IN_DRY_RUN = " (dry run: switching off is sent all the same)"

#: How far Z must differ across a turn before the text says the stand moved it.
#: Chosen: the read noise at rest is 0.04 µm and the corrections measured are
#: 8.7 µm (Ti2-E session 2, m2 §8.11 D7).
_Z_MOVED_UM = 0.5


@dataclass(frozen=True, slots=True)
class DriveResult:
    """What a drive action did, as the stand reads now.

    ``reached`` is ``False`` when the call returned but the stand is not where it
    was asked to be: the command prints ``text`` as an error and exits 1, the page
    shows it as the outcome.
    """

    text: str
    reached: bool = True


@dataclass(frozen=True, slots=True)
class AutofocusReading:
    """What one read of the autofocus says, and what a decision may be made from.

    ``engaged`` is the state's field (``None`` when the read failed) and ``known``
    is ``autofocus_known`` of the same state; ``text`` is for the operator and is
    never compared (FM-155).
    """

    text: str
    engaged: bool | None
    known: bool


def um_text(value: float) -> str:
    """Two decimals; a stage that reads ``-0.0`` at the origin shows ``0.00``."""
    text = f"{value:.2f}"
    return "0.00" if text == "-0.00" else text


def xy_text(position: XY) -> str:
    """``XY (x, y) µm``, as ``smc stage`` prints it."""
    return f"XY ({um_text(position.x_um)}, {um_text(position.y_um)}) µm"


def z_text(z_um: float) -> str:
    """``Z z µm``, as ``smc z`` prints it."""
    return f"Z {um_text(z_um)} µm"


def _cause(frame: ZFrame) -> str:
    """Why the frame is in doubt, on one line, without a vendor's stack.

    The cause of a frame that could not be read holds the exception's text, and
    .NET's may put each inner exception after `` ---> `` and then the stack: in
    the middle of a line, it would push Z off the console (FM-98).
    """
    first = next((line for line in frame.cause.splitlines() if line.strip()), "")
    return first.split(" ---> ")[0].strip()


def z_frame_text(z_um: float, frame: ZFrame | None) -> str:
    """``smc z get``'s line: Z, its frame and the stand's own display (m4 §15.2 D7).

    The display reads ``Z - origin`` (#1036), so the operator can compare it
    with the touch screen; a stand whose focus declares no frame prints
    ``z_text`` unchanged. In doubt the line names the cause (m4 §15.4 D14): a
    frame that could not be read is not put right by the turn the advice asks for.
    """
    if frame is None:
        return z_text(z_um)
    display = (
        "not read"
        if frame.origin_um is None
        else f"{um_text(z_um - frame.origin_um)} µm"
    )
    if frame.absolute:
        return f"Z {um_text(z_um)} µm, absolute; the stand's display: {display}"
    advice = f" {frame.advice}" if frame.advice else ""
    return (
        f"Z {um_text(z_um)} µm, frame in doubt ({_cause(frame)}); the stand's display: "
        f"{display}. "
        f"Absolute Z moves are refused.{advice}"
    )


def jog_xy(
    microscope: Microscope, dx_um: float, dy_um: float, *, force: bool = False
) -> DriveResult:
    """Move the XY stage by ``(dx_um, dy_um)``; the position it returns, or what dry run would do.

    Raises:
        CapabilityMissingError: The stand has no XY stage.
        SafetyRefusedError: The jog exceeds ``max_jog_um`` (unless ``force``) or
            leaves the soft limits.
        MicroscopeHaltedError: The stand is halted.
    """
    stage = microscope.require(XYStage)
    landed = stage.move_by_um(dx_um, dy_um, force=force)
    return _moved(
        microscope, xy_text(landed), lambda: xy_text(stage.position_um()), "stage"
    )


def move_xy(microscope: Microscope, x_um: float, y_um: float) -> DriveResult:
    """Move the XY stage to ``(x_um, y_um)``; the position it returns, or what dry run would do.

    ``smc stage move``'s call (#295). Only the profile's soft limits apply: an
    absolute target has no jog limit to refuse, and the page has no such control
    (its own absolute move is ``goto-well``).

    Raises:
        CapabilityMissingError: The stand has no XY stage.
        SafetyRefusedError: The target is outside the soft limits.
        MicroscopeHaltedError: The stand is halted.
    """
    stage = microscope.require(XYStage)
    landed = stage.move_to_um(x_um, y_um)
    return _moved(
        microscope, xy_text(landed), lambda: xy_text(stage.position_um()), "stage"
    )


def jog_z(microscope: Microscope, dz_um: float, *, force: bool = False) -> DriveResult:
    """Move the focus drive by ``dz_um``; the interlock suspends and relocks an engaged autofocus (FM-12).

    The text says so when the drive's end read lies more than 1 µm from where
    the jog should have put it (m2 §16 D5): the drive's own read before the
    jog plus ``dz_um``, none when that read failed or read no number (m2 §16.7
    D15).

    Raises:
        CapabilityMissingError: The stand has no focus drive.
        SafetyRefusedError: The jog exceeds ``max_z_jog_um`` (unless ``force``) or
            leaves the soft limits.
        MicroscopeHaltedError: The stand is halted.
    """
    drive = microscope.require(ZStage)
    # The layer's target is not exposed (m2 §16 D5): it is the drive's own read
    # before the jog plus the jog, read outside the move's lock section. A dry run
    # moves nothing and has no end read to compare.
    before = None if microscope.dry_run else _read_z(drive)
    landed = drive.move_by_um(dz_um, force=force)
    target = None if before is None else before + dz_um
    return _moved(
        microscope,
        _landed_text(landed, target, dry_run=microscope.dry_run),
        lambda: z_text(drive.position_um()),
        "drive",
    )


def move_z(microscope: Microscope, z_um: float) -> DriveResult:
    """Move the focus drive to ``z_um``; the position it returns, or what dry run would do.

    ``smc z move``'s call (#295); the interlock and the soft limits are the
    facade's, as for a jog.

    Raises:
        CapabilityMissingError: The stand has no focus drive.
        SafetyRefusedError: The target is outside the soft limits.
        MicroscopeHaltedError: The stand is halted.
    """
    drive = microscope.require(ZStage)
    landed = drive.move_to_um(z_um)
    return _moved(
        microscope,
        _landed_text(landed, float(z_um), dry_run=microscope.dry_run),
        lambda: z_text(drive.position_um()),
        "drive",
    )


def _landed_text(landed: float, target: float | None, *, dry_run: bool) -> str:
    """``Z z µm``, with where it lies when it is more than 1 µm from the target (m2 §16 D5).

    The layer's WARNING reaches the console only; the page shows this text, so
    an end read that lay 8 µm off at Ti2-E session 8 is said here too, with the
    advice to read Z again, since whether the drive or the read is off is not
    known. Not in dry run (the result is the target), and not when the target
    is unknown (a jog whose first read failed). A read that is no number counts
    as off: it compares false against every bound (FM-104).
    """
    if dry_run or target is None:
        return z_text(landed)
    distance = abs(landed - target)
    if distance <= SEGMENT_END_TOLERANCE_UM:
        return z_text(landed)
    return (
        f"{z_text(landed)}, {um_text(distance)} µm from the {um_text(target)} µm "
        f"asked: read Z again before relying on it (m2 §16)"
    )


def _moved(
    microscope: Microscope, landed: str, here: Callable[[], str], mover: str
) -> DriveResult:
    """The text of the four moves (``jog_*``, ``move_*``): where it landed, or what dry run would do.

    In dry run the move returned the target it would command, so the drive or the
    stage (``mover``) is read again, through ``here``, to show that it did not move;
    outside dry run nothing is read twice.
    """
    if microscope.dry_run:
        return DriveResult(
            f"[dry-run] would move to {landed}; the {mover} is at {here()}"
        )
    return DriveResult(landed)


def _read_z(zstage: ZStage) -> float | None:
    """Z now, or ``None`` when the read fails or reads no number: a turn that was sent is not undone by it.

    A read that is not finite is no read (FM-104, m2 §16.7 D15): a NaN
    taken as the jog's start gave it a target that compares false against
    every bound, and ``nan µm`` in the text of a turn that said Z was read.
    The turret's own WARNING has the cause, and nothing here keeps the
    exception (FM-98).
    """
    try:
        z_um = float(zstage.position_um())
    except HardwareError:
        return None
    return z_um if math.isfinite(z_um) else None


def _z_clause(before: float | None, after: float | None) -> str:
    """What the text says about Z across a turn: a move, nothing, or that it was not read."""
    if before is None or after is None:
        return "; Z could not be read around the turn"
    if abs(after - before) > _Z_MOVED_UM:
        return (
            f"; the stand moved Z from {um_text(before)} to {um_text(after)} µm "
            f"({after - before:+.2f} µm)"
        )
    return ""


@dataclass(frozen=True, slots=True)
class _OffsetRead:
    """One read of the autofocus offset: its value, or why there is none.

    ``cause`` is the failure's text on one line, kept as text and never as the
    exception (FM-98); the layer logs nothing for this read, so the text is the
    only place the cause reaches the operator (FM-170).
    """

    value: float | None
    cause: str = ""


def _read_offset(autofocus: Autofocus) -> _OffsetRead:
    """The offset now, or why it could not be read: a turn that was sent is not undone by it.

    Only ``HardwareError`` counts as a failed read, as in ``_read_z``. An empty
    message falls back to the class name, so the clause never ends in ``()``.
    """
    try:
        return _OffsetRead(float(autofocus.offset_native()))
    except HardwareError as exc:
        return _OffsetRead(None, " ".join(str(exc).split()) or type(exc).__name__)


def _offset_clause(
    autofocus: Autofocus, before: _OffsetRead, after: _OffsetRead
) -> str:
    """What the text says about the offset across a turn: a change, nothing, or why it was not read.

    The offset is in the device's own units and is compared exactly: no
    tolerance can be given without a measurement, and a device that holds an
    offset reads it back identically (m2 §8.11 D8). It says what was read, not
    why: that the value is the stand's for this objective is an inference.
    When both reads failed the first cause is the one named.
    """
    if before.value is None or after.value is None:
        cause = before.cause if before.value is None else after.cause
        return f"; the autofocus offset could not be read around the turn ({cause})"
    # ``nan != nan``: two reads of the same unreadable number are no change.
    same = before.value == after.value or (
        math.isnan(before.value) and math.isnan(after.value)
    )
    if same:
        return ""
    return (
        f"; the autofocus offset went from {before.value:g} to "
        f"{_offset_text(autofocus, after.value)}"
    )


def set_objective(
    microscope: Microscope,
    label: str,
    *,
    confirm: bool,
    ceiling: TurnCeiling | None = None,
) -> DriveResult:
    """Turn the turret to ``label``; the label it reads afterwards (FM-14, FM-125).

    The facade checks the confirmation first, then the label, so a refused turn
    sends nothing. Z and the autofocus offset are read before the turn, as
    reads, and again after it (the turret waits until Z is still): the Ti2-E
    moves Z during a turn and puts an offset of its own in place, so the text
    says what the stand did to them (m2 §8.11 D7, D8). A stand with no focus
    drive or no autofocus, and a dry run, say nothing about Z or the offset.
    On a stand whose profile maps objectives to condenser positions, the turn
    sets the condenser (m2 §14.5) and the text says where it is; a condenser
    that does not read the position the objective takes is ``reached=False``
    (m2 §14.2 D6).

    Where the profile sets ``[safety] turret_turn_z_um``, the layer lowers Z
    for the turn and brings it back by the stand's own step (m2 §15.5); the
    text says so, from ``turn_z_for`` of the Z read before, so the two never
    disagree. A move back that did not run is ``reached=False`` with the
    layer's own words. With ``ceiling`` (the page's, from the run document's
    registration, m2 §15.7), a new objective that reads the label asked and
    stands above it is moved down to it, once. While the frame of Z is in doubt
    the ceiling is not compared (it was recorded in the absolute frame), no Z is
    sent, and the turn, which is the way out of the doubt, is made and is
    ``reached=False``, in dry run too and when Z could not be read (m4 §15.4
    D13). Z is read in dry run too when a height or a ceiling is in play (a
    read), so that the dry-run text names the heights.

    Raises:
        CapabilityMissingError: The stand has no objective turret.
        SafetyRefusedError: ``confirm`` is false while the profile requires it.
        ValueError: ``label`` is not one of the turret's labels.
        MicroscopeHaltedError: The stand is halted.
    """
    turret = microscope.require(ObjectiveTurret)
    safety = microscope.profile.safety
    focus = microscope.get(ZStage)
    zstage = None if microscope.dry_run else focus
    autofocus = None if microscope.dry_run else microscope.get(Autofocus)
    # The condenser that follows the objective (m2 §14.8); none, or a profile
    # with no map, and the text is what it was before.
    condenser = (
        microscope.get(Condenser)
        if microscope.profile.condenser.for_objective
        else None
    )
    in_play = safety.turret_turn_z_um is not None or ceiling is not None
    # A turn to the objective in place sends nothing: no lowering, no ceiling.
    already = in_play and turret.current() == label
    read_before = zstage is not None or (focus is not None and in_play)
    z_before = _read_z(focus) if read_before and focus is not None else None
    # (Z before, the height) when the layer will lower Z for this turn.
    lowered: tuple[float, float] | None = None
    if z_before is not None and math.isfinite(z_before) and not already:
        height = safety.turn_z_for(z_before)
        lowered = None if height is None else (z_before, height)
    capped = (
        ceiling
        if ceiling is not None
        and not already
        and safety.z_away_from_sample == "decreasing"
        else None
    )
    offset_before = None if autofocus is None else _read_offset(autofocus)
    not_restored = _turn(turret, label, confirm=confirm)
    if not_restored is not None:
        # The operator is told to focus up: the offset the stand put in place
        # matters then as on any turn (m2 §8.11 D8).
        if autofocus is not None and offset_before is not None:
            not_restored += _offset_clause(
                autofocus, offset_before, _read_offset(autofocus)
            )
        return DriveResult(not_restored, reached=False)
    current = turret.current()
    # After the turn, once, and only for a ceiling that would be compared.
    frame = None if capped is None else microscope.z_frame()
    if microscope.dry_run:
        return DriveResult(
            _dry_turn_text(
                label,
                current,
                condenser,
                lowered=lowered,
                ceiling=capped,
                frame=frame,
            ),
            reached=frame is None or frame.absolute,
        )
    z_mid = None if zstage is None else _read_z(zstage)
    if z_mid is not None and not math.isfinite(z_mid):
        # NaN compares false both ways (FM-104): read as a number, it would send
        # the ceiling's move from a Z nobody knows, possibly a rise.
        z_mid = None
    reached = True
    if zstage is None:
        clauses = ""
    elif lowered is not None:
        clauses = _lowered_clause(*lowered, z_mid, brought=current == label)
    else:
        clauses = _z_clause(z_before, z_mid)
    if zstage is not None and ceiling is not None and current == label and not already:
        clause, reached = _ceiling_clause(
            zstage,
            ceiling,
            label,
            z_mid,
            decreasing=capped is not None,
            frame=frame,
        )
        clauses += clause
    if autofocus is not None and offset_before is not None:
        clauses += _offset_clause(autofocus, offset_before, _read_offset(autofocus))
    followed = True
    if condenser is not None:
        clause, followed = _condenser_clause(condenser, current)
        clauses += clause
    if current != label:
        return DriveResult(
            f"objective {current!r}, although {label!r} was asked{clauses}",
            reached=False,
        )
    return DriveResult(f"objective {current!r}{clauses}", reached=followed and reached)


def _turn(turret: ObjectiveTurret, label: str, *, confirm: bool) -> str | None:
    """Turn; ``None``, or the layer's text when Z was not brought back (m2 §15.7).

    ``TurnZNotRestoredError`` is the one exception caught: the turret turned and
    Z is low, away from the sample, which is a result that is not reached, not a
    failure of the action. Its text is kept without the role's prefix, and the
    exception is not (FM-98). Every other exception passes.
    """
    try:
        turret.select(label, confirm=confirm)
    except TurnZNotRestoredError as exc:
        return str(exc).removeprefix("objective_turret: ")
    return None


def _lowered_clause(
    z_before: float, height: float, z_mid: float | None, *, brought: bool
) -> str:
    """What the text says of Z after a turn that lowered it (m2 §15.7)."""
    if z_mid is None:
        return "; Z could not be read around the turn"
    if not brought:
        # The layer leaves Z low when the turret reads another label (m2 §15.5
        # step 5): "came back" would contradict it (FM-155).
        return (
            f"; Z went down to {um_text(height)} µm for the turn and was not brought "
            f"back: it reads {um_text(z_mid)} µm"
        )
    return (
        f"; Z went down to {um_text(height)} µm for the turn and came back by the "
        f"stand's own step: from {um_text(z_before)} to {um_text(z_mid)} µm "
        f"({z_mid - z_before:+.2f} µm)"
    )


def _under(ceiling: TurnCeiling) -> str:
    """The words that name the ceiling in a turn's text."""
    return f"the registration's focus under {ceiling.objective!r}"


def _in_doubt_clause(ceiling: TurnCeiling, frame: ZFrame | None) -> str | None:
    """Why the ceiling is not compared while the frame of Z is in doubt; ``None``: it may be.

    The registration's focus was recorded in the absolute frame, 6 mm from the
    one the Zeiss reads after a power-on: compared, Z read "at or under" it and
    the cap was skipped without a word (m4 §15.4 D13, FM-361).
    """
    if frame is None or frame.absolute:
        return None
    return (
        f"; not checked against {_under(ceiling)}: the frame of Z is in doubt "
        f"({_cause(frame)})"
    )


def _ceiling_clause(
    zstage: ZStage,
    ceiling: TurnCeiling,
    label: str,
    z_mid: float | None,
    *,
    decreasing: bool,
    frame: ZFrame | None,
) -> tuple[str, bool]:
    """Cap the new objective at the registration's focus (m2 §15.2 D7); the clause and ``reached``.

    Downward only, so always away from the sample: the move runs only when the
    profile says Z falls away from it and Z reads above the ceiling. A move
    that fails leaves the objective where ``scan`` would refuse its plane, so
    the turn is not reached; a halt or a stop passes unchanged (FM-64), and the
    cause is kept as text (FM-98). ``frame`` is the frame ``z_mid`` was read in:
    in doubt, nothing is compared or sent, whether or not Z was read, and the turn
    is not reached (m4 §15.4 D13). In a frame that can be compared, a Z that could
    not be read leaves the turn reached: the check that matters runs later (m2
    §15.10).
    """
    under = _under(ceiling)
    if not decreasing:
        return (
            "; not checked against the registration's focus: [safety] "
            'z_away_from_sample is not "decreasing"',
            True,
        )
    in_doubt = _in_doubt_clause(ceiling, frame)
    if in_doubt is not None:
        return in_doubt, False
    if z_mid is None:
        return f"; not checked against {under}: Z could not be read", True
    if z_mid <= ceiling.z_um:
        return f"; at or under {under} ({um_text(ceiling.z_um)} µm)", True
    cause: str | None = None
    try:
        landed = float(zstage.move_to_um(ceiling.z_um, keep_autofocus=False))
    except (MicroscopeHaltedError, MotionStoppedError):
        raise
    except HardwareError as exc:
        cause = " ".join(str(exc).split()) or type(exc).__name__
    if cause is not None:
        return (
            f"; not lowered to {under} ({um_text(ceiling.z_um)} µm): {cause}",
            False,
        )
    return (
        f"; then down to {um_text(landed)} µm, {under}: the profile's [focus_plane] "
        f"puts the glass plane under {label!r} under it",
        True,
    )


def _read_condenser(condenser: Condenser) -> _TextRead:
    """The condenser's label now, or why it could not be read; the read fails no turn.

    Only ``HardwareError`` counts as a failed read, as in ``_read_z``; the cause
    is kept as text, never the exception (FM-98).
    """
    try:
        return _TextRead(condenser.current())
    except HardwareError as exc:
        return _TextRead(None, " ".join(str(exc).split()) or type(exc).__name__)


@dataclass(frozen=True, slots=True)
class _TextRead:
    """One read of a label: its value, or why there is none (as ``_OffsetRead``)."""

    value: str | None
    cause: str = ""


def _condenser_clause(condenser: Condenser, objective: str) -> tuple[str, bool]:
    """What a turn's text says of the condenser, and whether it is where it follows.

    The position compared is the profile's for the objective read back, never
    the one asked (m2 §14.2 D6): the condenser follows what is in the light
    path. A condenser that reads another position makes the turn not reached,
    whatever the objective did (FM-155).
    """
    read = _read_condenser(condenser)
    if read.value is None:
        return f"; the condenser could not be read ({read.cause})", True
    wanted = condenser.for_objective(objective)
    if wanted is None:
        return (
            f"; the condenser is at {read.value!r} (the profile names no position "
            f"for this objective)",
            True,
        )
    if read.value != wanted:
        return (
            f"; the condenser reads {read.value!r}, although {wanted!r} follows "
            f"this objective",
            False,
        )
    return f"; the condenser is at {read.value!r}", True


def _dry_turn_text(
    label: str,
    current: str,
    condenser: Condenser | None,
    *,
    lowered: tuple[float, float] | None = None,
    ceiling: TurnCeiling | None = None,
    frame: ZFrame | None = None,
) -> str:
    """What a turn in dry run would do: the turret's words, and the condenser's when it follows.

    ``lowered`` is ``(z_before, height)`` when the layer would lower Z for the
    turn, and ``ceiling`` the registration's focus the drive would cap the new
    objective at (m2 §15.7); each adds its words to the turn's. While ``frame`` is
    in doubt the ceiling's words are that it is not compared, as after a real turn.
    They come after the condenser's words, so that ``and set the condenser to`` is
    not read as part of the cause (m4 §15.4).
    """
    if lowered is None:
        turn = f"[dry-run] would turn to {label!r}"
    else:
        z_before, height = lowered
        turn = (
            f"[dry-run] would lower Z from {um_text(z_before)} to {um_text(height)} "
            f"µm, turn to {label!r} and bring Z back by the stand's own step"
        )
    in_doubt = None if ceiling is None else _in_doubt_clause(ceiling, frame)
    if ceiling is not None and in_doubt is None:
        turn += f", no higher than {um_text(ceiling.z_um)} µm ({_under(ceiling)})"
    wanted = None if condenser is None else condenser.for_objective(label)
    if condenser is None or wanted is None:
        return f"{turn}{in_doubt or ''}; the turret is at {current!r}"
    read = _read_condenser(condenser)
    where = (
        f"the condenser at {read.value!r}"
        if read.value is not None
        else f"the condenser could not be read ({read.cause})"
    )
    return (
        f"{turn} and set the condenser to {wanted!r}{in_doubt or ''}; the turret is "
        f"at {current!r}, {where}"
    )


def set_condenser(microscope: Microscope, label: str) -> DriveResult:
    """Turn the condenser to ``label``; the label it reads afterwards (m2 §14.8).

    No confirmation: the condenser's turret turns inside its housing, above the
    plate, and moves no Z (m2 §14.2 D4). When the objective can be read and the
    profile names another position for it, the text says so: the next turn of
    the objective sets that position again.

    Raises:
        CapabilityMissingError: The stand has no condenser.
        ValueError: ``label`` is not one of the condenser's labels.
        MicroscopeHaltedError: The stand is halted.
    """
    condenser = microscope.require(Condenser)
    condenser.select(label)
    current = condenser.current()
    clause = _profile_position_clause(microscope, condenser, label)
    if microscope.dry_run:
        return DriveResult(
            f"[dry-run] would set the condenser to {label!r}; it is at "
            f"{current!r}{clause}"
        )
    if current != label:
        return DriveResult(
            f"condenser {current!r}, although {label!r} was asked{clause}",
            reached=False,
        )
    return DriveResult(f"condenser {current!r}{clause}")


def _profile_position_clause(
    microscope: Microscope, condenser: Condenser, label: str
) -> str:
    """``; the profile's position for objective 'O' is 'W'`` when it is not ``label``.

    An objective that cannot be read, or a stand with none, drops the clause:
    the set was made, and a read that only informs it fails nothing.
    """
    turret = microscope.get(ObjectiveTurret)
    if turret is None:
        return ""
    try:
        objective = turret.current()
    except HardwareError:
        return ""
    wanted = condenser.for_objective(objective)
    if wanted is None or wanted == label:
        return ""
    return f"; the profile's position for objective {objective!r} is {wanted!r}"


def read_autofocus(microscope: Microscope) -> AutofocusReading:
    """One fresh read of the autofocus: its words, and the fields a decision is made from.

    ``state()`` keeps a failed read as an error and the words say only ``autofocus
    ?``: when the state is not ``known`` the causes follow in brackets, once each and
    each on one line (a driver's message may span several, and an outcome is one
    line, FM-98), so the operator gets a finding and not a question mark (CLAUDE.md:
    failures are findings). A caller decides from ``engaged`` and ``known``, never
    from ``text`` (FM-155).
    """
    state = microscope.state()
    known = autofocus_known(state)
    text = describe_autofocus(state)
    if not known:
        causes = [
            " ".join(error.split())
            for error in state.errors
            if error.startswith("autofocus:")
        ]
        if causes:
            text += f" ({'; '.join(dict.fromkeys(causes))})"
    return AutofocusReading(text, state.autofocus_engaged, known)


def recipe_stand_side(profile: Profile, stand: Microscope | None) -> StandSide:
    """The facts a recipe's needs read, from the profile and the stand (m5 §35 D3, timelapse §4.5 D61).

    The worker builds the same value from its facts (``RecipeFacts.stand_side``); the tool
    and ``smc recipes check`` build it here, so that the three judge one value with
    ``smc.recipes.needs.lacks``. The autofocus is read through its capability,
    ``can_engage()``, a constant that reads no device (m4 §11.9, ADR-0003), so that this is
    safe at every tick of the page (FM-145); a stand with no autofocus, or none open, cannot
    engage. ``stand`` ``None`` is a closed stand: only the profile's needs are judged then, and
    no place found is known (timelapse §4.5 D57).
    """
    autofocus = None if stand is None else stand.get(Autofocus)
    return StandSide(
        connected=stand is not None,
        map_objective=profile.recipe.map_label,
        scan_objective=profile.recipe.scan_objective,
        holder_centre_um=(
            profile.holder.fixed_centre_um if stand is None else stand.plate_centre_um
        ),
        autofocus_can_engage=autofocus is not None and autofocus.can_engage(),
        xy_restarts=profile.holder.xy_restarts_at_power_on,
    )


def read_in_range(microscope: Microscope) -> str:
    """One read of whether the autofocus's reference is in range: ``in range: yes|no``, ``""``, or ``in range: ? (cause)``.

    Session 5's F13 read ``in range: no`` only after a failed engage. With the
    autofocus off, this read is what tells a reference out of reach from a wait
    that was too short (m2 §12.13). ``""`` is for a stand whose profile names no
    in-range property: ``is_in_range()`` is ``None`` there and nothing is said, so
    today's output stays as it is. A failed read is a ``?`` with its cause on one
    line, never an exception: the state of the autofocus is read by the caller and
    is the answer, this clause is a finding about it (FM-170). Only
    ``HardwareError`` counts as a failed read; anything else is a bug and
    propagates.

    Raises:
        CapabilityMissingError: The stand has no autofocus.
    """
    autofocus = microscope.require(Autofocus)
    try:
        in_range = autofocus.is_in_range()
    except HardwareError as exc:
        # An empty message falls back to the class name alone, so the clause
        # never ends in ``: )``.
        cause = " ".join(str(exc).split())
        named = f"{type(exc).__name__}: {cause}" if cause else type(exc).__name__
        return f"in range: ? ({named})"
    if in_range is None:
        return ""
    return "in range: yes" if in_range else "in range: no"


def engage_autofocus(
    microscope: Microscope,
    timeout_s: float | None = None,
    *,
    first_lock: bool = True,
) -> DriveResult:
    """Engage the autofocus and wait for the lock; ``reached`` only when it locked.

    ``timeout_s`` is how long to wait for this engage; ``None``: the profile's
    lock timeout. ``first_lock`` goes to ``Autofocus.engage`` as it is:
    ``False`` only repeats a lock the operator made (m2 §12.15 D27), as the recipe's
    map step does. The capability checks it before anything is sent. A lock logs,
    at INFO, how long the whole call took (settling included), so a probe can tell
    "the wait was too short" from "no lock"; the outcome text does not carry it,
    and a dry run, where ``True`` is the commanded outcome and not a lock, logs
    nothing.

    An autofocus that cannot engage (``can_engage()`` ``False``: DF2 holds focus
    one shot at a time) is refused first, before ``timeout_s`` is looked at and in
    a dry run too: it is a constant of the autofocus, and what it would answer to
    ``engage()`` is never worth a call that drives Z on the other kind (m4 §11.9).

    Raises:
        CapabilityMissingError: The stand has no autofocus.
        AutofocusUnsupportedError: The autofocus holds focus one shot at a time
            (``ENGAGE_ONE_SHOT``); nothing was sent.
        ValueError: ``timeout_s`` is out of the capability's bounds (finite, in
            (0, 600] s, above ``settle_s``); nothing was sent.
        SafetyRefusedError: The stand engages only at an offset seen locked with
            this objective, and none was; or, with ``first_lock=False``, the
            offset is at its floor. Neither in a dry run with ``first_lock=False``
            and the autofocus off (m2 §12.15 D35).
        MicroscopeHaltedError: The stand is halted.
    """
    autofocus = microscope.require(Autofocus)
    if not autofocus.can_engage():
        raise AutofocusUnsupportedError(ENGAGE_ONE_SHOT)
    started = time.monotonic()
    locked = autofocus.engage(timeout_s=timeout_s, first_lock=first_lock)
    if microscope.dry_run:
        return DriveResult(
            f"[dry-run] would engage the autofocus; {read_autofocus(microscope).text}"
        )
    if locked:
        logger.info(
            "autofocus engage: locked and settled in %.1f s",
            time.monotonic() - started,
        )
        return DriveResult("autofocus locked")
    # ``False`` means off by the capability's contract, but a search left running
    # drives Z: what the stand reads is said, never what the contract promises
    # (FM-155).
    now = read_autofocus(microscope)
    if now.engaged is False:
        return DriveResult("autofocus did not lock; it is off", reached=False)
    return DriveResult(f"autofocus did not lock; {now.text}", reached=False)


def disengage_autofocus(microscope: Microscope) -> DriveResult:
    """Switch the autofocus off: never refused, and sent in dry run too; what the stand reads after.

    Raises:
        CapabilityMissingError: The stand has no autofocus.
    """
    microscope.require(Autofocus).disengage()
    now = read_autofocus(microscope)
    # Switching off is sent in dry run, so what the stand reads after it is a
    # readback in both modes, and an autofocus still on is not reached in either.
    reached = now.engaged is False
    if microscope.dry_run:
        return DriveResult(now.text + _OFF_IN_DRY_RUN, reached=reached)
    return DriveResult(now.text, reached=reached)


def _offset_text(autofocus: Autofocus, value: float) -> str:
    """``5000 PFSOffset units``: the offset in its own units, never converted."""
    return f"{value:g} {autofocus.offset_unit() or 'device units'}"


def _outside_clause(
    value: float, limits: tuple[float, float], *, declared: bool
) -> str:
    """What the text says of an offset outside the soft limits; nothing for one inside or not finite.

    The limits bound smc's writes and never the stand's (a turn restores an
    offset, the knob under lock moves it), so a value outside them is the
    stand's own, and the text says so (m2 §12.10.6). The bounds themselves are
    inside, and a value that is not finite lies on no side. Above, a declared
    stand adds what that means there: an engage needs an offset read locked
    with this objective, and the stand's own button drives Z to the plane the
    offset names. Below, only the first clause: what a value under the floor
    means on the stand is not known (#364), so the text claims what is certain.
    """
    if not math.isfinite(value):
        return ""
    if value < limits[0]:
        return ": below them; smc would not set an offset there"
    if value > limits[1]:
        text = ": above them; smc would not set an offset there"
        if declared:
            text += (
                ", and here it engages only at an offset it has read locked with this "
                "objective (m2 §12.2 D1), and the stand's own button would drive Z to "
                "the plane this offset names (m2 §12.1)"
            )
        return text
    return ""


# What the floor read back off itself says of its cause, after the side (m2 §12.12
# D16): one readback cannot tell a device that rounds from one that ignored the
# write, since the device's step is not known, so both are named, the one the
# profile can fix first.
_FLOOR_NOT_HELD = (
    "; either this device does not hold the floor as written (set the floor, [safety] "
    "autofocus_offset_soft_limits, to a value it holds) or it did not take the write "
    "(read the offset again and check the stand) (m2 §12.12 D16)"
)


def read_autofocus_offset(microscope: Microscope) -> DriveResult:
    """The autofocus offset and its soft limits, whose lower bound is a first lock's floor (m2 §12.10).

    Reads only: ``smc autofocus offset`` with no option. An offset outside the
    soft limits is said to be, with what that means on this stand; the read
    still worked, so ``reached`` stays true.

    Raises:
        CapabilityMissingError: The stand has no autofocus.
    """
    autofocus = microscope.require(Autofocus)
    value = autofocus.offset_native()
    here = _offset_text(autofocus, value)
    limits = autofocus.offset_limits_native()
    if limits is None:
        return DriveResult(
            f"offset {here}, no soft limits in the profile (no floor: no first lock)"
        )
    outside = _outside_clause(
        value,
        limits,
        declared=microscope.profile.autofocus.engage_drives_z_to_offset,
    )
    return DriveResult(
        f"offset {here}, soft limits [{limits[0]:g}, {limits[1]:g}]{outside}"
    )


def offset_at_its_floor(microscope: Microscope) -> bool:
    """Whether ``engage(first_lock=False)`` would refuse the offset in place for its floor (m2 §12.15.5 D40).

    ``True`` on a stand that declares ``engage_drives_z_to_offset``, has offset soft
    limits, and whose offset reads at or below the lower one; ``False`` otherwise, and
    with no autofocus. Reads only. The recipe's focus question asks it while the operator
    is still at the cells: the layer's own refusal comes at the map, after the
    registration, and stays the guard (m2 §12.15 D27).

    Raises:
        HardwareError: The offset could not be read, or read as no number (FM-104): that
            is not an offset above the floor, and the caller says it is unknown.
    """
    if not microscope.profile.autofocus.engage_drives_z_to_offset:
        return False
    autofocus = microscope.get(Autofocus)
    if autofocus is None:
        return False
    limits = autofocus.offset_limits_native()
    if limits is None:
        return False
    offset = autofocus.offset_native()
    if not math.isfinite(offset):
        raise HardwareError(
            f"the autofocus offset reads {offset:g}, which is no number"
        )
    return offset <= limits[0]


def set_autofocus_offset(microscope: Microscope, value: float | None) -> DriveResult:
    """Set the autofocus offset; ``None``: the floor, the lower bound of the offset's soft limits.

    Step 2 of a first lock from below (m2 §12.10 D7): with the autofocus off the
    write moves no Z. One mutating call (m5 §6.1): the soft limits and the
    offset are reads. The text is the readback, and one that differs from the
    value asked says so with ``reached`` false (FM-155): the Ti2-E holds whole
    units, so 7927.5 honestly reads 7927. On a stand that declares
    ``engage_drives_z_to_offset``, the floor read back on either side of
    itself also says so, with both causes: a device that does not hold the
    floor as written, or one that did not take the write. A first lock's trip
    sends the operator here ("set the offset to its floor"), and a floor the
    device does not hold would land at the same offset again (m2 §12.12 D16,
    #487). Off a declared stand no first lock is taken, the floor has no such
    role, and the text is the readback's; ``--to`` and a readback that is not
    finite get no clause either.

    Raises:
        CapabilityMissingError: The stand has no autofocus.
        SafetyRefusedError: Outside the offset's soft limits; or, on a stand that
            declares ``engage_drives_z_to_offset``, the autofocus is on and not
            locked with a factor (m2 §12.10 D6).
        MicroscopeHaltedError: The stand is halted.
    """
    autofocus = microscope.require(Autofocus)
    floor_asked = value is None
    if value is None:
        limits = autofocus.offset_limits_native()
        if limits is None:
            return DriveResult(
                "no floor: [safety] autofocus_offset_soft_limits is not set (m2 "
                "§12.10)",
                reached=False,
            )
        value = limits[0]
    landed = autofocus.set_offset_native(value)
    if microscope.dry_run:
        return DriveResult(
            f"[dry-run] would set the offset to {_offset_text(autofocus, value)}; it "
            f"is at {_offset_text(autofocus, autofocus.offset_native())}"
        )
    if landed != value:
        text = f"offset {_offset_text(autofocus, landed)}, although {value:g} was asked"
        if (
            floor_asked
            and math.isfinite(landed)
            and microscope.profile.autofocus.engage_drives_z_to_offset
        ):
            # On a declared stand the floor is where a first lock starts, and the
            # advice of an engage (D14: "set the offset to its floor") sends the
            # operator back here: a floor the device does not hold lands at the
            # same offset again, and nothing else says so (m2 §12.12 D16). A
            # readback that is not finite lies on no side, so it gets no clause.
            if landed > value:
                text += ": above the floor, where engage() takes no first lock"
            else:
                text += (
                    ": below the floor, so setting the floor again may change nothing"
                )
            text += _FLOOR_NOT_HELD
        return DriveResult(text, reached=False)
    return DriveResult(f"offset {_offset_text(autofocus, landed)}")


def switch_light(microscope: Microscope, on: bool) -> DriveResult:
    """Switch the light source on or off; what it reads after the call (FM-47).

    Off is never refused and is sent in dry run; on, in dry run, is not sent.

    Off also closes every shutter a snap may open besides the light source (m4
    §14.3 D5): the Zeiss gate lights the TL shutter, which the ``light_source``
    role does not name, and *Light off* left it open. The text then says
    ``closed too: <names>``, and a shutter that did not close is said and makes
    ``reached`` false. A stand with no such shutter gets the text it always had.

    **An off that raises still closes the gate's shutters** (m4 §14.3 D5, the
    fix round of #1013): the Zeiss's Colibri is the light source *and* a Python
    shutter, and an LED that does not switch off raises here, which left the TL
    shutter that a failed ``BF`` snap had opened open. The gate's shutters are
    then closed with no ``besides`` (the light source's own shutter close is a
    second way to cut its light), a device that does not close is one WARNING,
    and the original error is raised unchanged, so that the page's and the
    CLI's texts on that path are what they were.

    Raises:
        CapabilityMissingError: The stand has no light source.
        HardwareError: The light source has no on/off that smc knows (a
            ``State`` device); the message says to use its shutter.
        MicroscopeHaltedError: ``on`` while the stand is halted.
    """
    light = microscope.require(LightSource)
    if on:
        light.set_on(True)
        now = _light_word(light.is_on())
    else:
        try:
            light.set_on(False)
            now = _light_word(light.is_on())
        except Exception:
            _close_gate_shutters_after_a_failed_off(microscope)
            raise
    if on and microscope.dry_run:
        return DriveResult(f"[dry-run] would switch the light on; it is {now}")
    asked = "on" if on else "off"
    reached = now == asked
    text = f"light {now}" if reached else f"light {now}, although {asked} was sent"
    if not on:
        # After the light source's own off, which stays first (D5). The role is the
        # one the LightSource capability is built on, from the facade's own table:
        # this module imports nothing of `smc.hardware.roles`.
        (light_role,) = CAPABILITY_ROLES[LightSource]
        gate = microscope.close_gate_shutters(besides=light_role)
        if gate.closed:
            text += f"; closed too: {', '.join(gate.closed)}"
        for name, cause in gate.failed:
            text += f"; {name} did not close ({cause}): the light may still be on"
            reached = False
    if microscope.dry_run:
        return DriveResult(text + _OFF_IN_DRY_RUN, reached=reached)
    return DriveResult(text, reached=reached)


def _close_gate_shutters_after_a_failed_off(microscope: Microscope) -> None:
    """Close every shutter a snap may open, no ``besides``, after the light source's off raised; never raises an ``Exception``.

    The caller re-raises the light source's own error, which is the outcome: what
    this finds goes to the log (a WARNING per device that did not close, and one
    for a list of devices that could not be read), since the operator is told the
    off failed and the stand's own software is the next place to look. An error
    of this close itself must not replace the one being raised, hence the
    catch; a ``KeyboardInterrupt`` is not caught.
    """
    try:
        gate = microscope.close_gate_shutters()
    except Exception as exc:
        logger.warning(
            "light off: the light source's off failed, and the gate's shutters "
            "could not be closed either (%s: %s)",
            type(exc).__name__,
            " ".join(str(exc).split()),
        )
        return
    for name, cause in gate.failed:
        logger.warning(
            "light off: the light source's off failed, and %s did not close (%s): "
            "the light may still be on",
            name,
            cause,
        )


def _light_word(on: bool | None) -> str:
    """``on``, ``off`` or ``?`` (``None``: no switch that smc knows)."""
    if on is None:
        return "?"
    return "on" if on else "off"
