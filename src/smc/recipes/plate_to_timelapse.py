"""The second recipe: from the plate to a tracked time-lapse (timelapse §4, #861, ADR-0013).

The skeleton of the Zeiss tool of #848, run on the demo stand before any part of it is made
good: the plate is registered and its wells scanned at the map objective, the operator marks
the objects to follow by a click on each well's mosaic (#990), and the marks start the
``timelapse`` plugin (#989), which takes a Z-stack per channel at each mark at each time point,
writes LiLiTTool's layout and follows each mark with a tracker.

**Version 1** is eleven steps and four operator answers: the plate and the wells, the focus at
the map objective and the plane of a second well (the last two are the shared steps' asks), and
the marks. Seven of the steps are ``PLATE_TO_NIS``'s own objects, taken by key (D29): the turn to the map
objective, the focus there and its lock, the calibration of the map objective, the registration
objective's turn and calibration, the plate registered, and the map. What this recipe owns, and
why those two are not shared:

* ``stand`` and ``plate-on``: ``PLATE_TO_NIS``'s need a **scan objective** and the first ask names
  the turn to it (FM-14). This recipe never turns to the scan objective (D4: the skeleton's
  time-lapse runs at the map objective, with no offset between objectives), so its first ask names
  only the turns it makes and its stand needs only the map objective.
* ``marks``: the one question of the recipe's end. The operator ticks the objects to image (version
  3: the proposed ones, and the ones a click added); the step closes when a mark is ticked.
* ``timelapse``: the map objective's camera calibration into the run document, unless it holds
  one already (D32), then the plugin with the marks as its positions (D31). Everything else the
  plugin takes (channels, the stack, the time points, the interval, the tracker) is the stand's
  ``[suggest.timelapse]``.

**Version 2** (timelapse §4.3, #1067) is thirteen steps and runs on a stand whose autofocus does
not hold focus (Definite Focus 2 focuses one shot at a time, and a stand may have none): the two
shared steps that lock the autofocus, ``focus-map`` and ``map``, are skipped there (``SKIP_LOCK``),
and two of the recipe's own take their place. At ``focus-eye`` the operator focuses by eye in the
first well, with no lock; at ``map-eye`` the wells are scanned at the map objective with the
autofocus off, at that focus (D37). The recipe calls no autofocus of its own at the Zeiss, not one
shot (D37). Where the autofocus holds focus, ``focus-eye`` and ``map-eye`` are the ones skipped
(``SKIP_EYE``) and the steps, turns and asks are version 1's, in the same order; the capability
chooses the path, ``Autofocus.can_engage()`` and never a vendor (D38).

**Version 3** (timelapse §4.4, #1068) is fourteen steps: ``proposals`` runs between ``map`` (or
``map-eye``) and ``marks``. The ``well-objects`` plugin finds the objects on each scanned well's
stitched picture and the session writes them as marks, **unticked** (D47); ``marks`` becomes the
review where the operator visits each (Next and Previous), ticks the ones to image and corrects
the proposal by a click, and the time-lapse's positions are the **ticked** marks in the order the
sheet shows, ``ordered_marks`` (D51). No detector of embryos exists (#864): the proposal is the
existing ``dark-objects`` detection called by its name, and the click remains the way where it
finds nothing. A version 2 timeline is another recipe's (D42's rule).

**Version 4** (timelapse §4.5, #1153) is fifteen steps: at a stand whose XY restarts at each
power-on (``[holder] xy_restarts_at_power_on``, the Zeiss) no file can say where the plate is, so
at ``find-plate`` the operator brings the first clicked well under the objective and smc reads
where the plate lies (D55, D58). A well misnamed by a row or a column would register with no
residual, a whole pitch off, so there ``register`` closes only on wells of the plate's four edges
(D59), and a place found before the stand was connected again is not used (``place_is_lost``,
D60). On every other stand ``find-plate`` is skipped (``SKIP_FIND``) and the rest is version 3's.

**A stand whose Z is in doubt** (timelapse §4.9, #1233: the Zeiss before its first objective
turn after a power-on) takes no absolute Z, so no stack. The recipe says it at the plate's
question (``z_first``), where nothing would be done twice, refuses the marks' answer
(``Z_NOT_SET``) and, for a document answered before, the time-lapse itself; and a time-lapse that
took no image ends ``failed`` with ``NO_IMAGE_TAKEN`` for a headline, never ``done``.

A dry run ends after the map: it takes no frame, so no mosaic and no mark exist to follow (D14).
Pure: nothing here runs, moves or reads a file. The plugin's names are strings, never an import
(a recipe imports no backend of ``smc.hardware`` and no plugin).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Final

from pydantic import ValidationError

from smc.plugins.slots import (
    NOTHING_IMAGED,
    CameraCalibration,
    PlateResult,
    TimelapseResult,
    visits_problem_head,
)
from smc.plugins.slots.plate import holder_estimate, normalise_well, well_geometry
from smc.recipes.needs import MAP_OBJECTIVE, PLATE_PLACE
from smc.recipes.plate_to_nis import (
    ASK_PLATE_ON,
    NO_PLATE,
    NO_WELLS,
    PLATE_TO_NIS,
    map_turns,
)
from smc.recipes.shape import (
    MARKS_ASK,
    AskTemplate,
    Connect,
    GoTo,
    PlacePlate,
    Recipe,
    RecipeFacts,
    Run,
    Step,
    Turn,
    next_position,
    parts_ask,
)
from smc.run import RecipeTimeline, RunDocument, StageStatus, ordered_marks

__all__ = [
    "ASK_FIND_PLATE",
    "ASK_FOCUS_EYE",
    "ASK_MARKS",
    "EYE_STEPS",
    "FIND_PLATE",
    "FOCUS_NOT_AT_THE_MAP",
    "MAP_EYE_AGAIN",
    "NOT_AT_THE_MAP",
    "NO_IMAGE_TAKEN",
    "NO_MAP_OBJECTIVE",
    "NO_TICK",
    "PLACE_LOST",
    "PLATE_NOT_AT_THE_MAP",
    "PLATE_TO_TIMELAPSE",
    "PROPOSALS_AGAIN",
    "ROOT_COMPANION",
    "SHARED_STEPS",
    "SKIP_CALIBRATION",
    "SKIP_EYE",
    "SKIP_FIND",
    "SKIP_LOCK",
    "Z_BEFORE_THE_PLATE",
    "Z_NOT_SET",
    "edges_missed",
    "place_is_lost",
    "plate_centre_shown",
    "question_well",
    "timelapse_companion",
    "timelapse_ended_title",
    "timelapse_notes",
    "tracker_line",
]

#: The marks question (D30, D49): the tool draws its ``marks`` screen for the key ``MARKS_ASK``,
#: and says these words above the picture, as a card (m5 §30.15 D101). The objects found are
#: circled on each well's mosaic and shown as cards in the left column (timelapse §4.6 D71); on
#: a well where nothing was found the card does not promise circles.
ASK_MARKS: Final = AskTemplate(
    "Choose the objects to image",
    (
        "the objects found, if any, are circled on each well's mosaic, each with a card",
        "Next and Previous take the stage to each in turn; tick the ones to image",
        "a click on the mosaic adds an object, a click on a circle removes it",
    ),
)
#: Why ``marks`` is not closed, and why the time-lapse has nothing to visit (D49: a mark that is
#: not ticked is not imaged).
NO_TICK: Final = "tick at least one object to image"
#: Why ``proposals`` is not closed in a real run when its record is usable (D49): the objects the
#: plugin found were not written as marks (the document could not be written at the run's end),
#: so the next click, *Try again* on the tool, runs the plugin again.
PROPOSALS_AGAIN: Final = "the objects found were not written as marks: press Try again"
#: The ``stand`` step's refusal when the profile names no map objective: the scan objective is
#: this recipe's no concern, but a profile names the two together (``RecipeSection``).
NO_MAP_OBJECTIVE: Final = (
    "the profile names no [recipe] map_objective: an expert adds it to the profile"
)
#: The time-lapse's refusal when the turret was left at another objective than the one the marks
#: were made at (D4: no turn): the positions are the map objective's frames', and the files'
#: pixel size and the tracker's calibration are its own. ``{now}`` and ``{map}`` are labels.
NOT_AT_THE_MAP: Final = (
    "the turret reads {now}, not {map}, where the objects were marked: an expert turns it "
    "back on the bench, then press Try again"
)
#: Why ``camera-calibration`` runs nothing: the run document holds the map objective's already,
#: as the registration at the map objective left it (D32). ``{map}`` is the label.
SKIP_CALIBRATION: Final = (
    "the run document already holds the camera calibration of {map}"
)

#: Why ``focus-map`` and ``map`` end ``done`` with nothing run at a stand whose autofocus does not
#: hold focus (D38, #1067): their ``Engage`` would be refused, and the wells are scanned at the
#: operator's focus instead (``focus-eye``, ``map-eye``). ASCII (FM-20).
SKIP_LOCK: Final = "this stand's autofocus does not hold focus: the wells are scanned at the operator's focus"
#: Why ``focus-eye`` and ``map-eye`` end ``done`` with nothing run at a stand whose autofocus
#: holds focus (D38): the operator locks it at ``focus-map`` and ``map`` scans under that lock.
SKIP_EYE: Final = (
    "this stand's autofocus holds focus: the wells are mapped under its lock"
)
#: The question of ``focus-eye`` (D39): the focus by eye at the map objective, in the first well
#: clicked, and no lock. The tool draws its focus screen with the hint and without *Lock the
#: autofocus* for the key ``focus-eye`` (``shows_the_lock`` is true for ``focus-map`` and the
#: planes' questions only). ``{well}`` is the first well, ``{map}`` the map objective.
ASK_FOCUS_EYE: Final = AskTemplate(
    "Focus on the cells in {well} at {map}",
    ("find the cells with Live and the Z buttons",),
    "smc scans the wells at this focus.",
)
#: Why *go on* at ``focus-eye`` is refused (D39), read at the click (FM-169): a focus made at
#: another objective, or with no stand to read, is not the focus the wells are scanned at.
#: ``{why}`` is ``the stand is not connected`` or ``the turret reads {now}, not {map}``.
FOCUS_NOT_AT_THE_MAP: Final = "{why}: focus on the cells in {well} at {map}, then go on"
#: What a failed wells' scan says in the words of a page, and what the operator's tool says instead
#: (#1191): the tool has *Try again* and no *Scan* button, and *Autofocus off* is the bench's.
_SCAN_WORDS_ON_THE_TOOL: Final = (
    (
        "press Autofocus off on the bench",
        "an expert presses Autofocus off on the bench",
    ),
    ("then run the scan again", "then press Try again"),
)
#: Why ``map-eye`` is not closed (D40): the next click, *Try again* on the tool, scans the wells
#: again (the scan is ``rerun_unless_closed``). ``{map}`` is the map objective.
MAP_EYE_AGAIN: Final = (
    "the wells were not scanned at {map}: press Try again to scan them again"
)

#: The key of the step, and of its ask, at which the operator shows the plate (D58): the tool
#: draws its focus screen with the XY arrows for it.
FIND_PLATE: Final = "find-plate"
#: The question of ``find-plate`` (D58). ``{well}`` is the first well clicked. The headline is
#: read back for the well it named (``question_well``, D77).
ASK_FIND_PLATE: Final = AskTemplate(
    "Bring {well} under the objective",
    (
        "move the stage with the arrows, or with the stand's joystick, until the light goes "
        "through {well}",
        "with Live, bring the middle of {well} into the picture, to about 2 mm",
    ),
    "This stand forgets where the plate is when it is switched off: smc finds the plate "
    "from {well}.",
)
#: Why ``find-plate`` ends ``done`` with nothing asked on every other stand (D58).
SKIP_FIND: Final = (
    "this stand's XY keeps its origin: the profile says where its holder puts a plate"
)
#: Why *go on* at ``find-plate`` is refused, read at the click (FM-169): ``{why}`` as
#: ``FOCUS_NOT_AT_THE_MAP``'s.
PLATE_NOT_AT_THE_MAP: Final = (
    "{why}: bring {well} under the objective at {map}, then go on"
)
#: Why ``find-plate`` is not closed: no place is kept on this connection.
PLATE_NOT_PLACED: Final = "the plate's place was not found: press Try again"
#: The refusal of a press after a reconnection, before anything is stamped or moved (D60).
PLACE_LOST: Final = (
    "the stand was connected again since the plate was found: it may have been switched "
    "off, and the plate's place is not known any more. Press Start a new plate"
)
#: Why ``register`` is not closed on a stand whose XY restarts (D59). ``{edges}`` is ``row D or
#: column 1``: the edges of the plate no measured well lies on.
EDGE_MISSED: Final = (
    "smc found no well of {edges}: is the well you brought under the objective {well}? If "
    "not, press Start a new plate and show it again; if it is, look for a bubble or liquid "
    "at the walls there, then press Try again"
)
#: What a registration that failed there says before the plugin's words (D59, m5 §45 D6):
#: the question to ask oneself first, then the way out, then what the plugin said, which came
#: first and buried them.
SHOWN_WELL: Final = (
    "is the well you brought under the objective {well}? If not, press Start a new plate "
    "and show it again; if it is: {words}"
)

#: What the plate screen's card says first while the frame of Z is in doubt (D83): before the
#: plate goes on nothing is lost by the turn and the new start, which lose the plate's place
#: later (D60). It does not refuse: the wells can be scanned without it.
Z_BEFORE_THE_PLATE: Final = AskTemplate(
    "Before the plate goes on, turn the objective once",
    (
        "with nothing on the stage, turn to another objective and back on the stand's touch "
        "screen",
        "close smc and start it again: Disconnect then Connect is not enough",
    ),
    "the stand was switched on and smc cannot set its height yet. The wells can be scanned "
    "and the objects chosen without this, but no time-lapse can start.",
)
#: Why the time-lapse cannot start while the frame of Z is in doubt, and the way out (D84): a
#: new plate on every stand, because the plate was taken off.
Z_NOT_SET: Final = (
    "the time-lapse cannot start: smc cannot set the stand's height until the objective is "
    "turned once after the stand is switched on. Take the plate off, turn to another "
    "objective and back on the stand's touch screen, close smc and start it again, then "
    "start a new plate"
)
#: The headline of a time-lapse that took no image (D87): the head of the step's words, which
#: ``timelapse_ended_title`` reads back for the ended screen's title.
NO_IMAGE_TAKEN: Final = "No image was taken"

#: The file a time-lapse's folder holds beside each position's: every position's images with
#: paths relative to the folder, for Bio-Formats (``smc.plugins.timelapse.companion``'s
#: ``COMPANION_NAME``, which a test pins to this).
ROOT_COMPANION: Final = "ome-tiff.companion.ome"

#: The keys of ``PLATE_TO_NIS``'s steps this recipe takes as its own (D29): ``focus-map`` and
#: ``map`` with their skip for a stand whose autofocus does not hold focus (D38), ``register`` with
#: the whole-plate check of a stand whose XY restarts (D59), the four others as the very objects.
SHARED_STEPS: Final = (
    "map-objective",
    "focus-map",
    "calibrate-map",
    "register-objective",
    "calibrate-register",
    "register",
    "map",
)
#: The two steps of version 2 that take the place of ``focus-map`` and ``map`` where the autofocus
#: does not hold focus (D38), in the order the recipe runs them.
EYE_STEPS: Final = ("focus-eye", "map-eye")


def _map(facts: RecipeFacts) -> str:
    return facts.map_objective or "the map objective"


def _stand_closed(facts: RecipeFacts) -> str | None:
    """The stand is open and the map objective (and the registration objective, when another) is on the turret (step 1)."""
    if not facts.connected:
        return "the stand is not connected: press Connect"
    if facts.map_objective is None:
        return NO_MAP_OBJECTIVE
    named = [facts.map_objective]
    register = facts.register_objective
    if register is not None and register != facts.map_objective:
        named.append(register)
    if not facts.objective_labels:
        return "the turret's labels could not be read: an expert checks the stand"
    missing = [label for label in named if label not in facts.objective_labels]
    if missing:
        return (
            f"the turret has no {' and no '.join(repr(label) for label in missing)}: an "
            f"expert corrects [recipe] in the profile"
        )
    return None


def _plate_on_closed(facts: RecipeFacts) -> str | None:
    """A plate chosen and a well clicked (step 2)."""
    if facts.plate is None:
        return NO_PLATE
    if not facts.wells:
        return NO_WELLS
    return None


def _ticked(facts: RecipeFacts) -> str | None:
    """The run document holds a ticked mark: the question's check (step 13, D49)."""
    return None if any(mark.ticked for mark in facts.document.marks) else NO_TICK


