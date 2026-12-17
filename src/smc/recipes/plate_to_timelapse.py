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

A dry run ends after the map: it takes no frame, so no mosaic and no mark exist to follow (D14).
Pure: nothing here runs, moves or reads a file. The plugin's names are strings, never an import
(a recipe imports no backend of ``smc.hardware`` and no plugin).
"""

from __future__ import annotations

import json
from typing import Final

from pydantic import ValidationError

from smc.plugins.slots import CameraCalibration, TimelapseResult
from smc.recipes.plate_to_nis import (
    ASK_PLATE_ON,
    NO_PLATE,
    NO_WELLS,
    PLATE_TO_NIS,
)
from smc.recipes.shape import (
    MARKS_ASK,
    AskTemplate,
    Connect,
    Recipe,
    RecipeFacts,
    Run,
    Step,
    parts_ask,
)
from smc.run import RunDocument, StageStatus

__all__ = [
    "ASK_MARKS",
    "NOT_AT_THE_MAP",
    "NO_MAP_OBJECTIVE",
    "NO_MARK",
    "PLATE_TO_TIMELAPSE",
    "ROOT_COMPANION",
    "SHARED_STEPS",
    "SKIP_CALIBRATION",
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

#: The file a time-lapse's folder holds beside each position's: every position's images with
#: paths relative to the folder, for Bio-Formats (``smc.plugins.timelapse.companion``'s
#: ``COMPANION_NAME``, which a test pins to this).
ROOT_COMPANION: Final = "ome-tiff.companion.ome"

#: The keys of ``PLATE_TO_NIS``'s steps this recipe takes as its own, in order (D29).
SHARED_STEPS: Final = (
    "map-objective",
    "focus-map",
    "calibrate-map",
    "register-objective",
    "calibrate-register",
    "register",
    "map",
)


def _map(facts: RecipeFacts) -> str:
    return facts.map_objective or "the map objective"


def _registers_at_the_map(facts: RecipeFacts) -> bool:
    return facts.register_objective in (None, facts.map_objective)


def _turns(facts: RecipeFacts) -> str:
    """Every turn this recipe makes, by name, and no other (FM-14).

    The turn to the map objective; and, when the plate is registered at another objective, the
    turn there and back. It never turns to the scan objective, so the first ask does not name
    one: an operator's answer confirms the turns it reads, and one it does not name would be
    made unconfirmed.
    """
    if _registers_at_the_map(facts):
        return f"turns to {_map(facts)}"
    register = facts.register_objective or "the registration objective"
    return (
        f"turns to {_map(facts)}, to {register} to register the plate and back to "
        f"{_map(facts)}"
    )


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


PLATE_TO_TIMELAPSE = Recipe(
    name="plate-to-timelapse",
    version=1,
    title="From the plate to a tracked time-lapse",
    steps=(
        Step("stand", lambda f: "The stand", (Connect(),), _stand_closed),
        Step(
            "plate-on",
            lambda f: "The plate and the wells",
            (parts_ask("plate-on", lambda f: ASK_PLATE_ON.format(turns=_turns(f))),),
            _plate_on_closed,
        ),
        *(_shared(key) for key in SHARED_STEPS),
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
)
