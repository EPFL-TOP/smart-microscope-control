"""What the plate page says to do next: a value and a command, no widget (m5 §8.3).

The guide is a function of the run document's checklist, the page's selection and
captures, and the profile; it keeps no state, and the page draws it above its tools.
It holds no Panel and no device, so every sentence it builds is tested as text. Its
one promise is the one the page's *Run* button keeps: the pairs the step shows are the
pairs it runs, and ``command_line`` is the same call typed in a terminal (principle 5).
"""

from __future__ import annotations

import ast
import html
import json
import math
import re
import shlex
import unicodedata
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import timezone
from pathlib import Path, PurePath
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, Literal, cast
from urllib.parse import quote

import numpy.typing as npt

from smc.hardware.profile import axes_mirrored
from smc.plugins.frame_signal import carries_signal, saturated
from smc.plugins.frames import image_direction_of_stage_step, stage_side_of_image_side
from smc.plugins.objective_offsets.algorithm import MAX_TARGETS
from smc.plugins.plate_registration.algorithm import (
    GOOD_RESIDUAL_UM,
    reachable_refs,
    suggested_refs,
)
from smc.plugins.slots import WellGeometry, holder_estimate

# Moved to the map's pure model (m5 §24.5), and given back here so that every caller keeps it.
from smc.ui.plate_drawing import MAP_CELLS_UP_TO, map_frame, operator_flips

if TYPE_CHECKING:
    from datetime import datetime

    from smc.hardware.profile import StageDirection
    from smc.plugins.api import Progress
    from smc.plugins.cells.live import LiveSnapshot
    from smc.plugins.geometry import Matrix2
    from smc.plugins.slots import (
        ObjectiveOffsetsResult,
        PlateResult,
        ScanPlanResult,
        WellRef,
    )
    from smc.plugins.slots.plate import PlateOrientation
    from smc.ui.controller import (
        ChainStatus,
        CheckItem,
        LoadedPreset,
        MapPose,
        PlanLayer,
        PoseKind,
        ResultCard,
        RunClock,
        ScanEnd,
        ScanSummary,
        WellView,
    )

__all__ = [
    "AGAIN_NOTE",
    "ASSUMED_LINE_CHARS",
    "AUTOFOCUS_WORDS",
    "CALIBRATE_DRY_RUN",
    "CALIBRATE_LEAD",
    "CALIBRATE_LIGHT_OFF",
    "CALIBRATE_NAMES_NONE",
    "CALIBRATE_NOT_KNOWN",
    "CALIBRATE_NO_OFFER",
    "CALIBRATE_REUSE_ROUTED",
    "CALIBRATIONS_FOLDER",
    "CALIBRATION_HOW_WINDOWS_NOTE",
    "CALIBRATION_LINE_CHARS",
    "CAMERA_NOT_CALIBRATED_NOTE",
    "CAPTURE_FAR",
    "CAPTURE_SAME_PLACE",
    "CAPTURE_WELLS",
    "CELL_FOCUS_WORDS",
    "CENTRES_CUT_NOTE",
    "CENTRES_UNREACHABLE_NOTE",
    "CHAIN_ASSUMED",
    "CHECKPOINT_NOTE",
    "CHECKPOINT_NOTE_SCAN",
    "CONDENSER_ACTIVITY",
    "CONDENSER_TITLE",
    "COUNT_CELLS_DRY",
    "COUNT_CELLS_LABEL",
    "COUNT_CELLS_UNPARSED",
    "COVERAGE_WORDS",
    "DISCONNECT_RELEASES",
    "DRY_RUN_NO_FRAME",
    "END_LIVE_LABEL",
    "FILES_HEADING",
    "FOCUS_MAP_NONE",
    "FRAME_DARK",
    "FRAME_SATURATED",
    "GOTO_ESTIMATED",
    "GOTO_ESTIMATED_SHOWN",
    "GOTO_NOT_DURING_LIVE",
    "GOTO_REFUSED_DURING_LIVE",
    "GOTO_ROW_AT",
    "GOTO_ROW_AT_ESTIMATE",
    "GOTO_ROW_AT_SHOWN",
    "GOTO_ROW_GOING",
    "GOTO_UNPLACED",
    "GOTO_UNPLACED_RESTARTS",
    "GOTO_WALL_NEEDS_REGISTRATION",
    "LAY_OUT_FIRST",
    "LEFT_NOT_KNOWN_NO_TIMING",
    "LIVE_MISS_WORDS",
    "MAP_FIELDS_UP_TO",
    "MAP_NOT_COPIED",
    "MAP_NO_LOCKED_FRAME",
    "MARK_PLACED_BEFORE",
    "MAX_POSITIONS",
    "MEASURE_AFTER_THE_SCAN",
    "MEASURE_NOT_IN_A_DRY_RUN",
    "MEASURE_THE_TIME",
    "MOSAIC_LISTENER_DROPPED",
    "MOSAIC_NO_PLAN",
    "NEW_PLATE_LEAVES",
    "NOTHING_LEFT",
    "NOT_CONNECTED",
    "NO_CALIBRATION_FOR_SIDES",
    "NO_FILES_YET",
    "OBJECTS_HINT",
    "OFFSETS_DRY_RUN",
    "OFFSETS_MEASURE_LABEL",
    "OFFSETS_NOTHING_ARMED",
    "OFFSETS_NOT_TURNED_BACK",
    "OFFSETS_NO_DOCUMENT",
    "OFFSETS_NO_FILE",
    "OFFSETS_PLAN_CHANGED",
    "OFFSETS_RESTART_FIRST",
    "OFFSETS_STALE",
    "OFFSETS_TITLE",
    "OFFSETS_TOO_MANY",
    "OFFSETS_TURRET_UNREAD",
    "ORIENTATION_IN_STAGE_TERMS",
    "OTHER_WAYS_TO_REGISTER",
    "PLAN_CALIBRATION_NONE_MADE",
    "PLATE_NOT_CHOSEN",
    "RECIPE_CHOICE_FOLLOWS",
    "RECIPE_CHOICE_UNKNOWN",
    "RECIPE_DEFAULT_UNKNOWN",
    "RECIPE_DRY_RUN_END",
    "RECIPE_DRY_RUN_END_TIMELAPSE",
    "RECIPE_TIMELINE_UNKNOWN",
    "REGISTER_ACROSS_A_TURN",
    "REGISTER_FIRST",
    "REGISTER_OBJECTIVES_DIFFER",
    "RELOCK_NOTE",
    "RESULT_CHOICES",
    "RESULT_NAMES",
    "RESULT_OPTIONAL_READS",
    "RESULT_READS",
    "RESULT_SHORT",
    "RESULT_TOOLS",
    "RUN_ALL_LABEL",
    "RUN_THE_RECIPE",
    "SAMPLE_REGISTERS",
    "SCAN_CHECKPOINT_KEPT",
    "SCAN_CONTINUE",
    "SCAN_FAILED",
    "SCAN_FAILED_UNCOUNTED",
    "SCAN_FIRST",
    "SCAN_HALTED",
    "SCAN_MAP_RESUME_NOTE",
    "SCAN_NEEDS_A_LOCK",
    "SCAN_REPLACES",
    "SCAN_START_AGAIN",
    "SCAN_START_AGAIN_CONFIRM",
    "SCAN_START_AGAIN_CONFIRM_UNCOUNTED",
    "SCAN_STOPPED",
    "SCAN_STOPPED_UNCOUNTED",
    "SCAN_WITHOUT_A_LOCK",
    "SCREEN_LEADS",
    "SCREEN_TITLES",
    "SELECTION_KEPT_ITS_NAMES",
    "SELECTOR_OBJECTS",
    "SELECT_WELLS",
    "SET_CONDENSER",
    "SIDES_ON_OTHER_AXES",
    "STAND_HALTED",
    "STEPS",
    "STEP_OF_SLOT",
    "STEP_TITLES",
    "STOP_SEGMENT_AXES",
    "TIME_NOT_KNOWN",
    "TOOL_TITLES",
    "TRY_AGAIN",
    "WALLS_DRY_RUN",
    "WALLS_MAX_CENTRES",
    "WALLS_MIN_CENTRES",
    "WALLS_NEED_CALIBRATION",
    "CalibrationNote",
    "CalibrationNumbers",
    "CentreRow",
    "CondenserFollow",
    "GotoAnswer",
    "KeptMap",
    "NextStep",
    "ResultRow",
    "StepName",
    "StepState",
    "a1_corner",
    "again_note",
    "busy_note",
    "calibrate_changed",
    "calibrate_command_folder_note",
    "calibrate_is_the_plates",
    "calibrate_label",
    "calibrate_measured_other",
    "calibrate_position_unknown",
    "calibrate_replaces",
    "calibrate_stand_routed",
    "calibrate_wait",
    "calibration_at_its_position",
    "calibration_denied",
    "calibration_failed",
    "calibration_file",
    "calibration_goes_to_a_document",
    "calibration_held_line",
    "calibration_how_text",
    "calibration_light",
    "calibration_missing_line",
    "calibration_note_line",
    "calibration_numbers_text",
    "calibration_paths",
    "calibration_read_line",
    "calibrations_held_heading",
    "capture_centre_label",
    "capture_note",
    "capture_wall_label",
    "captured_before",
    "centre_rows",
    "centres_reach_note",
    "centres_text",
    "chain_line",
    "checkpoint_note",
    "colour_bar_title",
    "command_line",
    "condenser_outcome",
    "condenser_strip_part",
    "continue_label",
    "count_cells_note",
    "drive_image_note",
    "duration_text",
    "error_words",
    "field_source_line",
    "files_html",
    "files_lines",
    "focus_map_file",
    "focus_map_lines",
    "forget_label",
    "frame_hint",
    "goto_row_text",
    "image_sides_note",
    "known_text",
    "lay_out_wait",
    "live_cells_lines",
    "local_time",
    "map_frame",
    "map_title",
    "measured_before",
    "needs_calibration",
    "next_slot",
    "objective_in_place_line",
    "objective_line",
    "objective_turn_confirmation",
    "objects_hint",
    "objects_labels",
    "offsets_card_lines",
    "offsets_changed",
    "offsets_confirm_text",
    "offsets_in_two_documents",
    "offsets_is_the_plates",
    "offsets_lead",
    "offsets_lead_unread",
    "offsets_no_objective",
    "offsets_not_on_turret",
    "offsets_others",
    "offsets_plan_heading",
    "offsets_plate_refusal",
    "offsets_run_line",
    "offsets_written_line",
    "opening_step",
    "orientation_label",
    "orientation_note",
    "orientation_order",
    "pace_left_s",
    "page_words",
    "plain_default",
    "plan_calibration_frame",
    "plan_calibration_missing",
    "plan_calibration_other_objective",
    "plan_calibration_used",
    "plan_selection_note",
    "plan_title",
    "plate_from_line",
    "plate_rows_note",
    "preset_differences",
    "preset_note_text",
    "register_objective_refusal",
    "register_replace_note",
    "registered_line",
    "relock_note",
    "replace_note",
    "result_row",
    "results_left",
    "run_all_wait",
    "run_file_line",
    "scan_actions_wait",
    "scan_again_confirm",
    "scan_end_lines",
    "scan_lead",
    "scan_lock_note",
    "scan_plan_card_lines",
    "scan_progress_lines",
    "scan_title",
    "scan_wait",
    "scanned_line",
    "side_words",
    "stage_label",
    "stand_calibration_failed",
    "step_button_label",
    "step_states",
    "stop_refused_text",
    "stop_segments_clause",
    "suggested_centres",
    "time_line",
    "tool_title",
    "turret_position",
    "usual_orientation",
    "wall_touches_note",
    "walls_card_lines",
    "walls_centres_problem",
    "walls_square_wells",
    "well_label",
    "well_under",
    "wells_from_line",
    "wells_known_lines",
    "wells_text",
]

#: What the scan plan waits for. The page cannot choose wells for the operator:
#: which wells to image is the experiment (m5 §8.6).
SELECT_WELLS = (
    "select the wells to scan: click them on the map, or type a range in Wells "
    "(A1:D6, C*, all)"
)

#: What plate registration waits for on a stand that has no sample to register from:
#: the plate's place is measured by centring wells, never guessed. Three centres fit the
#: plate and check each other; two fit it and check only their spacing (m5 §15 D7).
CAPTURE_WELLS = (
    "centre a well under the objective (Live and the Drive pad), click it on the "
    "map and press Capture centre; three wells far apart fit the plate and check "
    "each other"
)

#: Why a tool that takes the plate does not run while the page shows the placeholder
#: (m5 §11.3): the page opens on a 96-well that nothing named, and a registration run
#: with it on a 24-well plate puts A1 two pitches wrong, with no residual to say so.
PLATE_NOT_CHOSEN = (
    "choose the plate on the stage first: the page shows a 96-well placeholder"
)

#: The label of the live button while a live view runs: ``busy_note`` quotes it and the
#: page draws it, from this one constant, so that the note never names a button the
#: page does not have (m5 §11.2).
END_LIVE_LABEL = "End live"

#: Why the step stops at ``scan`` on a page served with ``--dry-run`` (m5 §8.8.1): a dry
#: run walks the fields and takes no frame, so ``cells`` and what follows fail on a
#: missing frame, and the way out of a terminal run is not obvious (a run that is not a
#: dry run refuses what a dry run made).
DRY_RUN_NO_FRAME = (
    "this page is a dry run: scan walks the fields and takes no frame, so cells and "
    "the tools after it have nothing to read. Serve the page without --dry-run on a "
    "stand whose stage is simulated (demo-sample), or run the chain with smc run "
    "from plate-registration, without --dry-run: a run that is not a dry run "
    "refuses what a dry run made"
)

#: Past this many fields the map draws none of the scan plan (m5 §14.1): a first part
#: would show an arbitrary corner of the plan as if it were all of it, and a figure's
#: fields are about 33 bytes each on the websocket at every redraw (measured, §14), so
#: 5000 is about 165 kB. The title and the card say the count instead.
MAP_FIELDS_UP_TO = 5000

#: How many well centres ``plate-walls`` takes: the page's copy of the plugin's bounds
#: (``plate_walls.plugin._MIN_WELLS`` and ``_MAX_WELLS``), pinned by a test. The plugin
#: refuses a count it does not accept before anything moves; the page says so first.
WALLS_MIN_CENTRES = 2
WALLS_MAX_CENTRES = 6

#: Why ``plate-walls`` does not run on a page served with ``--dry-run`` (m5 §12.3). The
#: plugin refuses a dry run before it moves anything, and its refusal is a ``failed``
#: record that would replace a usable plate (m5 §11.4): the controller refuses first.
WALLS_DRY_RUN = (
    "plate-walls images the walls, which a dry run does not do: serve the page "
    "without --dry-run (demo-sample's stage is simulated), or register with "
    "plate-registration"
)

#: Why ``plate-walls`` waits when the run document has no ``camera-calibration`` at all
#: (m5 §12.3). The document's own words say the same for a terminal; the page has the
#: tool one region up.
WALLS_NEED_CALIBRATION = (
    "plate-walls reads the camera's calibration: run camera-calibration first "
    "(Set up), with the objective you register with in place, on a field with "
    "texture (a well's wall will do)"
)

#: Why a wall cannot be captured, nor driven to, without a ``camera-calibration``
#: (m5 §13.1): the operator names it on the image, and only the calibration's
#: rotation and mirror say which stage side that is (FM-189). The same fix as
#: ``WALLS_NEED_CALIBRATION``, a text of its own: here a side cannot be mapped, there
#: a tool cannot run.
NO_CALIBRATION_FOR_SIDES = (
    "walls are named on the image, and no camera calibration says which stage side "
    "that is: run camera-calibration (Set up), then try again"
)

#: Why a drive click goes nowhere on an *unplaced* map (m3 §5.5 D6): no registered plate,
#: and no holder to estimate one from, so the page cannot say where a well is.
GOTO_UNPLACED = (
    "the plate is not registered, and this stand's profile does not say where its "
    "holder puts a plate ([holder] plate_centre_xy_um): register the plate, or "
    "drive with the arrows"
)

#: The same at a stand whose XY restarts at each power-on (timelapse §4.5 D56): a centre
#: written in its profile is not used, so the words do not ask for one.
GOTO_UNPLACED_RESTARTS = (
    "the plate is not registered, and this stand's XY restarts at each power-on, so "
    "nothing says where the plate is: register the plate, or drive with the arrows"
)


def measured_before(slot: str, tool: str, *, own: bool) -> str:
    """Why the page runs no tool on a place from before the stand was connected again, at a stand whose XY restarts (timelapse §4.5 D60, §4.5.5 D74).

    ``slot`` is what the tool would read and ``tool`` the title of the one that made it;
    ``own`` when that record is the tool's own, whose places it would go on with. Each case
    names what unblocks it, and only that: a plate registered again does not make a scan from
    before current, nor a stopped tool's places. Plain text.
    """
    if own:
        return (
            f"the stand was connected again since {tool} ran: it may have been switched "
            "off, and the places it was given are not known any more. It cannot be "
            "continued: start a new plate on the operator's tool, or register the plate "
            "again and choose its places again"
        )
    head = (
        f"the stand was connected again since the {slot} was measured: it may have been "
        "switched off, and the plate's place is not known any more. "
    )
    if slot == "plate":
        return f"{head}Register the plate again, or start a new plate on the operator's tool"
    return (
        f"{head}Register the plate again, then run again each tool after it, up to "
        f"{tool}; or start a new plate on the operator's tool"
    )


#: Why no drive goes to a mark that was there before the stand was connected again, at a stand
#: whose XY restarts, whatever was measured since (timelapse §4.5.5 D75).
MARK_PLACED_BEFORE = (
    "the stand was connected again since this object was marked: it may have been switched "
    "off, and the object is not known to be there any more. Register the plate again, scan "
    "it again and mark the object again, or start a new plate on the operator's tool"
)


def captured_before(names: Sequence[str]) -> str:
    """Why captures made before the stand was connected are not registered from, on a stand whose XY restarts (timelapse §4.5 D60).

    ``names`` are the captures as the page says them (``the centre of A1``). *Forget* is in
    the expert view only, so the words say where. Plain text.
    """
    return (
        f"captured before the stand was connected again: {', '.join(names)}. It may have "
        f"been switched off since, and XY then counts from another place: capture them "
        f"again, or turn on Expert view and press Forget there"
    )


#: Why a wall of an *estimated* well is not driven to (m3 §5.5 D6): the holder's estimate
#: can be a few hundred µm off, more than a wall's offset from the centre.
GOTO_WALL_NEEDS_REGISTRATION = (
    "a wall is reached through a registered plate: go to the centre, and register "
    "the plate"
)

#: What the drive's answer says while it goes to an *estimated* well (m3 §5.5 D7), a
#: ``str.format`` template with ``{well}``: the operator then centres it by eye.
GOTO_ESTIMATED = (
    "going to {well}: the holder's estimate, not registered; centre it by eye"
)
#: The same where the operator showed smc the plate's place (timelapse §4.5.5 D78).
GOTO_ESTIMATED_SHOWN = (
    "going to {well}: estimated from the well shown, not registered; centre it by eye"
)


# -- round 2: the texts of m5 §17.12.5 (#475), copied from the design, never retyped -----

#: What Live and Snap say of a frame that carries no light (m5 §17.12 D22, #457): the light
#: path is the usual cause (F8, Ti2-E session 3: the light path on the eyepiece).
FRAME_DARK = "The frame is dark: is the light on, and the light path on the camera?"

#: What they say of a frame at the camera's full scale: the remedy is the exposure, not the light.
FRAME_SATURATED = "The frame is saturated: lower the exposure."

#: A capture further than one pitch from where the map puts its well (found on the owner's walk:
#: H1 captured at A12's place, 99 mm off). A note, never a refusal: the registration's own
#: residual bound refuses a bad fit.
CAPTURE_FAR = (
    "{well} was captured {distance_mm:.1f} mm from where the map puts it: is the "
    "stage over {well}? Redo it there."
)

#: Two captures of two wells at one place (the same walk).
CAPTURE_SAME_PLACE = (
    "{well} and {other} were captured at the same place: redo the one that is wrong."
)

#: Why *Register the plate* is refused with the turret turned since the centres were captured
#: (m5 §17.12 D13, #373): the matrix, the centres' scale and the offsets are an objective's.
REGISTER_ACROSS_A_TURN = (
    "The centres were captured with the {captured}; the {in_place} is in place: turn "
    "back to the {captured}, or redo the centres with the {in_place}."
)

#: Why it is refused when the centres were captured with more than one objective.
REGISTER_OBJECTIVES_DIFFER = (
    "The centres were captured with different objectives ({which}): redo them with "
    "one objective."
)

#: What a Plate row says of the *Go to* sent from it (m5 §17.12.3), in place of the tool's
#: whole outcome, which names assumptions that the guided screens have no card for.
GOTO_ROW_GOING = "Going to {well}…"
GOTO_ROW_AT_ESTIMATE = (
    "At {well}, the holder's estimate: centre it by eye with Live and the arrows, then "
    "capture."
)
GOTO_ROW_AT_SHOWN = (
    "At {well}, estimated from the well shown: centre it by eye with Live and the "
    "arrows, then capture."
)
GOTO_ROW_AT = "At {well}."

#: What *Again* replaces, on one line under a Results row (D20): the short names of what it
#: makes out of date, since the long note was drawn under every row at all times.
AGAIN_NOTE = "Again makes {names} out of date; Run all that are left runs them again."

#: The arrows' note on a stand whose camera is not calibrated: it names the Stand screen's
#: button, not a tab that the guided page no longer has.
CAMERA_NOT_CALIBRATED_NOTE = (
    "Which way the image moves for an arrow is not known: Calibrate the camera, on "
    "the Stand screen, measures it."
)

#: The Stand screen says once what the header said on every screen (D15).
DISCONNECT_RELEASES = "Disconnect releases {stand} for NIS-Elements or ZEN."

#: Above the centre rows: *Register the plate* uses the profile's sample while nothing is
#: captured (D23). The rows say it each in its own words, and the map says the plate is only
#: estimated; this says once what the button will do.
SAMPLE_REGISTERS = (
    "Register the plate uses the profile's sample while no centre is captured; "
    "capture three to measure this plate."
)

#: The Wells screen's plan line while no timing was measured (part B replaces it with a button).
TIME_NOT_KNOWN = "Time: not known (no timing measured yet)"

#: The Scan screen's *Left* while the plan has no timing (#514): the pace of the fields in a well
#: knows nothing of the stage's travel between two wells, and the plan has no figure for it either.
LEFT_NOT_KNOWN_NO_TIMING = "Left: not known (no timing measured yet)"

#: The Wells screen's two fields, in plain words, above each (D20): the fields are the tools'
#: own and keep their names in the expert view.
COVERAGE_WORDS = "How much of each well's width the fields span: 0.4 is 40 %."
AUTOFOCUS_WORDS = (
    "Autofocus: if-engaged uses it when it is on and locked; required refuses to "
    "start unless it is; off never uses it and refuses to start when it is on. "
    "The scan never switches it on."
)