def _proposed(facts: RecipeFacts) -> str | None:
    """``proposals``' check: the ``well-objects`` record is usable and, in a real run, its objects were written as marks (D49).

    The session writes the marks at the end of the run (D47) and names the attempt it wrote them
    from (``marks_proposed_from``): a record whose attempt is another was never adopted, whether
    the write failed or the record is from before the step, and the next click runs the plugin
    again (the ``Run`` is ``rerun_unless_closed``). Read as data (FM-125): a record that is not
    ``done`` is the ``unusable`` text's to say. A dry run ends before this step (D14).
    """
    unusable = facts.unusable("well-objects")
    if unusable is not None:
        return unusable
    if facts.dry_run:
        return None
    record = facts.document.provider("well-objects")
    if (
        record is None
        or record.status is not StageStatus.done
        or facts.document.marks_proposed_from != record.attempt
    ):
        return PROPOSALS_AGAIN
    return None


def _not_at_the_map(facts: RecipeFacts) -> str | None:
    """The refusal of a turret that reads another objective than the map's, ``None`` when it is there or nothing is to be moved (D4).

    Nothing in this recipe turns after the map: a turret that reads another objective was turned
    by somebody. Both tools of the step judge it: the plugin, whose positions are the map
    objective's frames', and the calibration before it, which measures or checks the objective
    that is in place. A calibration taken at the wrong objective would be *made by the step*,
    so that the next click, with the turret turned back, would take it as done (FM-300) and run
    the time-lapse untracked.
    """
    if (
        facts.dry_run
        or facts.map_objective is None
        or facts.objective == facts.map_objective
    ):
        return None
    return NOT_AT_THE_MAP.format(
        now=facts.objective or "no objective", map=facts.map_objective
    )


