"""The plate in another objective's frame (m3 §18; the offsets are m2 §13).

A plate registered with the 4x or the 10x is scanned with the 40x, and two
objectives do not centre the same feature at the same stage position. The
offsets between them are the profile's, handed out by
``ObjectiveTurret.offset()``; this module moves a registered plate from the
frame of the objective it was registered with to the frame of the objective
that uses it. Only XY moves: the layer applies no Z offset (m2 §13.2).

What it decides, because a stage will visit the positions it hands out:

* **Unknown moves unshifted and says so** (the rules of ``plate_for_objective``).
  An objective that was not recorded, an offset that was not measured and a
  stand with no turret each give the registration's own plate and a line for
  ``assumed``; none gives a shift of zero as if it had been measured.
* **The same objective is the same frame**, with no line and no question put
  to the profile: nothing is shifted that need not be.
* **A translated plate is validated, never copied.** It is built once by
  ``PlateResult.model_validate``, so a shift that would put A1 at ``nan`` is
  refused as any other plate is; ``model_copy`` would skip that.
* **An empty turret position is no objective** (FM-125): ``""`` is refused by
  ``objective_for``, in every stage that asks which objective is in use.
* **A Z is compared with, never moved to** (``start_plane``, m3 §29). The layer
  applies no Z offset; where the profile says an objective's glass plane lies
  under another's focus, a start Z above the Z the registration ran at is flagged,
  by its sign only. A plate moved into another objective's frame carries no Z
  (FM-216).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from smc.plugins.errors import PluginRunError
from smc.plugins.slots import PlateResult

if TYPE_CHECKING:
    import logging
    from collections.abc import Mapping

    from smc.hardware.capabilities import ObjectiveOffset, ObjectiveTurret

__all__ = [
    "PlateInFrame",
    "StartPlane",
    "TurnCeiling",
    "log_frame",
    "objective_for",
    "objective_shift_um",
    "plate_for_objective",
    "shift_between",
    "start_plane",
    "start_plane_on_map",
    "turn_ceiling",
]


def objective_for(
    stage: str, requested: str | None, turret: ObjectiveTurret | None
) -> tuple[str | None, bool]:
    """The objective a stage works with, and whether it is the one in place.

    Without a turret the objective is unknown (``None``) and the camera's size is
    the only one there is, so it counts as in place. An objective that is asked
    for and cannot be checked (no turret) is refused: a plan for an objective
    that may not be there is the plan this stage exists not to make. So is a
    turret at an empty position, whose label is ``""`` (the protocol lists empty
    positions): that is no objective, and taking it for one would plan with the
    camera's size for an "objective" that does not exist. A turret that cannot be
    read raises its own error, which is not caught: it is not "no objective"
    (FM-19).

    Raises:
        PluginRunError: The turret is at an empty position, the stand has no
            turret and an objective was asked for, or the objective asked for is
            not on the turret.
    """
    if requested is None:
        if turret is None:
            return None, True
        current = turret.current()
        if not current:
            raise PluginRunError(
                stage,
                "no objective is in place: the turret is at an empty position; "
                "turn it to an objective, or give objective to plan for one",
            )
        return current, True
    if turret is None:
        raise PluginRunError(
            stage,
            "the stand has no turret, so objective cannot be checked; leave it unset",
        )
    known = [label for label in turret.labels() if label]
    if requested not in known:
        raise PluginRunError(
            stage, f"objective {requested!r} is not on the turret: {', '.join(known)}"
        )
    return requested, requested == turret.current()


def objective_shift_um(
    origin: ObjectiveOffset, target: ObjectiveOffset
) -> tuple[float, float] | None:
    """What to add to a position found with ``origin`` to have it with ``target``, in µm.

    ``target.xy_um - origin.xy_um`` per axis (m2 §13.2: ``p_O = p_reference +
    offset(O)``). ``None`` when either offset is not measured, or when the two
    were measured from different references, which say nothing about each other.
    """
    if origin.xy_um is None or target.xy_um is None:
        return None
    if origin.reference != target.reference:
        return None
    return (target.xy_um[0] - origin.xy_um[0], target.xy_um[1] - origin.xy_um[1])


@dataclass(frozen=True, slots=True)
class PlateInFrame:
    """A plate in the frame of the objective in use: the plate, the shift applied and what it assumed.

    ``plate`` is the registration's own when ``shift_um`` is ``(0.0, 0.0)`` (the
    same objective) or ``None`` (nothing could be applied), and a translated
    copy otherwise. ``assumed`` is empty when the frame is known, and one line
    when it is not: the caller adds it to its own ``assumed``.
    """

    plate: PlateResult
    #: The objective in use, as the caller gave it.
    objective: str | None
    shift_um: tuple[float, float] | None
    assumed: tuple[str, ...]


def plate_for_objective(
    plate: PlateResult, objective: str | None, turret: ObjectiveTurret | None
) -> PlateInFrame:
    """``plate`` as ``objective`` sees it, by the offsets the turret hands out.

    In this order:

    1. ``objective`` is the plate's own (both unknown included): the plate itself,
       no shift, no line.
    2. The plate does not record its objective: the plate itself, unshifted.
    3. The objective in use is unknown: the plate itself, unshifted.
    4. There is no turret, or the offset between the two is not measured: the plate
       itself, unshifted.
    5. Otherwise the plate translated: A1 and every reference move by the shift, the
       rotation and everything else stay, and the plate's objective becomes
       ``objective``.

    Rules 2 to 4 say so in ``assumed``: the positions are the registration's, not
    corrected. The caller logs that line as a WARNING (``log_frame``).

    Raises:
        pydantic.ValidationError: The translated plate is refused by validation
            (a shift that makes a position not finite).
    """
    if objective == plate.objective:
        return PlateInFrame(plate, objective, (0.0, 0.0), ())
    if plate.objective is None:
        return PlateInFrame(
            plate,
            objective,
            None,
            (
                "the plate does not record the objective it was registered with: no "
                f"offset between objectives is applied for {objective}",
            ),
        )
    if objective is None:
        return PlateInFrame(
            plate,
            None,
            None,
            (
                "the objective in use is unknown: the plate's positions are "
                f"{plate.objective}'s, and no offset between objectives is applied",
            ),
        )
    shift = (
        None
        if turret is None
        else objective_shift_um(
            turret.offset(plate.objective), turret.offset(objective)
        )
    )
    if shift is None:
        return PlateInFrame(
            plate,
            objective,
            None,
            (
                f"the offset between {plate.objective} and {objective} is not "
                "measured (the profile's [objectives]): the positions are "
                f"{plate.objective}'s, not corrected",
            ),
        )
    return PlateInFrame(_translated(plate, objective, shift), objective, shift, ())


def shift_between(
    origin: str | None, target: str | None, turret: ObjectiveTurret | None
) -> tuple[tuple[float, float] | None, str | None]:
    """What to add to positions found with ``origin`` to have them with ``target``, and why not.

    The rules of ``plate_for_objective``, for positions rather than a plate: a
    selection's stops were placed in the frame of its scan's objective, and the
    plan that visits them is for another one (m3 §28.4). In this order:

    1. ``origin == target`` (both unknown included): ``(0.0, 0.0)``, no line.
    2. ``origin`` is unknown: no shift, and the line that says so.
    3. ``target`` is unknown: no shift, and the line.
    4. No turret, or the offset between the two is not measured: no shift, and
       the line.
    5. Otherwise the measured shift, ``target`` minus ``origin``, with no line.

    Unknown is never a shift of zero: the caller adds ``(0.0, 0.0)`` when it
    goes on without one, and its ``assumed`` carries the line, so the positions
    are read as uncorrected.
    """
    if origin == target:
        return (0.0, 0.0), None
    if origin is None:
        return None, (
            "the selection's scan did not record its objective: no offset between "
            f"objectives is applied for {target}"
        )
    if target is None:
        return None, (
            f"the objective in use is unknown: the selection's positions are "
            f"{origin}'s, and no offset between objectives is applied"
        )
    shift = (
        None
        if turret is None
        else objective_shift_um(turret.offset(origin), turret.offset(target))
    )
    if shift is None:
        return None, (
            f"the offset between {origin} and {target} is not measured (the "
            f"profile's [objectives]): the selection's positions are {origin}'s, "
            "not corrected"
        )
    return shift, None


def _translated(
    plate: PlateResult, objective: str, shift_um: tuple[float, float]
) -> PlateResult:
    """``plate`` moved by ``shift_um``: A1 and every reference; the rotation is a plate's, not an objective's.

    The shift is a translation, the same for every position on the stage (m2
    §13.2), so moving A1 moves every well centre and every wall by exactly the
    shift. It is built through ``model_validate``, which ``model_copy`` is not.
    """
    dx_um, dy_um = shift_um
    dump = plate.model_dump()
    dump["a1_center_xy_um"] = (
        plate.a1_center_xy_um[0] + dx_um,
        plate.a1_center_xy_um[1] + dy_um,
    )
    dump["refs"] = [
        {**ref, "x_um": ref["x_um"] + dx_um, "y_um": ref["y_um"] + dy_um}
        for ref in dump["refs"]
    ]
    dump["objective"] = objective
    # The Z was read under the registration's objective, and the plate is labelled
    # with the other one now: the plate would carry a focus it was never read at
    # (FM-216). Z is compared with, never moved to (m2 §13.2), so none is carried.
    dump["focus_z_um"] = None
    return PlateResult.model_validate(dump)


def log_frame(
    logger: logging.Logger,
    plate: PlateResult,
    frame: PlateInFrame,
    turret: ObjectiveTurret | None,
) -> None:
    """Say what ``plate_for_objective`` did: its line as a WARNING, a measured shift as INFO.

    A line in ``assumed`` is read in the run document afterwards; the operator
    at the console reads the log, and an unshifted move is the one to see. The
    INFO line names the shift and when each offset was measured, so that a
    position that is off can be traced to the numbers it came from.
    """
    for line in frame.assumed:
        logger.warning(line)
    if frame.plate is plate or turret is None or frame.shift_um is None:
        return
    # Only a translated plate gets here, so both objectives are known.
    assert plate.objective is not None
    assert frame.objective is not None
    logger.info(
        "the plate registered with %s is moved into the frame of %s by (%+.2f, "
        "%+.2f) µm; offsets measured: %s %s, %s %s",
        plate.objective,
        frame.objective,
        frame.shift_um[0] + 0.0,
        frame.shift_um[1] + 0.0,
        plate.objective,
        turret.offset(plate.objective).measured or "(the reference)",
        frame.objective,
        turret.offset(frame.objective).measured or "(the reference)",
    )


@dataclass(frozen=True)
class StartPlane:
    """A start Z compared with the Z the registration ran at (m3 §29.5).

    ``why_not`` is ``None`` exactly when the two were compared; then ``reference``
    and ``reference_z_um`` are set. When it is set, they say what is known: the
    objective the profile puts ``objective``'s glass plane under (``None`` when it
    names none), and never a Z.
    """

    #: The objective in place.
    objective: str
    #: Z read before anything moved.
    z_um: float
    #: The objective under whose focus the profile puts ``objective``'s glass plane.
    reference: str | None
    #: The Z compared with, read under ``reference`` (the Z plate-walls ran at, or
    #: the focus map's in the operator's well); ``None``: not compared.
    reference_z_um: float | None
    #: Why it was not compared; ``None`` exactly when it was.
    why_not: str | None
    #: The words for the reference Z in the two compared texts: the plate's Z by
    #: default (m3 §29.5), the focus map's Z in the operator's well for a ``map``
    #: scan (m3 §29.11), so that one class writes both and §29.5's texts stay as
    #: they were, byte for byte.
    against: str = "the Z plate-walls ran at"

    @property
    def above(self) -> bool:
        """Compared, and the start lies above the registration's focus: the plane to refuse.

        The margin is 0 (m3 §29.2 D4): the nearest good 40x plane lay about 20 µm
        under the 10x's focus and the wrong one 18 to 27 µm above it, so 0 lies
        between them. Strictly above: an equal Z passes. The floats are compared as
        read, with no rounding.
        """
        return (
            self.why_not is None
            and self.reference_z_um is not None
            and self.z_um > self.reference_z_um
        )

    def text(self) -> str:
        """The line for ``assumed``, the log and a refusal: what was compared, or why not.

        A pass says what was *not* measured: that the plane is the glass's first
        sharp plane. The difference is written to one decimal and the Zs to two.
        """
        if self.why_not is not None:
            return (
                "the start plane was not checked against the registration's focus: "
                f"{self.why_not}"
            )
        assert self.reference is not None
        assert self.reference_z_um is not None
        if self.above:
            return (
                f"the start Z {self.z_um:.2f} µm lies "
                f"{self.z_um - self.reference_z_um:.1f} µm above {self.against} "
                f"under {self.reference} ({self.reference_z_um:.2f} µm), and "
                f"the profile's [focus_plane] puts the glass plane under "
                f"{self.objective} under that focus: this is probably a plane above "
                "the glass (#731)"
            )
        # `+ 0.0`: an equal Z gives -0.0, which `:.1f` would write as `-0.0`.
        under_um = -(self.z_um - self.reference_z_um) + 0.0
        return (
            f"the start Z {self.z_um:.2f} µm lies {under_um:.1f} µm under "
            f"{self.against} under {self.reference} "
            f"({self.reference_z_um:.2f} µm), as the profile's [focus_plane] has "
            f"the glass plane under {self.objective}; whether it is the glass's "
            "first sharp plane was not measured"
        )


def start_plane(
    under_focus_of: Mapping[str, str],
    plate: PlateResult,
    objective: str,
    z_um: float,
) -> StartPlane | None:
    """``z_um`` against the Z the plate's registration ran at, where the profile says to compare.

    Pure: a plate and numbers in, no capability (m3 §29.5). ``None`` when
    ``under_focus_of`` is empty (the stand is not asked: no check and no line) or
    the plate is registered under ``objective`` itself (one objective: nothing to
    compare). Otherwise a ``StartPlane``, whose ``why_not`` is the first of, in
    this order:

    1. ``objective`` is not a key of ``under_focus_of``;
    2. the plate was not registered under the key's value;
    3. the plate records no Z (``plate-walls`` records one; no other method does).

    A plate under another objective than the profile names is never compared, even
    when it has a Z: that Z was read in another objective's focus, not the one the
    relation is about.

    Raises:
        ValueError: ``z_um`` is not finite, so that no comparison can silently be
            false for ``nan`` (FM-104).
    """
    if not under_focus_of or plate.objective == objective:
        return None
    if not math.isfinite(z_um):
        raise ValueError(f"Z {z_um} µm is not a number")
    reference = under_focus_of.get(objective)
    if reference is None:
        return StartPlane(
            objective,
            z_um,
            None,
            None,
            "the profile's [focus_plane] does not say under which objective's focus "
            f"the glass plane under {objective} lies",
        )
    if plate.objective != reference:
        registered = (
            plate.objective if plate.objective is not None else "no named objective"
        )
        return StartPlane(
            objective,
            z_um,
            reference,
            None,
            f"the plate was registered under {registered}, and the profile's "
            f"[focus_plane] puts the glass plane under {objective} under "
            f"{reference}'s focus",
        )
    if plate.focus_z_um is None:
        why = (
            "plate-walls recorded no Z for it (an smc before #731, a Z it could not "
            "read, or an autofocus it switched off)"
            if plate.method == "wall-images"
            else f"a registration by {plate.method} records no Z"
        )
        return StartPlane(objective, z_um, reference, None, why)
    return StartPlane(objective, z_um, reference, plate.focus_z_um, None)


def start_plane_on_map(
    under_focus_of: Mapping[str, str],
    map_objective: str | None,
    objective: str,
    z_um: float,
    map_z_um: float,
    well: str,
) -> StartPlane | None:
    """``z_um`` against the focus map's Z in the operator's well, for a ``map`` scan (m3 §29.11).

    The recipe locks the autofocus at the registration's objective before its map,
    so ``plate-walls`` records no Z and the plate has nothing to compare with. The
    map is the better reference anyway: its locked frames are the 10x's focus in
    each well, where the plate's Z is one read in the registration's last well, and
    the bottom differs by up to 31 µm between the wells of one plate (D6, FM-215).
    Only the sign is checked, by the same profile relation as ``start_plane``: the
    difference itself is never carried (FM-207).

    ``None`` when ``under_focus_of`` is empty (the stand is not asked) or the map was
    scanned under ``objective`` itself. Otherwise a ``StartPlane`` whose ``why_not``
    is the first of: ``objective`` is not a key; the map was not scanned under the
    key's value. Else the compared one, its reference named for the map's Z in
    ``well``.

    Raises:
        ValueError: ``z_um`` or ``map_z_um`` is not finite, so that no comparison can
            silently be false for ``nan`` (FM-104).
    """
    if not under_focus_of or map_objective == objective:
        return None
    for value in (z_um, map_z_um):
        if not math.isfinite(value):
            raise ValueError(f"Z {value} µm is not a number")
    reference = under_focus_of.get(objective)
    if reference is None:
        return StartPlane(
            objective,
            z_um,
            None,
            None,
            "the profile's [focus_plane] does not say under which objective's focus "
            f"the glass plane under {objective} lies",
        )
    if map_objective != reference:
        scanned = map_objective if map_objective is not None else "no named objective"
        return StartPlane(
            objective,
            z_um,
            reference,
            None,
            f"the focus map was scanned under {scanned}, and the profile's "
            f"[focus_plane] puts the glass plane under {objective} under "
            f"{reference}'s focus",
        )
    return StartPlane(
        objective,
        z_um,
        reference,
        map_z_um,
        None,
        against=f"the focus map's Z here in {well}",
    )


@dataclass(frozen=True)
class TurnCeiling:
    """The highest Z a turn may leave ``objective``'s new objective at (m2 §15.6).

    A fact of its sign only: the 40x's plane of cells lay 23 to 130 µm under the
    10x's focus at every visit (FM-207), so the registration's focus bounds it,
    and no target is computed from it.
    """

    #: The Z plate-walls ran at.
    z_um: float
    #: The plate's objective, under whose focus that Z was read.
    objective: str


def turn_ceiling(
    under_focus_of: Mapping[str, str], plate: PlateResult | None, objective: str
) -> TurnCeiling | None:
    """The registration's focus, where the profile puts ``objective``'s glass plane under it.

    Pure, beside ``start_plane`` (m3 §29.5), with the same relation: the ceiling
    applies to an objective whose ``[focus_plane]`` reference is the plate's
    objective, never to the plate's own objective (a turn back to the 10x is not
    capped). ``None`` when there is no plate, the profile names no reference for
    ``objective`` or another one, or the plate records no finite Z. It never
    raises: a turn without a ceiling is the turn of before.
    """
    if plate is None or plate.objective is None:
        return None
    if under_focus_of.get(objective) != plate.objective:
        return None
    z_um = plate.focus_z_um
    if z_um is None or not math.isfinite(z_um):
        return None
    return TurnCeiling(z_um, plate.objective)