#: The Scan screen's focus block (m5 §25 D2, D3, D4, #634): the words above the scan's own
#: ``cell_focus`` field, what the focus map line says when the page holds none, and what a
#: map scan's two actions after a stop say about the operator's focus. ``FOCUS_MAP_NONE`` is
#: written for the 10x scan the page keeps as the map (§25 D1), never for a terminal's copy.
CELL_FOCUS_WORDS = "How the scan focuses on the cells"
FOCUS_MAP_NONE = (
    "No focus map kept yet: scan the wells with the autofocus locked first; "
    "the page keeps that scan as the map."
)
#: Why the recipe's ``map`` step is not closed when the run document's last scan is the
#: registration objective's own and kept no map (m5 §28.10 D22): a scan with no frame locked
#: (FM-154), and a copy that could not be written (FM-296). They replace ``FOCUS_MAP_NONE``
#: there, whose words send the operator to the bench, and the recipe adds what the next click
#: does (``MAP_AGAIN``).
MAP_NO_LOCKED_FRAME = "the scan at {register} took no frame with the autofocus locked, so it is no focus map"
MAP_NOT_COPIED = (
    "the scan at {register} could not be kept as {file}: close any program that holds "
    "that file open"
)
#: Said in the map scan's outcome when its mosaic is not drawn because the scan plan could not
#: be read at the click (m5 §30.11 D37): a document changed between the check and the scan, never
#: a refusal of the scan.
MOSAIC_NO_PLAN = "the well's mosaic is not drawn: the scan plan could not be read"
#: The runner's guard dropped the mosaic's listener part way (a bug of the builder's own, in the
#: log): the wells it was drawing are half fed and recorded with the fields they lack (#960).
MOSAIC_LISTENER_DROPPED = (
    "the well mosaic stopped receiving the scan's frames part way (the log says why): "
    "its pictures lack the fields taken after that, the frames themselves are saved"
)
SCAN_MAP_RESUME_NOTE = (
    "Continue the scan keeps the focus this scan started with: focusing again now "
    "changes nothing. Start again takes the focus as it is now."
)

#: Why everything that needs the stand is refused while the page holds none (m5 §7.2):
#: the one reason a disabled control gives, and the first one. The controller's too.
NOT_CONNECTED = "the stand is not connected"

#: What a halted stand is, in the page's words: the clause every STOP note starts from, so
#: that the accepted stop and the refused one say the same thing about the halt (#544).
STAND_HALTED = "the stand is halted (Resume clears the halt)"

#: The condenser's control on the page (m5 §31, #745): the drive action's name, which is also
#: the prefix of its outcome (``<name>: <text>``, m5 §6.3) and what the tool routes its line
#: by, the row's title and its button. One place, so that renaming the action fails the test
#: that reads the session's outcome and the one that reads the routing.
CONDENSER_ACTIVITY: Final = "condenser set"
CONDENSER_TITLE: Final = "Condenser"
SET_CONDENSER: Final = "Set condenser"

#: The Scan screen after a scan that did not end ``done`` (m5 §17.12 D17, part B). The two
#: ``UNCOUNTED`` variants are for a page that kept no progress of that scan (it was opened
#: after the stop, or another activity ran since): never ``field None of None``.
SCAN_STOPPED = "Stopped by STOP at field {done} of {total}."
SCAN_STOPPED_UNCOUNTED = "Stopped by STOP."
SCAN_FAILED = "Failed at field {done} of {total}: {text}"
SCAN_FAILED_UNCOUNTED = "Failed: {text}"
SCAN_CONTINUE = "Continue the scan"
SCAN_START_AGAIN = "Start again"
SCAN_START_AGAIN_CONFIRM = (
    "Start again drops the {done} fields already taken: press again to drop them."
)
SCAN_START_AGAIN_CONFIRM_UNCOUNTED = (
    "Start again drops the fields already taken: press again to drop them."
)
SCAN_HALTED = "Press Resume (top right) first: the stand is halted."
#: What the first press of *Start a new plate* says when a tool could still go on, and starts
#: nothing (timelapse §4.5.5 D76). ``{tool}`` is the tool's title; the 10 s are ``CONFIRM_S``.
NEW_PLATE_LEAVES = (
    "{tool} stopped and can go on with Try again. Press Start a new plate again within "
    "10 s to leave it there"
)
SCAN_REPLACES = "Starting the scan again replaces this one ({frames} frames)."
#: Why the scan's own *Run* (the expert view) does not start it afresh over a checkpoint the
#: Scan screen continues: the page's words, not ``close this page first`` (D17).
SCAN_CHECKPOINT_KEPT = (
    "{status} with a checkpoint: Continue the scan, on the Scan screen, takes it up; "
    "Start again there drops it"
)
#: What a single run of a tool that feeds a stopped or failed stage's checkpoint says **before**
#: the click (m5 §17.12.11 D30): the run is not refused (it is the operator's deliberate choice,
#: FM-236), but it makes the checkpoint out of date in one click. ``{status}`` is ``stopped`` or
#: ``failed``, ``{stage}`` the stage's plugin name (the command's).
CHECKPOINT_NOTE_SCAN = (
    "This puts the {status} scan out of date: Continue the scan will not be offered "
    "any more, and Start the scan takes it from the first field."
)
CHECKPOINT_NOTE = (
    "This puts the {status} {stage} out of date: smc run {stage} --resume cannot "
    "continue it afterwards."
)
#: The Wells screen's button while the plan has no time (m5 §17.12 D18), and its wait on a page
#: served with ``--dry-run``: ``timing`` refuses a dry run, whose calls take no time to measure.
MEASURE_THE_TIME = "Measure the time"
MEASURE_NOT_IN_A_DRY_RUN = (
    "A dry run cannot time the stand: serve the page without --dry-run to measure it."
)
#: ... and while a stopped scan's checkpoint stands: the fields laid out again would put it out
#: of date (FM-172, the adversarial review of #470). The controller's chain refuses it too.
MEASURE_AFTER_THE_SCAN = (
    "Continue the scan or Start again first: laying the fields out again would drop "
    "the stopped scan's checkpoint."
)
#: What the Wells screen says under *Measure the time*'s line when the timing left the autofocus
#: not locked, and what the Scan screen says before a click whose scan would not have one (m5 §20,
#: #546). The page's own *Autofocus on* locks again at the offset now set when this page read that
#: offset locked since Connect; ``smc autofocus engage`` opens the stand anew and is refused
#: whatever a page read (m2 §12.5), so the notes name the button and not the command. All three
#: carry the condition: after a fresh Connect no lock has been read, and the status does not say
#: which offsets were (the owner's decision on #546, option c). Notes, never waits: no button is
#: disabled by them (FM-169).
RELOCK_NOTE = (
    "The autofocus is not locked: Autofocus on, under the image, locks it again at the "
    "offset now set if this page has read that offset locked since Connect. After a "
    "Disconnect, or from smc autofocus engage in a terminal, no lock has been read, and "
    "the engage is refused."
)
SCAN_NEEDS_A_LOCK = (
    "Autofocus is required and it is not locked, so the scan will refuse to start: "
    "press Autofocus on, under the image, first, if this page has read the offset now "
    "set locked since Connect."
)
SCAN_WITHOUT_A_LOCK = (
    "The autofocus is not locked, so the scan will not use it (if-engaged): press "
    "Autofocus on, under the image, to scan with it, if this page has read the offset "
    "now set locked since Connect."
)


@dataclass(frozen=True, slots=True)
class NextStep:
    """The tool the run document needs next, with the values to run it and why.

    ``params`` are ``smc run --param`` pairs, the call the button makes. ``why``
    holds one line for the tool and one for each value it carries, each saying
    where the value comes from; the others are the other ways to fill the slot.
    ``plugin`` is ``None`` when there is nothing to run (the workflow is done, or
    no registered plugin fills the slot), and ``blocked`` is why the tool cannot run
    now: the step is still drawn, so the operator reads what to do. ``command`` is
    ``""`` without a tool.
    """

    plugin: str | None
    params: tuple[str, ...]
    why: tuple[str, ...]
    command: str
    blocked: str | None


def next_slot(checklist: Sequence[CheckItem]) -> CheckItem | None:
    """The first slot the workflow needs and does not have in a usable state, or ``None``.

    The optional slots (``camera-calibration``, ``timings``, a third party's) are
    never a next step: the workflow runs without them.
    """
    for item in checklist:
        if not item.optional and item.state != "ok":
            return item
    return None


# -- the steps of the guided page (m5 §17.5, #443) -------------------------------------

#: The five screens of the guided page, in the order an operator walks them.
StepName = Literal["stand", "plate", "wells", "scan", "results"]

STEPS: tuple[StepName, ...] = ("stand", "plate", "wells", "scan", "results")

STEP_TITLES: Mapping[StepName, str] = {
    "stand": "Stand",
    "plate": "Plate",
    "wells": "Wells",
    "scan": "Scan",
    "results": "Results",
}

#: Which screen holds the tools of a checklist slot (m5 §17.5). A slot not listed (a third
#: party's) belongs to no screen: it is in the expert view only, and the step bar never
#: says it is waiting for it.
STEP_OF_SLOT: Mapping[str, StepName] = {
    "camera-calibration": "stand",
    "timings": "stand",
    "plate": "plate",
    "scan-plan": "wells",
    "scan": "scan",
    "cells": "results",
    "density": "results",
    "route": "results",
    "report": "results",
    "nis-export": "results",
}

#: The question each screen answers (m5 §17.4, D8). The scan's title is the fallback of a
#: page with neither a plan nor a selection: ``scan_title`` names the wells otherwise.
SCREEN_TITLES: Mapping[StepName, str] = {
    "stand": "Which stand, and which preset?",
    "plate": "Where is the plate?",
    "wells": "Which wells?",
    "scan": "Scan the selected wells",
    "results": "Results",
}

#: The one sentence under a screen's title (m5 §17.4).
SCREEN_LEADS: Mapping[StepName, str] = {
    "stand": (
        "The preset fills in the plate, the scan's coverage and the cell detector. "
        "You can change any of them later."
    ),
    "plate": (
        "Centre three wells far apart by eye, with Live and the arrows, and capture "
        "each centre."
    ),
    "wells": (
        "Click wells on the map, or type them. The map shows the fields and the time "
        "the scan will take."
    ),
    "scan": "STOP, at the top right, stops the scan.",
    "results": "Each step reads the one before. Run the next one, or all that are left.",
}

#: A step's summary is one line under its button and never wider than the button's column:
#: 22 characters, so that the step bar is one line tall (m5 §17.12 D15).
_SUMMARY_CHARS = 22


@dataclass(frozen=True, slots=True)
class StepState:
    """What the step bar draws for one step: a tick, the suggestion, one line (m5 §17.5).

    The state is the run document's and the connection's, never a view's: the step
    *shown* belongs to the browser tab (D6), whereas *done* and *suggested* are the same
    in every tab (FM-151).
    """

    step: StepName
    done: bool
    suggested: bool
    summary: str


def _cut(text: str) -> str:
    """``text`` as a summary line: cut with an ellipsis rather than overflow the button."""
    if len(text) <= _SUMMARY_CHARS:
        return text
    return text[: _SUMMARY_CHARS - 1] + "…"


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def step_states(
    checklist: Sequence[CheckItem],
    *,
    connected: bool,
    stand: str,
    preset: str | None,
    plate: str,
    plan: PlanLayer | None,
) -> tuple[StepState, ...]:
    """The five steps' states, in ``STEPS`` order, from the checklist and the connection.

    The *stand* step is done by the connection alone: the optional slots (the camera's
    calibration, the timings) never decide a step, since the workflow runs without them.
    Another step is done when every required slot it holds is ``ok``, and a step the
    checklist holds no required slot of is not done (unknown beats guessed: an empty
    checklist says nothing about the plate). At most one step is suggested, the one that
    holds ``next_slot``, or the stand while the page is not connected: nothing else can
    run before it. A step that is neither done nor suggested has an empty summary, and
    the suggested one says ``next``; *results* says how many of its tools are done as
    soon as one is, since five tools are not one decision.

    ``stand`` is the profile's name (``PlatePage.stand_name``, read without the stand),
    ``preset`` the loaded preset's name, ``plate`` the plate the page is about and
    ``plan`` the usable scan plan (``None``: none, or not readable).
    """
    held: dict[StepName, list[CheckItem]] = {step: [] for step in STEPS}
    for item in checklist:
        step = STEP_OF_SLOT.get(item.slot)
        if step is not None:
            held[step].append(item)

    following = next_slot(checklist)
    suggested: StepName | None
    if not connected:
        suggested = "stand"
    elif following is None:
        suggested = None
    else:
        suggested = STEP_OF_SLOT.get(following.slot)

    states: list[StepState] = []
    for step in STEPS:
        required = [item for item in held[step] if not item.optional]
        done_slots = sum(1 for item in held[step] if item.state == "ok")
        done = (
            connected
            if step == "stand"
            else bool(required) and all(item.state == "ok" for item in required)
        )
        summary = ""
        if step == "stand":
            if not connected:
                summary = "not connected"
            elif preset:
                summary = f"{stand}, preset {preset}"
            else:
                summary = stand
        elif step == "results" and done_slots:
            summary = f"{done_slots} of {len(held[step])} done"
        elif done and step == "plate":
            summary = f"{plate}, registered"
        elif done and step == "wells":
            summary = (
                f"{_count(plan.wells, 'well')}, {_count(plan.count, 'field')}"
                if plan is not None
                else "laid out"
            )
        elif done and step == "scan":
            summary = "scanned"
        elif step == suggested:
            summary = "next"
        states.append(
            StepState(
                step=step,
                done=done,
                suggested=step == suggested,
                summary=_cut(summary),
            )
        )
    return tuple(states)


def opening_step(states: Sequence[StepState]) -> StepName:
    """The step the page opens on: the suggested one, else *results* (m5 §17.5, D2).

    Nothing left to do means the operator comes to read what was made. Only the
    opening is the page's choice: afterwards the screen changes by the operator's
    click alone (D2).
    """
    for state in states:
        if state.suggested:
            return state.step
    return "results"


def step_button_label(index: int, state: StepState) -> str:
    """A step button's label: ``2. Plate ✓`` when done, ``2. Plate`` otherwise.

    The number makes each button's accessible name unique: *Plate* is also a select's
    label and the map's title, which ``/ui-check`` locates by text (m5 §17.5).
    """
    tick = " ✓" if state.done else ""
    return f"{index}. {STEP_TITLES[state.step]}{tick}"


def continue_label(step: StepName) -> str | None:
    """The *Continue* button's label on ``step``: the next step's title, ``None`` after the last."""
    position = STEPS.index(step)
    if position + 1 >= len(STEPS):
        return None
    return f"Continue to {STEP_TITLES[STEPS[position + 1]]}"


# -- the Stand and Plate screens (m5 §17.4.1, §17.4.2, #444) ---------------------------

#: Why *Go to* is disabled while Live runs, and what is still possible (m5 §17.2 D11): a
#: ``goto-well`` run is refused during Live (§5.2), whereas a capture reads the stage and
#: is accepted (measured on the owner's walk, #431). Per well the path is Go to, Live,
#: the arrows, Capture, End live, and nothing ends Live on its own.
GOTO_NOT_DURING_LIVE = "End live to go to another well; Capture works during Live"

#: What a drive click on the map says while Live runs (m5 §23.2 D6, #627): ``goto-well`` is a
#: plugin run and Live is its own worker (§5.2), so the click goes nowhere; the text says why the
#: stage did not move and what to press. The click spends Drive (the view's rule since #514: an
#: armed stage that stays armed after a click is the danger), so Drive is switched on again. The
#: arrows are a drive action of one capability call and do work during Live (§6.3). The words are
#: the design's and the tests quote them whole; the *End live* part is the page's own label.
GOTO_REFUSED_DURING_LIVE = (
    f"live is running, so the stage did not move: press {END_LIVE_LABEL}, switch Drive on "
    "and click the well again. The arrows work during Live."
)

#: What the Plate screen says of the two other ways to register (m5 §17.2 D3, §17.4.2): the
#: guided path offers three centres by eye only, and these two are run from the expert view.
OTHER_WAYS_TO_REGISTER = (
    "Other ways to register: from the walls of 2 or 3 wells (slower; measures the "
    "wells' size too) or automatically (surveys the plate, about 7 minutes): in the "
    "expert view."
)


@dataclass(frozen=True, slots=True)
class CalibrationNumbers:
    """The numbers of a camera calibration the Stand screen says, as its document holds them (m5 §23.2 D3, D4).

    The ones the operator reads against the image: the pixel size (``sqrt(|det M|)``), the
    rotation and the mirror (the orientation), the residual of the correlation and the probe
    step it is read against. ``response``, ``return_error_um`` and the frame stay in the
    document. Device-native values, never converted here (CLAUDE.md): the page rounds them
    for the line and keeps these as they are.
    """

    pixel_size_um: float
    rotation_deg: float
    mirrored: bool
    residual_um: float
    step_um: float


@dataclass(frozen=True, slots=True)
class CalibrationNote:
    """What the Stand screen says of the camera's calibration: the objective it was made at, and when.

    ``objective`` is the turret label the latest usable ``camera-calibration`` recorded,
    ``None`` when it recorded none (*unknown*, not "the one in place"). ``when_utc`` is
    the record's time in UTC as a result card prints it (``YYYY-MM-DD HH:MM:SS``, or its
    unknown-time placeholder): the page says the zone beside it. ``when_local`` is the
    same time in the PC's local zone to the minute (``local_time``), which the guided
    screens say; ``""`` for a note built without it, and then ``when_utc`` is said
    (m5 §17.12 D20).

    ``numbers``, ``notes`` and ``where`` are what the pane under the known block adds (m5
    §23.2 D4): the calibration's numbers, its own ``assumed`` lines (each on one line, as the
    cards cut them) and the file it is in, as the page spells it and never resolved (FM-24).
    They are read by ``calibration_numbers_text`` only: ``known_text`` reads the first three
    fields and is unchanged. ``None``, ``()`` and ``""`` for a note built without them.
    """

    objective: str | None
    when_utc: str
    when_local: str = ""
    numbers: CalibrationNumbers | None = None
    notes: tuple[str, ...] = ()
    where: str = ""


def needs_calibration(
    objective: str | None, calibration: CalibrationNote | None
) -> bool:
    """Whether the Stand screen offers *Calibrate the camera* (m5 §17.4.1).

    When there is no calibration at all, or when both objectives are known and differ:
    rotation and mirror belong to the optical path, but the matrix's scale is an
    objective's, and the arrows' note must not say which way the image moves from the
    matrix of another one. An objective that is not known, on either side, is no
    difference the page can see, so it offers nothing it cannot justify.
    """
    if calibration is None:
        return True
    return (
        objective is not None
        and calibration.objective is not None
        and objective != calibration.objective
    )


def objective_line(objective: str | None) -> str:
    """The "known" blocks' first line: the objective in place as the strip reads it, or that it is not known (m5 §17.2 D7).

    One line for the Stand screen's block and the Wells screen's, so that the two never
    say the objective in two ways. The label is the stand's own (FM-139: plain text).
    """
    return (
        "Objective: not known"
        if objective is None
        else f"Objective: {objective}, in place"
    )


def known_text(
    *,
    objective: str | None,
    calibration: CalibrationNote | None,
    light_on: bool | None,
    stand: str | None = None,
) -> str:
    """The "known" block of the Stand screen: three lines, each saying what it rests on (m5 §17.2 D7, §17.4.1).

    Plain text, never markup (FM-139): the turret's label is the stand's. A value the
    page has not read says ``not known`` and a camera with no calibration says what the
    operator loses (the arrows cannot say which way the image moves): an unknown is
    never shown as a value (CLAUDE.md). ``objective`` is the one in place as the strip
    reads it, ``calibration`` the latest usable one, ``light_on`` the light as read. The
    calibration's time is the PC's local one (``CalibrationNote.when_local``), the UTC
    one for a note that has none. ``stand`` is the stand's name **while it is
    connected**, ``None`` otherwise: a fourth line says that Disconnect releases it for
    the vendor's software, which is a fact of the Stand screen and no longer of the
    header (m5 §17.12 D15).
    """
    first = objective_line(objective)
    if calibration is None:
        camera = (
            "Camera: not calibrated (the arrows cannot say which way the image moves)"
        )
    else:
        when = (
            calibration.when_local
            if calibration.when_local
            else f"{calibration.when_utc} UTC"
        )
        if calibration.objective is None:
            camera = f"Camera: calibrated on {when}, objective not recorded"
        else:
            camera = f"Camera: calibrated at {calibration.objective} on {when}"
            if objective is not None and objective != calibration.objective:
                camera += f", not at {objective}"
    light = (
        "Light: not known"
        if light_on is None
        else f"Light: {'on' if light_on else 'off'}"
    )
    lines = [first, camera, light]
    if stand is not None:
        lines.append(DISCONNECT_RELEASES.format(stand=stand))
    return "\n".join(lines)


#: The longest a line of the calibration pane is, in characters before its ``…`` (m5 §23.2
#: D5): the result card's bound for a sentence (``controller._CARD_TEXT_CHARS``, which a test
#: pins this equal to). The fixed text of the pane is far shorter, so the bound cuts only a
#: value nobody wrote, a label, a path or a note (FM-125, FM-205).
CALIBRATION_LINE_CHARS = 600


def _calibration_line(text: str) -> str:
    """``text`` on one line, cut at ``CALIBRATION_LINE_CHARS`` with a ``…`` when it was longer."""
    flat = _flat(text)
    if len(flat) <= CALIBRATION_LINE_CHARS:
        return flat
    return flat[:CALIBRATION_LINE_CHARS] + "…"


def calibration_numbers_text(note: CalibrationNote) -> str:
    """The Stand screen's pane under the known block: which calibration, its numbers and where it is, then the tool's own words (m5 §23.2 D3).

    Three lines and the calibration's ``assumed`` lines::

        Camera calibration at <objective>, measured <when>.
        Pixel size <p> µm, rotation <r>°, <mirrored | not mirrored>, residual <e> µm, probe step <s> µm.
        Written to <where>.
        assumed: <note>

    ``<when>`` is the PC's time to the minute, ``<when_utc> UTC`` for a note with no local
    one, as the known block says it. The pixel size has four decimals, the rotation one, the
    residual two and the step is ``:g``; a rotation that rounds to zero is ``0.0`` and never
    ``-0.0``, which the operator would read as an angle. The third line is left out for a
    note with no ``where``. Plain text, never markup (FM-139): the label, the path and the
    notes are the stand's and a document's. Each line is on one line and cut at
    ``CALIBRATION_LINE_CHARS`` (FM-125: a value nobody wrote, ``1e300`` in a hand-edited
    file, must not give an unbounded line). ``""`` for a note without numbers: a pane that
    says nothing takes no height.
    """
    numbers = note.numbers
    if numbers is None:
        return ""
    when = note.when_local if note.when_local else f"{note.when_utc} UTC"
    at = (
        "(objective not recorded)"
        if note.objective is None
        else f"at {_flat(note.objective)}"
    )
    # ``+ 0.0`` turns a negative zero into zero, after the rounding that can make one.
    rotation = round(numbers.rotation_deg, 1) + 0.0
    mirror = "mirrored" if numbers.mirrored else "not mirrored"
    lines = [
        f"Camera calibration {at}, measured {when}.",
        f"Pixel size {numbers.pixel_size_um:.4f} µm, rotation {rotation:.1f}°, {mirror}, "
        f"residual {numbers.residual_um:.2f} µm, probe step {numbers.step_um:g} µm.",
    ]
    if note.where:
        lines.append(f"Written to {note.where}.")
    lines.extend(f"assumed: {' '.join(line.split())}" for line in note.notes)
    return "\n".join(_calibration_line(line) for line in lines)


#: Why the rows are not the plate's far corners, when the stand's soft limits cut them
#: (m5 §19.2 D5). ``{corners}`` is the plate's own list, joined in words. It says what
#: the holder is: the rows are an estimate from the profile's ``[holder]`` and
#: ``[safety]``, never a measurement (FM-217).
CENTRES_CUT_NOTE = (
    "Not the plate's far corners ({corners}): the stage's soft limits cut them, as the "
    "holder places this plate."
)

#: The same line when no well of the plate is inside the limits as the holder places it:
#: the rows are the corners (never an empty list, §19.2 D4), *Go to* is refused on each
#: with the layer's own words, and this says where to look.
CENTRES_UNREACHABLE_NOTE = (
    "No well of this plate lies inside the stage's soft limits as the holder places it, "
    "so Go to will be refused: check the profile's [holder] and [safety]."
)