def _z_not_set(facts: RecipeFacts) -> str | None:
    """Why the time-lapse cannot start: the frame of Z is in doubt, read at the press (D84); ``None``: it can.

    A dry run ends before the time-lapse and refuses nothing.
    """
    return Z_NOT_SET if facts.z_in_doubt and not facts.dry_run else None


def _no_timelapse_now(facts: RecipeFacts) -> str | None:
    """The refusal of both tools of the ``timelapse`` step: Z first, then the objective in place.

    The marks' answer is refused while Z is in doubt, but a document answered before still
    comes here (D84); the calibration is not taken first, for a time-lapse that cannot start.
    """
    z = _z_not_set(facts)
    return _not_at_the_map(facts) if z is None else f"{NO_IMAGE_TAKEN}: {z}"


def _from_kept(facts: RecipeFacts) -> tuple[str, ...] | str:
    return _no_timelapse_now(facts) or ("from_kept=true",)


def _result_of(document: RunDocument, slot: str) -> dict[str, object] | None:
    """The ``done`` record of ``slot``'s result, or ``None``: missing, not done, or no result."""
    record = document.provider(slot)
    if record is None or record.status is not StageStatus.done:
        return None
    return record.result


def _calibrated_at_the_map(facts: RecipeFacts) -> str | None:
    """``camera-calibration``'s skip: the run document holds a usable calibration of the map objective (D32).

    The registration at the map objective measures it (the demo's case, and every stand whose
    lowest usable objective is the map's); the time-lapse reads it for the tracker's matrix and
    the files' pixel size. A calibration of another objective, a stale one or one that does not
    validate is no skip: the step takes the stand's kept calibration of the map objective, checked
    on the plate. Read as data (FM-125): a result this smc does not read is a run, never a raise.
    """
    if facts.unusable("camera-calibration") is not None:
        return None
    result = _result_of(facts.document, "camera-calibration")
    if result is None:
        return None
    try:
        found = CameraCalibration.model_validate(result)
    except ValidationError:
        return None
    if found.objective != facts.map_objective:
        return None
    return SKIP_CALIBRATION.format(map=_map(facts))


