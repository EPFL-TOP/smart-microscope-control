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
* ``marks``: the one question of the recipe's end. The operator clicks each object on its well's
  mosaic; the step closes when the run document holds a mark.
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

A dry run ends after the map: it takes no frame, so no mosaic and no mark exist to follow (D14).
Pure: nothing here runs, moves or reads a file. The plugin's names are strings, never an import
(a recipe imports no backend of ``smc.hardware`` and no plugin).
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Final

from pydantic import ValidationError

from smc.plugins.slots import CameraCalibration, TimelapseResult
from smc.recipes.needs import HOLDER_CENTRE, MAP_OBJECTIVE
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
    Recipe,
    RecipeFacts,
    Run,
    Step,
    Turn,
    parts_ask,
)
from smc.run import RunDocument, StageStatus

__all__ = [
    "ASK_FOCUS_EYE",
    "ASK_MARKS",
    "EYE_STEPS",
    "FOCUS_NOT_AT_THE_MAP",
    "MAP_EYE_AGAIN",
    "NOT_AT_THE_MAP",
    "NO_MAP_OBJECTIVE",
    "NO_MARK",
    "PLATE_TO_TIMELAPSE",
    "ROOT_COMPANION",
    "SHARED_STEPS",
    "SKIP_CALIBRATION",
    "SKIP_EYE",
    "SKIP_LOCK",
    "timelapse_companion",
    "timelapse_notes",
]

#: The marks question (D30): the tool draws its ``marks`` screen for the key ``MARKS_ASK``, and
#: says these words above the picture, as a card (m5 §30.15 D101). Drive is the toggle of that
#: screen.
ASK_MARKS: Final = AskTemplate(
    "Mark the objects to follow",
    (
        "click each object to follow on its well's mosaic",
        "with Drive on, a click on a mark takes the stage to it",
    ),
)
#: Why ``marks`` is not closed, and why the time-lapse has nothing to visit.
NO_MARK: Final = "mark at least one object on a well's mosaic"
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
#: Why ``map-eye`` is not closed (D40): the next click, *Try again* on the tool, scans the wells
#: again (the scan is ``rerun_unless_closed``). ``{map}`` is the map objective.
MAP_EYE_AGAIN: Final = (
    "the wells were not scanned at {map}: press Try again to scan them again"
)

#: The file a time-lapse's folder holds beside each position's: every position's images with
#: paths relative to the folder, for Bio-Formats (``smc.plugins.timelapse.companion``'s
#: ``COMPANION_NAME``, which a test pins to this).
ROOT_COMPANION: Final = "ome-tiff.companion.ome"

#: The keys of ``PLATE_TO_NIS``'s steps this recipe takes as its own (D29): ``focus-map`` and
#: ``map`` with their skip for a stand whose autofocus does not hold focus (D38), the five others
#: as the very objects.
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


def _marked(facts: RecipeFacts) -> str | None:
    """The run document holds a mark: the question's check (step 10)."""
    return None if facts.document.marks else NO_MARK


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


def _from_kept(facts: RecipeFacts) -> tuple[str, ...] | str:
    return _not_at_the_map(facts) or ("from_kept=true",)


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
    """The time-lapse's one pair: ``positions``, one per mark in the document's order, each at the Z of its field (D31).

    The recipe gives the positions only: the channels, the stack, the time points, the interval
    and the tracker are the stand's ``[suggest.timelapse]``, and a preset's pair for
    ``positions`` loses to the marks (the recipe's pairs are the last layer). A real run refuses
    while the turret reads another objective than the map's: nothing turned it, so somebody did,
    and the marks are that objective's frames' positions.
    """
    if not facts.document.marks:
        return NO_MARK
    refused = _not_at_the_map(facts)
    if refused is not None:
        return refused
    stops = [
        {"name": mark.name, "x_um": mark.x_um, "y_um": mark.y_um, "z_um": mark.z_um}
        for mark in facts.document.marks
    ]
    return (f"positions={json.dumps(stops)}",)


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