def _reachable_centres(
    plate: str,
    holder_centre_um: tuple[float, float] | None,
    orientation: PlateOrientation,
    xy_limits_um: tuple[tuple[float, float], tuple[float, float]] | None,
    mirrored: bool,
) -> tuple[str, ...] | None:
    """The reachable far corners the rows would be, ``()`` when no well is inside, ``None`` when nothing is cut.

    ``None`` is *nothing placed* (no holder: the plate's map is unplaced), *nothing
    cut* (no soft limits) or *the corners are all inside* (the reachable ones are the
    corners): the two public functions then fall back to ``suggested_refs``, and the
    note is empty (m5 §19.2 D2, D5). The plate is checked first so that every path
    raises ``useq``'s own error for a plate it does not know. ``mirrored`` is the
    stand's layout, which places the holder's estimate (m3 §35 D8).
    """
    corners = suggested_refs(plate)
    if holder_centre_um is None or xy_limits_um is None:
        return None
    reachable = reachable_refs(
        holder_estimate(plate, holder_centre_um, orientation, mirrored=mirrored),
        xy_limits_um,
    )
    return None if reachable == corners else reachable


def _join_names(names: Sequence[str]) -> str:
    """``A1``, ``A1 and A4``, ``A1, A6 and D1``: well names in words, for a note."""
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def suggested_centres(
    plate: str,
    *,
    holder_centre_um: tuple[float, float] | None = None,
    orientation: PlateOrientation = "not-turned",
    xy_limits_um: tuple[tuple[float, float], tuple[float, float]] | None = None,
    mirrored: bool = False,
) -> tuple[str, ...]:
    """The wells the Plate screen suggests centring: the plate's far corners, or the far corners of what the stage reaches (m5 §17.4.2, §19).

    The corners are A1, the last column of row A and the last row of column 1, as the
    plate prints them whatever way it lies in its holder (a turn renames the operator's
    captures, §16 D6, never this list). They are far apart, so they pin the rotation
    down: adjacent wells barely constrain it. It is the layer's own list for the same
    purpose (``plate-registration``'s ``suggested_refs``, which the sample's references
    use), so that the screen and the tool never disagree about which three wells make a
    good calibration; a one-well plate (a coverslip) has one.

    On a stand whose soft limits are narrower than the plate in its holder, the corners
    include wells that *Go to* refuses (the Ti2-E's A6 and D1, #512). With the holder's
    centre and the soft limits both given, the list is ``reachable_refs`` of the holder's
    estimate: the far corners of the wells inside the travel, with a margin. Without
    either, or when no well is inside, it is the corners (D2, D4): the layer's refusal
    stays the guard and this list is a courtesy (FM-169), built from the profile and
    never from the connected stand. ``mirrored`` is the stand's layout (its
    ``[holder]``'s ``stage_mirrored is True``), which places the estimate (m3 §35 D8).

    Raises:
        ValueError: ``plate`` is not a plate of ``useq``'s registry.
    """
    reachable = _reachable_centres(
        plate, holder_centre_um, orientation, xy_limits_um, mirrored
    )
    return reachable if reachable else suggested_refs(plate)


def centres_reach_note(
    plate: str,
    *,
    holder_centre_um: tuple[float, float] | None = None,
    orientation: PlateOrientation = "not-turned",
    xy_limits_um: tuple[tuple[float, float], tuple[float, float]] | None = None,
    mirrored: bool = False,
) -> str:
    """The line that says why the rows are not the plate's far corners, or ``""`` when they are (m5 §19.2 D5).

    The arguments are ``suggested_centres``'. Plain text (FM-139), drawn under the rows
    and taking no height while it has nothing to say. It names the corners that were cut
    so that an operator who read the plate's far corners in the plugin docs finds the
    difference explained, and it says that the position is the holder's, an estimate
    (FM-217).

    Raises:
        ValueError: ``plate`` is not a plate of ``useq``'s registry.
    """
    reachable = _reachable_centres(
        plate, holder_centre_um, orientation, xy_limits_um, mirrored
    )
    if reachable is None:
        return ""
    if not reachable:
        return CENTRES_UNREACHABLE_NOTE
    return CENTRES_CUT_NOTE.format(corners=_join_names(suggested_refs(plate)))


@dataclass(frozen=True, slots=True)
class CentreRow:
    """One row of the Plate screen's centres: the well, the sentence about it, and whether it is captured.

    ``captured`` picks the row's second button: *Capture the centre of <well>*, or *Redo*.
    """

    well: str
    text: str
    captured: bool


def _um_one(value: float) -> str:
    """``value`` to a tenth of a micrometre; ``-0.0`` is printed ``0.0``, as the strip's ``_um`` does."""
    text = f"{value:.1f}"
    return text[1:] if text.startswith("-") and float(text) == 0.0 else text


def centre_rows(
    plate: str,
    refs: Sequence[WellRef],
    objectives: Mapping[str, str | None],
    *,
    pose: PoseKind,
    from_sample: bool,
    suggested: Sequence[str] | None = None,
) -> tuple[CentreRow, ...]:
    """The Plate screen's centres: the suggested wells in their order, then the other captures in capture order (m5 §17.4.2).

    The suggestion is not a rule: a well clicked on the map and captured is listed
    too, after the three. A captured row says where and with which objective, so that a
    turn of the turret between two captures is visible (#373 is not decided here); an
    objective the page did not read, or a capture restored from a run document, says
    ``the objective not known`` and never the one in place. A well not captured says
    what to do, in the words the map's pose allows (D10): on an *estimated* map the
    stage goes to the holder's estimate and the operator centres it by eye, on an
    *unplaced* one nothing can go there (``goto`` refuses) and the arrows do. With
    ``from_sample`` (a profile ``[sample]`` of this plate and nothing captured) the
    registration runs from the sample's own centres: *known, not measured* (m5 §8.2).

    ``suggested`` is the wells to list, the page's choice (``PlatePage.suggested_centres``,
    which cuts the plate's corners by the stand's soft limits, §19); ``None`` is the plate's
    own ``suggested_centres(plate)``, as before.
    """
    captured = {ref.well: ref for ref in refs}
    if suggested is None:
        suggested = suggested_centres(plate)
    wells = [*suggested, *(ref.well for ref in refs if ref.well not in suggested)]
    rows: list[CentreRow] = []
    for well in wells:
        ref = captured.get(well)
        if ref is not None:
            label = objectives.get(well)
            used = "the objective not known" if label is None else label
            text = (
                f"{well}: captured at ({_um_one(ref.x_um)}, {_um_one(ref.y_um)}) "
                f"µm with {used}"
            )
        elif from_sample:
            text = f"{well}: known from the profile's sample, not measured"
        elif pose == "estimated":
            text = f"{well}: go there (estimated position), centre it by eye, capture"
        elif pose == "unplaced":
            text = f"{well}: jog there with the arrows, centre it, capture"
        else:
            text = f"{well}: go there, centre it, capture"
        rows.append(CentreRow(well=well, text=text, captured=ref is not None))
    return tuple(rows)


def registered_line(result: PlateResult) -> str:
    """The Plate screen's result line: the residual and the turn of the plate just registered (m5 §17.4.2).

    A seed or a lattice fit measures no residual, and says so: an unknown is not a
    zero (CLAUDE.md). The rotation is the plate's own, to a hundredth of a degree. A
    measured residual says the bound the tool refuses beyond (``GOOD_RESIDUAL_UM``), so
    that 62.3 µm reads as good or as bad without a manual (m5 §17.12 D20).
    """
    residual = (
        "residual not measured"
        if result.residual_um is None
        else f"residual {result.residual_um:.1f} µm of the {GOOD_RESIDUAL_UM:g} µm allowed"
    )
    return f"Registered: {residual}, turned {result.rotation_deg:.2f}\N{DEGREE SIGN}"


def register_replace_note(result: PlateResult) -> str:
    """What *Register the plate* replaces when a plate is already registered, said before the click (m5 §11.4, FM-172).

    The latest attempt decides the ``plate`` slot even when it fails, so a failed
    registration leaves no plate where a usable one stood. The page does not refuse: the
    captures stay, so the way back is to *Redo* the centre that was wrong and register
    again. The tool's own note (``replace_note``) names the expert view's *Run* and
    *Forget*, which this screen does not have: this one names its own buttons, and the
    plate it speaks of is the result line's, a few lines above. Plain text (FM-139).
    """
    wells = "1 well" if result.n_refs == 1 else f"{result.n_refs} wells"
    return (
        f"Registering again replaces this plate ({result.method}, {wells}). A failed "
        "run leaves no plate; the centres captured stay, so Redo the wrong one and "
        "register again to get a plate back."
    )


def plate_from_line(
    *,
    plate: str,
    chosen: bool,
    loaded: LoadedPreset | None,
    sample_plate: str | None,
) -> str:
    """Where the Plate screen's plate comes from, on one line under the menu (m5 §17.2 D7).

    The first that holds: nothing named it (the page's placeholder, which no tool runs
    on, §11.3); the loaded preset's plate; the profile's ``[sample]``'s; else the
    operator's own choice on this page.
    """
    if not chosen:
        return "the page's placeholder: choose the plate on the stage"
    if (
        loaded is not None
        and loaded.file.preset is not None
        and loaded.file.preset.plate == plate
    ):
        return f"from the preset {loaded.file.name}"
    if sample_plate == plate:
        return "from the profile's sample"
    return "chosen on this page"


def capture_centre_label(well: str | None) -> str:
    """The *Capture centre* button's label: the well it records, as the page drew it (m5 §11.1).

    The operator reads the well on the button before pressing it: a capture
    recorded under a well the operator did not mean is a wall at the wrong place,
    and nothing else on the page showed which well that was.
    """
    return "Capture centre" if well is None else f"Capture centre of {well}"


def capture_wall_label(well: str | None, side: str) -> str:
    """The *Capture wall* button's label: the well and the *Wall* select's value as it stands.

    The select's values are sides on the image (m5 §13.1), and the label says so
    (``at image left``): a button that said only ``left`` could be read as the
    stage's.
    """
    return "Capture wall" if well is None else f"Capture {well} wall at image {side}"


def image_sides_note(matrix: Matrix2 | None) -> str:
    """What each side of the image is on the stage, under the capture buttons (m5 §13.2).

    The operator names a wall as the image shows it and the layer takes stage
    directions: the note says the mapping the page will use, so that a wall named
    on the image is not a surprise in the capture list. A matrix that ``frames``
    refuses gives ``frames``' own text (a camera too far from a quarter turn names
    no side), and no matrix says what to run. Plain text (FM-139).
    """
    if matrix is None:
        return (
            "Walls are named on the image. No camera calibration says which stage "
            "side each one is: run camera-calibration (Set up) to capture a wall or "
            "drive to one."
        )
    try:
        left, right, top, bottom = (
            stage_side_of_image_side(side, matrix)
            for side in ("left", "right", "top", "bottom")
        )
    except ValueError as exc:
        return str(exc)
    return (
        f"On the image: left is the stage's {left}, right {right}, top {top}, "
        f"bottom {bottom} (from the camera calibration)."
    )


def drive_image_note(matrix: Matrix2 | None) -> str:
    """What the Drive pad's arrows do to the image, under the pad (m5 §13.2).

    The arrows stay in the stage's axes (the owner's decision of 2026-11-03: it is
    the stage that moves, so the image is normally inverted, and microscopy's
    standards are kept); the note says what each does to the image on this stand,
    from the camera calibration, and *not known* when there is none. ``↑`` is a
    +Y step and ``→`` a +X step. Plain text (FM-139).
    """
    if matrix is None:
        return CAMERA_NOT_CALIBRATED_NOTE
    try:
        up = image_direction_of_stage_step("+Y", matrix)
        right = image_direction_of_stage_step("+X", matrix)
    except ValueError as exc:
        return str(exc)
    return f"On the image, ↑ moves it {up}, → moves it {right}; ↓ and ← the opposite."


def forget_label(well: str | None) -> str:
    """The *Forget* button's label: the well whose captures it drops."""
    return "Forget" if well is None else f"Forget {well}"


def busy_note(running: str, *, live: bool) -> str:
    """Why a tool's *Run* is disabled while an activity goes, beside the button (m5 §11.2).

    A tool does not run during another activity (one at a time, m5 §2.1) and the
    strip that says what runs is three regions away: the reason is said where the
    operator looks. Live is told apart because the way out is one button, whose
    label the note quotes; any other activity ends by itself or by STOP.
    """
    if live:
        return f"Live is running: press {END_LIVE_LABEL}, then run the tool."
    return f"{running} is running: wait for it to end, or press STOP."


def walls_centres_problem(captured: int) -> str | None:
    """Why ``plate-walls`` cannot run with ``captured`` centres, or ``None`` (m5 §12.3).

    The count is the page's copy of the plugin's (``WALLS_MIN_CENTRES`` to
    ``WALLS_MAX_CENTRES``). Fewer than two says what to do next, in the operator's
    words (Live, the Drive pad, the map); more than six says to forget some. The
    texts say ``2 or 3`` as the design does: two wells measure, a third checks the
    fit (m3 §17.4), and a fourth to sixth are allowed, not advised.
    """
    if captured == 0:
        return (
            "plate-walls needs the centres of 2 or 3 wells: centre a well under the "
            "objective (Live and the Drive pad), click it on the map and press "
            "Capture centre; then a second well, far from the first"
        )
    if captured < WALLS_MIN_CENTRES:
        return (
            f"{captured} centre captured, plate-walls needs 2 or 3 wells: centre a "
            "second well, far from the first, click it on the map and press Capture "
            "centre"
        )
    if captured > WALLS_MAX_CENTRES:
        return (
            f"plate-walls takes at most {WALLS_MAX_CENTRES} wells and {captured} "
            "centres are captured: Forget some"
        )
    return None


def walls_square_wells(plate: str) -> str:
    """Why ``plate-walls`` does not run on ``plate``, whose wells are square (m5 §12.3, #375).

    The plugin's own refusal, word for word: it fits circles and refuses a 384- or
    1536-well plate before it moves, and its refusal is a ``failed`` record that
    replaces a usable plate (m5 §11.4). The page says it beside the button and the
    controller refuses first, so the operator reads one sentence whoever refuses.
    A test pins the words to the plugin's.
    """
    return (
        f"plate-walls fits round wells, and the {plate} plate's are square: "
        "register it with plate-registration"
    )


def centres_text(refs: Sequence[WellRef]) -> str:
    """The centres captured on the page, one line each in capture order (m5 §12.5).

    Plain text, never markup (FM-139): a well's name comes from the page, but the
    positions are what the operator checks against the stage, so they are shown,
    to a tenth of a micrometre.
    """
    if not refs:
        return "no centre captured yet"
    lines = [f"centres captured ({len(refs)}):"]
    lines += [f"  {ref.well} ({ref.x_um:.1f}, {ref.y_um:.1f}) µm" for ref in refs]
    return "\n".join(lines)


def wall_touches_note(touches: int) -> str:
    """What becomes of the wall captures under ``plate-walls``, said once (m5 §12.5).

    They are ``plate-registration``'s; ``plate-walls`` images the walls itself and
    ignores them. The operator who touched a wall would wonder; ``""`` for none.
    """
    if touches <= 0:
        return ""
    these = "1 wall capture is" if touches == 1 else f"{touches} wall captures are"
    return (
        f"{these} for plate-registration; plate-walls images the walls itself and "
        "ignores them"
    )


def walls_card_lines(result: PlateResult) -> tuple[str, ...]:
    """The card of a plate registered from images: each well measured, then the plate (m5 §12.6).

    One line per well of ``walls.wells``, in the order given: the fitted centre,
    the diameter and the frames its four sides took; then one for the plate, with
    the residual and the rotation. The generic card shows a result's first keys and
    cuts the walls, the part an operator reads. ``residual unknown`` when nothing
    measured it: an unknown is not a zero. When smc chose the wells and passed some
    over (they lost their wall, m3 §33.7), one line names them between the wells and
    the plate: ``passed over: B2, B5``; a registration with none has the card it had.
    """
    lines: list[str] = []
    if result.walls is not None:
        for fit in result.walls.wells:
            frames = sum(side.frames for side in fit.walls)
            x_um, y_um = fit.center_xy_um
            lines.append(
                f"{fit.well}: centre ({x_um:.1f}, {y_um:.1f}) µm, "
                f"{fit.diameter_um:.0f} µm across, {frames} frames"
            )
        if result.walls.passed_over:
            lines.append(
                "passed over: " + ", ".join(p.well for p in result.walls.passed_over)
            )
    residual = (
        "residual unknown"
        if result.residual_um is None
        else f"residual {result.residual_um:.1f} µm"
    )
    lines.append(
        f"plate {result.plate}: {residual}, rotation {result.rotation_deg:.2f}°"
    )
    return tuple(lines)


#: The four stage directions a ``[holder] back`` or ``right`` may be.
_STAGE_DIRECTIONS: tuple[str, ...] = ("+X", "-X", "+Y", "-Y")

#: The two orientations, in ``ORIENTATION_DEG``'s order: the order of *Plate lies*.
_ORIENTATIONS: tuple[PlateOrientation, ...] = ("not-turned", "turned-180")

#: A1's corner in the stage's terms for each orientation and layout (m3 §24 D1, §35 D9):
#: ``useq``'s layout puts A1 at -X +Y, and a plate turned 180° has it at +X -Y; on a
#: mirrored layout (rows toward +Y) A1 is at -X -Y, and turned 180° at +X +Y.
_A1_STAGE_CORNER: Mapping[tuple[PlateOrientation, bool], tuple[str, str]] = {
    ("not-turned", False): ("-X", "+Y"),
    ("turned-180", False): ("+X", "-Y"),
    ("not-turned", True): ("-X", "-Y"),
    ("turned-180", True): ("+X", "+Y"),
}

#: Where A1 is on the map **in the stage's axes** (X right, Y up), which is how the map is
#: drawn when the profile names no sides, or names them on the other axes (m5 §26 D2).
#: With the sides on the usual axes the map faces the operator and A1's corner is the
#: stand's words (``a1_corner``).
_A1_MAP_CORNER: Mapping[tuple[PlateOrientation, bool], str] = {
    ("not-turned", False): "top left",
    ("turned-180", False): "bottom right",
    ("not-turned", True): "bottom left",
    ("turned-180", True): "top right",
}

#: What the note under *Plate lies* says while the profile names no side of the stand
#: (m5 §16 D3, §26): the choices are then in the stage's terms and the map is drawn in the
#: stage's axes, and this says why and what would change it.
ORIENTATION_IN_STAGE_TERMS = (
    "this stand does not say which side of it is the back, so the corners are named "
    "in stage terms and the map is drawn in the stage's axes (X to the right, Y up): "
    "its profile's [holder] back and right would name them and draw the map as you "
    "face the stand"
)

#: What the note says when the profile names the back on the stage's X axis and the
#: right on Y (m5 §26 D2): the sides are known, and the map is not turned a quarter.
SIDES_ON_OTHER_AXES = (
    "this stand's back is on the stage's X axis and its right on Y, which the map "
    "does not draw: it stays in the stage's axes (X to the right, Y up), and its "
    "side labels say which side is which"
)


#: What the strip adds when a turn renamed the plate under a selection (m5 §16 D6): a
#: selection is names, the printed wells, which now lie elsewhere on the stage.
SELECTION_KEPT_ITS_NAMES = (
    "the selection kept its names; with the plate turned they lie elsewhere"
)


def _opposite(direction: str) -> str:
    """``-X`` for ``+X``: the other end of one stage axis."""
    return ("-" if direction[0] == "+" else "+") + direction[1:]


def side_words(back: str | None, right: str | None) -> dict[str, str]:
    """The words for each stage direction, from the profile's ``[holder] back`` and ``right`` (m5 §16 D3).

    ``{}`` unless both are set: one side alone would name a corner by half. The
    profile refuses one alone or two on one axis; this only reads what it accepted.
    """
    if back is None or right is None:
        return {}
    return {
        back: "back of the stand",
        _opposite(back): "front of the stand",
        right: "operator's right",
        _opposite(right): "operator's left",
    }


def a1_corner(
    orientation: PlateOrientation,
    back: str | None,
    right: str | None,
    *,
    mirrored: bool,
) -> str:
    """The corner A1 is at, in the operator's words when the stand says its sides (m5 §16 D3).

    ``the back left``, back-or-front first, from the stage corner of the orientation
    and the layout, and the profile's directions; each word is found by the direction,
    never by its axis, so a stand whose back is +X says it right (FM-73). Without the
    directions, ``stage -X +Y``. ``mirrored`` is the plate's own layout: a registered
    plate's or a seed's ``PlateResult.mirrored``, the stand's for an estimate (m3 §35
    D9), so that a saved plate names its corner as it was fitted.
    """
    x, y = _A1_STAGE_CORNER[(orientation, mirrored)]
    if back is None or right is None:
        return f"stage {x} {y}"
    # The corner's direction on the back's axis, and the one on the right's: the
    # profile keeps them on different axes, so each is found exactly once.
    depth = x if x[1] == back[1] else y
    width = x if x[1] == right[1] else y
    front_or_back = "back" if depth == back else "front"
    left_or_right = "right" if width == right else "left"
    return f"the {front_or_back} {left_or_right}"


def usual_orientation(back: str | None, right: str | None) -> PlateOrientation:
    """The orientation that lays A1 at the back left of the stand: the pose a plate is read in (m5 §26 D4).

    On the Ti2-E (``back = "-Y"``, ``right = "-X"``) that is ``turned-180``, which is why the
    page opened on the other choice in every session until #613: the stage's default is not
    the operator's upright. The first of the orientations (in ``ORIENTATION_DEG``'s order)
    whose corner is ``the back left`` on the stand's own layout (``axes_mirrored``: on the
    Zeiss, ``not-turned``, m3 §35 D9); ``not-turned``, the stage's default, when the stand
    names no side.
    """
    if back is None or right is None:
        return "not-turned"
    mirrored = _stand_mirrored(back, right)
    for orientation in _ORIENTATIONS:
        if a1_corner(orientation, back, right, mirrored=mirrored) == "the back left":
            return orientation
    return "not-turned"


def _stand_mirrored(back: str | None, right: str | None) -> bool:
    """Whether the stand whose sides these are lays its rows toward +Y (m3 §35 D1).

    The page passes the profile's ``[holder]`` words as text; a word that is no stage
    direction (the profile refuses one) is read as a stand that does not say.
    """
    if back not in _STAGE_DIRECTIONS or right not in _STAGE_DIRECTIONS:
        return False
    return (
        axes_mirrored(cast("StageDirection", back), cast("StageDirection", right))
        is True
    )


def orientation_order(
    back: str | None, right: str | None
) -> tuple[PlateOrientation, ...]:
    """Both orientations, the usual one first: the order of *Plate lies*, whose first option is the page's start (m5 §26 D3, D4)."""
    usual = usual_orientation(back, right)
    return (usual, *(o for o in _ORIENTATIONS if o != usual))


def orientation_note(back: str | None, right: str | None) -> str:
    """What stands under *Plate lies*, ``""`` for nothing (m5 §26 D2).

    Nothing when the map faces the operator (the sides are on the usual axes). Otherwise
    one of the two reasons the map stays in the stage's axes: the sides are named on the
    other axes (a quarter turn the map does not draw), or they are not named at all.
    """
    if operator_flips(back, right) is not None:
        return ""
    if side_words(back, right):
        return SIDES_ON_OTHER_AXES
    return ORIENTATION_IN_STAGE_TERMS


def orientation_label(
    orientation: PlateOrientation, back: str | None, right: str | None
) -> str:
    """The *Plate lies* choice's label: ``A1 at the back left``, or in the stage's terms ``Turned 180°: A1 at stage +X -Y`` (m5 §26 D3).

    With the stand's sides known the label is A1's corner alone, for both choices: *Turned*
    is a word of the stage's frame, and on the Ti2-E the plate the operator calls upright is
    ``turned-180``, so the word would repeat the confusion of the drawing (#547). Without the
    sides the stage's terms are the only ones there are, both labelled, since "A1 at stage
    -X +Y" alone does not say it is the plate as ``useq`` lays it.
    """
    corner = (
        f"A1 at "
        f"{a1_corner(orientation, back, right, mirrored=_stand_mirrored(back, right))}"
    )
    if back is not None and right is not None:
        return corner
    if orientation == "turned-180":
        return f"Turned 180\N{DEGREE SIGN}: {corner}"
    return f"Not turned: {corner}"