def _timelapse_pairs(facts: RecipeFacts) -> tuple[str, ...] | str:
    """The time-lapse's one pair: ``positions``, one per **ticked** mark in ``ordered_marks``' order, each at the Z of its field (D31, D51).

    The recipe gives the positions only: the channels, the stack, the time points, the interval
    and the tracker are the stand's ``[suggest.timelapse]``, and a preset's pair for
    ``positions`` loses to the marks (the recipe's pairs are the last layer). The order is the
    sheet's and the visits' (D51: the plate's order, then the mark's number), one function the
    page and this share. A real run refuses while the turret reads another objective than the
    map's: nothing turned it, so somebody did, and the marks are that objective's frames'
    positions. It refuses first while the frame of Z is in doubt (D84).
    """
    ticked = [mark for mark in ordered_marks(facts.document.marks) if mark.ticked]
    if not ticked:
        return NO_TICK
    refused = _no_timelapse_now(facts)
    if refused is not None:
        return refused
    stops = [
        {"name": mark.name, "x_um": mark.x_um, "y_um": mark.y_um, "z_um": mark.z_um}
        for mark in ticked
    ]
    return (f"positions={json.dumps(stops)}",)


def _timelapse_failed(facts: RecipeFacts, words: str) -> str:
    """The words of a time-lapse that failed: ``NO_IMAGE_TAKEN`` and why when it took no image (D87).

    While the frame of Z is in doubt the why is what to do about it, never the layer's refusal
    of one move. A time-lapse that failed otherwise (a full disk) keeps its own words.
    """
    _, taken_none, reason = words.partition(NOTHING_IMAGED)
    if not taken_none:
        return words
    why = Z_NOT_SET if facts.z_in_doubt else reason.lstrip(": ")
    return f"{NO_IMAGE_TAKEN}: {why}"