def _well(facts: RecipeFacts) -> str:
    return facts.wells[0] if facts.wells else "the first well clicked"


def _focus_not_at_the_map(facts: RecipeFacts) -> str | None:
    """Why *go on* at ``focus-eye`` is refused, read at the click (D39, FM-169); ``None``: the answer is taken.

    The wells are scanned at the Z the operator focused at, with nothing moving it between (D37),
    so a focus made while the turret reads another objective, or on no stand, is not the focus of
    the map objective. A dry run focuses nothing and refuses nothing.
    """
    if facts.dry_run:
        return None
    if not facts.connected:
        why = "the stand is not connected"
    elif facts.map_objective is not None and facts.objective != facts.map_objective:
        why = f"the turret reads {facts.objective or 'no objective'}, not {_map(facts)}"
    else:
        return None
    return FOCUS_NOT_AT_THE_MAP.format(why=why, well=_well(facts), map=_map(facts))


def _eye_scan_pairs(facts: RecipeFacts) -> tuple[str, ...]:
    """The wells' scan at the operator's focus: the autofocus off, in a real run and a dry run alike (D40).

    On a stand whose autofocus holds one shot at a time the scan uses none in either mode
    (measured), and a scan with ``autofocus=off`` reads Z at every field without moving it. The
    wells and the objective are ``scan-plan``'s, which ``map-eye`` runs before it.
    """
    return ("autofocus=off",)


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


def timelapse_notes(document: RunDocument) -> tuple[str, ...]:
    """What the done screen says of a finished time-lapse: where it is, then every line the run assumed (D33, FM-326).

    ``The time-lapse is in timelapse/<token>``, then the result's own ``assumed`` lines, each as
    the plugin worded it: the autofocus switched off, a tracker that gave up, visits that had a
    problem, a companion that could not be written. The screen says *Done* because the recipe
    ended; the plugin's lines are what says whether the night was worth it. No ``timelapse``
    record that ended ``done`` and validates, and no line.
    """
    found = _timelapse_of(document)
    if found is None:
        return ()
    return (f"The time-lapse is in {found.folder}", *found.assumed)


#: ``PLATE_TO_NIS``'s ``focus-map`` and ``map`` with the skip of a stand whose autofocus does not
#: hold focus (D38, D29 amended): ``dataclasses.replace`` keeps ``actions`` and ``closed`` by
#: reference, so a later change of either in ``PLATE_TO_NIS`` still reaches this recipe, and the
#: pin of ``PLATE_TO_NIS.version`` still guards it. The five other shared steps are the objects
#: themselves.
_FOCUS_MAP: Final = replace(_shared("focus-map"), skip_when=_one_shot)
_MAP: Final = replace(_shared("map"), skip_when=_one_shot)

PLATE_TO_TIMELAPSE = Recipe(
    name="plate-to-timelapse",
    version=2,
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
        _shared("register"),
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
                Run("scan", _eye_scan_pairs, rerun_unless_closed=True, mosaic=True),
            ),
            _scanned_at_the_map,
            skip_when=_holds,
        ),
        _MAP,
        # D27: the operator's tool draws its marks screen for this question, and its button
        # waits for a first mark; the step's check is the same fact read on the server.
        Step(
            "marks",
            lambda f: "The objects marked",
            (parts_ask(MARKS_ASK, lambda f: ASK_MARKS.format()),),
            _marked,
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
                Run("timelapse", _timelapse_pairs),
            ),
            lambda f: f.unusable("timelapse"),
            reuses="the stand's kept camera calibration, checked on the plate",
        ),
    ),
    # A dry-run scan writes no frame, so no mosaic exists to mark (D14).
    dry_run_ends_after="map",
    # m5 §35 D2, amended by timelapse §4.3 D41: `register`'s holder; it never turns to the scan
    # objective, so needs no scan objective, and where the autofocus does not hold focus the
    # eye's path runs, so needs no autofocus that holds.
    needs=(MAP_OBJECTIVE, HOLDER_CENTRE),
)