def map_title(plate: str, pose: MapPose) -> str:
    """What the map's title says about how its plate was placed, before the scan plan's suffix (m5 §15 D4, §16 D8).

    A well name read off the map is trusted, so the title says on its face which of
    *registered* (measured), *seed* (one well given, the rotation taken from the
    declared orientation), *estimated* (from the stand's holder) or *unplaced* (the
    stand says nothing) the map is, and for the last two what the operator would need
    to act on it: where the estimate puts the plate, which orientation was declared and
    which corner of the map A1 is at, or that the cross then shows the stage and no
    well. A registered plate and a seed name A1's corner (``pose.a1_corner``), the check
    the operator makes against the plate. Plain text, never markup (FM-139): the plate
    name is quoted as it is. The holder's centre is shown to whole µm, which is finer
    than it is known.
    """
    corner = f", A1 at {pose.a1_corner}" if pose.a1_corner else ""
    if pose.from_before:
        return (
            f"{plate}: registered before the stand was connected again{corner}: it may "
            "have been switched off since, so the stage is not shown on it"
        )
    if pose.kind == "registered":
        return f"{plate}: the registered plate{corner}"
    if pose.kind == "seed":
        well = f" ({pose.seed_well})" if pose.seed_well else ""
        return (
            f"{plate}: placed from one well{well}, not registered: "
            f"the rotation is taken from the declared orientation{corner}, "
            "not measured"
        )
    if pose.kind == "estimated":
        # `round` is an int: no "-0" for a point a fraction of a micron below zero. A
        # pose with no centre (the controller never builds one) claims no position.
        centre = pose.holder_centre_um
        where = (
            ""
            if centre is None
            else (
                f"centred at stage ({round(centre[0])}, {round(centre[1])}) "
                "\N{MICRO SIGN}m, "
            )
        )
        source = "the well shown" if pose.shown else "the stand's holder"
        # "declared": the estimate measured no orientation, the operator said it (FM-217).
        if pose.facing:
            # The map faces the operator: A1's corner is the stand's words, and the
            # map's own corner is no extra information (§26 D5).
            return (
                f"{plate}: estimated from {source}, not registered: "
                f"{where}declared A1 at {pose.a1_corner}"
            )
        turned = (
            "turned 180\N{DEGREE SIGN}"
            if pose.orientation == "turned-180"
            else "not turned"
        )
        return (
            f"{plate}: estimated from {source}, not registered: "
            f"{where}declared {turned}, A1 at the "
            f"{_A1_MAP_CORNER[(pose.orientation, pose.mirrored)]} of this map"
        )
    if pose.restarts:
        return (
            f"{plate}: not registered, and this stand's XY restarts at each power-on: "
            "nothing says where the plate is, so the stage is not shown on it"
        )
    return (
        f"{plate}: not registered, and this stand does not say where its plate lies: "
        "A1 is drawn at stage (0, 0), so the cross shows the stage and not a well"
    )


def stage_label(
    wells: Sequence[WellView], pose: MapPose, xy_um: tuple[float, float] | None
) -> str:
    """The text by the cross: the well the stage is over, and on what that name rests (m5 §15 D5).

    ``""`` when there is no position (a closed stand), when the map is *unplaced* (its
    A1 is the stage's origin, so a name would be a coincidence of the drawing), or when
    the point is on no well. Otherwise ``over B3``, then ``(estimated)`` or
    ``(rotation assumed)`` for the poses that did not measure the plate: a name read off
    an estimate is an assumption, and a plate turned 180° swaps every name (m5 §15 D6).

    Each ``WellView`` is turned into a ``WellGeometry``, the one place that knows a well's
    shape (a disc, or a rectangle turned with the plate), rather than copying the test:
    0.19 ms over the 1536 wells of the largest plate. The first well in the view's order
    that contains the point wins; wells do not overlap.
    """
    return well_label(well_under(wells, pose, xy_um), pose)


def well_label(well: str | None, pose: MapPose) -> str:
    """``stage_label``'s text for a well already found by ``well_under``: ``""`` for none.

    The operator's tool finds the well once per tick for its zoom and its cross (m5 §30.8
    D18, FM-145), and words it here, so that the two say the same as the bench's label.
    """
    if well is None:
        return ""
    note = {"estimated": " (estimated)", "seed": " (rotation assumed)"}
    return f"over {well}{note.get(pose.kind, '')}"


def well_under(
    wells: Sequence[WellView], pose: MapPose, xy_um: tuple[float, float] | None
) -> str | None:
    """The name of the well whose outline holds the point, by ``stage_label``'s rule (m5 §30.8 D18).

    ``None`` when there is no position (a closed stand), when the map is *unplaced* (a name
    would be a coincidence of the drawing) or its registration is from before the connection
    of a stand whose XY restarts (timelapse §4.5.5 D78), or when the point is on no well. The
    operator's tool frames its zoom on this well, so the zoom and the cross's label name the
    same well: one rule, read once per tick (FM-145).
    """
    if xy_um is None or pose.kind == "unplaced" or pose.from_before:
        return None
    x_um, y_um = xy_um
    for well in wells:
        geometry = WellGeometry(
            well=well.well,
            center_um=well.center_um,
            size_um=well.size_um,
            circular=well.circular,
            rotation_deg=well.rotation_deg,
        )
        if geometry.contains(x_um, y_um):
            return well.well
    return None


def plan_title(plan: PlanLayer | None, *, drawn_up_to: int = MAP_FIELDS_UP_TO) -> str:
    """The suffix the map's title gets for the scan plan it draws, ``""`` for none (m5 §14.3).

    Past ``drawn_up_to`` fields the layer holds none (a first part of the plan would
    pass for all of it), so the title is where the operator reads that the plan exists
    and why it is not drawn. The bound is a keyword so that the boundary is tested
    without a plan of five thousand fields.
    """
    if plan is None:
        return ""
    fields = "1 field" if plan.count == 1 else f"{plan.count} fields"
    wells = "1 well" if plan.wells == 1 else f"{plan.wells} wells"
    text = f"; scan plan: {fields} in {wells}"
    if plan.count > drawn_up_to:
        text += f", too many to draw (over {drawn_up_to})"
    return text


def duration_text(seconds: float) -> str:
    """``seconds`` as the page says a duration: to the second, then minutes, then hours (m5 §14.3).

    Rounded to the nearest second (Python's ``round``): ``42.16`` is ``42 s``. Under
    a minute ``<s> s``, under an hour ``<m> min <ss> s``, from an hour ``<h> h <mm>
    min`` with the seconds dropped, because an estimate of hours is not read to the
    second. The rounding comes first, so ``59.6`` is ``1 min 00 s``, never ``60 s``.
    """
    total = round(seconds)
    if total < 60:
        return f"{total} s"
    if total < 3600:
        minutes, rest = divmod(total, 60)
        return f"{minutes} min {rest:02d} s"
    hours, rest = divmod(total, 3600)
    return f"{hours} h {rest // 60:02d} min"


#: How many wells the scan plan's card names before it counts the others.
_CARD_WELLS = 6


def scan_plan_card_lines(result: ScanPlanResult) -> tuple[str, ...]:
    """The card of a scan plan: the wells, the fields, the field and the estimate (m5 §14.3).

    Built from the result because the generic card shows its first eight keys and
    cut ``estimate_s`` away, the figure the operator wants before pressing *scan*.
    The wells are named in the plan's order (the visiting order, not the
    alphabetical one). The estimate says what ``estimate_s()`` sums, the moves, one
    lock of the autofocus in each well when the stand has one and the timings know its
    cost, and the snaps, and no more: it leaves out a channel change, the cells, the
    report and the export. Which of the three texts it is follows the plan's second
    figure (m5 §14.3, #549): below the first, a lock was counted; equal, none was; and
    absent, the plan was written when a refocus was charged at every field, and says so.
    An unknown estimate says what makes it unknown and what to run, and is never a zero
    (CLAUDE.md: unknown beats guessed).
    """
    names = list(result.wells[:_CARD_WELLS])
    if len(result.wells) > _CARD_WELLS:
        names.append(f"… {len(result.wells) - _CARD_WELLS} more")
    wells = f"wells: {len(result.wells)}"
    if names:
        wells += f" ({', '.join(names)})"
    width_um, height_um = result.fov_um
    at = "" if result.objective is None else f" at {result.objective}"
    field = f"field: {width_um:g} × {height_um:g} µm{at}"  # noqa: RUF001
    selection = result.selection
    if selection is not None:
        # A plan from a selection has no grid (m3 §28.9): the selector chose its
        # fields, and an overlap between fields nobody laid would mean nothing.
        fields = (
            f"fields: {len(result.fields)}, chosen by selector "
            f"'{selection.selector}' in {selection.run_doc}"
        )
        if selection.wells_without_fields:
            fields += (
                f"; none in {len(selection.wells_without_fields)} of the wells named"
            )
    else:
        grid = f"a grid of {result.rows} × {result.columns} in each well"  # noqa: RUF001
        planned = result.rows * result.columns * len(result.wells)
        if len(result.fields) == planned:
            fields = f"fields: {len(result.fields)}, {grid}"
        else:
            fields = (
                f"fields: {len(result.fields)} of {planned}, {grid}, "
                "the fields that miss the well left out"
            )
        field += f", overlap {result.overlap:g}"
    if result.estimate_s is None:
        estimate = (
            "estimate: unknown, no usable timing: run timing, then scan-plan again"
        )
    else:
        without = result.estimate_without_autofocus_s
        if without is None:
            sums = "the moves, refocus and snaps of the timings"
        elif without < result.estimate_s:
            sums = "the moves, the autofocus locked again in each well, and the snaps of the timings"
        else:
            sums = "the moves and snaps of the timings"
        estimate = f"estimate: about {duration_text(result.estimate_s)} ({sums})"
    return (wells, fields, field, estimate)


# -- the Wells and Scan screens (m5 §17.4.3, §17.4.4, §17.10, #445) ---------------------

#: What *Lay out the fields* waits for before a plate is registered (m5 §17.10.3): the
#: scan plan reads the plate's place, and the stand's holder estimate is not a registration.
REGISTER_FIRST = "register the plate first: step 2, Plate"

#: What *Start the scan* waits for while there is no usable plan (m5 §17.10.3): a stale,
#: foreign or missing plan is not what the scan would do.
LAY_OUT_FIRST = "lay out the fields first: step 3, Wells"

#: One well name as a plate prints it: the row's letters, then the column's number. Bounded:
#: a plate has rows of one or two letters and columns of one or two digits, and a name taken
#: from a record as it comes (FM-125) may hold five thousand digits, which ``int()`` refuses
#: (Python's limit is 4300): the page's texts are drawn before its strip, so one such name
#: would stop the strip, the problems line and the buttons at every tick.
_WELL_NAME = re.compile(r"([A-Za-z]{1,6})(\d{1,6})")


def _plate_order(name: str) -> tuple[int, int, str, int, str]:
    """A well's sort key in plate order: ``B2`` before ``B11``, ``Z1`` before ``AA1`` (m5 §17.10.3).

    A name that is not a letter group and a number sorts last, by its text: the page names
    what a plan holds and does not refuse an odd name.
    """
    found = _WELL_NAME.fullmatch(name)
    if found is None:
        return (1, 0, "", 0, name)
    row, column = found.groups()
    return (0, len(row), row.upper(), int(column), name)


def wells_text(wells: Sequence[str]) -> str:
    """Wells as a title says them: one, two, three by name in plate order, then a count (m5 §17.10.3).

    ``B2``, ``B2 and B11``, ``A1, A2 and A3``, and from four wells ``12 wells``. The order
    is the plate's, never the order they come in (the demo scans B11 first): the operator
    reads which wells, not the route. A repeated name counts once.
    """
    ordered = sorted(set(wells), key=_plate_order)
    if not ordered:
        return "no wells"
    if len(ordered) == 1:
        return ordered[0]
    if len(ordered) <= 3:
        return f"{', '.join(ordered[:-1])} and {ordered[-1]}"
    return f"{len(ordered)} wells"


def scan_title(plan_wells: Sequence[str], selection: Sequence[str]) -> str:
    """The Scan screen's title, from the **plan's** wells (m5 §17.4.4, §17.10.3).

    The plan is what ``scan`` does (§14.1), so it names the wells; the selection stands in
    while there is no plan, and the static title while there is neither.
    """
    if plan_wells:
        return f"Scan {wells_text(plan_wells)}"
    if selection:
        return f"Scan {wells_text(selection)}"
    return SCREEN_TITLES["scan"]


#: The axis the Scan lead names for each role whose moves a ``[safety]`` key cuts into
#: segments: the operator reads ``XY`` and ``Z`` (the status line's words), never the
#: role names the strip uses (m5 §17.12.10 D29).
STOP_SEGMENT_AXES: Mapping[str, str] = MappingProxyType(
    {"xy_stage": "XY", "focus": "Z"}
)


def stop_segments_clause(segments_um: Sequence[tuple[str, float]]) -> str:
    """The clause the Scan lead adds on a stand that cuts its moves into segments: ``"; a long one ends at … (at most 5000 µm in XY, 100 µm in Z)"``, ``""`` if none (m5 §17.12.10 D29).

    A stop the device refuses ends a move only at the end of the segment under way when the
    profile cuts the move (``[safety] max_segment_um``, ``max_z_segment_um``, m2 §11.12,
    #507), and the clause says so with the profile's own size, never one typed here (written
    ``:g``, as the strip and the CLI write it). The pairs come in the profile's order and a
    role the page has no axis for is skipped, so a profile that cuts nothing the page names
    gets ``""`` and the lead is the unsegmented text. It includes its leading ``"; "``.
    """
    sizes = [
        f"{size_um:g} µm in {STOP_SEGMENT_AXES[role]}"
        for role, size_um in segments_um
        if role in STOP_SEGMENT_AXES
    ]
    if not sizes:
        return ""
    return f"; a long one ends at the end of its current segment (at most {', '.join(sizes)})"


#: The phrases the layer writes for a program, and what the page says in their place: the
#: operator's way out is the **STOP** and **Resume** buttons, never a call (FM-254, #544,
#: m5 §17.12.12 D36). The layer's texts are right for the CLI and for a caller, so they are
#: not changed there. The order matters: the two motion errors' endings contain ``check the
#: stand and call `resume()` ``, so they come before it, and the first three entries stay first.
_LAYER_PHRASES = (
    (" (`Microscope.stop()`)", ""),
    ("call `resume()` to continue", "press Resume to continue"),
    ("then call `resume()`", "then press Resume"),
    (
        "wait for it (`wait()`) or stop it (`stop()`), or, if it never settles, check the stand and call `resume()`",
        "wait for it or press STOP; if it never settles, press STOP, check the stand, then press Resume",
    ),
    (
        "wait for them (`wait()`) or stop them (`stop()`), or, if them never settles, check the stand and call `resume()`",
        "wait for them or press STOP; if they never settle, press STOP, check the stand, then press Resume",
    ),
    (
        "`wait()` stops nothing, so it may still be moving. Stop it (`stop()`) if it should not be, or wait longer.",
        "the wait stops nothing, so it may still be moving. Press STOP if it should not be, or wait longer.",
    ),
    ("check the stand and call `resume()`", "check the stand and press Resume"),
    (
        "stop() and check the stand, then resume()",
        "press STOP and check the stand, then press Resume",
    ),
    # A login that did not return is final for the process (#1039): the page's next Connect
    # would fail at once, so "run the command again" is a restart of smc (#1102).
    (
        "wait a minute and run the command again; otherwise:",
        "wait a minute, restart smc and press Connect; otherwise close smc (this one "
        "cannot log in again), recover MTB as below, then start smc again:",
    ),
    # A one-shot autofocus's refusals name commands that cannot run while the page holds the
    # stand (#1115): the scan's periodic mode is switched off by the bench's Autofocus off
    # (the operator's tool has no such button), and the engage's focus by the Z buttons.
    (
        "switch it off with smc autofocus disengage",
        "press Autofocus off on the bench",
    ),
    ("focus with smc z move, or by hand", "focus with the Z buttons, or by hand"),
    # An absolute Z refused while the frame of Z is in doubt says what stays allowed, and
    # names the CLI's jog (#1191) and the profile's key of its limit (#1233): on the page it
    # is the Z buttons, which offer no jog over the limit.
    (
        "Jogs (smc z jog) stay allowed within [safety] max_z_jog_um",
        "Jogs with the Z buttons stay allowed",
    ),
    # A target outside the soft limits names the profile's section (#1233): the operator changes
    # no profile, and an expert at the bench knows where the limits are.
    (
        "change [safety] in the profile if the limits are wrong",
        "if the limits are wrong, an expert changes them in the stand's profile",
    ),
)


def page_words(text: str) -> str:
    """``text``, an error's message from the layer, with its advice said as the page says it (FM-254, m5 §17.12.12 D36).

    The layer advises a program in calls: ``MicroscopeHaltedError`` ends "call `resume()`
    to continue", the facade's failed emergency stop "then call `resume()`", a motion still
    tracked "wait for it (`wait()`) or stop it (`stop()`), or ... call `resume()`", and the
    autofocus's texts "stop() and check the stand, then resume()". On the page the same ways
    out are the **STOP** and **Resume** buttons, said as a sequence the page can always
    follow (STOP is always there, and pressed with nothing running it halts the stand, which
    is what offers **Resume**): ``Resume`` alone is not offered while nothing is halted, and
    it drops every tracked motion, so it is never advised before a STOP.

    Only the phrases of ``_LAYER_PHRASES`` are replaced, each where it stands; any other
    text, a backtick call included, comes back as it is (a device name in backticks is not
    a call). A test walks the layer's string literals and fails on one that still names
    ``stop()``, ``resume()`` or ``wait()`` after this function, so that a new advice worded
    with a call is said here before it reaches the page (D37). The tests build the layer's
    real errors, so that a rewording there fails there.
    """
    for layer, page in _LAYER_PHRASES:
        text = text.replace(layer, page)
    return text


def stop_refused_text(
    refused: Sequence[str],
    *,
    autofocus: str | None,
    segments_um: Sequence[tuple[str, float]] = (),
) -> str:
    """What a STOP that some devices refused did, in the page's words (FM-117, m3 §15, #544).

    The stand is halted, the autofocus was switched off first (the layer's fallback that
    ends a move PFS drives, named where the stand has one), and the devices in ``refused``
    do not stop what they are moving: a move already sent finishes first, and a long one
    ends at the end of its current segment when the profile cuts it (``segments_um`` are the
    profile's ``(role, size)`` pairs, the Scan lead's own clause, never sizes typed here).
    The facade's sentence is not used: it begins at "the emergency stop" and ends on a call
    of the API, and the page prefixed it with its own "halted, but".

    ``refused`` are the layer's motion names, ``<role word> <device label>``
    (``"xy_stage XYStage"``); the label is what the operator knows the device by, and a name
    with no label is said as it is. ``autofocus`` is the autofocus role's label, ``None``
    for a stand with none: then nothing is said of it, since nothing was switched off. The
    text never starts with "stopped" (FM-117): a move may run on.
    """
    devices = [name.split(" ", 1)[-1] for name in refused]
    switched = (
        "" if autofocus is None else f" and the autofocus ({autofocus}) is switched off"
    )
    verb = "refuses" if len(devices) == 1 else "refuse"
    return (
        f"{STAND_HALTED}{switched}. {_join_names(devices)} {verb} a stop on this stand: "
        f"a move already sent finishes first{stop_segments_clause(segments_um)}. "
        "Use the stand's own controls to stop a move that must not finish."
    )


def scan_lead(
    plan: PlanLayer | None,
    *,
    stop_refused: bool,
    stop_segments_um: Sequence[tuple[str, float]] = (),
) -> str:
    """The Scan screen's lead: the plan's count and objective, where STOP is, and what it does not stop (m5 §17.10.3, §17.12.10).

    On a stand whose profile says a role refuses its stop (``stop_refused_by``) a move
    already sent runs to its target, and the lead says so (FM-117): STOP is offered, never
    promised more than it does. When the profile also cuts that role's moves into segments,
    a long move ends at the end of its current segment, as the CLI has said since #507 and
    the strip since #527: ``stop_segments_um`` are the profile's ``(role, size)`` pairs, the
    sizes are its own, and they are ignored on a stand with no refusal. Without a plan the
    static lead stands, with the same addition.
    """
    stop = SCREEN_LEADS["scan"]
    if stop_refused:
        stop += (
            " A move already sent finishes first on this stand"
            f"{stop_segments_clause(stop_segments_um)}."
        )
    if plan is None:
        return stop
    fields = _count(plan.count, "field")
    at = "" if plan.objective is None else f" at {plan.objective}"
    return f"{fields}{at}. {stop}"


def scan_lock_note(
    mode: str, *, autofocus_locked: bool | None, dry_run: bool, halted: bool
) -> str:
    """What the Scan screen says before the click when the scan's ``autofocus`` field wants a lock the stand does not have (m5 §20 D3).

    ``mode`` is the field's value as the click would send it (the typed text stripped, or the
    tool's default when empty, through ``plain_default``). ``required`` is refused by the
    scan's own check at the start, and ``if-engaged`` would scan without the autofocus:
    both are told, and both name the page's button, which the plugin's own refusal text
    (read on the CLI too) does not (D6). ``off``, an unknown read (an autofocus that is on and
    not locked reads unknown too: the scan refuses it and the engage is refused at an offset
    not seen locked, FM-252) and a value the tool would refuse say nothing. It is a note and
    never a wait: the scan's check is the one guard (FM-169). Not on a dry run (D4, FM-182),
    and not while the stand is halted: after a STOP the autofocus reads off and *Autofocus
    on* is refused until *Resume*, so the advice would be wrong (D40, FM-252). ``halted``
    has no default: a caller decides. Plain text (FM-139).
    """
    if dry_run or halted or autofocus_locked is not False:
        return ""
    if mode == "required":
        return SCAN_NEEDS_A_LOCK
    if mode == "if-engaged":
        return SCAN_WITHOUT_A_LOCK
    return ""


def time_line(plan: PlanLayer, autofocus: str, cell_focus: str = "") -> str:
    """The Wells screen's ``Time`` line for the autofocus mode the field holds, and what it does not count (m5 §17.10.3, #549, §25 D5).

    The plan carries two figures, with the autofocus used and with it not used, and the
    mode is the ``scan`` tool's ``autofocus`` field, which the plan cannot know: it is
    chosen after the plan is made. The text is read stripped; ``off`` and ``required``
    are themselves and every other text, the empty one and a mistyped one included, reads
    as ``if-engaged`` (the tool's default), because ``scan`` refuses a mistyped value with
    its own words when it runs and the line is not where that is said. ``if-engaged`` gives
    both figures, since the page cannot know whether ``scan`` will find the autofocus on.

    A plan with nothing to say about the autofocus (an older plan has one figure; a stand
    with no autofocus, or timings with no lock time, has two equal ones) reads as the
    plain figure, and so does one whose second figure is above the first, which the result
    model refuses but a layer built from a hand-edited record could hold. An unknown
    estimate is ``TIME_NOT_KNOWN``, never ``0 s`` (FM-170).

    ``cell_focus`` is the text of the ``scan`` tool's field of that name as typed. The plan
    reads none, and a sweep around each field (or the map's check of a well) costs time no
    estimate holds, so when it is neither empty nor ``off`` the line says the focus on the
    cells is not counted, after every form above and ``Time: not known`` too: the figures
    stay the plan's, and no number is guessed for what was not measured (FM-170).
    """
    line = _autofocus_time_line(plan, autofocus)
    mode = cell_focus.strip()
    if mode in ("", "off"):
        return line
    return f"{line}; the focus on the cells (cell_focus={mode}) is not counted"