def _shared(key: str) -> Step:
    """``PLATE_TO_NIS``'s step ``key``, the very object (D29); the import fails when it is gone."""
    for step in PLATE_TO_NIS.steps:
        if step.key == key:
            return step
    raise ValueError(
        f"plate-to-nis has no step {key!r}: check the steps plate-to-timelapse shares"
    )


def _shared_run(key: str, plugin: str) -> Run:
    """The ``Run`` of ``plugin`` in ``PLATE_TO_NIS``'s step ``key``, the very object (D38).

    ``map-eye`` plans its fields with the map's own ``scan-plan``, so that the fields are the same
    on both paths and no second copy of the map's pairs can drift from the first. Found by the
    plugin's name, as the step is found by its key; the import fails when it is gone.
    """
    for action in _shared(key).actions:
        if isinstance(action, Run) and action.plugin == plugin:
            return action
    raise ValueError(
        f"plate-to-nis has no {plugin!r} run in its step {key!r}: check the steps "
        "plate-to-timelapse shares"
    )


def _one_shot(facts: RecipeFacts) -> str | None:
    """``focus-map`` and ``map``'s skip: the stand is open and its autofocus does not hold focus (D38).

    The capability, ``Autofocus.can_engage()``, never a vendor: a stand with no autofocus reads
    ``False`` and takes the eye's path too. A stand that is not connected skips neither path: the
    press opens the stand before any step (m5 §35 D5), and unknown is not lacking.
    """
    if facts.connected and not facts.autofocus_can_engage:
        return SKIP_LOCK
    return None


def _holds(facts: RecipeFacts) -> str | None:
    """``focus-eye`` and ``map-eye``'s skip: the stand is open and its autofocus holds focus (D38)."""
    if facts.connected and facts.autofocus_can_engage:
        return SKIP_EYE
    return None


#: What a well's name is made of: its row, then its column.
_LETTERS: Final = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_DIGITS: Final = "0123456789"


def _well(facts: RecipeFacts) -> str:
    return facts.wells[0] if facts.wells else "the first well clicked"


def _asked_well(facts: RecipeFacts) -> str | None:
    """The well the latest question of ``find-plate`` named, read from the timeline; ``None`` with no such question, or a headline that is not the template's."""
    timeline = facts.document.recipe
    if timeline is None:
        return None
    for event in reversed(timeline.events):
        if event.step == FIND_PLATE and event.kind == "asked":
            return None if event.ask is None else _well_named(event.ask.headline)
    return None


def _well_named(headline: str) -> str | None:
    """The well in a ``find-plate`` headline, ``None`` when it is not the template's with the name of a well (a row, then a column)."""
    before, after = ASK_FIND_PLATE.headline.split("{well}")
    if not (headline.startswith(before) and headline.endswith(after)):
        return None
    well = headline.removeprefix(before).removesuffix(after)
    column = well.lstrip(_LETTERS)
    row = well.removesuffix(column)
    named = row and column and not column.strip(_DIGITS)
    return well if named else None


def question_well(facts: RecipeFacts) -> str:
    """The well the operator was asked to bring under the objective (D77): the question's, else the first one clicked.

    The selection can change between the question and the answer, and the well under the
    objective is the one the question named: the first well of the new selection would place the
    plate whole pitches off.
    """
    return _asked_well(facts) or _well(facts)


def _focus_not_at_the_map(facts: RecipeFacts) -> str | None:
    """Why *go on* at ``focus-eye`` is refused, read at the click (D39, FM-169); ``None``: the answer is taken.

    The wells are scanned at the Z the operator focused at, with nothing moving it between (D37),
    so a focus made while the turret reads another objective, or on no stand, is not the focus of
    the map objective. A dry run focuses nothing and refuses nothing.
    """
    why = None if facts.dry_run else _why_not_at_the_map(facts)
    if why is None:
        return None
    return FOCUS_NOT_AT_THE_MAP.format(why=why, well=_well(facts), map=_map(facts))


def _why_not_at_the_map(facts: RecipeFacts) -> str | None:
    """``the stand is not connected`` or ``the turret reads {now}, not {map}``; ``None`` at the map objective."""
    if not facts.connected:
        return "the stand is not connected"
    if facts.map_objective is not None and facts.objective != facts.map_objective:
        return (
            f"the turret reads {facts.objective or 'no objective'}, not {_map(facts)}"
        )
    return None


def _keeps_its_origin(facts: RecipeFacts) -> str | None:
    """``find-plate``'s skip: a stand whose profile does not say that XY restarts (D58)."""
    return None if facts.xy_restarts else SKIP_FIND


def _plate_not_at_the_map(facts: RecipeFacts) -> str | None:
    """Why *go on* at ``find-plate`` is refused, read at the click (D58, FM-169); ``None``: the answer is taken.

    A well shown under another objective is off by the shift between the two, and on no stand
    there is no XY to read. A dry run refuses nothing.
    """
    why = None if facts.dry_run else _why_not_at_the_map(facts)
    if why is None:
        return None
    return PLATE_NOT_AT_THE_MAP.format(
        why=why, well=question_well(facts), map=_map(facts)
    )


