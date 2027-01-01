"""The first recipe: from the plate on the stage to the position list loaded in NIS-Elements (m5 §28.3, ADR-0012).

Session 7's chain at the Ti2-E (#737), in the order it proved: the stand, the plate and the
wells clicked, the registration at the 10x, the turn to the 40x and its own calibration, the
fields, the scan with the cells counted as it goes, the density, the route, the report and the
list for NIS. Its three stops are the operator's (the owner, 2026-12-04): the plate on the
stage and the wells clicked, the focus by eye at the 10x (where the operator also locks the
autofocus), the focus by eye at the 40x. Each is counted in the timeline. It is the
**baseline** (#733): the plugins as they are, so that each later issue of the build is measured
against its minutes (#775 chooses the registration's wells but does not focus, m3 §33.8).

**Version 2** (#777, m5 §28.8) scans every well clicked at the 40x in its own focus. Version 1
took every well at the Z of the operator's focus in the first one, and the bottom differs by up
to 31 µm between the wells of one plate against a depth of field of about 1 µm. After the
registration, ``lock-register`` locks the autofocus again at the offset the operator's lock made
seen (``plate-walls`` switches it off for the walls), and ``map`` scans the wells clicked at the
10x under the lock: the page keeps that scan as the focus map (m5 §25 D1). The 40x scan then
runs with ``cell_focus=map``: each well's Z is the map's plus that well's anchor, which smc
measures by sweeps near the well's centre (m3 §21.12). The operator still focuses the 40x once,
in the first well clicked (the start anchor); #760 removes that last focus stop once the
stand's stacks say how to find the first sharp plane from below. A timeline of version 1 is
another recipe's (D15): it is finished on the bench, or the recipe starts in a new run document.

**Version 3** (#804, m5 §28.9) leaves no well out. Version 2's scan left out a well where no
anchor sweep found a peak (m3 §21.12 D23) and named it on the last line. Version 3 scans with
``unanchored=ask``: the scan anchors every well before its first field and, when one has no
anchor, ends waiting for the operator's focus there; the recipe drives to that well and asks
(``ASK_FOCUS_LEFT_OUT``), and the next click resumes the scan, which takes the operator's focus
as the well's anchor (m3 §21.12.8 D25). A timeline of version 2 is another recipe's (D16).

**Version 4** (#814, m5 §28.10) lets a restart of the map through. ``lock-register`` goes into
the head of ``map`` (``GoTo``, ``Engage``, then the fields and the scan), so that a restart of
``map`` locks again in the first well, after a STOP too (D20); and the map's scan and the
registration's calibration are flagged ``rerun_unless_closed`` (D21), so that a record the step
made and its own check refused (a map scan that kept no map, a calibration of another objective)
is made again by the next click rather than taken again. Fourteen steps. A timeline of version 3
is another recipe's (D24).

**Version 5** (#846, m5 §28.12) registers the plate at the stand's lowest-magnification
objective that can be used, whatever its name: three roles (D26). The operator's focus and
lock, the map and the map's calibration are the **map objective**'s (``[recipe]
map_objective``, version 4's registration objective); the walls are the **registration
objective**'s, the profile's override or the rule's choice (``choose_register_objective``:
the lowest magnification with a usable kept camera calibration, else the map objective, D27);
the scan is the scan objective's. The map objective's calibration goes into its turret
position's document (``calibrate-map``) before the turn to the registration objective, at the
operator's focus in the first well, since the map's ``scan-plan`` at another objective than the
plate's reads it there; it is skipped (``Run.skip_when``, D32) when the two objectives are one.
``map`` turns back to the map objective first, so that a restart of it after anything left
another objective in place locks at the map's (D31). Sixteen steps. On a stand with nothing
lower than the map objective, version 5 runs version 4's plugins, turns and stops in the same
order. A timeline of version 4 is another recipe's (D36).

**Version 6** (#924, m3 §34 D9) measures the plate's shift between the map objective and the
scan objective, which no profile held and nothing applied (the 40x positions were the 10x's,
about 40 µm off at the Ti2-E). After ``calibrate-scan`` and before ``lay-out``, the step
``shift`` runs ``objective-shift`` on the first ``SHIFT_WELLS`` wells clicked: two wall edges
of each, imaged at both objectives, the turret turning once per edge, with the scan objective
in place at the end, then drives back to the first well clicked, where the operator focused
at the scan objective and the scan starts. The value is the plate's, in the run document, and ``nis-export`` adds it
to the list; a run that measured none (an edge not found, wells that disagree) closes the step
and the list says it is not corrected. The first ask names these turns too (FM-14). The
profile's ``[recipe] measure_objective_shift = false`` skips the step (``SKIP_SHIFT``) and drops
the turns from the ask. Seventeen steps. A timeline of version 5 is another recipe's. Since
#1112 the step takes only a shift read on the texture (``measured_from``, m3 §34.10 D24): a
restart measures again a record that was not, and says why (``SHIFT_NOT_ON_TEXTURE``).

**Version 7** (#946, m5 §30.12) goes from the map to the list with no 40x scan (the owner,
2026-12-09: D50). The dark objects are found on the map's own frames (``objects``: ``cells``
with ``detector=dark-objects``), the 40x fields are chosen among them and ordered
(``fields``: ``route`` with ``selector=low-mag-survey`` at the scan objective, ``labels`` the
cells record's own classes and ``wall_margin_um=WALL_MARGIN_UM``), and ``nis-export`` writes
them with the plate's shift added. Both steps run the recipe's pairs alone
(``Run.own_pairs_only``, D52), so that the algorithm runs at its own defaults whatever the
bench saved; the algorithm is named by its registered names and nothing of it is imported
here (D53), so the collaborator's next release, or a stand-in in a test, runs with no change
of this module. ``focus-scan``, ``lay-out``, ``scan`` and ``results`` are gone; the turn to
the scan objective and its calibration stay, since ``shift`` reads them. The 40x scan by smc
is the bench's. The list carries no Z and no autofocus offset (D56), and ``done_notes`` says
what the run's end leaves to the operator: the wells left out of the list and why, the shift
not measured, the focus to make in NIS-Elements (D57). Fifteen steps, two operator answers.
A timeline of version 6 is another recipe's.

**Version 8** (#947, m5 §34) stops between the fields and the list. The step ``choice`` asks
the operator to check the 40x fields on each well, drawn large over the well's mosaic with the
objects, the route and the band left out along the wall, and to save the list (``ASK_CHOICE``);
the tool's ``choice`` screen is drawn for that question (``CHOICE_ASK``), and the band is the
one number it lets the operator change: *Choose again* runs ``route`` alone with
``fields_pairs(facts, wall_margin_um=...)``, the very pairs the step ``fields`` makes, so that
the two differ by the band only. Saving answers the question and ``export`` writes the latest
``route``, so the list is the choice the screen shows. Sixteen steps, three operator answers. A
timeline of version 7 is another recipe's.

**Version 9** (#988, m5 §30.14) brings back the focus at the scan objective, before the check
and the shift that run there. The turn to the scan objective moves no XY and lands Z about 47 µm
under where it was, which at the Ti2-E is anywhere from some 80 µm under the 40x's plane of
cells to 25 µm above it, over the map's last field: ``calibrate-scan`` and ``shift`` read the
field and the wall there. The step ``focus-scan`` drives to the first well clicked and asks the
operator to focus up from below to the first sharp plane of cells (``ASK_FOCUS_SCAN``, no lock);
the check and the shift then run in that plane. Seventeen steps, four operator answers. The
other changes are the words of the end: a ``Run`` ends its step in the recipe's words when it
failed (``Run.failed_words``): the three calibration checks say what an expert does on the
bench and that *Try again* then passes (``CHECK_ON_THE_BENCH``), and a plate with no object,
or where no field was chosen, names its wells and says to start a new plate (``NO_OBJECT_ON_PLATE``,
``NO_FIELD_ON_PLATE``); a well left out of the list says first that the map took no frame in it,
and how many of its frames were not read when only some were (``NO_FRAME``,
``UNLOCKED_SHARE``). A timeline of version 8 is another recipe's.

Since #1024 (m5 §30.14.7) the words of the end depend on what failed (``RecipeFacts.run_failure``,
words only, so no step and no version changes): the bench advice follows only the plugin's own
refusal of the check, ``fields`` says to start a new plate only when ``route`` chose no field and
otherwise keeps the plate (``ROUTE_ON_THE_BENCH``), and an empty plate names the wells that were
counted and the frames not read.

**Version 10** (#926, m5 §30.13) maps each well clicked at its own plane. Version 9 mapped every
well under the lock the operator took in the first one, at one autofocus offset: at the Ti2-E
the cells of two wells of one plate lay up to 13.6 µm apart under one offset, against a depth
of field of about 6 µm at the 10x. After the map step's ``GoTo`` and ``Engage``, ``well-planes``
sweeps each other well at the first's offset, moves the lock to the sharpest plane through the
offset, and asks in that well (``AskFor("well-plane", ...)``: ``CONFIRM_PLANE``, or
``FOCUS_PLANE_BY_HAND`` when it found none); the next click resumes it with the operator's
answer, read under the lock. The map's scan then engages each well at its own offset
(``well_offsets``), and refuses with ``PLANES_MISSING`` without them. A dry run skips the step
(``SKIP_PLANES``) and maps at one offset. The first ask and the turns are unchanged: the step
turns nothing. Seventeen steps; one more operator answer per well clicked after the first. A
timeline of version 9 is another recipe's. A wrong first focus is gone back to from another
well's question (m5 §30.13.8, #1046): the tool's *Focus {first} again* runs ``well-planes`` once
with ``REFOCUS_PAIRS``, which asks in the first well (``ASK_FOCUS_AGAIN``, refused without a
lock), and every other well is asked again from the new reference; no step, key or order
changes, so the version stays 10.

The recipe declares what it needs of a stand (``PLATE_TO_NIS.needs``, m5 §35 D2): both
objectives, the holder's centre and an autofocus that holds focus. The page says what a stand
lacks before the first step (``smc.recipes.needs``), so the steps below no longer meet it
halfway. In version 10 the profile's ``[recipe] measure_objective_shift = false`` also skips
``scan-objective``, ``focus-scan`` and ``calibrate-scan`` (``Step.skip_when``,
``SKIP_AT_THE_SCAN``, D8), since nothing then reads them, and the first ask names no turn to
the scan objective.

**Version 11** (#1074, m5 §36) lets the operator look at the fields at the 40x and edit them in
the tool at the question ``choice``: the edits are the run document's ``field_edits``, the
``route`` record stays the selector's proposal, and the step ``export`` runs ``fields-edit``
before ``nis-export`` (D4), so the list written is the proposal with the edits applied, and with
no edit the proposal itself. No question, step or key is added: the editor is a mode of the
``choice`` screen. A timeline of version 10 is another recipe's.

The objectives are the profile's ``[recipe]`` (D5) and the rule's (D27); the calibrations are the stand's kept ones
(``from_kept``, m3 §30.6, D4). **The registration's wells are smc's** in a real run (m5 §28.2
D3, m3 §33): ``plate-walls`` gets the plate and its orientation and chooses the wells from the
holder's estimate, and the wells clicked are the wells scanned only. A dry run measures
nothing, so it keeps ``plate-registration`` with the wells clicked at the holder's estimates
(``registration_refs``). Pure: nothing here runs, moves or reads a file.
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from typing import Final, TypeVar

from pydantic import BaseModel, ValidationError

from smc.plugins.slots import (
    WHY_WORDS,
    Z_MOVED_UNLOCKED,
    AskedWhy,
    CameraCalibration,
    CellsResult,
    FocusMapUse,
    NisExportResult,
    ObjectiveShiftResult,
    RouteResult,
    ScanPlanResult,
    ScanResult,
    WellPlanesCheckpoint,
    WellPlanesResult,
    WellRef,
    holder_estimate,
    normalise_well,
    signed_um,
    well_geometry,
    why_words,
)
from smc.recipes.needs import (
    AUTOFOCUS_HOLDS,
    HOLDER_CENTRE,
    MAP_OBJECTIVE,
    SCAN_OBJECTIVE,
)
from smc.recipes.shape import (
    CHOICE_ASK,
    AskTemplate,
    AskText,
    Connect,
    Engage,
    GoTo,
    Recipe,
    RecipeFacts,
    Run,
    Step,
    Turn,
    parts_ask,
    parts_ask_for,
)
from smc.run import RunDocument, StageStatus

__all__ = [
    "ASK_CHOICE",
    "ASK_FOCUS_AGAIN",
    "ASK_FOCUS_LEFT_OUT",
    "ASK_FOCUS_MAP",
    "ASK_FOCUS_SCAN",
    "ASK_PLATE_ON",
    "CHECK_ON_THE_BENCH",
    "CONFIRM_PLANE",
    "DETECTOR",
    "FOCUS_AT_THE_FLOOR",
    "FOCUS_NOT_LOCKED",
    "FOCUS_PLANE_BY_HAND",
    "MAP_AGAIN",
    "MAX_REFS",
    "NOT_LOCKED",
    "NO_FIELD",
    "NO_FIELD_ON_PLATE",
    "NO_FRAME",
    "NO_HOLDER",
    "NO_OBJECT",
    "NO_OBJECTS_FOUND",
    "NO_OBJECT_ON_PLATE",
    "NO_PLATE",
    "NO_RECIPE_OBJECTIVES",
    "NO_WELLS",
    "NO_Z",
    "OFFSET_NOT_MEASURED",
    "PLANES_MISSING",
    "PLATE_TO_NIS",
    "PLATE_UNLOCKED_SHARE",
    "PLATE_UNLOCKED_SHARE_ONE",
    "REFOCUS_PAIRS",
    "ROUTE_ON_THE_BENCH",
    "SELECTOR",
    "SHIFT_AGAIN",
    "SHIFT_NOT_ON_TEXTURE",
    "SHIFT_WELLS",
    "SKIP_AT_THE_SCAN",
    "SKIP_CALIBRATE_MAP",
    "SKIP_PLANES",
    "SKIP_SHIFT",
    "UNLOCKED_SHARE",
    "UNLOCKED_SHARE_ONE",
    "WALL_MARGIN_UM",
    "WELLS_NAMED",
    "Z_MOVED_UNLOCKED",
    "asked_plane",
    "asked_well",
    "done_notes",
    "fields_pairs",
    "map_turns",
    "registration_refs",
    "wells_left_out",
    "wells_named",
]

#: The questions below are written in parts (m5 §30.15 D100, D101): a headline, the steps to
#: do, and why. The tool draws them as a card and closes the steps with the press of its one
#: button, whose label it reads from its own state (never typed here, FM-155), so no question
#: says *then go on*. The sentence the strip and the bench show is derived: ``AskText.sentence``.
#:
#: The first stop (D2): the plate, the wells and every turn it confirms (D5, FM-14); ``turns``
#: is ``_turns``' (m5 §28.12 D31).
ASK_PLATE_ON = AskTemplate(
    "Put the plate on the stage",
    (
        "choose the plate in the list",
        "put it on the stage with A1 at the back left",
        "click the wells to scan on the map",
    ),
    "Going on confirms every turn the recipe makes: it {turns}.",
)
#: The second stop: the focus by eye at the map objective, and the lock there: the layer
#: engages only at an offset it has seen locked (m2 §12.2 D1), so ``map``'s engage relocks at
#: the operator's (m5 §28.8 D12, §28.10 D20, §28.12 D33). The operator's tool ends Live itself,
#: so the ask does not say to (m5 §30 D6).
ASK_FOCUS_MAP = AskTemplate(
    "Focus on the cells in {well} at {map}",
    ("find the cells with Live and the Z buttons", "lock the autofocus there"),
    "smc locks the autofocus again only where you lock it now.",
)
#: Why *go on* at ``focus-map`` is refused (m5 §28.13 D86): the map's ``Engage`` only repeats
#: the operator's lock (m2 §12.15 D27), so an answer with no lock at the map objective would
#: end at the map in other words, or, before #1045, in a lock from the floor 1.2 mm under the
#: cells. ``{why}`` is ``_not_locked``'s. Named ``NOT_LOCKED`` in the design; that name was
#: already D75's note of a well left out (below).
FOCUS_NOT_LOCKED: Final = (
    "{why}: lock the autofocus on the cells in {well} at {map}, then go on; smc locks it "
    "again only where you locked it"
)
#: Why *go on* is refused under a lock held at the offset's floor (m5 §28.13.5): the operator
#: has locked, and the thing left to do is the knob. The map's ``Engage`` never locks again
#: there (m2 §12.15 D27), and the operator reads *lowest offset*, not the layer's *floor*.
FOCUS_AT_THE_FLOOR: Final = (
    "the autofocus is locked at its lowest offset, where smc never locks again: turn the "
    "focus knob until the cells in {well} are sharp at {map}, then go on"
)
#: Why ``calibrate-map`` runs nothing when the plate is registered at the map objective (m5
#: §28.12 D32): ``calibrate-register`` measures that objective's calibration into the run
#: document, which the map's ``scan-plan`` reads for a plate of its own objective.
SKIP_CALIBRATE_MAP = (
    "the plate is registered at {map}, whose calibration the registration measures"
)
#: The question after a 40x scan that waits for the operator in a well no anchor sweep found a
#: peak in (m5 §28.9 D18): the recipe drives to the well's centre first, so Live shows it;
#: the operator may move within the well to find cells (the scan takes the well of the map's
#: nearest locked frame, m3 §21.12.8 D25). Version 7 runs no 40x scan and asks it no more;
#: the words and ``asked_well`` stay, as the reading of a version 6 scan's checkpoint and the
#: words the session's walk of ``AskFor`` is tested with.
ASK_FOCUS_LEFT_OUT = AskTemplate(
    "Focus on the cells in {well} at {scan}",
    (
        "focus up from below to the first sharp plane of cells, with Live and the Z buttons",
    ),
    "smc did not find the cells in {well}.",
)
#: The last stop of version 8 (m5 §34 D1): the operator checks the scan objective's fields on each
#: well and saves the list; the tool's own button says *Save the list* for it
#: (``smc.ui.tool.LABEL_SAVE_LIST``), and the band along the wall is changed on the screen.
ASK_CHOICE = AskTemplate(
    "Check the {scan} fields on each well",
    (
        "look at the fields drawn on each well",
        "change the band along the wall if needed",
    ),
)
#: The question after the turn to the scan objective (m5 §30.14 D71): the plane of the cells at
#: the scan objective is the operator's, found from below (the one wrong plane seen lay above
#: the right one, FM-287), in the first well clicked, where ``calibrate-scan`` then checks and
#: ``shift`` images the walls. No lock: the 40x's first lock from the floor is #539's.
ASK_FOCUS_SCAN = AskTemplate(
    "Focus on the cells in {well} at {scan}",
    (
        "focus up from below to the first sharp plane of cells, with Live and the Z buttons",
    ),
    "The camera check and the shift between the objectives are measured at this focus.",
)
#: The question after ``well-planes`` found a peak in a well and moved the lock to it (m5 §30.13
#: D63): the stage is in that well, Live shows it at that plane, and the operator confirms it or
#: focuses with the knob, the autofocus locked (the Z buttons move a drive the relock undoes,
#: #839). ``{dz}`` the sweep's difference from the first well's plane, signed, one decimal.
CONFIRM_PLANE: Final = AskTemplate(
    "Check the focus in {well} at {map}",
    (
        "look at the cells with Live",
        "if they are not sharp, lock the autofocus and turn the focus knob until they are",
    ),
    "smc focused {well} at {map}, {dz} µm from {first}'s plane.",
)
#: The question when ``well-planes`` found no plane it could take in a well (D63): ``{why}`` is
#: one of ``smc.plugins.well_planes.plugin.WHY_WORDS`` (or ``EDGE_WORDS``).
FOCUS_PLANE_BY_HAND: Final = AskTemplate(
    "Focus on the cells in {well} at {map}",
    ("lock the autofocus", "turn the focus knob until the cells are sharp"),
    "smc found no sharp plane of cells in {well} ({why}).",
)
#: The question in the first well after the operator pressed *Focus {first} again* at another
#: well's question (m5 §30.13.8 D91): ``well-planes`` locked there at the first focus's offset,
#: and the operator corrects it with the knob under the lock (a focus by eye and a lock would
#: be undone on the Ti2-E). ``{first}`` the first well clicked, ``{map}`` the map objective.
ASK_FOCUS_AGAIN: Final = AskTemplate(
    "Focus on the cells in {first} again, at {map}",
    (
        "lock the autofocus if it is not locked",
        "turn the focus knob until the cells are sharp",
    ),
    "smc then measures the other wells again from this focus.",
)
#: What the press of *Focus {first} again* adds to ``well-planes``' pairs, for that run only
#: (D90).
REFOCUS_PAIRS: Final = ("refocus_first=true",)
#: The map's scan with no usable ``well-planes`` record (D69): *Try again* restarts the step,
#: which measures them.
PLANES_MISSING: Final = "the wells' planes were not measured: press Try again"
#: Why ``well-planes`` runs nothing in a dry run (D69).
SKIP_PLANES: Final = (
    "a dry run measures nothing, so the wells are mapped at {first}'s offset"
)
#: What a failed check of a kept calibration adds for the tool's operator, after the plugin's
#: own refusal only (m5 §30.14 D72, D112): the plugin's sentences end with what an expert does
#: on the bench, and the tool has one button on its ended screen. ``{words}`` are the plugin's,
#: kept whole.
CHECK_ON_THE_BENCH = (
    "{words}; on this tool, ask an expert to do that on the bench, then press Try again"
)
#: What a ``route`` that failed for any cause but a plate with no field adds (m5 §30.14 D113):
#: its records are the plate's, which holds, so the map is kept and the bench is where to look.
ROUTE_ON_THE_BENCH: Final = (
    "{words}; the map is kept: on this tool, ask an expert to look at this on the bench, "
    "then press Try again"
)
#: What the next click does after the ``map`` step's check refused (m5 §28.10 D22): the step
#: restarts at its ``GoTo``, locks again in the first well clicked and, its scan flagged
#: ``rerun_unless_closed`` (D21), scans again; so the operator needs no bench tool. The
#: click is the one button of the operator's tool on its ended screen, whose label is
#: ``smc.ui.tool.LABEL_TRY_AGAIN`` (m5 §30 D7; a test pins the two together, for this module
#: imports no UI).
MAP_AGAIN = "press Try again to lock the autofocus in {well} and scan the wells again"

NO_RECIPE_OBJECTIVES = (
    "the profile names no [recipe] objectives: an expert adds map_objective and "
    "scan_objective"
)
NO_PLATE = "choose the plate on the Plate screen"
NO_WELLS = "click the wells to scan on the map"
NO_HOLDER = (
    "the profile has no [holder] plate_centre_xy_um: an expert registers the plate on "
    "the bench"
)

_M = TypeVar("_M", bound=BaseModel)

#: ``plate-walls`` takes 2 to 6 references (m3 §17.4): the first six wells clicked.
MAX_REFS = 6
#: ``objective-shift`` measures the shift on the first two wells clicked: two give the
#: wells' agreement, four turns over the plate (m3 §34 D9).
SHIFT_WELLS: Final = 2
#: Why the ``shift`` step runs nothing (m3 §34 D9): the profile's explicit skip.
SKIP_SHIFT: Final[str] = (
    "the profile's [recipe] measure_objective_shift is false, so the list is not "
    "corrected for the shift between {map} and {scan}"
)
#: Why the steps at the scan objective run nothing (m5 §35 D8, §30.14 D76): with the shift not
#: measured nothing reads the turn, the focus or the calibration there.
SKIP_AT_THE_SCAN: Final[str] = (
    "the profile's [recipe] measure_objective_shift is false, so nothing is measured at {scan}"
)
#: Why the ``shift`` step does not take the shift the document holds (m3 §34.10 D24): a record
#: written before #1043 (no ``measured_from``), whose value is the walls' fit, or one that does
#: not read as a shift. Said while the step measures again and at the head of its outcome.
SHIFT_NOT_ON_TEXTURE: Final[str] = (
    "the shift kept in this run document was not read on the texture both objectives show, "
    "so it is not used"
)
#: The ``shift`` step's words when its check refuses such a record: the next press measures again.
SHIFT_AGAIN: Final[str] = "{words}; press Try again to measure it again"

#: The collaborator's algorithm, by its registered names (m5 §30.12 D53): the cells stage's
#: detector and ``route``'s selector. Strings, never an import: whatever is registered under
#: these names runs, with no change here. The orderer is ``route``'s default.
DETECTOR: Final = "dark-objects"
SELECTOR: Final = "low-mag-survey"
#: The wall's exclusion measured on the Ti2-E's 10x frames (``docs/algorithms/low-mag-survey.md``,
#: *The wall band*): a stand's number, on ``route``, and the one parameter of the algorithm's
#: the recipe sets (D51).
WALL_MARGIN_UM: Final = 800.0
#: Why ``fields`` does not run: no usable ``cells`` record for its labels (D51). *Try again* reads
#: the same record, so the words say what to do instead (m5 §30.14 D74).
NO_OBJECTS_FOUND: Final = (
    "the objects found on this plate cannot be read: start a new plate, and an expert "
    "looks at the cells record on the bench"
)
#: Why ``fields`` does not run: the cells stage read the map and found no object in any well (m5
#: §30.14 D74). Nothing on the tool changes that, and *Try again* would run the same check on
#: the same records, so the words say to start a new plate and what to check on the bench.
#: ``{wells}`` is ``wells_named`` of the wells the record counts; the share of the frames not
#: read follows, when any was not (D114).
NO_OBJECT_ON_PLATE: Final = (
    "no object was found on the {map} frames of {wells}, so no {scan} field can be chosen: "
    "start a new plate, after checking on the bench that the wells hold cells and that the "
    "map is in focus"
)
#: The share an empty plate's line adds (D114, FM-154): ``{k}`` of the ``scan`` record's ``{n}``
#: frames, ``k > 0``; the singular for one.
PLATE_UNLOCKED_SHARE: Final = (
    "{k} of the plate's {n} {map} frames were not read: the autofocus was not locked on "
    "them"
)
PLATE_UNLOCKED_SHARE_ONE: Final = (
    "1 of the plate's {n} {map} frames was not read: the autofocus was not locked on it"
)
#: The ``fields`` step's words when ``route`` found objects but kept no field anywhere (m5
#: §30.14 D74, D113): what to do first (m5 §28.8 D13), route's own sentence last, whatever it is.
NO_FIELD_ON_PLATE: Final = (
    "no {scan} field was chosen on this plate ({n} objects on the {map} frames of "
    "{wells}): start a new plate, and an expert chooses the fields from this plate's run "
    "document on the bench; route said: {words}"
)

#: What the run's end says of a well of the map left out of the list, by the first cause that
#: holds (m5 §30.12 D57, §30.14 D75): ``{well}`` the well, ``{map}`` and ``{scan}`` the
#: objectives' labels, ``{n}`` the well's count of objects, ``{selector}`` ``SELECTOR``.
NO_FRAME: Final = (
    "{well}: the map took no {map} frame in it, so it is not in the list; scan it again "
    "on a new plate"
)
NOT_LOCKED: Final = (
    "{well}: the autofocus was not locked on its {map} frames, so its objects were not "
    "read and it is not in the list; scan it again on a new plate"
)
NO_OBJECT: Final = (
    "{well}: no object was found on its {map} frames, so it is not in the list; check on "
    "the bench that the well holds cells and that the map is in focus"
)
NO_FIELD: Final = (
    "{well}: {n} objects were found on its {map} frames, but {selector} kept no {scan} "
    "field there, so it is not in the list"
)
#: Said after ``NO_OBJECT`` or ``NO_FIELD`` when only some of a well's frames were not read (m5
#: §30.14 D75, FM-154): the cells stage skips an ``unlocked`` frame, so the count above is of the
#: others. ``{k}`` of the well's ``{n}`` frames.
UNLOCKED_SHARE: Final = (
    "{k} of its {n} {map} frames were not read: the autofocus was not locked on them"
)
#: The same for one frame (D114).
UNLOCKED_SHARE_ONE: Final = (
    "1 of its {n} {map} frames was not read: the autofocus was not locked on it"
)
#: What the run's end says of the list as a whole (D57): the shift not added, and no Z (D56).
OFFSET_NOT_MEASURED: Final = (
    "The list is not corrected for the shift between {map} and {scan}, which was not "
    "measured on this plate: in NIS-Elements the cells may lie off the centre of their "
    "fields."
)
NO_Z: Final = (
    "The list carries no Z and no autofocus offset: in NIS-Elements, focus at {scan} and "
    "switch the Perfect Focus on before you start the acquisition."
)


def _register(facts: RecipeFacts) -> str:
    return facts.register_objective or "the registration objective"


def _map(facts: RecipeFacts) -> str:
    return facts.map_objective or "the map objective"


def _scan(facts: RecipeFacts) -> str:
    return facts.scan_objective or "the scan objective"


def _well(facts: RecipeFacts) -> str:
    return facts.wells[0] if facts.wells else "the first well clicked"


def _not_locked(facts: RecipeFacts) -> str | None:
    """Why *go on* at ``focus-map`` is refused, in the order of D86 and m5 §28.13.5; ``None``: taken.

    A dry run never shows a lock (the demo's ``is_locked()`` reads ``False`` there, measured),
    and an autofocus that cannot hold focus continuously meets ``Engage``'s own refusal at the
    map, as before; neither is refused here. A stand not connected has no autofocus to read,
    which is why it is said before ``autofocus_can_engage``, ``False`` there too. A lock that
    could not be read is not one that reads off (FM-19), and a lock at the offset's floor is
    one the map's ``Engage`` refuses to repeat: said here, while the operator is at the cells,
    and not after the registration (FM-353).
    """
    if facts.dry_run:
        return None
    if not facts.connected:
        why = "the stand is not connected"
    elif not facts.autofocus_can_engage:
        return None
    elif facts.map_objective is not None and facts.objective != facts.map_objective:
        why = f"the turret reads {facts.objective or 'no objective'}, not {_map(facts)}"
    elif facts.autofocus_locked is None:
        why = "the autofocus's lock could not be read (the log says why)"
    elif not facts.autofocus_locked:
        why = "the autofocus does not read locked"
    elif facts.autofocus_at_floor:
        return FOCUS_AT_THE_FLOOR.format(well=_well(facts), map=_map(facts))
    else:
        return None
    return FOCUS_NOT_LOCKED.format(why=why, well=_well(facts), map=_map(facts))


#: Wells ``wells_named`` names in full; past it, the first ``WELLS_NAMED - 1`` and the count of the rest.
WELLS_NAMED: Final = 6


def wells_named(wells: Sequence[str]) -> str:
    """The wells as a sentence says them: ``B2``, ``B2 and B3``, ``B2, B3 and B4`` (m5 §30.14 D74).

    Up to ``WELLS_NAMED`` wells in the order given; more are the first five and ``and {k}
    more``, so that the line of a 24-well plate stays one line on the tool's screen (FM-205).
    No well is ``the wells clicked``: the refusal that names them never has none, and says
    something true if it does.
    """
    names = [str(well) for well in wells]
    if not names:
        return "the wells clicked"
    if len(names) > WELLS_NAMED:
        kept = names[: WELLS_NAMED - 1]
        return f"{', '.join(kept)} and {len(names) - len(kept)} more"
    if len(names) == 1:
        return names[0]
    return f"{', '.join(names[:-1])} and {names[-1]}"


def _registers_at_the_map(facts: RecipeFacts) -> bool:
    """The registration objective is the map's: version 4's turns (m5 §28.12 D26)."""
    return facts.register_objective in (None, facts.map_objective)


def map_turns(facts: RecipeFacts) -> str:
    """Every turn a recipe that never turns to the scan objective makes, by name, and no other (FM-14).

    The turn to the map objective; and, when the plate is registered at another objective, the
    turn there and back. The first ask of ``plate-to-timelapse`` says these, and so does the
    one of this recipe when the profile skips the steps at the scan objective (m5 §35 D8): an
    operator's answer confirms the turns it reads, and one it does not name would be made
    unconfirmed.
    """
    if _registers_at_the_map(facts):
        return f"turns to {_map(facts)}"
    return (
        f"turns to {_map(facts)}, to {_register(facts)} to register the plate and back to "
        f"{_map(facts)}"
    )


def _turns(facts: RecipeFacts) -> str:
    """Every turn the first ask confirms, by name (m5 §28.12 D31, FM-14).

    Version 4's words when the plate is registered at the map objective; otherwise the turn
    to the registration objective and back are named too, so that the operator's answer
    confirms each turn the recipe makes.
    """
    # Version 10 (m5 §35 D8): a profile that does not measure the shift skips the three steps
    # at the scan objective, so the recipe never turns there: the words are the map's alone.
    if not facts.measure_objective_shift:
        return map_turns(facts)
    # Version 6 (m3 §34 D9): the shift step turns between the map and the scan objectives,
    # once per edge, over the loaded plate; the first ask names those turns too.
    shift = (
        f", turning between {_map(facts)} and {_scan(facts)} to measure the shift "
        "between them"
    )
    if _registers_at_the_map(facts):
        return f"turns to {_map(facts)} and later to {_scan(facts)}{shift}"
    return (
        f"turns to {_map(facts)}, to {_register(facts)} to register the plate, back to "
        f"{_map(facts)} and later to {_scan(facts)}{shift}"
    )


def _stand_closed(facts: RecipeFacts) -> str | None:
    """The stand is open and the ``[recipe]`` objectives are named and on the turret (step 1).

    The map and the scan objectives are the profile's; the registration objective is checked
    too when it is another: the profile's override may name a label the turret lacks (the
    rule chooses among the turret's own labels).
    """
    if not facts.connected:
        return "the stand is not connected: press Connect"
    if facts.map_objective is None or facts.scan_objective is None:
        return NO_RECIPE_OBJECTIVES
    named = [facts.map_objective, facts.scan_objective]
    register = facts.register_objective
    if register is not None and register not in named:
        named.insert(1, register)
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


def _in_place(label: str | None, facts: RecipeFacts) -> str | None:
    """The turret reads ``label`` (the steps that turn: ``map-objective``, ``register-objective``, ``scan-objective``).

    A dry run turns no turret (the layer logs the turn and sends nothing): the line says so,
    so that a dry run that stops here is not read as a turret that did not answer.
    """
    if label is None:
        return NO_RECIPE_OBJECTIVES
    if facts.objective == label:
        return None
    now = facts.objective or "no objective"
    if facts.dry_run:
        return (
            f"a dry run turns no turret: {now} is in place, not {label}, so the steps "
            f"from here need the stand"
        )
    return f"the turret reads {now}, not {label}: turn it again"


def _calibrated_at_register(facts: RecipeFacts) -> str | None:
    """The run document's camera calibration is usable and of the registration objective (``calibrate-register``).

    The registration objective is the facts' chosen one (m5 §28.12 D27), so a calibration of
    the map objective left in the run document by a profile that registered there before is
    refused, and the step's ``rerun_unless_closed`` measures the chosen one's (FM-236).
    """
    problem = facts.unusable("camera-calibration")
    if problem is not None:
        return problem
    provider = facts.document.provider("camera-calibration")
    if provider is None:  # unreachable once the slot is usable
        return "the run document has no camera-calibration"
    try:
        found = CameraCalibration.model_validate(provider.result)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "result"
        return f"camera-calibration: result does not validate: {where}: {first['msg']}"
    if found.objective != facts.register_objective:
        return (
            f"the camera calibration is of {found.objective or 'no objective'}, not "
            f"{_register(facts)}"
        )
    return None


def registration_refs(facts: RecipeFacts) -> tuple[WellRef, ...] | str:
    """The references a **dry run's** ``plate-registration`` gets: the wells clicked, at the holder's estimates (m5 §28.2 D3).

    A real run no longer takes them: ``plate-walls`` chooses its wells (m3 §33). A dry run
    measures nothing, so it keeps this and the page shows the registration it would make.
    The first ``MAX_REFS`` wells of the page's selection, in click order, each at its centre in
    ``holder_estimate`` of the page's plate and orientation: session 7 recorded its references
    there without centring, 110 to 190 µm from the registered centres. One well clicked gets a
    second reference, the well of ``reachable_corners`` whose estimated centre is farthest from
    it (ties: the first listed), when it is another well: two wells far apart pin the rotation.
    A ``str`` is the refusal, with what to do.
    """
    if facts.holder_centre_um is None:
        return NO_HOLDER
    if facts.plate is None:
        return NO_PLATE
    if not facts.wells:
        return NO_WELLS
    try:
        plan = holder_estimate(
            facts.plate,
            facts.holder_centre_um,
            facts.orientation,
            mirrored=facts.mirrored,
        )
        chosen = [well_geometry(plan, well) for well in facts.wells[:MAX_REFS]]
        if len(chosen) == 1:
            only = chosen[0]
            farthest = None
            best = -1.0
            for corner in facts.reachable_corners:
                if normalise_well(corner) == only.well:
                    continue
                other = well_geometry(plan, corner)
                distance = math.hypot(
                    other.center_um[0] - only.center_um[0],
                    other.center_um[1] - only.center_um[1],
                )
                if distance > best:
                    best, farthest = distance, other
            if farthest is not None:
                chosen.append(farthest)
    except ValueError as exc:
        # A plate useq does not know or a well not on it: the text, raised by no one (FM-98).
        return str(exc)
    return tuple(
        WellRef(
            well=geometry.well, x_um=geometry.center_um[0], y_um=geometry.center_um[1]
        )
        for geometry in chosen
    )


def _walls_pairs(facts: RecipeFacts) -> tuple[str, ...] | str:
    """What the registration step runs with (m3 §33.7).

    A real run: ``plate`` and ``orientation`` and **no ``refs``**, so that ``plate-walls``
    chooses the wells from the holder's estimate; it needs the holder and the plate, which
    are refused here with what to do, before anything runs. A dry run measures nothing:
    ``plate``, ``refs`` at the holder's estimates of the wells clicked, and ``orientation``,
    dumped as the page's ``_walls_pairs`` dumps them, for ``plate-registration``.
    """
    if not facts.dry_run:
        if facts.holder_centre_um is None:
            return NO_HOLDER
        if facts.plate is None:
            return NO_PLATE
        return (f"plate={facts.plate}", f"orientation={facts.orientation}")
    refs = registration_refs(facts)
    if isinstance(refs, str):
        return refs
    dumped = json.dumps([ref.model_dump(mode="json") for ref in refs])
    return (
        f"plate={facts.plate}",
        f"refs={dumped}",
        f"orientation={facts.orientation}",
    )


def _map_pairs(facts: RecipeFacts) -> tuple[str, ...] | str:
    """The map's fields: the wells clicked at the map objective (m5 §28.8 D12, §28.12 D26).

    Only ``wells`` and ``objective``: the coverage is the profile's ``[suggest.scan-plan]``
    or the tool's default. The calibration is the run document's own when the plate was
    registered at the map objective (``calibrate-register``), else the map objective's
    position document (``calibrate-map``), which ``scan-plan`` reads for a plate of another
    objective: never the registration objective's, whose fields would be another size.

    For a plate registered elsewhere, the map objective's document must be usable here too,
    not only at ``calibrate-map``'s check: the facts are read again at every action (D27),
    and without the document ``scan-plan`` falls back to the profile's pixel size and an
    upright camera with an ``assumed`` line, placing every field wrong on a turned camera
    (the adversarial review of #846).
    """
    if facts.map_objective is None:
        return NO_RECIPE_OBJECTIVES
    if not facts.wells:
        return NO_WELLS
    if not _registers_at_the_map(facts) and facts.map_calibration_problem is not None:
        return facts.map_calibration_problem
    return (f"wells={','.join(facts.wells)}", f"objective={facts.map_objective}")


def _map_is_register(facts: RecipeFacts) -> str | None:
    """``calibrate-map``'s skip: D32's text when the plate is registered at the map objective."""
    if not _registers_at_the_map(facts):
        return None
    return SKIP_CALIBRATE_MAP.format(map=_map(facts))


def _map_calibrated(facts: RecipeFacts) -> str | None:
    """``calibrate-map``'s check: nothing to check when it was skipped, else the map objective's document (D32)."""
    if _registers_at_the_map(facts):
        return None
    return facts.map_calibration_problem


def _mapped(facts: RecipeFacts) -> str | None:
    """The page's kept map is readable and of the map objective (``map``).

    A dry run's scan writes no frame, so no map is kept: there the step is closed when the
    scan is usable (D14), and the recipe ends after it. Otherwise a problem ends with what
    the next click does (m5 §28.10 D22): the click locks again and scans again, so the
    operator is never sent to the bench for a map the recipe can make.
    """
    if facts.dry_run:
        return facts.unusable("scan")
    problem = facts.focus_map_problem
    if problem is None:
        return None
    return f"{problem.removesuffix('.')}; {MAP_AGAIN.format(well=_well(facts))}"


def _map_scan_pairs(facts: RecipeFacts) -> tuple[str, ...] | str:
    """Only locked frames make the map (FM-154): the 10x scan requires the lock, each well at its own offset.

    A dry run locks nothing: ``map``'s engage is the commanded outcome and the stand still
    reads the autofocus off, so ``required`` would refuse the dry run's own map scan before
    D14's end. It takes no frame and keeps no map either way, so a dry run asks for the lock
    ``if-engaged`` and walks the fields, with no offsets (it measured none, m5 §30.13 D69).

    A real run passes every well's offset from the ``well-planes`` record when it is ``done``
    (D68, D69); without one it refuses with ``PLANES_MISSING``, so that no well is mapped at
    the first well's plane while the record says otherwise.
    """
    if facts.dry_run:
        return ("autofocus=if-engaged",)
    measured = _result_of(facts.document, "well-planes", WellPlanesResult)
    if measured is None:
        return PLANES_MISSING
    offsets = {plane.well: plane.pfs_offset for plane in measured.planes}
    return ("autofocus=required", f"well_offsets={json.dumps(offsets)}")


def _planes_pairs(facts: RecipeFacts) -> tuple[str, ...] | str:
    """``well-planes``' one pair: the wells clicked, in click order, as JSON; the first is the reference (D69)."""
    if not facts.wells:
        return NO_WELLS
    return (f"wells={json.dumps(list(facts.wells))}",)


def _no_planes_in_a_dry_run(facts: RecipeFacts) -> str | None:
    """``well-planes``' skip in a dry run (D69): it measures nothing, so the map keeps one offset."""
    if not facts.dry_run:
        return None
    return SKIP_PLANES.format(first=_well(facts))


def _planes_checkpoint(document: RunDocument) -> WellPlanesCheckpoint | None:
    """The ``well-planes`` record's checkpoint when the record is ``failed`` and it validates; else ``None`` (FM-125)."""
    record = document.provider("well-planes")
    if (
        record is None
        or record.status is not StageStatus.failed
        or record.checkpoint is None
    ):
        return None
    try:
        return WellPlanesCheckpoint.model_validate(record.checkpoint)
    except ValidationError:
        return None


def asked_plane(document: RunDocument) -> str | None:
    """The well ``well-planes`` waits for the operator in, or ``None`` (m5 §30.13 D63).

    The checkpoint's ``asked_well`` when the record is ``failed`` with a checkpoint that
    validates, as ``asked_well`` reads the scan's. A checkpoint with no question (a STOP or a
    failure between two wells) asks nothing: the step ends on the plugin's own words.
    """
    saved = _planes_checkpoint(document)
    return None if saved is None else saved.asked_well


def _request_plane(facts: RecipeFacts, well: str) -> AskText:
    """The question for ``well``, by why it was asked (D63): confirm the plane, or focus by hand."""
    saved = _planes_checkpoint(facts.document)
    first = _well(facts)
    if saved is not None and saved.refocus and saved.asked_well == well:
        # m5 §30.13.8 D91: the operator went back to the first well from another's question.
        return ASK_FOCUS_AGAIN.format(first=well, map=_map(facts))
    if saved is None or saved.asked is None or saved.asked_well != well:
        # The checkpoint changed between the subject and the text: the hand's words hold.
        return FOCUS_PLANE_BY_HAND.format(
            well=well, map=_map(facts), why=WHY_WORDS["no-lock"]
        )
    if saved.asked == "confirm" and saved.dz_um is not None:
        return CONFIRM_PLANE.format(
            well=well, map=_map(facts), dz=signed_um(saved.dz_um), first=first
        )
    asked: AskedWhy = "no-lock" if saved.asked == "confirm" else saved.asked
    return FOCUS_PLANE_BY_HAND.format(
        well=well,
        map=_map(facts),
        why=why_words(asked, range_um=saved.range_um, first=first, edge=saved.edge),
    )


def _first_well(facts: RecipeFacts) -> str | None:
    """The restart subject of ``well-plane`` (m5 §30.13.8 D94): the first well clicked, the reference."""
    return facts.wells[0] if facts.wells else None


def _refuse_plane(facts: RecipeFacts, well: str) -> str | None:
    """Why *go on* at a ``well-plane`` question is refused at the click; ``None``: taken (D95).

    Only the first well's question, after a focus again, is refused without a lock: its answer
    is the operator's own lock, read with no engage (D92). Another well's question refuses a
    lock at the offset's floor and nothing else (m5 §28.13.5): its offset is the one the map's
    scan engages at there (D68), and from the floor the scan would take a first lock in a plane
    the operator never saw. The rest is the tool's to decide on resume, as before (D64).
    """
    if well == _first_well(facts):
        return _not_locked(facts)
    if facts.dry_run or not facts.autofocus_at_floor:
        return None
    return FOCUS_AT_THE_FLOOR.format(well=well, map=_map(facts))


def asked_well(document: RunDocument) -> str | None:
    """The well a version 6 scan waits for the operator's focus in, or ``None`` (m5 §28.9.3).

    The ``scan`` record's ``focus_map.asked_well`` when the record is ``failed`` and holds a
    checkpoint whose ``focus_map`` validates as a ``FocusMapUse``. A checkpoint this smc does
    not read is no question: the step stops on the scan's own words.
    """
    record = document.provider("scan")
    if (
        record is None
        or record.status is not StageStatus.failed
        or record.checkpoint is None
    ):
        return None
    try:
        use = FocusMapUse.model_validate(record.checkpoint.get("focus_map"))
    except ValidationError:
        return None
    return use.asked_well


def _from_kept(facts: RecipeFacts) -> tuple[str, ...]:
    return ("from_kept=true",)


def _check_failed(facts: RecipeFacts, words: str) -> str:
    """The step's words when the check of a kept calibration failed: after the plugin's own refusal, its words and what to do on the tool (m5 §30.14 D72, D112).

    Every refusal of ``from_kept`` ends with what an expert does on the bench (m3 §30.5), and
    the check runs where the stage stands: an expert who moves it to a field with cells, or
    measures the calibration there, lets *Try again* pass. A full stop that ends the plugin's
    sentence is dropped, so that the ``;`` that follows is not preceded by one.

    Any other failure keeps its words as they are (``facts.run_failure`` is not
    ``plugin-refusal``): a halt says *press Resume*, the tool's own button, and "that" would
    point at nothing; a folder that cannot be made, a camera's exception or a record of another
    objective say their own.
    """
    if facts.run_failure != "plugin-refusal":
        return words
    return CHECK_ON_THE_BENCH.format(words=words.rstrip().removesuffix("."))


def _shift_pairs(facts: RecipeFacts) -> tuple[str, ...] | str:
    """What ``objective-shift`` runs with in the ``shift`` step (m3 §34 D9).

    The map objective is the origin and the scan objective the target, the first
    ``SHIFT_WELLS`` wells clicked, the turns confirmed by the first ask (FM-14), and the
    calibrations: the scan objective's position document (``calibrate-scan``'s), with the map
    objective's (``calibrate-map``'s) before it when the plate is not registered at the map
    objective; else the map's is the run document's own (``calibrate-register``'s). A
    document whose turret position is not known refuses the run here, with what to do.
    """
    if facts.map_objective is None or facts.scan_objective is None:
        return NO_RECIPE_OBJECTIVES
    if not facts.wells:
        return NO_WELLS
    documents = []
    if not _registers_at_the_map(facts):
        if facts.map_calibration_document is None:
            return facts.map_calibration_problem or _no_document(facts.map_objective)
        documents.append(str(facts.map_calibration_document))
    if facts.scan_calibration_document is None:
        return facts.scan_calibration_problem or _no_document(facts.scan_objective)
    documents.append(str(facts.scan_calibration_document))
    return (
        f"origin={facts.map_objective}",
        f"target={facts.scan_objective}",
        f"wells={json.dumps(list(facts.wells[:SHIFT_WELLS]))}",
        "confirm_turns=true",
        f"calibrations={json.dumps(documents)}",
    )


def _no_document(objective: str) -> str:
    return (
        f"the turret position of {objective} is not known, so its calibration document "
        "cannot be named: an expert checks the turret's labels"
    )


def _shift_not_measured(facts: RecipeFacts) -> str | None:
    """``shift``'s skip: the profile's ``[recipe] measure_objective_shift = false`` (m3 §34 D9)."""
    if facts.measure_objective_shift:
        return None
    return SKIP_SHIFT.format(map=_map(facts), scan=_scan(facts))


def _nothing_at_the_scan(facts: RecipeFacts) -> str | None:
    """The skip of the three steps at the scan objective: the shift is not measured, so nothing reads them (m5 §35 D8, §30.14 D76).

    ``scan-objective``, ``focus-scan`` and ``calibrate-scan`` exist for ``shift``, which
    images the plate at the scan objective; ``route`` takes that objective's pixel size from
    the turret or the profile, not from ``calibrate-scan``'s document. ``None``: the key is
    true and the steps run.
    """
    if facts.measure_objective_shift:
        return None
    return SKIP_AT_THE_SCAN.format(scan=_scan(facts))


def _shift_not_on_texture(facts: RecipeFacts) -> str | None:
    """Why the usable ``objective-shift`` record is not taken, ``None`` when it is or there is none (m3 §34.10 D24).

    A record written before #1043 has no ``measured_from``: its shift is the walls' fit, about
    110 µm off on the Ti2-E on 2026-12-15, and ``nis-export`` applies none of it (D17), so a
    step left open after its measure took it as already done and wrote the list uncorrected. A
    record that does not read as a shift is data that is not one (FM-125) and is not taken
    either. ``None`` when the step is skipped or nothing usable is there: the run says its own.
    """
    if (
        not facts.measure_objective_shift
        or facts.unusable("objective-shift") is not None
    ):
        return None
    shift = _result_of(facts.document, "objective-shift", ObjectiveShiftResult)
    if shift is not None and shift.measured_from == "texture":
        return None
    return SHIFT_NOT_ON_TEXTURE


def _shift_closed(facts: RecipeFacts) -> str | None:
    """``shift``'s check: nothing when skipped, else a usable record whose shift was read on the texture.

    A ``done`` record with no shift closes it (m5 §30.12 D57): the list is written
    uncorrected and says so, and the operator is not stopped. A record of the walls' fit does
    not (m3 §34.10 D24): the step's ``rerun_unless_closed`` measures it again.
    """
    if not facts.measure_objective_shift:
        return None
    problem = facts.unusable("objective-shift")
    if problem is not None:
        return problem
    why = _shift_not_on_texture(facts)
    return None if why is None else SHIFT_AGAIN.format(words=why)


def _objects_pairs(facts: RecipeFacts) -> tuple[str, ...]:
    """The ``objects`` step's one pair: the detector by its registered name (m5 §30.12 D51, D53)."""
    return (f"detector={DETECTOR}",)


def fields_pairs(
    facts: RecipeFacts, *, wall_margin_um: float = WALL_MARGIN_UM
) -> tuple[str, ...] | str:
    """What ``route`` runs with in the ``fields`` step (m5 §30.12 D51), and in the tool's *Choose again* (m5 §34 D4).

    The selector by its name, the scan objective's field, the wall margin, and the
    labels: the ``cells`` record's own classes, read from the document at the action and
    never named here, so that a detector registered under ``DETECTOR`` with another class
    needs no change. The record is data (FM-125): one that does not validate is refused in
    words, never raised. ``wall_margin_um`` is the stand's ``WALL_MARGIN_UM`` for the step
    and the band the operator typed for *Choose again*: one function makes both lists of
    pairs, so that they differ by the band only.
    """
    if facts.scan_objective is None:
        return NO_RECIPE_OBJECTIVES
    if facts.unusable("cells") is not None:
        return NO_OBJECTS_FOUND
    record = facts.document.provider("cells")
    if record is None:  # unreachable once the slot is usable
        return NO_OBJECTS_FOUND
    try:
        found = CellsResult.model_validate(record.result)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "result"
        return f"cells: result does not validate: {where}: {first['msg']}"
    if not found.classes:
        return NO_OBJECTS_FOUND
    if _objects_counted(found) == 0:
        # Nothing for ``route`` to choose among: its own refusal would end with *Try again*,
        # which runs it on the same record (m5 §30.14 D74). *Choose again* refuses the same.
        refused = NO_OBJECT_ON_PLATE.format(
            map=_map(facts),
            scan=_scan(facts),
            wells=wells_named(_wells_counted(found, facts)),
        )
        return refused + _frames_not_read(facts)
    return (
        f"selector={SELECTOR}",
        f"objective={facts.scan_objective}",
        f"wall_margin_um={wall_margin_um:g}",
        f"labels={json.dumps(list(found.classes))}",
    )


def _objects_counted(found: CellsResult) -> int:
    """Every object the ``cells`` record counts, over every well and every class."""
    return sum(n for counts in found.counts.values() for n in counts.values())


def _wells_counted(found: CellsResult | None, facts: RecipeFacts) -> tuple[str, ...]:
    """The wells a line about a plate with nothing to list names: those the ``cells`` record counts, in its order (m5 §30.14 D114).

    The wells clicked only when the record counts none or cannot be read: a well clicked
    whose frames no record counts was not read, so saying it holds nothing would be a guess.
    """
    counted = () if found is None else tuple(found.counts)
    return counted or facts.wells


def _frames_not_read(facts: RecipeFacts) -> str:
    """What the empty plate's line adds for the map's frames that were not read (m5 §30.14 D114, FM-154).

    The cells stage skips an ``unlocked`` frame, so "no object was found" is of the others: the
    operator who lost the lock must not be sent to look for missing cells. ``""`` when every
    frame was read, or when the ``scan`` record cannot be read (FM-125): it adds nothing.
    """
    scan = _result_of(facts.document, "scan", ScanResult)
    if scan is None:
        return ""
    k = sum(1 for frame in scan.frames if frame.focus == "unlocked")
    if k == 0:
        return ""
    share = PLATE_UNLOCKED_SHARE_ONE if k == 1 else PLATE_UNLOCKED_SHARE
    return "; " + share.format(k=k, n=len(scan.frames), map=_map(facts))


def _fields_failed(facts: RecipeFacts, words: str) -> str:
    """The ``fields`` step's words when ``route`` ended ``failed`` (m5 §30.14 D74, D113, §28.8 D13).

    When ``route`` chose no field (``facts.run_failure`` is ``no-field``), what to do comes
    first and route's sentence last: nothing on the tool changes it and *Try again* runs
    ``route`` on the same records, so the words say to start a new plate (a plate with no object
    never gets here: ``fields_pairs`` refuses it). Any other failure is the profile's, the
    records' or the code's: ``route`` moves nothing and reads records the plate already has, so
    the plate and its map are good and only the bench can change the outcome
    (``ROUTE_ON_THE_BENCH``). The count is read from the ``cells`` record as data (FM-125): one
    that cannot be read counts ``0`` and the line still says what to do.
    """
    if facts.run_failure != "no-field":
        return ROUTE_ON_THE_BENCH.format(words=words.rstrip().removesuffix("."))
    found = _result_of(facts.document, "cells", CellsResult)
    return NO_FIELD_ON_PLATE.format(
        scan=_scan(facts),
        map=_map(facts),
        n=0 if found is None else _objects_counted(found),
        wells=wells_named(_wells_counted(found, facts)),
        words=words,
    )


def _result_of(document: RunDocument, slot: str, model: type[_M]) -> _M | None:
    """The ``done`` record of ``slot`` read as ``model``, or ``None``: missing, not done, or not valid (FM-125)."""
    record = document.provider(slot)
    if record is None or record.status is not StageStatus.done:
        return None
    try:
        return model.model_validate(record.result)
    except ValidationError:
        return None


def wells_left_out(
    document: RunDocument, *, map_objective: str | None, scan_objective: str | None
) -> tuple[str, ...]:
    """What the run's end says of each well of the map with no stop in the route, in the plan's order (m5 §30.12 D57).

    The first cause that holds, read from the frames of the well in the ``scan`` record (m5
    §30.14 D75): it holds no frame (``NO_FRAME``), every frame of it is ``unlocked``
    (``NOT_LOCKED``: the cells stage skips those, and only those, FM-154), the cells record
    holds no object in it (``NO_OBJECT``), else the selector kept no field among its objects
    (``NO_FIELD``). The last two say, after ``; ``, how many of the well's frames were not read
    when some, not all, were ``unlocked`` (``UNLOCKED_SHARE``): the count of objects is of the
    others. Frames ``off`` or ``none`` are read ones. The records are read as data: a missing
    or invalid ``scan-plan``, ``scan``, ``cells`` or ``route`` record says nothing, as the
    session's line for a version 6 scan did.
    """
    # The route first: until it is written (every refresh of the tool before the run's end)
    # nothing else is read, and the map's scan of thousands of frames is not validated.
    route = _result_of(document, "route", RouteResult)
    if route is None:
        return ()
    plan = _result_of(document, "scan-plan", ScanPlanResult)
    cells = _result_of(document, "cells", CellsResult)
    scan = _result_of(document, "scan", ScanResult)
    if plan is None or cells is None or scan is None:
        return ()
    names = {
        "map": map_objective or "the map objective",
        "scan": scan_objective or "the scan objective",
        "selector": SELECTOR,
    }
    stopped = {stop.well for stop in route.positions}
    # Per well: how many frames the map took, and how many of them the cells stage skipped.
    taken: dict[str, int] = {}
    unlocked: dict[str, int] = {}
    for frame in scan.frames:
        taken[frame.well] = taken.get(frame.well, 0) + 1
        if frame.focus == "unlocked":
            unlocked[frame.well] = unlocked.get(frame.well, 0) + 1
    notes: list[str] = []
    for well in plan.wells:
        if well in stopped:
            continue
        n = taken.get(well, 0)
        k = unlocked.get(well, 0)
        if n == 0:
            notes.append(NO_FRAME.format(well=well, **names))
            continue
        if k == n:
            notes.append(NOT_LOCKED.format(well=well, **names))
            continue
        count = sum(cells.counts.get(well, {}).values())
        if count == 0:
            note = NO_OBJECT.format(well=well, **names)
        else:
            note = NO_FIELD.format(well=well, n=count, **names)
        if 0 < k < n:
            share = UNLOCKED_SHARE_ONE if k == 1 else UNLOCKED_SHARE
            note += "; " + share.format(k=k, n=n, **names)
        notes.append(note)
    return tuple(notes)


def done_notes(
    document: RunDocument, *, map_objective: str | None, scan_objective: str | None
) -> tuple[str, ...]:
    """Every line the run's end says beyond its time: the wells left out, then the list's own (m5 §30.12 D57).

    ``wells_left_out``, then ``OFFSET_NOT_MEASURED`` when the ``nis-export`` record added no
    shift (``offset_um`` ``None``, #924's D10) and ``NO_Z`` when it carries no Z (D56). A
    ``nis-export`` record that is missing or does not validate adds neither line.
    """
    names = {
        "map": map_objective or "the map objective",
        "scan": scan_objective or "the scan objective",
    }
    notes = list(
        wells_left_out(
            document, map_objective=map_objective, scan_objective=scan_objective
        )
    )
    exported = _result_of(document, "nis-export", NisExportResult)
    if exported is not None:
        if exported.offset_um is None:
            notes.append(OFFSET_NOT_MEASURED.format(**names))
        if exported.z_mode == "none":
            notes.append(NO_Z.format(**names))
    return tuple(notes)


def _proposal_unusable(facts: RecipeFacts) -> str | None:
    """Why the selector's proposal, the latest ``route`` record other than ``fields-edit``'s, cannot be read (m5 §36 D4).

    The steps ``fields`` and ``choice`` close on the proposal, not on the list: a
    ``fields-edit`` that failed at ``export`` (edits of another choice) would otherwise
    reopen ``fields`` and run ``route`` again over the operator's edits.
    """
    return facts.document.unusable(
        "route", profile=facts.profile, dry_run=facts.dry_run, reader="fields-edit"
    )


PLATE_TO_NIS = Recipe(
    name="plate-to-nis",
    version=11,
    title="From the plate to the NIS list",
    steps=(
        Step("stand", lambda f: "The stand", (Connect(),), _stand_closed),
        Step(
            "plate-on",
            lambda f: "The plate and the wells",
            (parts_ask("plate-on", lambda f: ASK_PLATE_ON.format(turns=_turns(f))),),
            _plate_on_closed,
        ),
        Step(
            "map-objective",
            lambda f: f"{_map(f)} in place",
            (Turn("map"),),
            lambda f: _in_place(f.map_objective, f),
        ),
        Step(
            "focus-map",
            lambda f: f"The focus at {_map(f)}",
            (
                GoTo(),
                parts_ask(
                    "focus-map",
                    lambda f: ASK_FOCUS_MAP.format(well=_well(f), map=_map(f)),
                    refuse_when=_not_locked,
                ),
            ),
            lambda f: None,
        ),
        # m5 §28.12 D31, D32: the map objective's calibration, into its turret position's
        # document, at the operator's focus in the first well and before the turn to the
        # registration objective; the map's scan-plan reads it there for a plate of another
        # objective. Skipped when the plate is registered at the map objective.
        Step(
            "calibrate-map",
            lambda f: f"The camera at {_map(f)}",
            (
                Run(
                    "camera-calibration",
                    _from_kept,
                    into="objective-doc",
                    skip_when=_map_is_register,
                    failed_words=_check_failed,
                ),
            ),
            _map_calibrated,
            reuses="the stand's kept camera calibration, checked on the plate",
        ),
        # The turn's line says why this objective (D30); in place, as on a stand with nothing
        # lower than the map objective, it turns nothing.
        Step(
            "register-objective",
            lambda f: f"{_register(f)} in place",
            (Turn("register"),),
            lambda f: _in_place(f.register_objective, f),
        ),
        Step(
            "calibrate-register",
            lambda f: f"The camera at {_register(f)}",
            # m5 §28.10 D21 (#800, item 1): a calibration of another objective than the
            # registration's, after the turret was turned during the focus, is measured again
            # once the turret is back, not taken again at every click.
            (
                Run(
                    "camera-calibration",
                    _from_kept,
                    rerun_unless_closed=True,
                    failed_words=_check_failed,
                ),
            ),
            _calibrated_at_register,
            reuses="the stand's kept camera calibration, checked on the plate",
        ),
        # The wells of the registration are smc's in a real run (m3 §33): the wells clicked are
        # the wells scanned. A dry run keeps the clicked wells as references (D9).
        Step(
            "register",
            lambda f: f"The plate registered at {_register(f)}",
            (Run("plate-walls", _walls_pairs, in_dry_run="plate-registration"),),
            lambda f: f.unusable("plate"),
        ),
        # The map turns back to the map objective first (m5 §28.12 D31): a restart of it after
        # anything left another objective in place turns, then locks; in place it turns
        # nothing. plate-walls switched the autofocus off for the walls (FM-223), and so did
        # a turn (FM-12): it is locked again in the first well, at the offset the operator
        # locked at focus-map (D12, D13, D33), at the head of the map's own step, so that every
        # restart of it locks again, after a STOP too (m5 §28.10 D20). The GoTo stays before
        # the Engage: a lock over a wall follows its reference to another plane. The wells
        # clicked are then scanned at the map objective under the lock: the page keeps the
        # scan as the focus map (m5 §25 D1). It counts no cells. A scan the step made that kept
        # no map is scanned again on the next click (D21).
        Step(
            "map",
            lambda f: f"The focus map at {_map(f)}",
            (
                Turn("map"),
                GoTo(),
                Engage(),
                # Version 10 (m5 §30.13 D69): each well clicked but the first swept at the
                # first's offset and its plane taken as an offset, asked in the well; the
                # map's scan then engages each well at its own. Skipped in a dry run.
                Run(
                    "well-planes",
                    _planes_pairs,
                    # m5 §30.13.8 (#1046): the first well's question after a focus again
                    # refuses an answer without a lock, the questions start again from it,
                    # and the press runs the tool once with REFOCUS_PAIRS.
                    asks=parts_ask_for(
                        "well-plane",
                        lambda f: asked_plane(f.document),
                        _request_plane,
                        refuse_when=_refuse_plane,
                        restart=_first_well,
                        restart_pairs=REFOCUS_PAIRS,
                    ),
                    skip_when=_no_planes_in_a_dry_run,
                ),
                Run("scan-plan", _map_pairs),
                Run("scan", _map_scan_pairs, rerun_unless_closed=True, mosaic=True),
            ),
            _mapped,
        ),
        Step(
            "scan-objective",
            lambda f: f"{_scan(f)} in place",
            (Turn("scan"),),
            lambda f: _in_place(f.scan_objective, f),
            skip_when=_nothing_at_the_scan,
        ),
        # Version 9 (m5 §30.14 D71): the turn lands the 40x anywhere from about 80 µm under its
        # plane of cells to 25 µm above it, over the map's last field, and the check of the
        # kept calibration and the shift's wall edges are imaged there. The operator goes to the
        # first well clicked and focuses up from below (version 6's step and words), so that
        # both run in the plane of the cells. No lock (#539) and no check: the answer is the
        # operator's, and `calibrate-scan` is the check that follows it.
        Step(
            "focus-scan",
            lambda f: f"The focus at {_scan(f)}",
            (
                GoTo(),
                parts_ask(
                    "focus-scan",
                    lambda f: ASK_FOCUS_SCAN.format(well=_well(f), scan=_scan(f)),
                ),
            ),
            lambda f: None,
            skip_when=_nothing_at_the_scan,
        ),
        Step(
            "calibrate-scan",
            lambda f: f"The camera at {_scan(f)}",
            (
                Run(
                    "camera-calibration",
                    _from_kept,
                    into="objective-doc",
                    failed_words=_check_failed,
                ),
            ),
            lambda f: f.scan_calibration_problem,
            reuses="the stand's kept camera calibration, checked on the plate",
            skip_when=_nothing_at_the_scan,
        ),
        # Version 6 (m3 §34 D9): the plate's shift between the map and the scan objectives,
        # from two wall edges of the first two wells clicked, at the scan objective that
        # scan-objective turned to and with calibrate-scan's document. A `done` record with no
        # shift closes it: the list says it is not corrected; one not read on the texture does
        # not, and a restart measures it again (m3 §34.10 D24). Skipped when the profile says so.
        # The plugin leaves the stage at its last wall frame (D2), over a wall: the GoTo brings
        # it back to the first well clicked, after a restart from a STOP too (#924's Plan
        # deviation), so that the run ends with a well under the objective.
        Step(
            "shift",
            lambda f: f"The shift between {_map(f)} and {_scan(f)}",
            (
                Run(
                    "objective-shift",
                    _shift_pairs,
                    skip_when=_shift_not_measured,
                    rerun_unless_closed=True,
                    not_taken=_shift_not_on_texture,
                ),
                GoTo(),
            ),
            _shift_closed,
        ),
        # Version 7 (m5 §30.12 D50, D51): the map's own frames read by the collaborator's
        # detector, then the scan objective's fields chosen among the objects and ordered by
        # the collaborator's selector, each with the recipe's pairs alone (D52) and by its
        # registered name (D53). Offline, nothing moves. A STOP ends the step `stopped`; the
        # next click continues the cells from their checkpoint and keeps a route that ended
        # `done` (D58, FM-236).
        Step(
            "objects",
            lambda f: f"The objects on the {_map(f)} frames",
            (Run("cells", _objects_pairs, own_pairs_only=True),),
            lambda f: f.unusable("cells"),
        ),
        Step(
            "fields",
            lambda f: f"The {_scan(f)} fields and their route",
            (
                Run(
                    "route",
                    fields_pairs,
                    own_pairs_only=True,
                    failed_words=_fields_failed,
                ),
            ),
            _proposal_unusable,
        ),
        # Version 8 (m5 §34 D1): the one question of the recipe's end. The operator checks the
        # fields on each well, may choose again with another band (``route`` alone, the tool's
        # own call), and saves the list: the answer is the press, and ``export`` then runs
        # ``nis-export`` on the latest ``route``, so the list is the choice the screen showed.
        Step(
            "choice",
            lambda f: "The fields checked on each well",
            (parts_ask(CHOICE_ASK, lambda f: ASK_CHOICE.format(scan=_scan(f))),),
            _proposal_unusable,
        ),
        # Version 11 (m5 §36 D4): ``fields-edit`` first, so that ``nis-export`` reads the list
        # with the operator's edits at the 40x applied as the latest provider of ``route``.
        Step(
            "export",
            lambda f: "The list for NIS-Elements",
            (Run("fields-edit"), Run("nis-export")),
            lambda f: f.unusable("nis-export"),
        ),
    ),
    # A dry-run scan writes no frame, so no map is kept and no object can be read on it (D14).
    dry_run_ends_after="map",
    # m5 §35 D2: both objectives, the holder's centre (the registration's pairs) and an
    # autofocus that holds focus (the map's Engage and the focus-map question).
    needs=(MAP_OBJECTIVE, SCAN_OBJECTIVE, HOLDER_CENTRE, AUTOFOCUS_HOLDS),
)