def _autofocus_time_line(plan: PlanLayer, autofocus: str) -> str:
    """``time_line`` without the focus on the cells: the plan's figures and the autofocus mode."""
    on = plan.estimate_s
    if on is None:
        return TIME_NOT_KNOWN
    off = plan.estimate_without_autofocus_s
    if off is None or off >= on:
        return f"Time: about {duration_text(on)}"
    mode = autofocus.strip()
    if mode == "off":
        return f"Time: about {duration_text(off)}, with the autofocus not used"
    line = (
        f"Time: about {duration_text(on)}, with the autofocus locked again in each well"
    )
    if mode == "required" or duration_text(off) == duration_text(on):
        return line
    return f"{line}; about {duration_text(off)} if it is off at the start"


def wells_known_lines(
    *,
    objective: str | None,
    plan: PlanLayer | None,
    out_of_date: str | None,
    assumed: Sequence[str],
    autofocus: str = "",
    cell_focus: str = "",
) -> tuple[str, ...]:
    """The Wells screen's "known" block under *Lay out the fields*: objective, fields, time, assumptions (m5 §17.4.3, §17.10.3).

    ``plan`` is the usable scan plan, ``None`` when there is none: then the line says the
    plan is out of date and why (``out_of_date``: the checklist's reason for the slot) or
    that none is laid out yet. A plan made with no timing says ``Time: not known`` with
    what to run, never ``0 s`` (FM-170, CLAUDE.md: unknown beats guessed). ``assumed`` are
    the plan card's own lines, drawn only beside a plan they are about. ``autofocus`` and
    ``cell_focus`` are the text of the ``scan`` tool's fields of those names as typed, which
    the ``Time`` line follows (``time_line``). Plain text (FM-139).
    """
    lines = [objective_line(objective)]
    if plan is None:
        lines.append(
            "Fields: not laid out yet"
            if out_of_date is None
            else f"Fields: out of date ({out_of_date})"
        )
        return tuple(lines)
    # The label already says "Fields", so the plural carries the bare number (``72 in 2
    # wells``) and only one says its noun (``1 field in 1 well``): ``Fields: 1`` alone
    # would read as a count of nothing (m5 §17.10.3).
    count = "1 field" if plan.count == 1 else str(plan.count)
    lines.append(f"Fields: {count} in {_count(plan.wells, 'well')}")
    lines.append(time_line(plan, autofocus, cell_focus))
    lines.extend(f"assumed: {line}" for line in assumed)
    return tuple(lines)


@dataclass(frozen=True, slots=True)
class KeptMap:
    """What the Scan screen says of the focus map the page kept: read on a redraw, never on a tick (m5 §25.3).

    ``file`` is the kept file's name, not its path; ``wells`` and ``objective`` are the
    copy's plan's and ``scanned_utc`` is when its ``scan`` ended, each ``None`` or empty
    when the copy does not say. ``problem`` is one line when the file cannot be read, and
    then the rest is empty: the line names the file and the reason, never a guess.
    """

    file: str
    wells: tuple[str, ...]
    objective: str | None
    scanned_utc: datetime | None
    problem: str | None


def focus_map_file(run_doc: Path) -> Path:
    """``<stem>.focus-map.json`` beside the run document: where the page keeps the 10x scan as the map (m5 §25 D1).

    A name beside the document and not a folder of its own: ``run.json`` keeps
    ``run.focus-map.json`` and the run folder stays the one place a run's files are.
    """
    return run_doc.with_name(f"{run_doc.stem}.focus-map.json")


def _utc_minute(when: datetime) -> str:
    """``when`` to the minute in UTC, or its own ISO text when the platform cannot show it (FM-125: a run document is data)."""
    aware = when if when.tzinfo is not None else when.replace(tzinfo=timezone.utc)
    try:
        return aware.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return aware.isoformat(timespec="minutes")


def focus_map_lines(
    *, cell_focus: str, typed_map: str, kept: KeptMap | None, first_well: str | None
) -> tuple[str, ...]:
    """The Scan screen's focus map line and anchor line, or ``()`` when ``cell_focus`` is not ``map`` (m5 §25 D3).

    The focus map line says where the scan's map comes from, the first that holds: the
    ``focus_map`` field as typed (it always wins, and ``null`` is none, as the parser reads
    it), the file the page kept (the wells, objective and time of the scan it is, in UTC
    like the run document's own times), a kept file that cannot be read, or none kept and
    how to get one. The anchor line tells the operator what a map scan asks of them before
    the click: the focus by eye near the centre of the first well is the scan's starting
    point, and every other well is anchored near its centre (the tool's check 5). Every word
    from the file or the field is data and goes out as plain text (FM-139).
    """
    if cell_focus.strip() != "map":
        return ()
    typed = typed_map.strip()
    if typed and typed != "null":
        first = f"Focus map: {typed}, typed on this page."
    elif kept is None:
        first = FOCUS_MAP_NONE
    elif kept.problem is not None:
        first = f"The kept focus map {kept.file} cannot be read ({kept.problem})."
    else:
        of = f" of {wells_text(kept.wells)}" if kept.wells else ""
        when = (
            "" if kept.scanned_utc is None else f", {_utc_minute(kept.scanned_utc)} UTC"
        )
        first = (
            f"Focus map: the scan{of} at {kept.objective or 'objective not recorded'}"
            f"{when}, kept by the page in {kept.file}."
        )
    anchor = (
        "Before you start: with Live, focus by eye on the cells near the centre of "
        f"{first_well or 'the first well'}. That focus is the scan's starting point; "
        "each well is then anchored near its centre."
    )
    return (first, anchor)


def plan_selection_note(plan_wells: Sequence[str], selection: Sequence[str]) -> str:
    """What the screens say when the wells selected are not the plan's wells, or ``""`` (m5 §17.4.3).

    The plan is what ``scan`` does and a selection changed since has not changed it
    (§14.1): the note says which wells each is for, and what to do. Compared as sets: the
    order a selection was made in is not a difference. No plan, nothing to compare.
    """
    if not plan_wells or set(plan_wells) == set(selection):
        return ""
    laid_out = f"The fields laid out are for {wells_text(plan_wells)}; "
    if not selection:
        return laid_out + "no well is selected now."
    return (
        laid_out
        + f"the wells selected now are {wells_text(selection)}. "
        + "Lay out the fields again to scan these."
    )


def field_source_line(
    *,
    value: str,
    default: str,
    preset: str | None,
    preset_value: str | None,
    suggested: str | None,
) -> str:
    """Where a tool's field on the Wells screen gets its value, on one line under it (m5 §17.2 D7, §17.10.3).

    The first that holds: the field is empty, so the tool's own default applies (shown
    without the quotes of a string default, as the placeholder is); the value is the loaded
    preset's; it is the profile's suggestion; else the operator typed it here.
    """
    if not value.strip():
        return f"the tool's default: {plain_default(default)}"
    if preset is not None and value == preset_value:
        return f"from the preset {preset}"
    if suggested is not None and value == suggested:
        return "from the profile's suggestions"
    return "typed on this page"


def wells_from_line(
    selection: Sequence[str],
    preset: str | None,
    preset_selection: Sequence[str] | None,
) -> str:
    """Where the Wells box's selection comes from, on one line under it (m5 §17.10.3).

    No well chosen is said as such; the loaded preset's selection, while the box still
    holds exactly it; else the operator's own choice (a click on the map or a typed range).
    """
    if not selection:
        return "no well chosen yet"
    if (
        preset is not None
        and preset_selection is not None
        and tuple(preset_selection) == tuple(selection)
    ):
        return f"from the preset {preset}"
    return "chosen on this page"


def lay_out_wait(
    *,
    connected: bool,
    plate_chosen: bool,
    registered: bool,
    blocked: str | None,
    selected: int,
) -> str | None:
    """Why *Lay out the fields* waits, or ``None``: the first of the stand, the plate, the registration, the tool, the selection (m5 §17.10.3).

    ``blocked`` is the controller's reason for ``scan-plan`` (its order puts a closed stand
    and a plate nothing named first, and then what the tool reads), so a missing
    registration says the step to take (``REGISTER_FIRST``) and not the document's words.
    """
    if not connected or not plate_chosen:
        return blocked
    if not registered:
        return REGISTER_FIRST
    if blocked is not None:
        return blocked
    if selected == 0:
        return SELECT_WELLS
    return None


def scan_wait(*, connected: bool, blocked: str | None, plan_usable: bool) -> str | None:
    """Why *Start the scan* waits, or ``None``: the stand, then the plan, then the tool's own reason (m5 §17.10.3).

    ``blocked`` is the controller's reason for ``scan``, which is ``None`` when nothing
    waits (a checkpoint it will not start over is one such reason: the page never starts
    a stage afresh over one, §2).
    """
    if not connected:
        return blocked
    if not plan_usable:
        return LAY_OUT_FIRST
    return blocked


def pace_left_s(done: int, total: int, clock: RunClock | None) -> float | None:
    """The seconds left at the pace between the first report and the latest, or ``None`` when it is not known (m5 §17.10.3, §40 D5).

    The rate is measured **between the first report and the latest**, never from the click:
    what comes before the first report (the start of a model, the travel to the first field)
    is not what each of the rest takes. ``None`` until there are two reports a clock tick
    apart (FM-197: Windows below Python 3.13 ticks every 15.6 ms, so two reports can carry one
    stamp), and once ``done`` reaches ``total``: never a division by zero, never a negative
    time.
    """
    if clock is None or done >= total:
        return None
    first, last = clock.first, clock.last
    if first is None or last is None or last[1] <= first[1] or last[0] <= first[0]:
        return None
    return (total - done) * (last[0] - first[0]) / (last[1] - first[1])


def scan_progress_lines(
    done: int,
    total: int,
    clock: RunClock | None,
    *,
    running: bool,
    timing_known: bool = True,
) -> tuple[str, ...]:
    """The Scan screen's lines under the bar: the field, the time so far and the time left (m5 §17.4.4, §17.10.3).

    *Left* is the rate **between the first report and the latest** times the fields that
    remain, never the rate from the click: the demo's scan takes 4.6 s to its first field
    and 0.19 s for each of the next, so a rate from the click said 2 min 47 s at the second
    field, where 13 s were (measured, §17.10.1). It is drawn only while the scan runs and
    has fields left, and says it is not known until there are two reports a clock tick
    apart (FM-197: Windows below Python 3.13 ticks every 15.6 ms, so two reports can carry
    one stamp): never a division by zero, never a negative time.

    ``timing_known`` is whether the plan carries a timing (``estimate_s``). Without one *Left*
    says it is not known, and gives no number: the pace of the fields inside a well says
    nothing of the stage's travel between two wells, and on the Ti2-E's rehearsal it said
    ``about 1 s`` for the 8 s that travel took (#514). The Wells screen says ``Time: not
    known`` for the same plan, and the two now agree (FM-170: an unknown is not a number).
    """
    lines = [f"Field {done} of {total}"]
    if clock is not None:
        lines.append(f"Elapsed {duration_text(max(0.0, clock.elapsed_s))}")
    if running and done < total and not timing_known:
        lines.append(LEFT_NOT_KNOWN_NO_TIMING)
    elif running and done < total:
        left = pace_left_s(done, total, clock)
        if left is not None:
            lines.append(
                f"Left about {duration_text(left)} (estimated from the fields so far)"
            )
        else:
            lines.append("Left: not known yet (it needs two fields)")
    return tuple(lines)


def scanned_line(summary: ScanSummary) -> str:
    """The Scan screen's result line, from the usable ``scan`` record (m5 §17.4.4, D8: the verb of the button).

    A dry run walks the fields and takes no frame: it says so, rather than ``0 frames, 0
    failed``, which would read as a scan that found nothing.
    """
    if summary.dry_run:
        return "Scanned in a dry run: no frame was taken"
    return f"Scanned: {_count(summary.frames, 'frame')}, {summary.failed} failed"


#: A record's ``error`` is ``<Type>: <message>`` (the runner's ``_error_line``); the screen says
#: the message alone, and the type stays in the run document and the log (m5 §17.12 D20).
_ERROR_TYPE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Interrupt): ")


def _without_type(text: str) -> str:
    """``text`` without a leading exception type name, on one line with its runs of blanks as one space."""
    flat = " ".join(text.split())
    return _ERROR_TYPE.sub("", flat, count=1) or flat


def scan_end_lines(end: ScanEnd) -> tuple[str, ...]:
    """What the Scan screen says of a scan that ended ``stopped`` or ``failed`` (m5 §17.12 D17).

    A STOP is said as a stop whatever the record says: a STOP that lands in a move ends the
    record ``failed`` (FM-64), and ``end.kind`` is the controller's, which knows STOP was
    pressed. How far it got is the progress the controller kept of that scan; a page that kept
    none (opened after the stop, or another activity ran since) drops the count rather than
    say ``field None of None``. A failure says its one line without the exception's type.
    Plain text (FM-139): the error comes from a plugin.
    """
    counted = end.done is not None and end.total is not None
    if end.kind == "stopped":
        if counted:
            return (SCAN_STOPPED.format(done=end.done, total=end.total),)
        return (SCAN_STOPPED_UNCOUNTED,)
    text = _without_type(end.text) or "no reason was recorded"
    if counted:
        return (SCAN_FAILED.format(done=end.done, total=end.total, text=text),)
    return (SCAN_FAILED_UNCOUNTED.format(text=text),)


def scan_again_confirm(done: int | None) -> str:
    """What the first click on *Start again* says: the second one drops the checkpoint (m5 §17.12 D17, FM-172)."""
    if done is None:
        return SCAN_START_AGAIN_CONFIRM_UNCOUNTED
    return SCAN_START_AGAIN_CONFIRM.format(done=done)


#: The Scan screen's check that counts the cells as the scan goes (m5 §27.2 D1).
COUNT_CELLS_LABEL = "Count the cells as the scan goes"
#: The line under the check in a dry run, where the check is disabled (D1).
COUNT_CELLS_DRY = "In a dry run the scan takes no frame: no cells are counted."
#: Why a scan counted nothing when the cells pairs did not parse (D2): the scan runs all the same.
COUNT_CELLS_UNPARSED = (
    "Cells are not counted as the scan goes: the cells settings do not parse ({error})."
)
#: What each kind of a frame the worker missed is said as (m5 §27.3), in ``LiveMissKind``'s order,
#: which is the order of a tie in the line of the misses. A test checks every kind has words.
LIVE_MISS_WORDS: Mapping[str, str] = MappingProxyType(
    {
        "unreachable": "the model server did not answer",
        "timeout": "a call timed out",
        "error": "the model failed",
        "identity": "the served model changed",
        "malformed": "the answer could not be read",
        "failed": "the detector failed",
        "label": "a class the model does not declare",
        "no-model": "no model",
        "stopped": "after the detection stopped",
        "full": "the detector was behind the scan",
        "store": "the store could not be written",
        "unfinished": "not reached when the scan ended",
    }
)
#: The kinds of a miss that say the worker itself stopped or failed: a ``finished`` worker
#: with one of them says the message it stopped with (D5). A served model's check message,
#: which a worker that ran to the end also keeps, is not said then.
_LIVE_STOP_KINDS = frozenset({"stopped", "no-model", "store"})


def count_cells_note(pairs: Sequence[str]) -> str:
    """D1's line under the check: the pairs joined by spaces, or the tool's defaults (m5 §27.2 D1).

    The pairs are those the click will pass, so that the operator sees which settings the
    worker and the ``cells`` stage after it will run with.
    """
    given = " ".join(pairs) if pairs else "the tool's defaults"
    return f"With the cells settings of the Results screen: {given}."


def objects_hint(selector: str, detector: str) -> str:
    """The hint under the cells row's detector, or ``""``: the route's selector reads another detector's objects than the one typed.

    Both are as typed on the page, the empty text being the tool's default (``most-cells``,
    which reads no detector's objects, and ``model``): so a selector that is not a key of
    ``SELECTOR_OBJECTS`` gives none, and a detector that is the one the selector reads gives
    none. The default detector is never the one a selector wants, so no default is looked up.
    Plain text (FM-139): the names come from the page's own fields.
    """
    wanted = SELECTOR_OBJECTS.get(selector)
    if wanted is None or wanted[0] == detector:
        return ""
    return OBJECTS_HINT.format(selector=selector, detector=wanted[0])


def objects_labels(selector: str) -> str:
    """The ``labels`` the route reads the selector's objects with, as the JSON ``route`` parses, or ``""`` for a selector that reads none."""
    wanted = SELECTOR_OBJECTS.get(selector)
    return "" if wanted is None else json.dumps([wanted[1]])


def _flat_line(text: str) -> str:
    """``text`` on one line, without a closing full stop: a model's message is data (FM-139)."""
    return " ".join(text.split()).rstrip(".")


def live_cells_lines(
    live: LiveSnapshot, *, scanning: bool, finish_timeout_s: float
) -> tuple[str, ...]:
    """D5's lines, in the order D5 gives them (m5 §27.2 D5).

    The state's line first (and, for a worker that stopped or failed, the message it
    stopped with), then the frames waiting, then the misses by kind, then the map's bound.
    Plain text: a model's message is data and is never markup (FM-139). At the 40x on the
    stand's CPU about half the frames are missed ``full``: the line says they are left to
    the cells tool, which is what happens, and does not read as a fault.
    """
    head = "Cells as the scan goes:"
    lines: list[str] = []
    counted = (
        f"{head} {live.detected} of {live.handed} frames detected, {live.cells} cells"
    )
    if live.state == "starting":
        lines.append(
            f"{head} getting the model ready; {_count(live.handed, 'frame')} "
            f"wait in memory."
        )
    elif live.state == "finished":
        left = max(live.handed - live.detected, 0)
        tail = (
            "none is left for the cells tool"
            if left == 0
            else f"the cells tool detects the other {left}"
        )
        lines.append(f"{counted}; {tail}.")
        message = _flat_line(live.message)
        stopped = live.model is None or any(
            miss.kind in _LIVE_STOP_KINDS for miss in live.missed
        )
        if message and stopped:
            lines.append(f"{message}.")
    else:
        where = ""
        if live.model is not None:
            pace = (
                ""
                if live.seconds_per_frame is None
                else f", {live.seconds_per_frame:.2f} s a frame"
            )
            where = f" ({live.model} on {live.runs_on or 'unknown'}{pace})"
        lines.append(f"{counted} so far{where}.")
        message = _flat_line(live.message)
        if live.state in ("stopped", "failed") and message:
            lines.append(f"{message}.")
    if live.waiting > 0 and live.state != "finished":
        if scanning and live.state != "starting":
            lines.append(
                f"{_count(live.waiting, 'frame')} waiting: the detector is behind "
                f"the scan."
            )
        elif not scanning:
            lines.append(
                f"The scan has ended: the {_count(live.waiting, 'frame')} waiting are "
                f"detected now (at most {finish_timeout_s:g} s); the cells tool "
                f"detects any left after that."
            )
    if live.missed:
        kinds: dict[str, int] = {}
        for miss in live.missed:
            kinds[miss.kind] = kinds.get(miss.kind, 0) + 1
        order = list(LIVE_MISS_WORDS)
        ranked = sorted(
            kinds.items(),
            key=lambda item: (
                -item[1],
                order.index(item[0]) if item[0] in order else len(order),
            ),
        )
        said = ", ".join(
            f"{count} {LIVE_MISS_WORDS.get(kind, kind)}" for kind, count in ranked
        )
        first = live.missed[0]
        why = _flat_line(first.message)
        lines.append(
            f"Missed {_count(len(live.missed), 'frame')}: {said}; the cells tool "
            f"detects them after the scan. The first: {first.frame}"
            f"{f', {why}' if why else ''}."
        )
    if live.cells > MAP_CELLS_UP_TO:
        lines.append(f"The map shows the first {MAP_CELLS_UP_TO} cells found.")
    return tuple(lines)


def scan_actions_wait(
    *, connected: bool, halted: bool, running: str | None
) -> str | None:
    """Why *Continue the scan* and *Start again* wait, or ``None`` (m5 §17.12 D17).

    The first that holds: the stand is closed; it is halted (the run would fail at its first
    move: *Resume* comes first); an activity goes (``busy_note``, Live told apart by its name,
    the one activity that ends by a button of its own). The tool's other reasons are the
    runner's, said as the outcome at the click (``check_ready(..., resume=True)``).
    """
    if not connected:
        return NOT_CONNECTED
    if halted:
        return SCAN_HALTED
    if running is not None:
        return busy_note(running, live=running == "live")
    return None


def plain_default(default: str) -> str:
    """A tool field's default as a placeholder shows it: one pair of matching quotes dropped (m5 §17.10.3).

    ``describe_params`` prints a string default with its quotes (``'if-engaged'``), which
    the operator would type if the placeholder were a value to copy. Only one pair, and
    only a ``'`` or a ``"`` at both ends: anything else is as it came. A tuple's repr
    (``('single',)``, the default of a field that takes a list) is its items joined by
    ``, `` (``single``): the repr's parentheses, quotes and trailing comma are Python's, not
    the operator's words; a text that does not read as a tuple of literals, and an empty
    tuple, are left as they came (m5 §17.12.3).
    """
    if len(default) >= 2 and default[0] == default[-1] and default[0] in "'\"":
        return default[1:-1]
    if default.startswith("(") and default.endswith(")"):
        try:
            found = ast.literal_eval(default)
        except (ValueError, SyntaxError, MemoryError, RecursionError):
            return default
        if isinstance(found, tuple) and found:
            return ", ".join(str(item) for item in found)
    return default


def replace_note(
    result: PlateResult, started_utc: datetime, *, keeps_captures: bool
) -> str:
    """What a *Run* of a tool that provides the plate replaces, said before the click (m5 §11.4).

    The latest attempt decides the ``plate`` slot even when it fails, so a failed
    run leaves no plate where the older one stood. The page does not refuse: the
    registration is a pure function of the captures, which stay, so the plate is
    had again by the same command minus the capture that was wrong. The time is
    the record's start in UTC, to the minute, and says so: this note sits in the expert
    view, under a tool's *Run*, beside the card that says ``done <time> UTC``, and a local
    time with no zone next to it read as a second, different time (m5 §17.12 D20: the
    guided screens say local time, the expert view UTC; #514). The method and the count
    are the result's own.

    ``keeps_captures`` is whether the tool runs from the page's captures
    (``plate-registration``, ``plate-walls``): under a tool that has none
    (``plate-finding``) the sentence about forgetting one is false, and the note
    ends after the failed run (m5 §12.7). It is required, so no call forgets it.
    """
    # A naive start is UTC, as the run document's times are: ``astimezone`` would read it as
    # the PC's own.
    aware = (
        started_utc
        if started_utc.tzinfo is not None
        else started_utc.replace(tzinfo=timezone.utc)
    )
    try:
        when = aware.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except (OSError, OverflowError, ValueError):
        # A start UTC cannot hold (year 1 under a positive offset): the record's own value,
        # as it is, not an exception that ends the page's redraw. A run document is data
        # (FM-125) and ``view()`` raises nothing for it.
        when = started_utc.isoformat(timespec="minutes")
    wells = "1 well" if result.n_refs == 1 else f"{result.n_refs} wells"
    note = (
        f"Run replaces the plate registered {when} ({result.method}, {wells}). "
        "A failed run leaves no plate"
    )
    if not keeps_captures:
        return note + "."
    return (
        note
        + "; the captures stay, so Forget the wrong one and Run again to get a plate back."
    )