def _placed(facts: RecipeFacts) -> str | None:
    """``find-plate``'s check: this connection holds a place of the plate (D58)."""
    return None if facts.holder_centre_um is not None else PLATE_NOT_PLACED


def plate_centre_shown(
    facts: RecipeFacts, x_um: float, y_um: float
) -> tuple[float, float] | str:
    """The centre of the plate's grid when the well the question named is under the objective at ``(x_um, y_um)`` (D58, D77); a ``str`` refuses.

    The position minus that well's centre on the plate laid about (0, 0) as the stand lays it
    (orientation and layout), so that ``holder_estimate`` at the centre puts the well there.
    """
    if facts.plate is None:
        return NO_PLATE
    if not facts.wells and _asked_well(facts) is None:
        return NO_WELLS
    try:
        plan = holder_estimate(
            facts.plate, (0.0, 0.0), facts.orientation, mirrored=facts.mirrored
        )
        offset = well_geometry(plan, question_well(facts)).center_um
    except ValueError as exc:
        return str(exc)
    return (x_um - offset[0], y_um - offset[1])


def edges_missed(plate: str, wells: Sequence[str]) -> tuple[str, ...]:
    """The plate's first and last row and column that none of ``wells`` lies on, as words (D59).

    A plate taken a whole pitch off still fits with no residual, on the wells that remain on it;
    the edge that fell off the plate is what is missing then.

    Raises:
        ValueError: ``useq`` does not know the plate.
    """
    plan = holder_estimate(plate, (0.0, 0.0), "not-turned", mirrored=False)
    names = [[str(name) for name in row] for row in plan.all_well_names]
    measured = {normalise_well(well) for well in wells}
    edges = (
        (f"row {names[0][0].rstrip(_DIGITS)}", names[0]),
        (f"row {names[-1][0].rstrip(_DIGITS)}", names[-1]),
        (f"column {names[0][0].lstrip(_LETTERS)}", [line[0] for line in names]),
        (f"column {names[0][-1].lstrip(_LETTERS)}", [line[-1] for line in names]),
    )
    return tuple(label for label, edge in edges if measured.isdisjoint(edge))


def _registered_whole(facts: RecipeFacts) -> str | None:
    """``register``'s check: ``PLATE_TO_NIS``'s, and on a stand whose XY restarts, a well measured on each edge of the plate (D59).

    There the plate's place comes from a well the operator named, and one named a row off
    registers with no residual, every well one row wrong. A dry run measures nothing.
    """
    problem = _shared("register").closed(facts)
    if problem is not None or facts.dry_run or not facts.xy_restarts:
        return problem
    missed = _missed_by_the_record(facts)
    if isinstance(missed, str):
        return missed
    if not missed:
        return None
    return EDGE_MISSED.format(edges=" or ".join(missed), well=question_well(facts))


def _misplaced(facts: RecipeFacts) -> bool:
    """``register``'s ``misplaced`` (D73): the plate registered, on a stand whose XY restarts, with an edge no measured well lies on.

    Not a registration that failed: it judged no place.
    """
    if (
        _shared("register").closed(facts) is not None
        or facts.dry_run
        or not facts.xy_restarts
    ):
        return False
    missed = _missed_by_the_record(facts)
    return not isinstance(missed, str) and bool(missed)


def _missed_by_the_record(facts: RecipeFacts) -> tuple[str, ...] | str:
    """The edges of the plate that the ``plate`` record measured no well of; a ``str`` when the record cannot be read."""
    record = facts.document.provider("plate")
    try:
        found = PlateResult.model_validate(None if record is None else record.result)
        return edges_missed(found.plate, [ref.well for ref in found.refs])
    except ValueError as exc:
        # Read as data (FM-125); pydantic's ValidationError is a ValueError.
        return f"the registered plate cannot be read: {str(exc).splitlines()[0]}"


def _registration_failed(facts: RecipeFacts, words: str) -> str:
    """The words of a registration that failed: the plugin's, on a stand whose XY restarts after the well to check (D59, m5 §45 D6)."""
    if not facts.xy_restarts:
        return words
    return SHOWN_WELL.format(words=words, well=question_well(facts))


def place_is_lost(
    recipe: Recipe, timeline: RecipeTimeline | None, opened_utc: datetime
) -> bool:
    """Whether the plate of ``timeline`` was shown before the stand was opened at ``opened_utc`` (D60).

    For a stand whose XY restarts, held, in a real run: the caller's to know. The last answer
    at ``find-plate`` or its end, whichever is later, is when the plate was shown: an answer
    whose XY was not read yet is as old as the place would be. A recipe that is over, or has no
    such step, has nothing to lose.
    """
    if timeline is None or next_position(recipe, timeline) is None:
        return False
    if all(step.key != FIND_PLATE for step in recipe.steps):
        return False
    shown = [
        event.utc
        for event in timeline.events
        if event.step == FIND_PLATE
        and (
            event.kind == "answered"
            or (event.kind == "ended" and event.action is None and event.how == "done")
        )
    ]
    return bool(shown) and max(shown) < opened_utc


def _eye_scan_pairs(facts: RecipeFacts) -> tuple[str, ...]:
    """The wells' scan at the operator's focus: the autofocus off, in a real run and a dry run alike (D40).

    On a stand whose autofocus holds one shot at a time the scan uses none in either mode
    (measured), and a scan with ``autofocus=off`` reads Z at every field without moving it. The
    wells and the objective are ``scan-plan``'s, which ``map-eye`` runs before it.
    """
    return ("autofocus=off",)