def command_line(
    plugin: str,
    params: Sequence[str],
    *,
    profile: str,
    run_doc: Path,
    dry_run: bool,
    preset: str | None = None,
    resume: bool = False,
) -> str:
    """The ``smc run`` command that makes the call a step makes, quoted for a POSIX shell.

    ``shlex.join`` makes a JSON value one single-quoted word, so the operator
    copies it whole. How it pastes into PowerShell or ``cmd.exe`` is not verified
    (m5 §9.1); the run document's record of the run is the reference, whichever
    shell reads the line.

    ``preset`` is what ``smc run --preset`` takes (the page passes the file's
    path): given, the terminal's run applies the preset as the page's does, and
    its record names the preset as the page's would (m5 §10.5). The pairs that
    follow repeat what the preset gives, so the command says all it runs.

    ``resume`` adds ``--resume``: the command that continues a stage's checkpoint, which
    the same command without it drops (m5 §17.12 D17).
    """
    words = ["smc", "run", plugin, "-p", profile, "--run-doc", str(run_doc)]
    if dry_run:
        words.append("--dry-run")
    if resume:
        words.append("--resume")
    if preset is not None:
        words += ["--preset", preset]
    for pair in params:
        words += ["--param", pair]
    return shlex.join(words)


def preset_differences(
    expected: Mapping[str, Mapping[str, str]],
    actual: Mapping[str, Mapping[str, str]],
) -> tuple[str, ...]:
    """What the page's fields hold that the loaded preset's load did not set, one line each (m5 §10.6).

    ``expected`` is what the load put in every field (the preset's value, else
    the profile's suggestion, else ``""``), per tool in the page's order, and
    ``actual`` what the fields hold now. A line is
    ``<tool> <key>: <value> (the preset: <expected>)`` for each field whose text,
    stripped, is not the expected one, with ``(default)`` for an empty text: the
    plugin's own default is what an empty field sends. A field the page no longer
    shows is read as empty. A value is shown on one line and cut, since a field
    may hold the whole of a JSON list; it is compared whole.
    """
    lines: list[str] = []
    for plugin, fields in expected.items():
        now = actual.get(plugin, {})
        for key, given in fields.items():
            # Both sides stripped: what a run sends is the stripped text, and a value
            # a hand edit left a space in is not a difference.
            wanted = given.strip()
            found = now.get(key, "").strip()
            if found != wanted:
                lines.append(
                    f"{plugin} {key}: {_shown(found)} (the preset: {_shown(wanted)})"
                )
    return tuple(lines)


def preset_note_text(loaded: LoadedPreset | None, differences: Sequence[str]) -> str:
    """The note under the *Preset* region: which preset, what it could not apply, what changed since.

    Plain text with line breaks, never markup (FM-139): the names come from a
    file a person edited. The mismatches and the differences are each cut at
    ``_NOTE_LINES`` lines, then ``… <n> more``, as a result card's lines are.
    """
    if loaded is None:
        return "no preset loaded"
    lines = [f"loaded: {loaded.file.name}  ({loaded.file.path})"]
    lines += [f"  {line}" for line in _cut_lines(loaded.mismatches)]
    if differences:
        lines.append("changed since loading:")
        lines += [f"  {line}" for line in _cut_lines(differences)]
    else:
        lines.append("the page holds the preset's values")
    return "\n".join(lines)


#: A note shows this many lines of each kind, as a result card shows its values (§2.4).
_NOTE_LINES = 8
#: A value in a difference is shown at most this long: a field may hold a whole JSON list.
_VALUE_CHARS = 80


def _cut_lines(lines: Sequence[str]) -> list[str]:
    if len(lines) <= _NOTE_LINES:
        return [_flat(line) for line in lines]
    return [
        *(_flat(line) for line in lines[:_NOTE_LINES]),
        f"… {len(lines) - _NOTE_LINES} more",
    ]


def _flat(text: str) -> str:
    """``text`` on one line: its line breaks are spaces."""
    return " ".join(text.split("\n")).replace("\r", " ")


def _shown(text: str) -> str:
    """A field's text as a difference shows it: ``(default)`` when empty, one line, cut."""
    if not text:
        return "(default)"
    flat = _flat(text)
    return flat if len(flat) <= _VALUE_CHARS else flat[:_VALUE_CHARS] + "…"


# -- the Results screen (m5 §17.4.5, §17.11, #446) ---------------------------------------

#: The tools of the Results screen in the checklist's order. Each is the slot it provides.
RESULT_TOOLS: tuple[str, ...] = ("cells", "density", "route", "report", "nis-export")

#: What each row calls its tool (m5 §17.4.5).
RESULT_NAMES: Mapping[str, str] = {
    "cells": "Count the cells",
    "density": "Density per well",
    "route": "Route through the densest fields",
    "report": "Report",
    "nis-export": "Export for NIS-Elements",
}

#: What each tool reads: the page's copy of the plugins' ``reads``, as ``WALLS_MIN_CENTRES``
#: is of ``plate-walls``' bounds, pinned by a test. A row finds the input it waits for from
#: this and the checklist, and never from the run document's sentence (``the run document
#: has no cells; smc run --list ...``), which is for a terminal. The guide stays pure: it
#: does not read the registry.
RESULT_READS: Mapping[str, tuple[str, ...]] = {
    "cells": ("scan",),
    "density": ("scan-plan", "scan", "cells"),
    "route": ("scan-plan", "scan", "cells"),
    "report": ("scan-plan", "scan", "cells", "density"),
    "nis-export": ("route",),
}

#: What each tool reads **if it is there** (the plugins' ``reads_optional``), pinned by the same
#: test. A tool that read an optional slot is out of date when that slot is made again, as one
#: that required it is (``RunDocument.is_stale``): ``report`` reads the route when there is one,
#: so a new route makes it stale. It is for ``again_note`` only: an optional input that is not
#: there never makes a row wait, so a row's state line does not read it.
RESULT_OPTIONAL_READS: Mapping[str, tuple[str, ...]] = {
    "cells": (),
    "density": (),
    "route": ("timings",),
    "report": ("route",),
    # m3 §34 D10: the plate's shift and the scan's objective, read when they are there.
    "nis-export": ("objective-shift", "scan"),
}

#: The parameters a row shows under *Choices and command*, which a profile or a preset fills.
RESULT_CHOICES: Mapping[str, tuple[str, ...]] = {
    "cells": ("detector",),
    # The two names are Selects over the installed algorithms (m5 §21, D1): the row's card
    # holds each with its summary and the chosen algorithm's fields.
    "route": ("labels", "fields_per_well", "selector", "orderer"),
}

#: The detector whose objects a selector reads from the cells record, and the class they have
#: (m5 §21; #931): ``smc.selection.dark_objects``' ``DETECTOR`` and ``OBJECT_LABEL`` for
#: ``low-mag-survey``, copied here because the guide stays pure and does not import the
#: algorithms (a test pins them equal). A selector that is not a key reads no detector's objects.
SELECTOR_OBJECTS: Mapping[str, tuple[str, str]] = {
    "low-mag-survey": ("dark-objects", "dark-object"),
}

#: The line under the cells row's detector when the route's selector reads another detector's
#: objects than the one chosen: the record would hold no object it can read, and the route
#: would be refused with the record's class named (m5 §21, #931). Plain text (FM-139).
OBJECTS_HINT = (
    "The route selects with {selector}, which reads the objects that the detector "
    "{detector} finds: set detector to {detector} here before counting the cells."
)

#: What a row says while the scan it reads has not run: its step is the screen before.
SCAN_FIRST = "scan first: step 4, Scan"

#: The label of the chain's button and what it says when there is none to run.
RUN_ALL_LABEL = "Run all that are left"
NOTHING_LEFT = "Nothing is left: every step is done."

#: The activity that runs the recipe from the plate to the NIS list (m5 §28): the bench's
#: temporary button had this label until the operator's tool replaced it (m5 §30, #782), and
#: its outcomes and its activity still begin with it.
RUN_THE_RECIPE = "Run the recipe"
#: The tool's button on its ended screen, which the texts that say what the next click does
#: name (``MAP_AGAIN``, the engage's refusals; a test pins them to ``smc.ui.tool``'s label).
TRY_AGAIN = "Try again"
#: Where a dry run of that recipe ends, and why (m5 §28.8 D14): its 10x scan takes no frame,
#: so no focus map is kept and no object can be read on the map. ``{scan}`` is the profile's
#: ``[recipe] scan_objective``. Version 7's words (m5 §30.12): the steps after the map are the
#: shift, the objects, the scan objective's fields and the list.
RECIPE_DRY_RUN_END = (
    "a dry run ends after the focus map: it takes no frame, so the map, the shift to "
    "{scan}, the objects, the {scan} fields and the list need the stand"
)
#: Where a dry run of the time-lapse recipe ends (timelapse §4.1, D14): the map's scan takes no
#: frame, so no mosaic exists to mark an object on and no time-lapse can be taken.
RECIPE_DRY_RUN_END_TIMELAPSE = (
    "a dry run ends after the focus map: it takes no frame, so there is no mosaic to mark and "
    "no time-lapse to take; both need the stand"
)
#: The choice of recipe (timelapse §4.2, D34), in the words ``PlatePage.choose_recipe`` refuses
#: with. ``{title}`` is the recipe's title, ``{name}`` what was asked; an activity that goes is
#: refused with the page's own ``<name> is running``.
RECIPE_CHOICE_FOLLOWS = (
    "This plate's run document follows {title}: start a new plate to choose another"
)
RECIPE_CHOICE_UNKNOWN = "No recipe is named {name!r}"
#: A profile's ``[recipe] default`` that names no recipe, said in the page's problems; ``{first}``
#: is the recipe offered instead.
RECIPE_DEFAULT_UNKNOWN = (
    "the profile's [recipe] default is {name!r}, which names no recipe of this smc "
    "({known}): {first} is offered first"
)
#: A run document whose timeline is of a recipe this smc does not know (a newer smc wrote it,
#: or a recipe was removed): the tool ends on it with no button, and its screen has no
#: *Start a new plate* either (that is the done screen's), so the words name what can be done
#: from outside the tool. ``{name}`` ``{version}``.
RECIPE_TIMELINE_UNKNOWN = (
    "This plate's run document follows {name} v{version}, which this smc does not know: "
    "use the smc that wrote it, or ask an expert for a new run document"
)
#: What a chain that ended ``done`` adds to its line: the first assumption any of its tools
#: made (m5 §17.12.11 D32, FM-165). The strip says the same line, cut at the same length, with
#: a count that points to the card; the guided screens have no card, so no count here.
CHAIN_ASSUMED = "Assumed: {line}"
#: An assumption is a diagnosis whose end often says what to do; the strip and the chain's line
#: show the first one cut here (the card holds every line).
ASSUMED_LINE_CHARS = 160

#: The heading of the files block, and what it says before any step wrote one.
FILES_HEADING = "Where the files are"
NO_FILES_YET = "No step has written a file yet."


@dataclass(frozen=True, slots=True)
class ResultRow:
    """What one row of the Results screen says (m5 §17.11.3).

    ``state`` is the state line; ``button`` is ``Again`` exactly when the tool is done, which
    ``done`` says too; ``wait`` is what it waits for beside its button (``""`` when nothing),
    and ``missing`` is true exactly when an input it reads is not done, which ``state`` then
    says and ``wait`` does not repeat.
    """

    plugin: str
    name: str
    state: str
    button: Literal["Run", "Again"]
    wait: str
    missing: bool
    done: bool


def _result_name(plugin: str) -> str:
    """A tool's plain name: the row's, else its plain title (``Timing``, D20), else its own name."""
    return RESULT_NAMES.get(plugin) or tool_title(plugin)


def _names(plugins: Sequence[str]) -> str:
    return ", ".join(_result_name(plugin) for plugin in plugins)


def _is_ok(items: Mapping[str, CheckItem], slot: str) -> bool:
    item = items.get(slot)
    return item is not None and item.state == "ok"


def results_left(checklist: Sequence[CheckItem]) -> tuple[str, ...]:
    """The tools of the Results screen that are not ``ok``, in the checklist's order (m5 §17.11.3).

    A tool that is ``not run`` and one whose result is ``unusable`` are both left: a chain
    runs them. One that is ``ok`` is never run by a chain, since running it again would make
    every tool that read it out of date.
    """
    return tuple(
        item.slot
        for item in checklist
        if item.slot in RESULT_TOOLS and item.state != "ok"
    )


def result_row(
    plugin: str,
    *,
    checklist: Sequence[CheckItem],
    card: ResultCard | None,
    blocked: str | None,
    dry_scan: bool,
    running: str | None,
    progress: tuple[int, int | None] | None,
) -> ResultRow:
    """One row of the Results screen: the tool's state line, its button and what it waits for (m5 §17.11.3).

    The state line is the first that holds: the tool runs now (with its own count, and
    without a total when the plugin reports none); it is done, when and whether in a dry
    run; its result is not usable, with the run document's reason; an input it reads is not
    done, named by the step that makes it; else ``Ready``. ``blocked`` is the controller's
    reason (the stand is closed, a checkpoint, a capability), and ``dry_scan`` is a page
    served with ``--dry-run`` over a scan that was one: such a scan took no frame, so a tool
    that reads ``scan`` has nothing to read (m5 §8.8.1).
    """
    items = {item.slot: item for item in checklist}
    item = items.get(plugin)
    done = item is not None and item.state == "ok"
    missing = False
    if running == plugin:
        if progress is None:
            state = "Running now"
        elif progress[1] is None:
            state = f"Running now: {progress[0]}"
        else:
            state = f"Running now: {progress[0]} of {progress[1]}"
    elif done:
        state = "Done"
        if card is not None:
            state = (
                f"Done {_flat(card.when_local)}"
                if card.when_local
                else f"Done {_flat(card.when_utc)} UTC"
            )
            if card.dry_run:
                state += " (dry run)"
    elif item is not None and item.state == "unusable":
        state = "Not usable"
        if item.reason:
            state = f"Not usable: {_flat(item.reason)}"
    else:
        absent = next(
            (slot for slot in RESULT_READS.get(plugin, ()) if not _is_ok(items, slot)),
            None,
        )
        if absent is None:
            state = "Ready"
        else:
            missing = True
            if absent == "scan-plan":
                state = LAY_OUT_FIRST
            elif absent == "scan":
                state = SCAN_FIRST
            elif absent in RESULT_TOOLS:
                state = f"after {_result_name(absent)}"
            else:
                state = f"after {absent}"
    if missing:
        wait = ""
    elif blocked is not None:
        wait = blocked
    elif dry_scan and "scan" in RESULT_READS.get(plugin, ()):
        wait = DRY_RUN_NO_FRAME
    else:
        wait = ""
    return ResultRow(
        plugin=plugin,
        name=_result_name(plugin),
        state=state,
        button="Again" if done else "Run",
        wait=wait,
        missing=missing,
        done=done,
    )


def run_all_wait(rows: Sequence[ResultRow], left: Sequence[str]) -> str | None:
    """Why *Run all that are left* waits, or ``None`` when it can start (m5 §17.11.3).

    The chain starts with the first tool left and stops at once if that tool cannot run, so
    the button waits for what that tool waits for: nothing is left, an input is missing (the
    row's state line says which step makes it), or the tool's own wait.
    """
    if not left:
        return NOTHING_LEFT
    first = next((row for row in rows if row.plugin == left[0]), None)
    if first is None:
        return None
    if first.missing:
        return first.state
    return first.wait or None


def again_note(plugin: str, checklist: Sequence[CheckItem]) -> str:
    """What *Again* replaces, or ``""`` (m5 §17.11.3; §11.4's idea, for the one place a click replaces a result others read).

    Named are the tools after this one that are done and read it, directly or through
    another: running it again makes their results out of date, and *Run all that are left*
    runs them again. A tool no later tool reads (``report``, ``nis-export``) says nothing.
    The rule is the plugins' ``reads`` and ``reads_optional`` (``RESULT_READS``,
    ``RESULT_OPTIONAL_READS``) and not "every tool after it": ``route`` does not read
    ``density``, so a new density leaves the route as it was, while ``report`` reads the
    route when there is one, so a new route makes it out of date.
    """
    items = {item.slot: item for item in checklist}
    if plugin not in RESULT_TOOLS or not _is_ok(items, plugin):
        return ""
    reached = {plugin}
    later: list[str] = []
    for tool in RESULT_TOOLS[RESULT_TOOLS.index(plugin) + 1 :]:
        if reached.intersection(RESULT_READS[tool]) or reached.intersection(
            RESULT_OPTIONAL_READS[tool]
        ):
            reached.add(tool)
            if _is_ok(items, tool):
                later.append(tool)
    if not later:
        return ""
    return AGAIN_NOTE.format(names=", ".join(RESULT_SHORT[tool] for tool in later))


def _sentence(text: str) -> str:
    """``text`` on one line and ending with a full stop: an outcome comes from outside and may end with none."""
    flat = _flat(text).strip()
    return flat if flat.endswith(".") else flat + "."


def checkpoint_note(stage: str, status: str) -> str:
    """What running a tool that feeds ``stage`` does to its ``status`` checkpoint, said before the click (m5 §17.12.11 D30).

    ``scan`` is continued from the Scan screen, so its note names the buttons; any other
    stage is continued with ``smc run <stage> --resume``. Both take strings, not the
    controller's types: this module imports nothing from the controller at run time.
    """
    template = CHECKPOINT_NOTE_SCAN if stage == "scan" else CHECKPOINT_NOTE
    return template.format(status=status, stage=stage)


def chain_line(chain: ChainStatus | None) -> str:
    """The one line that says what *Run all that are left* is doing or did (m5 §17.11.3).

    ``""`` before any chain. While a tool goes it says which, and how far along. After the
    end: all done, or where it stopped and why (the tool failed, was refused, or STOP landed
    in it or between two tools), what was done and what was not run, in the tools' plain
    names. Plain text, never markup: an outcome and a name come from outside (FM-139). A chain
    whose own code raised is told by the strip's outcome; its line reads like a stop.
    """
    if chain is None or not chain.plugins:
        return ""
    if chain.current is not None:
        return (
            f"Running {_result_name(chain.current)} "
            f"({len(chain.ended) + 1} of {len(chain.plugins)})."
        )
    done = [end.plugin for end in chain.ended if end.how == "done"]
    after = chain.plugins[len(chain.ended) :]
    last = chain.ended[-1] if chain.ended else None
    if last is not None and last.how == "done" and not after:
        # What a tool assumed is said only when the chain ended `done`: a stopped or failed
        # chain says where it stopped, and the tool's own card says the rest (D32).
        text = f"Done: {_names(done)}."
        first = next((line for end in chain.ended for line in end.assumed), None)
        if first is None:
            return text
        line = _flat(first)
        if len(line) > ASSUMED_LINE_CHARS:
            line = line[:ASSUMED_LINE_CHARS] + "…"
        return f"{text} {_sentence(CHAIN_ASSUMED.format(line=line))}"
    if last is None or last.how == "done":
        # A STOP between two tools (or before the first): nothing was refused or failed.
        head = f"Stopped before {_result_name(after[0])} by STOP."
        not_run = after[1:]
    else:
        name = _result_name(last.plugin)
        not_run = after
        if last.how == "failed":
            # A tool's own outcome begins with its title (``Route failed: ...``, D20): it
            # already says which tool and that it failed, so it is the head as it is.
            if last.outcome.startswith(f"{tool_title(last.plugin)} failed"):
                head = _sentence(last.outcome)
            else:
                head = _sentence(f"Stopped at {name}, which failed: {last.outcome}")
        elif last.how == "refused":
            head = _sentence(f"Stopped at {name}, which cannot run: {last.outcome}")
        else:
            head = f"Stopped at {name} by STOP."
    parts = [head]
    if done:
        parts.append(f"Done: {_names(done)}.")
    if not_run:
        parts.append(f"Not run: {_names(not_run)}.")
    return " ".join(parts)


def relock_note(
    chain: ChainStatus | None,
    *,
    autofocus_locked: bool | None,
    dry_run: bool,
    halted: bool,
) -> str:
    """What the Wells screen says under the chain's line once *Measure the time* has ended with the autofocus not locked (m5 §20 D2).

    ``timing`` switches the autofocus off before its probe, so the chain ends with a stand
    the operator must lock again, and the one button that does it in the connection that
    read the lock is *Autofocus on* (F10, Ti2-E session 5). The condition is the read
    (``autofocus_locked is False``: off only, an autofocus on and still searching reads
    unknown, FM-252), never the tool's own flag or the words of its
    ``assumed`` line (FM-155): an autofocus the timing found off, or one the operator locked
    again at the stand's controls since, is drawn as it reads. Not on a dry run, where
    *Autofocus on* sends nothing (D4, FM-182), and not while the stand is halted: a STOP
    switches the autofocus off first, so it reads off, and the halt refuses the click the
    note advises (``press Resume to continue``); the page already says what comes first
    (``HALTED`` in the strip, *Resume* on the page), so the note is silent and is drawn
    again from the same read after *Resume* (D40, FM-252). ``halted`` has no default: a
    caller decides. Plain text (FM-139).
    """
    if (
        chain is None
        or not chain.plugins
        or chain.label != MEASURE_THE_TIME
        or chain.current is not None
        or dry_run
        or halted
        or autofocus_locked is not False
    ):
        return ""
    return RELOCK_NOTE


def files_lines(cards: Mapping[str, ResultCard]) -> tuple[str, ...]:
    """A line for each file a step wrote: ``<the step's plain name>: <path>`` (m5 §17.11.3).

    The scan first (``Scan frames``), then each tool of the screen in its order. A card
    holds files only when its record ended ``done`` (FM-154), so a stopped or failed tool
    names none. A card's entry is ``<key>: <path>``: the key (``file``, ``folder``) is the
    run document's word and not the operator's, so the path is what follows the first
    ``": "`` (the whole entry when there is none).
    """
    lines: list[str] = []
    for plugin in ("scan", *RESULT_TOOLS):
        card = cards.get(plugin)
        if card is None:
            continue
        name = "Scan frames" if plugin == "scan" else _result_name(plugin)
        for entry in card.files:
            _key, separator, path = entry.partition(": ")
            lines.append(f"{name}: {_flat(path if separator else entry)}")
    return tuple(lines)


def colour_bar_title(label: str | None) -> str:
    """The map's colour bar title: the class the *Density of* select names, or nothing (m5 §17.4.5, #293 item 6)."""
    if not label:
        return ""
    return f"{_flat(label)} cells per mm²"


# -- round 2: plain words, notes drawn once, the map's frame, the files (m5 §17.12, #475) ---

#: The plain title of each built-in tool, for the outcome line (m5 §17.12 D20). A tool not
#: listed (a third party's) is named by its plugin name.
TOOL_TITLES: Mapping[str, str] = {
    "camera-calibration": "Camera calibration",
    "timing": "Timing",
    "goto-well": "Go to",
    "goto-point": "Go to a mark",
    "plate-registration": "Registration",
    "plate-walls": "Registration from the walls",
    "plate-finding": "Plate finding",
    "plate-orientation": "Plate orientation",
    "scan-plan": "Field layout",
    "scan": "Scan",
    "cells": "Count the cells",
    "density": "Density per well",
    "route": "Route",
    "report": "Report",
    "nis-export": "Export for NIS-Elements",
    "stage-report": "Stage report",
    # Two tools the design's table did not list; the test of the table asks for every one
    # the repository ships.
    "focus-on-cells": "Focus on cells",
    "objective-offsets": "Objective offsets",
    "objective-shift": "Objective shift",
    "plate-check": "Plate check",
    "well-planes": "Focus each well",
    "timelapse": "Time-lapse",
    "fields-edit": "The fields edited at the 40x",
    # timelapse §4.4 D45 (#1068): the proposal of the objects of each well.
    "well-objects": "Find the objects",
}

#: The short names the *Again* note lists (D20).
RESULT_SHORT: Mapping[str, str] = {
    "cells": "Count",
    "density": "Density",
    "route": "Route",
    "report": "Report",
    "nis-export": "Export",
}

#: A frame larger than this many pixels (1600 x 1600) is tested on every other row and column:
#: ``carries_signal`` takes 16.5 ms on the Prime 95B's 1200 x 1200 and 70.8 ms on 2048 x 2048
#: (measured, m5 §17.12 D22), and the test runs once per new frame.
_FULL_TEST_PIXELS = 1600 * 1600

#: Two captures closer than this fraction of a pitch are at one place. Not one pitch: two
#: neighbouring wells, each centred by eye, are one pitch apart and are right.
_SAME_PLACE_PITCH_FRACTION = 0.5


@dataclass(frozen=True, slots=True)
class GotoAnswer:
    """What the last *Go to* said, for the Plate row it was sent from (m5 §17.12.3).

    ``phase`` is ``going`` while the run goes, ``at`` once it ended ``done``, ``refused``
    when the page refused it before anything started, ``failed`` when it ended any other
    way (a failure, a STOP). ``estimated`` is whether the target was the holder's estimate
    and not a registered plate, so that the row says to centre it by eye, and ``shown``
    whether that estimate was made from a well the operator showed. ``text`` is the
    refusal's or failure's one line, without the tool's name (``""`` for the other phases).
    It is a value, replaced whole and never edited, so that a tab reads one or the other
    (FM-151).
    """

    well: str
    phase: Literal["going", "at", "refused", "failed"]
    estimated: bool
    text: str
    shown: bool = False


def tool_title(plugin: str) -> str:
    """A tool's plain title for the outcome line; a plugin the table has not is named by its own name (m5 §17.12 D20)."""
    return TOOL_TITLES.get(plugin, plugin)


def local_time(when_utc: datetime) -> str:
    """``when_utc`` in the PC's own zone, to the minute, as the guided screens say a time (m5 §17.12 D20).

    A naive datetime is taken as UTC (the run document's times are; one without a zone
    would otherwise be read as the PC's). A time the PC cannot show in its zone (Windows
    before 1970 or after year 3000, year 1 or 9999 under an offset) is the value's own
    ISO text, never an exception: a run document is data (FM-125) and ``view()`` raises
    nothing for it.
    """
    aware = (
        when_utc
        if when_utc.tzinfo is not None
        else when_utc.replace(tzinfo=timezone.utc)
    )
    try:
        return aware.astimezone().strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return aware.isoformat(timespec="minutes")


def frame_hint(image: npt.NDArray[Any], bit_depth: int) -> str:
    """What the image says about a frame that carries no useful light, or ``""`` (m5 §17.12 D22, #457).

    ``bit_depth`` is the camera's: a frame whose depth is not known (zero, a plugin's frame)
    is not judged, since the full scale and the dark floor both depend on it. Saturated is
    asked **before** dark: a frame at full scale everywhere spans no counts, and the light
    path is not its remedy. A frame larger than 1600 x 1600 is tested on every other row and
    column, which is a quarter of the work and the same verdict for a frame (a dark one is
    dark everywhere). A frame that is not a 2-D array of numbers says nothing.
    """
    if bit_depth <= 0:
        return ""
    sample = image[::2, ::2] if image.size > _FULL_TEST_PIXELS else image
    try:
        if saturated(sample, bit_depth):
            return FRAME_SATURATED
        if not carries_signal(sample, bit_depth):
            return FRAME_DARK
    except ValueError:
        return ""
    return ""


def capture_note(
    well: str,
    captured_um: tuple[float, float],
    expected_um: tuple[float, float] | None,
    pitch_um: float,
    others: Mapping[str, tuple[float, float]],
) -> str:
    """A note on one captured centre that is far from its well or on another's place, or ``""`` (m5 §17.12.3).

    ``expected_um`` is where the map's pose puts the centre of this well (registered, seed or
    estimated), ``None`` on an *unplaced* map, which puts none: then nothing is far. A capture
    more than one pitch of the plate from it is ``CAPTURE_FAR``: it is another well's place
    (H1 captured at A12's, 99 mm off, on the owner's walk). A capture within half a pitch of
    another well's capture is ``CAPTURE_SAME_PLACE``: two wells cannot be closer than a pitch,
    so one of the two is wrong. The first that holds. A note, never a refusal: a bad fit is
    refused by the registration's own residual bound, and a capture by eye is the operator's.
    ``others`` are the other wells' captures, never this one's.
    """
    if expected_um is not None:
        distance_um = _distance_um(captured_um, expected_um)
        if distance_um > pitch_um:
            return CAPTURE_FAR.format(well=well, distance_mm=distance_um / 1000.0)
    for other, place in others.items():
        if other != well and (
            _distance_um(captured_um, place) < _SAME_PLACE_PITCH_FRACTION * pitch_um
        ):
            return CAPTURE_SAME_PLACE.format(well=well, other=other)
    return ""


def _distance_um(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def register_objective_refusal(
    objectives: Mapping[str, str | None], in_place: str | None
) -> str | None:
    """Why *Register the plate* is refused for the objectives of its captures, or ``None`` (m5 §17.12 D13, #373).

    A plate registered from centres captured with one objective and then another puts the
    wells where neither objective saw them, and the offsets of #382 read the objective a
    registration records. Only the **known** labels are compared: a capture restored from a
    run document, or taken while the turret could not be read, has none and refuses nothing,
    and a turret that is not read (``in_place`` is ``None``) refuses the turn nothing (the
    tool's own ``assumed`` says the objective). Captures made with two objectives are refused
    whatever the turret says. Plain text: the labels are the stand's (FM-139).
    """
    known = list(dict.fromkeys(label for label in objectives.values() if label))
    if len(known) > 1:
        which = ", ".join(known[:-1]) + f" and {known[-1]}"
        return REGISTER_OBJECTIVES_DIFFER.format(which=which)
    if not known or in_place is None or known[0] == in_place:
        return None
    return REGISTER_ACROSS_A_TURN.format(captured=known[0], in_place=in_place)


def goto_row_text(answer: GotoAnswer | None, well: str) -> str:
    """What the Plate row of ``well`` says of the *Go to* that was sent from it; ``""`` for another row (m5 §17.12.3).

    The row of the well the drive was sent to, and no other: the answer is one for the whole
    page. The refusal's or failure's line is the controller's, without the tool's name.
    """
    if answer is None or answer.well != well:
        return ""
    if answer.phase == "going":
        return GOTO_ROW_GOING.format(well=well)
    if answer.phase == "at":
        if not answer.estimated:
            return GOTO_ROW_AT.format(well=well)
        template = GOTO_ROW_AT_SHOWN if answer.shown else GOTO_ROW_AT_ESTIMATE
        return template.format(well=well)
    return answer.text


def plate_rows_note(*, running: str | None, live: bool, from_sample: bool) -> str:
    """The one note above the Plate screen's centre rows: what holds for every row, once (m5 §17.12 D19, D23).

    The busy sentence and ``GOTO_NOT_DURING_LIVE`` were drawn under each row, four times
    during a *Go to*. Live is told apart from any other activity, as ``busy_note`` does.
    ``from_sample`` adds what *Register the plate* does while nothing is captured.
    """
    lines: list[str] = []
    if live:
        lines.append(GOTO_NOT_DURING_LIVE)
    elif running is not None:
        lines.append(busy_note(running, live=False))
    if from_sample:
        lines.append(SAMPLE_REGISTERS)
    return "\n".join(lines)


def _inside(path_text: str, run_folder: PurePath) -> PurePath | None:
    """``path_text`` relative to ``run_folder``, or ``None`` when it is not a path inside it.

    The text is parsed in the run folder's own flavour, so that a Windows path is read as one
    on any PC (a page served on Windows names its files with backslashes); a ``..`` is no
    file of the folder, whatever the text says.
    """
    try:
        relative = type(run_folder)(path_text).relative_to(run_folder)
    except (ValueError, TypeError):
        return None
    if not relative.parts or ".." in relative.parts:
        return None
    return relative


def run_file_line(name: str, relative: PurePath) -> str:
    """One ``<div>`` of ``name`` and a link to ``/run-files/<relative, as POSIX and URL-quoted>``, opened in a new tab.

    The one place a link to a run file is made (``files_html`` and the tool's done screen): the
    texts are escaped with ``html.escape`` (FM-139: a file name is data, and ``<``, ``&`` and
    ``"`` are legal in one), and a Windows relative path is quoted as POSIX, since the route
    takes ``/``.
    """
    href = "/run-files/" + quote(relative.as_posix(), safe="/")
    shown = html.escape(relative.as_posix())
    return (
        f'<div>{html.escape(name)}: <a href="{html.escape(href)}" target="_blank" '
        f'rel="noopener">{shown}</a></div>'
    )


def files_html(cards: Mapping[str, ResultCard], run_folder: PurePath | None) -> str:
    """*Where the files are* as HTML: a link for each file inside the run folder, the others as text (m5 §17.12 D21).

    The one HTML pane of the page, so that every text in it is escaped with ``html.escape``
    (FM-139: a file name is data, and ``<``, ``&`` and ``"`` are legal in one). A ``file`` of a
    card inside ``run_folder`` is a link to ``/run-files/<its path relative to the folder, as
    POSIX and URL-quoted>``, opened in a new tab; a Windows relative path is quoted as POSIX
    too, the route takes ``/``. A ``folder`` (the scan's frames), a file outside the run folder
    (``nis-export``'s absolute ``out=``) and a path that cannot be read as one stay text: the
    route serves only the files of the run document (``PlatePage.run_file``). Without
    any file, ``NO_FILES_YET``.
    """
    lines: list[str] = []
    for plugin in ("scan", *RESULT_TOOLS):
        card = cards.get(plugin)
        if card is None:
            continue
        name = "Scan frames" if plugin == "scan" else _result_name(plugin)
        for entry in card.files:
            key, separator, path = entry.partition(": ")
            text = _flat(path if separator else entry)
            relative = (
                _inside(text, run_folder)
                if run_folder is not None and separator and key == "file"
                else None
            )
            if relative is None:
                lines.append(f"<div>{html.escape(name)}: {html.escape(text)}</div>")
                continue
            lines.append(run_file_line(name, relative))
    if not lines:
        return f"<div>{html.escape(NO_FILES_YET)}</div>"
    return "".join(lines)


# -- the offsets between objectives (m5 §18, #382) ---------------------------------------

#: The offsets block's title: the text of its Card (D1).
OFFSETS_TITLE = "Measure the offsets between objectives"

#: What the block waits for while no calibration document is typed and the page holds none
#: it may use (m5 §18.2 D3, §18.6 D16): the button above makes them, a terminal does too.
OFFSETS_NO_DOCUMENT = "Calibrate the camera at each objective to measure (the button above), or give one run document per line."

#: Why the block does not run on a page served with ``--dry-run`` (D8): the tool refuses a
#: dry run before anything moves, and its refusal would be a ``failed`` record that
#: replaces a usable result (m5 §11.4, FM-206). The tool's own words, pinned by a test.
OFFSETS_DRY_RUN = (
    "a dry run cannot turn the turret or image the walls; run it without --dry-run"
)

#: The sixth line is not read: a run measures at most ``MAX_TARGETS`` objectives (D3).
OFFSETS_TOO_MANY = f"at most {MAX_TARGETS} objectives in one run"

#: What follows the objective in place once a run has ended (D5): nothing in the page turns
#: the turret back (FM-88).
OFFSETS_NOT_TURNED_BACK = "(the turret is not turned back)"

#: What a click on *Turn and measure* with nothing armed says (D4, FM-169).
OFFSETS_NOTHING_ARMED = "choose the documents and press Measure the offsets again"

#: What a write says when the lines it was asked to write are not the ones it now computes (D7).
OFFSETS_PLAN_CHANGED = (
    "the offsets or the profile changed since they were shown: look at them again "
    "(Refresh)"
)

#: A profile with no file has nothing to write into (D7).
OFFSETS_NO_FILE = "this stand's profile is built into smc, with no file to write"

#: Added to the library's refusal of a reference changed since the run, when this page itself
#: wrote into the profile earlier: the stand it holds still has the offsets it started with, so
#: the tool measures from the old reference and every new result is refused the same way until
#: the page is started again (the review of #382).
OFFSETS_RESTART_FIRST = (
    "this page wrote into the profile since it started and still measures from the offsets "
    "it started with: restart it before measuring again"
)

#: Under the how-to's command on a Windows page: its own note, since no button of the block makes
#: this call (the block's button runs the tool into a document of its own: the terminal's
#: command is the other way, m5 §18.6) and the line carries a placeholder.
CALIBRATION_HOW_WINDOWS_NOTE = (
    "On Windows that line is quoted for a POSIX shell: in PowerShell or cmd.exe, drop the single "
    "quotes around the profile's path, and write the objective's name for <objective> in the "
    "document's name."
)

#: Under a result whose inputs were produced again since (D6).
OFFSETS_STALE = "out of date: the plate was registered again since"

#: The turret's labels could not be read (no turret, or the read failed), so no objective of a
#: document can be checked against it: the page does not guess that one is there.
OFFSETS_TURRET_UNREAD = (
    "the turret's objectives could not be read: check the stand, then try again"
)

#: ``PluginRunError: objective-offsets: <words>``: the type, then the tool's own name.
_ERROR_TYPE = re.compile(r"^[A-Za-z_][\w.]*Error: ")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}T")


def _on_date(when: str) -> str:
    """``on <date>`` for an ISO time and ``at an unknown time`` for any other text: a calibration's time as a line says it (#735)."""
    return f"on {when[:10]}" if _ISO_DATE.match(when) else "at an unknown time"


#: The two tools whose error the block words: one prefix at most is dropped (``error_words``).
_TOOL_PREFIXES = ("objective-offsets: ", "camera-calibration: ")


def offsets_others(labels: Sequence[str], plate_objective: str) -> tuple[str, ...]:
    """The turret's other objectives: its labels in order, without the empty positions and without the plate's own (m5 §18.3).

    The plate's objective is the one its centres were captured with, and its offset
    from itself is zero by definition, so it is never one to measure.
    """
    return tuple(
        label for label in labels if label.strip() and label != plate_objective
    )


def calibration_paths(text: str) -> tuple[str, ...]:
    """The paths typed one per line: each stripped of its blanks and of one pair of surrounding quotes, blank lines dropped (m5 §18.3).

    Windows' *Copy as path* puts a pair of ``"`` around what it copies, and its Properties
    dialog puts an invisible U+202A (left-to-right embedding) before the path it copies: the
    OS refuses the name with it (``EINVAL``), and an operator cannot see why. A Unicode
    format character (category ``Cf``) at either end of a line is dropped with the blanks. A
    path is shown and kept as typed afterwards, never resolved (FM-24, FM-50).
    """
    paths: list[str] = []
    for line in re.split(r"\r\n|\r|\n", text):
        path = _trimmed(line, blanks=True)
        if len(path) >= 2 and path[0] == '"' and path[-1] == '"':
            path = _trimmed(path[1:-1], blanks=False)
        if path.strip():
            paths.append(path)
    return tuple(paths)


def _trimmed(text: str, *, blanks: bool) -> str:
    """``text`` without the Unicode format characters at its ends, and the blanks too when ``blanks``."""

    def drop(char: str) -> bool:
        return unicodedata.category(char) == "Cf" or (blanks and char.isspace())

    start, end = 0, len(text)
    while start < end and drop(text[start]):
        start += 1
    while end > start and drop(text[end - 1]):
        end -= 1
    return text[start:end]


def offsets_lead(plate_objective: str, others: Sequence[str]) -> str:
    """The block's first lines: the objective the plate was registered with, the others and what the page does (D3).

    One line of plain text (FM-139): a label is the stand's. With no other objective
    on the turret there is nothing to measure, and it says so.
    """
    registered = f"The plate was registered with {plate_objective}."
    if not others:
        return _flat(f"{registered} The turret has no other objective.")
    return _flat(
        f"{registered} Other objectives on the turret: {', '.join(others)}. The page "
        "turns the turret to each objective of the calibrations below, finds the walls "
        "of the wells it registered again, and says how far the same wells moved."
    )


def objective_in_place_line(objective: str | None, *, running: bool) -> str:
    """``Objective in place: <label>``, read from the stand at every tick, or that it is not known (D5).

    Not known is a turret between two objectives or a read that failed: while a run
    goes it is most likely turning, and the line says so. A blank label is an empty
    turret position, which is no objective in place.
    """
    if objective is None or not objective.strip():
        turning = " (the turret may be turning)" if running else ""
        return f"Objective in place: not known{turning}"
    return _flat(f"Objective in place: {objective}")


def condenser_strip_part(condenser: str | None) -> str | None:
    """The strip's ``condenser <label>``, right after the objective; ``None`` when the stand reads none (m5 §31 D1).

    ``None`` is a stand with no condenser or a read that failed (the failure is a line of
    ``problems``, as every read's is): nothing is drawn for it, never ``condenser ?``. The label
    is the stand's as read, an empty one included (FM-125): the strip says what the condenser
    says. Plain text (FM-139): the strip is a text pane.
    """
    if condenser is None:
        return None
    return f"condenser {condenser}"


def objective_turn_confirmation(label: str, condenser_position: str | None) -> str:
    """The bench's *Change objective* confirmation, with the condenser's position when the profile names one (m5 §31 D9, FM-14).

    The text the bench always showed, byte for byte, when ``condenser_position`` is ``None``: a
    stand with no condenser, a profile that maps none for ``label``, a stand that is closed or
    whose read failed all say nothing of it. A position is the profile's answer for ``label``
    (``Condenser.for_objective``); naming it before the click is what lets the operator see that
    the turn also turns the condenser, which the layer does after the turret (m2 §14.2 D3).
    Both labels are quoted as ``repr`` quotes them, and are plain text (FM-139).
    """
    text = (
        f"Turn the turret to {label!r}? A turn can drive an objective into a loaded "
        "plate: check that the stage is clear. The autofocus is switched off and not "
        "engaged again."
    )
    if condenser_position is None:
        return text
    return f"{text} The condenser is then set to {condenser_position!r}."


def condenser_outcome(outcome: str | None) -> str:
    """``outcome`` when the condenser's drive action wrote it, else ``""`` (m5 §31 D7).

    A drive action's outcome is ``<name>: <text>`` (m5 §6.3) and the page keeps the latest one
    only, whichever action wrote it. The tool's line under the condenser row shows the
    condenser's own and nothing else, so a Z jog's outcome or the end of Live empties it. The
    routing is by the documented prefix and is display only: no decision about the stand reads
    this text (FM-155), the select follows readings and the strip says where the condenser is.
    """
    if outcome is None or not outcome.startswith(f"{CONDENSER_ACTIVITY}: "):
        return ""
    return outcome


class CondenserFollow:
    """Which label the condenser select shows next: the stand's reading when it changes, never the operator's pick (m5 §31 D3).

    The first reading puts the select where the condenser is, and so does every later one that
    differs from the last it followed: an objective turn that set the condenser, a hand turn,
    another tab's press. Until then the operator's pick stays, and a pick the stand did not
    honour stays too while the strip says where the condenser is. The pick is not a reading, so
    the select does not snap back to a read that still shows the old label right after a set
    (FM-188). The select shows the operator's pick as the operator's and never as the stand's
    word.

    Each view keeps its own: two tabs follow the same readings and keep their own picks
    (FM-151). A reading that is not among the choices is never put on the select (it would be no
    option) and is the last one followed all the same, so that it does not come back as a change.
    """

    def __init__(self) -> None:
        # ``None`` is "no reading followed yet": a reading is never ``None`` here, ``follow``
        # returns before it records one, and an empty label is a reading (FM-125).
        self._last: str | None = None

    def follow(self, reading: str | None, options: Collection[str]) -> str | None:
        """The label to put on the select now, or ``None`` to leave it as it is.

        A ``None`` reading (no condenser, or a read that failed) and a reading equal to the last
        one followed are left; otherwise the reading is recorded as followed, and it is returned
        when it is one of ``options``.
        """
        if reading is None or reading == self._last:
            return None
        self._last = reading
        return reading if reading in options else None

    def reset(self) -> None:
        """A new list of choices: the next reading is followed again, the select having been rebuilt."""
        self._last = None


def offsets_run_line(progress: Progress | None) -> str:
    """While the tool runs: its last report with the count, or that none has come yet (D5).

    The first report came 5.9 s after the click on the demo stage (m5 §18.1): the turn
    and the walk to the first well come before it. An unknown total is the report alone.
    """
    if progress is None:
        return "no report yet: the turn and the walk to the first well come first"
    report = _flat(progress.message).strip()
    if progress.total is None:
        return report
    count = f"({progress.done} of {progress.total})"
    return f"{report} {count}" if report else count


def offsets_confirm_text(in_place: str | None, targets: Sequence[str]) -> str:
    """The question the block asks before the turret turns: where it turns, what to check, where it is left (D4, FM-14).

    Said once, after *Measure the offsets* and before *Turn and measure*: a turn with the
    plate on the stage can drive an objective into it, and nothing turns back.

    Raises:
        ValueError: ``targets`` is empty; the block never asks without one.
    """
    if not targets:
        raise ValueError("offsets_confirm_text needs at least one objective to turn to")
    turns = ", then ".join(targets)
    now = "not known" if in_place is None or not in_place.strip() else in_place
    return _flat(
        f"Turn the turret to {turns}, with the plate on the stage? Check that each "
        "objective clears the plate (its working distance, the plate's height) and "
        f"that the stage is clear. In place now: {now}. The turret is left at "
        f"{targets[-1]}, not turned back, and the autofocus is switched off and not "
        "engaged again."
    )


def offsets_card_lines(result: ObjectiveOffsetsResult) -> tuple[str, ...]:
    """The card of an ``objective-offsets`` result: each target's shift, the offsets to write and where the turret is left (D6).

    One line per target, as its measure says it: the shift from the plate's objective
    (``:+.2f``, and a ``-0.0`` is written ``+0.00``), the spread of its wells and the
    bound it was held to. The generic card counts ``measures: 2 items`` and says
    nothing an operator reads (m5 §18.1). Each line is one line (FM-139: a label is the
    stand's); the card cuts each at its own bound.
    """
    lines: list[str] = []
    for measure in result.measures:
        wells = ", ".join(well.well for well in measure.wells)
        lines.append(
            _flat(
                f"{measure.objective}: shift from {result.plate_objective} "
                f"{_xy(measure.shift_xy_um)} µm, spread {measure.spread_um:.2f} µm over "
                f"{wells} (bound {measure.max_spread_um:.2f} µm)"
            )
        )
    written = ", ".join(
        f"{offset.objective} {_xy(offset.xy_offset_um)} µm" for offset in result.offsets
    )
    lines.append(_flat(f"offsets to write: {written or 'none'}"))
    lines.append(_flat(f"the turret is left at {result.objective_in_place}"))
    return tuple(lines)


def _xy(value: tuple[float, float]) -> str:
    """``(+x, +y)`` to two decimals; a value that rounds to zero is ``+0.00``, never ``-0.00``.

    Rounded first, then ``+ 0.0``: the sum turns a ``-0.0`` into ``0.0``, but ``-0.001``
    is not ``-0.0`` and printed ``-0.00`` (#514, the CLI's preview had the same fault).
    """
    x_um, y_um = (round(number, 2) + 0.0 for number in value)
    return f"({x_um:+.2f}, {y_um:+.2f})"


def error_words(text: str) -> str:
    """``text`` as the tool words it: without the exception's type and without the tool's own name (D6, m5 §18.6.3).

    The card's ``error`` is ``PluginRunError: objective-offsets: <words>``, or
    ``camera-calibration: <words>`` for a calibration the page made; the block draws the
    words, which name what to do. Any other text is returned as it is.
    """
    words = _ERROR_TYPE.sub("", text, count=1)
    for prefix in _TOOL_PREFIXES:
        if words.startswith(prefix):
            return words[len(prefix) :]
    return words