def _scan_failed(facts: RecipeFacts, words: str) -> str:
    """The words of the wells' scan that failed, naming what the operator's tool offers (#1191, m5 §30.14 D72).

    A refusal of the scan ends on what a page with a *Scan* button and an *Autofocus off* does
    ("run the scan again"); the tool's ended screen has *Try again* and a link to the bench,
    where *Autofocus off* is an expert's. Both phrases are the ones the step's line arrives
    with (the plugin's, the page's); a text without them is left as it is.
    """
    for bench, tool in _SCAN_WORDS_ON_THE_TOOL:
        words = words.replace(bench, tool)
    return words


def _scanned_at_the_map(facts: RecipeFacts) -> str | None:
    """``map-eye``'s check: the document's last ``scan`` is usable and, in a real run, was taken at the map objective (D40).

    The scan this step makes is ``rerun_unless_closed``: a ``scan`` from before the step, taken at
    another objective, is not the wells' map, and the next click scans again rather than mark on
    it (FM-166, FM-236). A dry run writes no frame, so it asks only that the scan is usable (D14).
    The record is read as data (FM-125): a result that names no objective is not at the map's.
    """
    unusable = facts.unusable("scan")
    if unusable is not None:
        return unusable
    if facts.dry_run:
        return None
    result = _result_of(facts.document, "scan")
    if (
        result is not None
        and facts.map_objective is not None
        and result.get("objective") == facts.map_objective
    ):
        return None
    return MAP_EYE_AGAIN.format(map=_map(facts))


def timelapse_companion(document: RunDocument) -> str | None:
    """The root companion's path, run-relative and POSIX, when the ``timelapse`` record ended ``done``; else ``None`` (D33).

    The record's ``folder`` is ``timelapse/<token>``; a folder that is not a relative path
    inside the run folder is no folder to link (FM-24, FM-125: the document is data). The file
    is the one Bio-Formats reads; whether it exists on the disk is the reader's ``is_file``.
    """
    found = _timelapse_of(document)
    return None if found is None else f"{found.folder}/{ROOT_COMPANION}"


def _timelapse_of(document: RunDocument) -> TimelapseResult | None:
    """The ``timelapse`` record's result when it ended ``done``, validates, and names a folder inside the run folder; else ``None``."""
    result = _result_of(document, "timelapse")
    if result is None:
        return None
    try:
        found = TimelapseResult.model_validate(result)
    except ValidationError:
        return None
    parts = found.folder.split("/")
    if "" in parts or ".." in parts or "." in parts:
        return None
    if "\\" in found.folder or ":" in found.folder:
        return None
    return found


def timelapse_ended_title(document: RunDocument) -> str | None:
    """``NO_IMAGE_TAKEN`` when the ``timelapse`` step last ended without an image, in this recipe's own words; else ``None`` (D87).

    Read from the timeline, as ``question_well`` reads its question: an ``ended`` event holds
    a text and no parts. A run that took none ended ``failed`` and its words start with the
    headline; a press refused in doubt ended ``refused``, and the worker puts the tool's title
    before the words, so the headline is looked for and not only at their start.
    """
    if document.recipe is None:
        return None
    for event in reversed(document.recipe.events):
        if event.step == "timelapse" and event.action is None:
            ended = event.kind == "ended" and event.how != "done"
            return (
                NO_IMAGE_TAKEN
                if ended and f"{NO_IMAGE_TAKEN}: " in event.text
                else None
            )
    return None


def tracker_line(result: TimelapseResult) -> str:
    """Which tracker followed the objects, as the done screen says it (timelapse §4.10 D95).

    A position counts as not followed only when ``tracked`` reads ``"off"`` (no
    calibration, or a tracker that gave up); why is an ``assumed`` line's.
    """
    if not result.tracker:
        return "No tracker followed the objects"
    left = [name for name in result.positions if result.tracked.get(name) == "off"]
    if not left:
        return f"The objects were followed by the tracker {result.tracker}"
    if len(left) == len(result.positions):
        return f"The tracker {result.tracker} followed no object"
    return (
        f"The objects were followed by the tracker {result.tracker}, "
        f"except {', '.join(left)}"
    )


def timelapse_notes(document: RunDocument) -> tuple[str, ...]:
    """What the done screen says of a finished time-lapse: where it is, who followed, then every line the run assumed (D33, FM-326).

    ``The time-lapse is in timelapse/<token>``, ``tracker_line``, then the result's own
    ``assumed`` lines, each as the plugin worded it: the autofocus switched off, a tracker
    that gave up, visits that had a problem, a companion that could not be written. The screen
    says *Done* because the recipe ended; the plugin's lines are what says whether the night
    was worth it. No ``timelapse`` record that ended ``done`` and validates, and no line.

    The line that counts the visits with a problem names an exception's class and a file, for
    an expert who reads the record; the screen says the same from the result's own fields (D88).
    """
    found = _timelapse_of(document)
    if found is None:
        return ()
    lines = found.assumed
    if found.visits_failed > 0 and found.first_failure is not None:
        t, position, words = found.first_failure
        head = visits_problem_head(found.visits_failed, found.visits)
        said = f"{head}, the first at time point {t + 1}, {position}: {words}"
        lines = tuple(said if line.startswith(head) else line for line in lines)
    return (f"The time-lapse is in {found.folder}", tracker_line(found), *lines)