def offsets_plate_refusal(plate: PlateResult) -> str | None:
    """The tool's refusal of a plate it cannot measure from, in its words, or ``None`` (D8, m3 §20.6 item 3).

    A plate registered by eye or fitted has positions nobody measured; one that records
    no objective has none to compare with; one whose wall images name another objective
    was mixed by hand. The page's copy of ``objective_offsets.plugin._checked_plate``,
    pinned to it by a test: the page says it before the click, for a state it holds, and
    the tool says it again.
    """
    if plate.method != "wall-images" or plate.walls is None:
        return (
            f"the plate was registered with {plate.method}: objective-offsets "
            "compares the centres plate-walls measured, so register it with "
            "plate-walls"
        )
    if not plate.objective:
        return (
            "the plate does not record the objective it was registered with: "
            "register it with plate-walls on a stand with a turret"
        )
    if plate.walls.objective != plate.objective:
        return (
            f"the plate's record names {plate.objective} and its wall images "
            f"{plate.walls.objective}: register it again with plate-walls"
        )
    return None


def offsets_is_the_plates(objective: str) -> str:
    """Why an objective whose document is typed is left out: it is the one the plate was registered with (D3)."""
    return _flat(
        f"{objective} is the objective the plate was registered with: its offset from "
        "itself is zero; leave its document out"
    )


def offsets_not_on_turret(objective: str, labels: Sequence[str]) -> str:
    """Why a document's objective is refused: the turret has no such position (D3)."""
    on_turret = ", ".join(label for label in labels if label.strip())
    return _flat(f"{objective} is not on the turret: {on_turret}")


def offsets_in_two_documents(objective: str, first: str, second: str) -> str:
    """Why two lines are refused: both documents hold a calibration of the same objective (D3)."""
    return _flat(f"{objective} is in two documents: {first} and {second}")


def offsets_no_objective(path: str) -> str:
    """Why a document is refused: its calibration records no objective, so it cannot name the one to measure (D3)."""
    return _flat(
        f"{path}: the calibration records no objective, so it cannot name one to measure"
    )


def calibration_read_line(
    path: str, objective: str | None, measured: str, reused: str | None = None
) -> str:
    """The line under the field for a document the tool accepts: its path as typed, its objective and its date (D3).

    ``measured`` is what ``calibration_from`` returns: the time of the measurement to the
    second, or ``at an unknown time``; only the date is shown. ``reused`` is the time of the
    copy for a document that a reuse made (``calibration_dated``, #735), ``None`` for a
    measurement; the line then ends ``, reused on <date>``, so that the date of the copy is
    never read as the age of the calibration.
    """
    when = (
        f" on {measured[:10]}" if _ISO_DATE.match(measured) else ", at an unknown time"
    )
    if reused is not None:
        when += f", reused {_on_date(reused)}"
    at = "an unknown objective" if objective is None else objective
    return _flat(f"{path}: calibrated at {at}{when}")


def offsets_changed(was: Sequence[str], now: Sequence[str]) -> str:
    """Why *Turn and measure* turns nothing: the documents name other objectives than the ones the operator confirmed (D4, FM-169)."""
    return _flat(
        "the objectives changed since you confirmed them "
        f"({', '.join(was)} → {', '.join(now)}): measure again"
    )


def offsets_plan_heading(path: str) -> str:
    """The line above the preview: what a write replaces, and where (D7)."""
    return _flat(f"Writing these replaces what {path} holds:")


def offsets_written_line(path: str) -> str:
    """What the block says after a write, while the result is the one written: the profile is changed, the running page is not (D7)."""
    return _flat(
        f"Written into {path}. The page keeps the offsets it was started with: "
        "restart it to use these."
    )


def offsets_lead_unread(plate_objective: str) -> str:
    """The block's first line while the turret's labels are not read (the stand is closed, or the read failed): what is known, and when the rest is (D3).

    The turret is the stand's, and a closed stand has none to name: saying that it has no other
    objective would be a statement about a stand nobody asked.
    """
    return _flat(
        f"The plate was registered with {plate_objective}. The turret's other "
        "objectives are read when the stand is connected."
    )


def calibration_how_text(command: str) -> str:
    """How to make the calibration document of an objective, in the operator's steps (D9).

    The block's button makes the documents of the page itself (m5 §18.6); this is the other
    way, a terminal's, which needs the stand: *Disconnect* releases it, *Connect* takes it
    back. ``command`` is the page's own ``smc run camera-calibration`` line,
    ``cal-<objective>.json`` standing for the file the operator names; a relative path is
    read from where ``smc ui`` was started, as the tool reads it.
    """
    return "\n".join(
        [
            "1. In the drive bar, Change objective to the objective, and bring a well's "
            "wall into the image (Live and the arrows).",
            "2. Press Disconnect on the Stand screen: the terminal needs the stand.",
            f"3. In a terminal, run this, then press Connect again:\n   {_flat(command)}",
            "A relative path is read from where smc ui was started.",
        ]
    )


# -- the page makes the camera calibration of each objective (m5 §18.6, #501) -------------

#: The folder beside the run document that holds one calibration document per turret
#: position (D11): never inside ``run.json``, whose calibration the plate was registered with
#: (FM-216).
CALIBRATIONS_FOLDER = "calibrations"

#: How many turret positions the page reads a document for (D11). The Ti2-E's nosepiece has 6
#: and the demo's turret 6; that no nosepiece the lab uses has more than 7 is assumed, not
#: measured. The bound is a read's, so that a folder with 10 000 files costs nothing.
MAX_POSITIONS = 12

#: Why the block's button waits on a page served with ``--dry-run`` (D12): the tool's own
#: refusal, pinned to its raise by a test. Written into a position's document it would
#: replace the usable calibration it holds (FM-206).
CALIBRATE_DRY_RUN = "a dry run cannot measure the camera; run it without --dry-run"

#: The turret is between two objectives, or its read failed (D12).
CALIBRATE_NOT_KNOWN = "the objective in place is not known: wait for the turret to stop turning, or check the stand"

#: The block is only offered for a plate registered from its walls, so a click without an
#: offer is the Stand screen's button's case (D13).
CALIBRATE_NO_OFFER = "the plate is not registered from its walls: calibrate with the Stand screen's button, into the run document"

#: A click whose button named no objective (D13, FM-169): the controller refuses it.
CALIBRATE_NAMES_NONE = (
    "the button names no objective: wait until it does, then press it again"
)

#: Under the block's lead: what the operator does before the button, and what the stage does
#: after it (D12).
CALIBRATE_LEAD = "To calibrate the camera at an objective: turn the turret to it (Stand screen, Change objective), bring a well's wall into the image (the arrows, Live), then press the button. The stage moves by about a quarter of the field in X, then in Y, and comes back."

#: The label of the block's *Measure the offsets* (m5 §18.6 D23): ``plate_page.py`` draws it and
#: ``scripts/dev/ui_snap.py`` looks for the button by it, with a copy that a test pins (FM-45).
OFFSETS_MEASURE_LABEL = "Measure the offsets"

#: Why a calibration waits while the light reads off (D20, FM-206): the tool refuses a dark frame
#: before anything moves, and its refusal is a ``failed`` record that replaces the position's
#: usable document. An unknown light (no switch smc knows, a read that raised) refuses nothing.
CALIBRATE_LIGHT_OFF = "the light reads off, so the camera's frame would be dark and the calibration would fail: switch it on (Light on, in the drive bar), then press the button again"

#: Why the Stand screen's button refuses a typed ``from_run_doc`` when it would write into the
#: objective's own document (D19): that field reuses a calibration *into the run document*, where
#: it would replace the plate's, so it is the expert view's.
CALIBRATE_REUSE_ROUTED = "the form's from_run_doc reuses a calibration into the run document, where it would replace the plate's: clear it to calibrate into the objective's own document, or use Run camera-calibration in the expert view"

#: The reason ``plan_calibration_missing`` gives when the position's file does not exist (m5
#: §18.6 D24 item 6): no calibration of that objective has been made on this page.
PLAN_CALIBRATION_NONE_MADE = "none has been made"


def calibration_file(position: int) -> str:
    """The file name of a turret position's calibration document: ``position-<n>.json`` (D11).

    A label is free text that a configuration renames and a path is built from none of it
    (FM-24, FM-77): the name is a small integer the page writes itself.

    Raises:
        ValueError: ``position`` is outside ``1..MAX_POSITIONS``.
    """
    if not 1 <= position <= MAX_POSITIONS:
        raise ValueError(
            f"a turret position is 1 to {MAX_POSITIONS}, not {position}: "
            "the page holds no document for it"
        )
    return f"position-{position}.json"


def turret_position(labels: Sequence[str], objective: str | None) -> int | None:
    """The turret position of ``objective``: its label's index in ``labels`` plus one, or ``None`` when that is not one position (D11).

    ``labels`` are every position's label in position order, **empty positions included**
    (``ObjectiveTurret.labels``), so the index counts them. ``None`` for no objective, a
    blank one, a label the turret does not have, a label **two** positions carry (which of
    them is in place cannot be said) and a position past ``MAX_POSITIONS``: the page names no
    file for a position it does not know.
    """
    if objective is None or not objective.strip():
        return None
    found = [index for index, label in enumerate(labels) if label == objective]
    if len(found) != 1:
        return None
    position = found[0] + 1
    return position if position <= MAX_POSITIONS else None


def calibrate_wait(
    *,
    connected: bool,
    running: str | None,
    live: bool,
    dry_run: bool,
    objective: str | None,
    plate_objective: str,
    light_on: bool | None,
) -> str | None:
    """Why *Calibrate the camera* waits, or ``None``: the one function the view draws and the controller refuses with (D12, D20, FM-169, FM-206).

    The first that holds: the stand is closed, an activity goes, the page is a dry run (the
    tool refuses it, and its refusal is a ``failed`` record that replaces the position's
    usable document), the objective in place is not known (a blank label is an empty
    position), it is the plate's own (its calibration is the run document's), or the light
    reads off (the tool refuses a dark frame the same way: ``CALIBRATE_LIGHT_OFF``).

    ``light_on`` is **required**, so that the view, the controller and the Stand screen cannot
    forget it (FM-169). ``None`` (no switch smc knows, a read that raised) refuses nothing: the
    tool decides, and an unknown is not a refusal the page can justify. A frame that is dark
    with the light on is still the tool's refusal (D20 says what that leaves).
    """
    if not connected:
        return NOT_CONNECTED
    if running is not None:
        return busy_note(running, live=live)
    if dry_run:
        return CALIBRATE_DRY_RUN
    if objective is None or not objective.strip():
        return CALIBRATE_NOT_KNOWN
    if objective == plate_objective:
        return calibrate_is_the_plates(objective)
    if light_on is False:
        return CALIBRATE_LIGHT_OFF
    return None


def calibration_light(light_on: bool | None, auto_shutter: bool | None) -> bool | None:
    """The light as ``calibrate_wait`` takes it: ``light_on``, except that a light that reads off while the core's auto-shutter is on is unknown (D20, FM-206).

    On a stand whose lamp is the core's shutter (the Ti2-E's ``DiaLamp``) with auto-shutter on, the
    shutter reads closed at rest and Micro-Manager opens it around the camera's own snap, which is
    what the tool does: the switch at rest says nothing of the frame, and ``CALIBRATE_LIGHT_OFF``
    would be a false refusal (found by the review of #557, probed on the Ti2-E's own layout). An
    unknown light refuses nothing. ``auto_shutter`` is ``None`` when it could not be read (no
    shutter, a read that raised) and then the light stands as read: a stand that cannot say
    whether the exposure opens the lamp keeps the refusal D20 designed.
    """
    if light_on is False and auto_shutter is True:
        return None
    return light_on


def calibration_goes_to_a_document(
    plate_objective: str | None, objective: str | None
) -> bool:
    """Whether the Stand screen's *Calibrate the camera* is run into the objective's own document and not into the run document (D19, FM-169, FM-216).

    ``True`` exactly when the block is offered (``plate_objective`` is the objective the plate was
    registered with from its walls, ``None`` for no offer) and the objective in place is known and
    is not the plate's. The one condition the Stand screen's note, its command, its disabled state
    and the controller's route read, so that what the button says and what the click does cannot
    differ. At the plate's own objective the run document's calibration is the one
    ``plate-walls`` reads; with no offer there is no registration from walls to protect.
    """
    return (
        plate_objective is not None
        and objective is not None
        and bool(objective.strip())
        and objective != plate_objective
    )


def calibration_at_its_position(
    labels: Sequence[str], position: int, objective: str | None
) -> bool | None:
    """Whether ``objective`` is the label at turret ``position`` now: a document is its file's position's (D21, FM-216).

    The file names a position (the label's index plus one when the button was pressed) and the
    document names an objective (the one the tool read when it ran): a turn at the handset between
    the two reads, or a relabelled turret later, leaves the file holding another objective's
    calibration. ``None`` for no labels (they were not read: nothing is known); else ``True``
    exactly when ``1 <= position <= len(labels)`` and ``labels[position - 1] == objective``, so
    that a position past the labels, an objective that is ``None`` or blank, and another label are
    all ``False``.
    """
    if not labels:
        return None
    if objective is None or not objective.strip():
        return False
    return 1 <= position <= len(labels) and labels[position - 1] == objective


def calibrate_label(objective: str | None, plate_objective: str, *, again: bool) -> str:
    """The button's label: it names the objective in place, and says ``again`` when the position holds a usable document (D12).

    The click carries this objective, and the controller runs only if the turret still reads
    it (FM-177). For no objective, a blank one or the plate's the button waits and names none.
    """
    if objective is None or not objective.strip() or objective == plate_objective:
        return "Calibrate the camera at another objective"
    if again:
        return _flat(f"Calibrate the camera again at {objective}")
    return _flat(f"Calibrate the camera at {objective}")


def calibrate_is_the_plates(objective: str) -> str:
    """Why the block does not calibrate the plate's own objective: its calibration is the run document's (D12)."""
    return _flat(
        f"{objective} is the objective the plate was registered with: its calibration "
        "is the run document's (Stand screen, Calibrate the camera); turn the turret to "
        "an objective to measure"
    )


def calibrate_changed(expected: str, now: str) -> str:
    """Why a click calibrates nothing: the turret no longer reads the label the button showed (D12, FM-177)."""
    return _flat(
        f"the objective in place is {now}, not {expected} as the button said: press it "
        "again"
    )


def calibrate_position_unknown(label: str) -> str:
    """Why a click calibrates nothing: the file of the label's position cannot be named (D13)."""
    return _flat(
        f"the turret position of {label} is not known: its labels could not be read, "
        f"two positions carry that label, or it is past position {MAX_POSITIONS}"
    )


def calibrate_replaces(objective: str, measured: str) -> str:
    """What a new calibration replaces, said before the click: a failed or stopped one leaves the position with none (D13, FM-172).

    ``measured`` is what ``calibration_from`` returns for the held document; its date is the
    first ten characters when it is an ISO time, as ``calibration_read_line`` shows one.
    """
    when = measured[:10] if _ISO_DATE.match(measured) else "an unknown time"
    return _flat(
        f"A new calibration replaces the one of {when}: if it fails or is stopped, "
        f"{objective} has none until one succeeds."
    )


def calibrate_stand_routed(plate_objective: str, objective: str, file: str) -> str:
    """The Stand screen's note: its *Calibrate the camera* is kept in the objective's own document and the plate's calibration stays as it is (D19, FM-216).

    ``file`` is ``calibration_file(position)``. It replaces D17's warning, which described a click
    that no longer happens: the plate registered with ``plate_objective`` keeps the calibration in
    the run document, and the block's *Measure the offsets* uses the document this one makes.
    """
    return _flat(
        f"The plate was registered with {plate_objective}: a calibration at {objective} "
        f"here is kept in its own document, {CALIBRATIONS_FOLDER}/{file}, and the "
        "plate's calibration stays as it is. Lay out the fields (Wells screen) and "
        f"{OFFSETS_TITLE} (Plate screen) use it."
    )


def calibrate_command_folder_note(folder: str) -> str:
    """Under the Stand screen's routed command: the page makes the folder, a terminal does not (D19, ADR-0006 principle 5)."""
    return _flat(
        f"The folder {folder} must exist first: the page makes it, a terminal does not."
    )


def calibrate_measured_other(expected: str, measured: str | None, file: str) -> str:
    """The outcome of a calibration whose record names another objective than the button's: the turret was turned between the click's read and the tool's (D21, FM-177).

    What is on the disk is the other objective's calibration in ``file``, the position's own
    document, and the objective the button named has none: the run replaced the previous document
    and D13 rejected a copy kept aside. ``measured`` is ``None`` for a record that names no
    objective. The strip says ``Camera calibration: `` and this text, never ``done``.
    """
    named = "an unknown objective" if measured is None else measured
    return _flat(
        f"it measured {named}, not {expected} as the button said (the turret was "
        f"turned during the run): {file} holds a calibration of {named} and {expected} "
        f"has none; put {expected} in place and press the button again"
    )


def calibration_denied(folder: str, reason: str) -> str:
    """The one line for a folder the account cannot look into, instead of one line per position (D22, FM-98, FM-139).

    ``reason`` is the error's class and its ``strerror``, never its file name: plain text, one
    line. Which objectives have a calibration is not known, so none is listed as missing under it.
    """
    return _flat(
        f"{folder}: the page cannot look into this folder ({reason}); which "
        "objectives have a calibration is not known"
    )


def calibrations_held_heading(folder: str) -> str:
    """The line above the list of the documents the page holds (D15)."""
    return _flat(
        f"Camera calibrations the page holds, one document per objective, in {folder}:"
    )


def calibration_held_line(
    position: int,
    label: str | None,
    objective: str | None,
    measured: str,
    problem: str | None,
    *,
    plate_objective: str,
    at_position: bool | None,
    reused: str | None = None,
) -> str:
    """One document of the list: its objective and date, or its position and why it is not usable, and why it is left out of the default (D15, D16, D21).

    A usable document is ``<objective>: calibrated on <date>``, with what keeps it out of the
    empty field's default added after a semicolon when it is the plate's objective. One with a
    ``problem`` is ``position <n> (<label>): <problem>``; the label is the position's own, when
    the page knows it. ``at_position`` is whether the document's objective is the label of its own
    position (``calibration_at_its_position``; ``None`` is not known, and says nothing): a
    document that is not has a line of its own (D21), naming no objective of the turret, so that
    the objective the file should hold is listed as having none. A document that a reuse made
    says so after its date (``, reused on <date>``: ``reused`` is the time of the copy, #735).
    Plain text on one line (FM-139): a label, a path and a tool's words come from outside.
    """
    where = (
        f"position {position}"
        if label is None or not label.strip()
        else f"position {position} ({label})"
    )
    if problem is not None:
        return _flat(f"{where}: {problem}")
    named = "an unknown objective" if objective is None else objective
    if at_position is False:
        act = (
            "type the documents to use"
            if label is None or not label.strip()
            else f"calibrate {label} again, or type the documents to use"
        )
        return _flat(
            f"{where}: the document holds a calibration of {named}, not of the "
            "objective at this position now (the turret was turned during a run, or "
            f"relabelled since): {act}"
        )
    when = (
        f" on {measured[:10]}" if _ISO_DATE.match(measured) else ", at an unknown time"
    )
    if reused is not None:
        when += f", reused {_on_date(reused)}"
    line = f"{named}: calibrated{when}"
    if objective is not None and objective == plate_objective:
        line += "; the plate's objective, not measured from itself"
    return _flat(line)


def calibration_missing_line(label: str) -> str:
    """The line of an objective of the turret that no usable document names (D15)."""
    return _flat(f"{label}: no calibration yet")


def calibration_note_line(objective: str, note: str) -> str:
    """One ``assumed`` line of a calibration, indented two spaces under its document (D15)."""
    return _flat(f"  {objective}: {note}")


def calibration_failed(words: str) -> str:
    """The problem of a document whose last record ended ``failed``: the tool's own words, not ``ended failed; run it again`` (D15).

    The reason (the light path, a field with no texture, a step that wrapped) is what the
    operator acts on, and the strip's outcome is gone at the next activity.
    """
    return _flat(f"the last calibration failed: {words}")


def stand_calibration_failed(text: str) -> str:
    """The Stand screen's line under *Calibrate the camera* after a calibration that failed: ``The last calibration failed: <text>`` (m5 §22.2 D1).

    ``text`` is the tool's words (``PageView.calibration_failed``, or what follows
    ``calibration_failed``'s own prefix in a position document's problem). It is that
    function's line with its first letter in capitals, so that the Plate screen's block and
    this line say one thing in the same words. Plain text on one line (FM-139): the words are
    a tool's and a path in them is the stand's.
    """
    line = calibration_failed(text)
    return line[:1].upper() + line[1:]


def plan_calibration_used(
    objective: str, file: str, measured: str, reused: str | None = None
) -> str:
    """The Wells screen's note when *Lay out the fields* will use the objective's own calibration document (m5 §18.6 D26, FM-216).

    ``file`` is ``calibration_file(position)`` and ``measured`` what ``calibration_from`` returns
    for the document: its date is the first ten characters when it is an ISO time and
    ``at an unknown time`` otherwise, as ``calibration_held_line`` says one. ``reused`` is the
    time of the copy when a reuse made the document (``calibration_dated``): the note says
    ``made on <measured> and reused on <reused>`` (F15, #735: it said ``made on`` the day of the
    copy, and the camera's turn drifts between days). Plain text on one line (FM-139): an
    objective's label comes from outside.
    """
    when = _on_date(measured)
    if reused is not None:
        when += f" and reused {_on_date(reused)}"
    return _flat(
        f"Lay out the fields uses the camera calibration of {objective} made {when} "
        f"({CALIBRATIONS_FOLDER}/{file}): the camera's turn and mirror are measured, "
        "not assumed."
    )


def plan_calibration_missing(objective: str, why: str) -> str:
    """The Wells screen's note when no document of the objective can be used: the plan then assumes rotation 0 and no mirror, and how to get one (m5 §18.6 D26, FM-216).

    It is said **before** the click, because the tool's own ``assumed`` lines are on the card
    after the plan, and a camera turned 177 degrees plans a route about 270 um off at the 40X
    without the strip saying so (§18.6.1). It is a note and never a wait: the operator may want
    rotation 0. ``why`` is one of D24's reasons (``calibrate_position_unknown``,
    ``PLAN_CALIBRATION_NONE_MADE``, a held document's ``problem``, a ``denied`` line or
    ``plan_calibration_other_objective``).
    """
    return _flat(
        f"No camera calibration of {objective} can be used ({why}): Lay out the fields "
        "assumes the profile's pixel size, rotation 0 and no mirror, and the positions "
        "of cells in the fields will be wrong if the camera is turned or mirrored. To "
        f"get one: Stand screen, Calibrate the camera, with {objective} in place."
    )


def plan_calibration_other_objective(file: str, found: str | None) -> str:
    """Why a position's document is not the plan's objective's: it holds another objective's calibration (m5 §18.6 D24 item 7, D21).

    A turn at the handset during a calibration, or a relabelled turret, leaves a file holding
    another objective's calibration; ``found`` is ``None`` for a record that names none.
    """
    named = "an unknown objective" if found is None else found
    return _flat(f"{CALIBRATIONS_FOLDER}/{file} holds a calibration of {named}")


def plan_calibration_frame(
    objective: str, file: str, held_px: tuple[int, int], camera_px: tuple[int, int]
) -> str:
    """The one refusal of the click: the document's frame is not the camera's, so the tool would refuse it with a ``failed`` record that replaces the usable plan (m5 §18.6 D25, FM-206, FM-73).

    The frames are ``(height, width)`` as the tool compares them, so that a transposed frame
    is another frame. The way out is to calibrate again at the objective: the run replaces
    the document.
    """
    return _flat(
        f"the camera calibration of {objective} in {CALIBRATIONS_FOLDER}/{file} is of a "
        f"frame of {held_px[0]} by {held_px[1]} px, the camera gives {camera_px[0]} by "
        f"{camera_px[1]} px (binning or the region changed): calibrate the camera at "
        f"{objective} again (Stand screen, Calibrate the camera)"
    )