#: ``PLATE_TO_NIS``'s ``focus-map`` and ``map`` with the skip of a stand whose autofocus does not
#: hold focus (D38, D29 amended): ``dataclasses.replace`` keeps ``actions`` and ``closed`` by
#: reference, so a later change of either in ``PLATE_TO_NIS`` still reaches this recipe, and the
#: pin of ``PLATE_TO_NIS.version`` still guards it. The four other shared steps are the objects
#: themselves.
_FOCUS_MAP: Final = replace(_shared("focus-map"), skip_when=_one_shot)
_MAP: Final = replace(_shared("map"), skip_when=_one_shot)
#: ``PLATE_TO_NIS``'s ``register`` with D59's check and words, the walls measured again after a
#: refusal of the check, which withdraws the place and the record (D73). Off a stand whose XY
#: restarts the check and the words are the shared ones.
_REGISTER: Final = replace(
    _shared("register"),
    actions=(
        replace(
            _shared_run("register", "plate-walls"),
            rerun_unless_closed=True,
            failed_words=_registration_failed,
        ),
    ),
    closed=_registered_whole,
    misplaced=_misplaced,
)

PLATE_TO_TIMELAPSE = Recipe(
    name="plate-to-timelapse",
    version=4,
    title="From the plate to a tracked time-lapse",
    steps=(
        Step("stand", lambda f: "The stand", (Connect(),), _stand_closed),
        Step(
            "plate-on",
            lambda f: "The plate and the wells",
            (parts_ask("plate-on", lambda f: ASK_PLATE_ON.format(turns=map_turns(f))),),
            _plate_on_closed,
        ),
        _shared("map-objective"),
        # D58: the plate's place, before the first drive to a well.
        Step(
            FIND_PLATE,
            lambda f: "The plate under the objective",
            (
                parts_ask(
                    FIND_PLATE,
                    lambda f: ASK_FIND_PLATE.format(well=_well(f)),
                    refuse_when=_plate_not_at_the_map,
                ),
                PlacePlate(),
            ),
            _placed,
            skip_when=_keeps_its_origin,
        ),
        _FOCUS_MAP,
        # D39: where the autofocus does not hold focus, the operator's focus by eye in the first
        # well, with no lock; the answer is the check, as ``focus-map``'s. Skipped where it holds.
        Step(
            "focus-eye",
            lambda f: f"The focus at {_map(f)}",
            (
                GoTo(),
                parts_ask(
                    "focus-eye",
                    lambda f: ASK_FOCUS_EYE.format(well=_well(f), map=_map(f)),
                    refuse_when=_focus_not_at_the_map,
                ),
            ),
            lambda f: None,
            skip_when=_holds,
        ),
        _shared("calibrate-map"),
        _shared("register-objective"),
        _shared("calibrate-register"),
        _REGISTER,
        # D40: the wells at the operator's focus, the autofocus off. The turn back to the map
        # objective first (in place it turns nothing), so that a restart after anything left
        # another objective in place scans at the map's; the map's own ``scan-plan``, so that the
        # fields are the same on both paths. No ``GoTo`` and no ``Engage``: nothing moves Z
        # between the focus and the scan (D37), and the scan visits the wells itself. Before
        # ``map`` so that a dry run ends after ``map`` on both paths (a skipped step ends done).
        Step(
            "map-eye",
            lambda f: f"The wells at {_map(f)}",
            (
                Turn("map"),
                _shared_run("map", "scan-plan"),
                Run(
                    "scan",
                    _eye_scan_pairs,
                    rerun_unless_closed=True,
                    mosaic=True,
                    failed_words=_scan_failed,
                ),
            ),
            _scanned_at_the_map,
            skip_when=_holds,
        ),
        _MAP,
        # D45, D47, D49: the objects of each scanned well, found on its stitched picture and
        # written as unticked marks by the session at the run's end. The run is again unless the
        # step's check passes (a record whose objects were not written as marks).
        Step(
            "proposals",
            lambda f: f"The objects found at {_map(f)}",
            (Run("well-objects", rerun_unless_closed=True, proposes_marks=True),),
            _proposed,
        ),
        # D27, D49: the operator's tool draws its marks screen for this question, and its button
        # waits for a first ticked mark; the step's check is the same fact read on the server.
        Step(
            "marks",
            lambda f: "The objects to image",
            (
                # D84: refused while Z is in doubt, before anything is stamped (FM-353).
                parts_ask(
                    MARKS_ASK, lambda f: ASK_MARKS.format(), refuse_when=_z_not_set
                ),
            ),
            _ticked,
        ),
        # D32: the calibration first, from the stand's kept one unless the run document holds
        # the map objective's; D31: then the plugin, with the marks. A STOP ends the step
        # ``stopped``, and the next click continues the plugin from its checkpoint (FM-236):
        # a time-lapse this step made is not run again, one from before the step is.
        Step(
            "timelapse",
            lambda f: f"The time-lapse at {_map(f)}",
            (
                Run(
                    "camera-calibration",
                    _from_kept,
                    skip_when=_calibrated_at_the_map,
                ),
                Run("timelapse", _timelapse_pairs, failed_words=_timelapse_failed),
            ),
            lambda f: f.unusable("timelapse"),
            reuses="the stand's kept camera calibration, checked on the plate",
        ),
    ),
    # A dry-run scan writes no frame, so no mosaic exists to mark (D14).
    dry_run_ends_after="map",
    # m5 §35 D2, amended by timelapse §4.3 D41 and §4.5 D61: the plate's place, from the
    # profile or from the well shown at `find-plate`; it never turns to the scan
    # objective, so needs no scan objective, and where the autofocus does not hold focus the
    # eye's path runs, so needs no autofocus that holds.
    needs=(MAP_OBJECTIVE, PLATE_PLACE),
    z_first=Z_BEFORE_THE_PLATE,
)
