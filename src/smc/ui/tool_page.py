"""The operator's tool at ``/``: the recipe from the plate to the NIS list, five screens and one button (m5 §30, ADR-0012).

A view of the server's one ``PlatePage``, as the bench at ``/bench`` is another (D2): the plate,
the wells, the stand and the run document are the page's, so a tab of the tool and a tab of the
bench draw the same and a well clicked on one is chosen on the other. This module holds view
state only (the screen drawn, the frame last drawn, a press waiting for Live to end); the
decision of which screen and what the button says is the pure ``smc.ui.tool.tool_state``, read
again from the server's own state at every press, because a button Panel drew disabled still
calls its handler (FM-169).

Three rules the view keeps, each measured or decided:

* **Every press is the recipe's own *Run*.** The tool adds no turn, no plugin call and no
  recipe action: ``page.run_recipe()`` answers the question that waits, stamped at the press
  (m5 §28 D7). One press is not the recipe's: a closed stand reopened in the middle of the
  recipe (a restart of the service) is the page's *Connect*, since an answer to a question
  that the stand cannot be asked would be written without an operator's focus behind it.
  Before the first question is answered the operator names the plate in the list: a 96-well
  plate that was never chosen is the page's placeholder, the list starts on *Choose the
  plate* until it is named, and a press that finds it unnamed is refused with that line
  (unknown beats guessed: a 24-well plate registered as a 96-well one is wrong everywhere
  after it).
* **A press that writes nothing says why.** The recipe's worker refuses some clicks before it
  writes a stamp (a run document held open, a timeline of another recipe version, a halted
  stand), and the screen is drawn from the stamps: the tool keeps the stamps' count and the
  count of ended activities at each press, and when the activity has ended with the count
  unchanged it puts the recipe's line on the warning line (FM-98: a failure is a finding).
* **Text is words, never markup** (FM-139, FM-271). Every line, the strip included, is the
  bench's escaping ``TextPane`` (the lines in the page's font, not the ``<pre>``'s monospace);
  the three links are the only HTML, built here from constants and from ``files_html``, which
  escapes what it quotes.
* **Bokeh models are written from the callbacks and the guarded handlers** (FM-171), and the
  view is rebuilt when a shared state changed, never at each tick (FM-145, FM-151).

Where the stand moves or the operator focuses (the ``focus`` and ``going`` screens) the page
is two halves (m5 §30.8): on the left the words, the button, then under one *Whole plate* the
whole plate and a zoom on the well being imaged side by side, the fields marked as the scan
images them; on the right the image, as high as the window allows, with *Enlarge* for a focus
by eye (#885). The two maps are side by side and share one button so that both, the button
and every other control are above the fold of the stand's 620 px window (§30.9, #911).

The image has two views once the recipe's map scan builds the wells' mosaics (m5 §30.11,
#927): *Frames*, the frames as they come, and *Well*, the well being scanned as one picture,
the fields it lacks outlined in red, which the view shows by itself once when the map's scan
ends and where a click on a field opens that frame whole. The view is per tab (FM-151) and
forgets its choices with the run document.

The ``choice`` screen (m5 §34, #947) is the recipe's last question: the survey chose the 40x
fields on each well and the operator checks them before the list is written. It is a narrow
left column of its own (the band left out along the wall, *Choose again*, the counts, the shift
the list adds, the button that saves) and the whole right for the well's mosaic with the choice
drawn over it, large. The two left columns are told apart by their visibility and never by a
width changed on a live column (§30.8.1). The ``done`` screen keeps its left column and shows the
same picture read only, with the band the list was saved with.
"""

from __future__ import annotations

import dataclasses
import functools
import html
import io
import logging
import math
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Final, Literal, cast

import numpy as np
import panel as pn
import useq
from PIL import Image
from pydantic import ValidationError

from smc.data import Scan, load_scan
from smc.data.draw import UNPLACED_GREY, canvas_of, outline_of
from smc.plugins.fields_edit.algorithm import FieldProblem, field_problems
from smc.plugins.fields_edit.plugin import FieldsEditPlugin, proposal_bounds
from smc.plugins.geometry import Matrix2
from smc.plugins.kept_times import RecipeTimes
from smc.plugins.nis_export.plugin import offset_for
from smc.plugins.slots import (
    NisExportResult,
    ObjectiveShiftResult,
    RouteResult,
    WallSide,
)
from smc.recipes import RECIPES, Recipe, lacks_line, timeline_summary
from smc.recipes.plate_to_nis import WALL_MARGIN_UM, done_notes
from smc.recipes.plate_to_timelapse import (
    FIND_PLATE,
    PLACE_LOST,
    PLATE_TO_TIMELAPSE,
    timelapse_companion,
    timelapse_ended_title,
    timelapse_notes,
)
from smc.recipes.times import smc_seconds, wells_answered
from smc.run import Mark, RunDocument, StageRecord, StageStatus, ordered_marks
from smc.run.document import AskText, RecipeEvent, RecipeTimeline, well_sort_key
from smc.ui.controller import PageStatus, PlatePage, PlateView, RecipeLine
from smc.ui.field_cells import (
    NO_LIVE_CELLS,
    NOT_YET,
    FieldCells,
    cell_boxes,
    cells_line,
    shown_cells,
)
from smc.ui.field_editor import (
    ACCEPT_LABEL,
    ADD_LABEL,
    BACK_LABEL,
    BUSY,
    CELLS_LABEL,
    CELLS_MODE_ON,
    CHOOSE_AGAIN_DROPS,
    CONFIRM_S,
    DEFAULT_NUDGE_UM,
    DELETE_LABEL,
    EDIT_KEYS,
    EDIT_MAP_BELOW_PX,
    EDIT_MAP_MIN_PX,
    EDIT_MAP_PX,
    END_LIVE_FIRST,
    FIELD_ACTIVITY,
    FIELD_LINE,
    FIELD_TITLE,
    FOCUS_LINE,
    LIVE_ENDED_TITLE,
    LIVE_FRAME_CLICK,
    LIVE_LABEL,
    LIVE_TITLE,
    NO_FIELDS_EDIT,
    NOT_AT_THE_FIELDS,
    NUDGE_STEPS_UM,
    OFF_FIELD,
    REDO_LABEL,
    RETAKE_LABEL,
    SAVE_LABEL,
    SHAPE_DIFFERS,
    SHIFT_STEPS,
    STATE_ADDED,
    STATE_MOVED,
    STATE_NOT_A_FIELD,
    STATE_PROPOSED,
    STEP_LABEL,
    TIME_TARGET,
    UNDO_LABEL,
    WALK_LABEL,
    FieldVisit,
    Side,
    click_delta,
    field_at,
    frame_layers,
    light_line,
    map_layers,
    nudge_delta,
    problems_line,
    time_line,
)
from smc.ui.field_editor import NEXT_LABEL as EDIT_NEXT_LABEL
from smc.ui.field_editor import PREVIOUS_LABEL as EDIT_PREVIOUS_LABEL
from smc.ui.frames import Frame, Spot
from smc.ui.guide import (
    CONDENSER_TITLE,
    NEW_PLATE_LEAVES,
    RECIPE_TIMELINE_UNKNOWN,
    SCAN_HALTED,
    SET_CONDENSER,
    CondenserFollow,
    condenser_outcome,
    files_html,
    pace_left_s,
    page_words,
    run_file_line,
    tool_title,
    well_label,
    well_under,
)
from smc.ui.image_view import (
    LIVE_MAX_SIDE_PX,
    STILL_MAX_SIDE_PX,
    ImageView,
    Overlay,
)
from smc.ui.journal import JOURNAL_TOLD, Place, unrecorded
from smc.ui.keys import KeyListener, KeyPress
from smc.ui.look import (
    ACTION_MAX_PX,
    HEADLINE_EM,
    LEAD_EM,
    MODE_LOOK,
    NEUTRAL,
    QUIET,
    RAIL_LEFT,
    RAIL_PX,
    SMALL_EM,
    STEP_EM,
    TRANSITION,
    WARNING,
)
from smc.ui.marks import (
    GOTO_POINT,
    MARK_KEYS,
    MARK_KEYS_LINE,
    MARK_RADIUS_PX,
    THUMB_PX,
    drive_end_words,
    mark_near,
    mark_standing_line,
    neighbour,
    thumbnail,
)
from smc.ui.plate_drawing import MapField, MapFlips
from smc.ui.plate_folder import (
    FOLDER_SAME,
    FOLDER_USED,
    FOLDER_USED_BARE,
    PlateFolderError,
    human_bytes,
)
from smc.ui.plate_map import WHOLE_PLATE_LABEL, PlateMap
from smc.ui.plate_page import (
    FRAME_TICK_MS,
    NO_LABEL,
    TICK_MS,
    TextPane,
    _default_step,
    _steps,
    plate_drawing,
    progress_field,
    progress_imaged,
    status_line,
)
from smc.ui.session import EngageAnswer, _file_path
from smc.ui.sheet_scroll import SheetScroll, mark_card_class
from smc.ui.shift_overlay import (
    SHIFT_APPLIED,
    SHIFT_APPLIED_NAME,
    SHIFT_EDGE_NAME,
    SHIFT_SWITCH,
    SHIFT_SWITCH_NAME,
    SHIFT_ZOOM_HINT,
    EdgeChoice,
    default_edge,
    draw_edge,
    edge_choices,
    legend_of,
)
from smc.ui.tool import (
    BENCH_LINK,
    CHOICE_NOT_USABLE,
    CONNECT_ACTIVITY,
    CONNECTING,
    EDIT_CARD,
    EDIT_CARD_CELLS,
    ENDING_LIVE,
    LABEL_BEGIN,
    LABEL_CONNECT,
    LABEL_END_LIVE,
    LABEL_NEW_PLATE,
    LABEL_PLATE_ON,
    LABEL_SAVE_LIST,
    LIVE_ACTIVITY,
    MODE_WORDS,
    OPEN_THE_BENCH,
    RECIPE_LABEL,
    TAB_TITLES,
    RailPart,
    RequestCard,
    ToolMode,
    ToolScreen,
    ToolState,
    halted_card,
    lacks_card,
    progress_words,
    rail_parts,
    rail_time,
    rail_words,
    request_card,
    short_folder,
    still_line,
    time_left,
    tool_mode,
    tool_state,
    turn_id,
    xy_arrows,
)
from smc.ui.turn import TurnNotice
from smc.ui.well_choice import (
    BAND_COLOUR,
    BAND_STEP_UM,
    CELL_COLOUR,
    CHOICE_KEYS_LINE,
    CHOICE_LAYERS,
    FIELD_COLOUR,
    MAX_BAND_UM,
    ROUTE_COLOUR,
    WELL_KEYS,
    WellChoice,
    band_of,
    band_rings,
    choice_counts,
    well_choice,
)
from smc.ui.well_mosaic import (
    MOSAIC_MAX_PX,
    WellMosaics,
    WellPicture,
    drawn_grey,
    drawn_point,
    frame_tilt_deg,
    missing_boxes,
    picture_point,
    read_field,
    words_of,
)

__all__ = [
    "ARROW_STEPS_UM",
    "ARROW_STEP_NAME",
    "BAND_INPUT_NAME",
    "BAND_LABEL",
    "BENCH_URL",
    "CHOICE_LAYERS_NAME",
    "CHOICE_LEFT_PX",
    "CHOICE_WELL_NAME",
    "CHOOSE_AGAIN_LABEL",
    "CHOOSE_AGAIN_NAME",
    "DRIVE_LABEL",
    "DRIVE_ON",
    "EDIT_BUTTON_PX",
    "EDIT_MAP_NAME",
    "EDIT_NAME",
    "FIRST_MARK",
    "FOCUS_AGAIN_LABEL",
    "FOCUS_AGAIN_NAME",
    "LAST_MARK",
    "MARK_UNTICKED_COLOUR",
    "MOSAIC_TITLE",
    "NEXT_NAME",
    "PREVIOUS_NAME",
    "RIGHT_VIEWS",
    "SHEET_BOX_NAME",
    "SHEET_NAME",
    "SHEET_STYLES",
    "TICKED_LINE",
    "WALK_BUTTON_NAME",
    "ToolView",
    "build",
    "shows_focus_again",
    "shows_the_arrows",
    "shows_the_hint",
    "shows_the_lock",
]

log = logging.getLogger(__name__)

#: Where the expert's bench is served (D3), opened in a new tab so that the tool's page is kept.
BENCH_URL = "/bench"

#: The sizes of m5 §30.8 D14 as §30.9 D24 and D28 amend them: the large map of the plate
#: screen; on the focus and going screens the whole plate and the zoom on one well side by
#: side in the left half, each half of it wide and ``PLATE_MAP_PX`` and ``WELL_MAP_PX`` high
#: (one above the other, 240 and 300 px, they ended 15 px under an 800 px window and 195 under the
#: stand's 620 px one: ``/ui-check``, #859); the image's box in the right half,
#: ``calc(100vh - FRAME_BELOW_PX)`` high and never below ``FRAME_MIN_PX``. ``FRAME_BELOW_PX``
#: is the one constant to change when the header grows: it is what the header row and the
#: image's bar (82 px at the top) and the Z row (46 px) take of the window, measured on the page
#: at 1280 x 800 and 1280 x 620 (#911), and one more line of the strip.
#:
#: The request card (m5 §30.15 D99, D107, #1042) took 142 px of the 620 where the one-line
#: question took 49, and the maps ended 50 px under the stand's window (``/ui-check``'s
#: ``tool-focus-short``: 395 to 665) and 72 under it with the condenser's line. The maps fall
#: from 270 to 205 px, the pane margins of the card from 5 to 2 px (``CARD_LINE_MARGIN``), and
#: the plate screen's map from 440 to 330 px: the plate card has four steps and a why, and the
#: map must still end above the window's 800 px with the folder row's red line two lines long
#: (measured: the map started at 462 and ended at 902). A card that does not fit at these
#: sizes is a plan deviation, never a smaller font.
BIG_MAP_PX = 330
PLATE_MAP_PX = 205
WELL_MAP_PX = 205
FRAME_BELOW_PX = 150
FRAME_MIN_PX = 360
#: The shift view's three lines under the picture (the legend, the zoom hint and the edge's
#: words, two lines each but the hint) end 46 px under the window, at 1280 x 800 and at the
#: stand's 1280 x 620, with the fields' room (measured by ``/ui-check``'s ``tool-shift`` and
#: ``tool-shift-620``, #1056, m5 §37 D9): the box is this much shorter while the view is on,
#: and the fields' view keeps ``FRAME_BELOW_PX`` alone. A picture of the shift is square and
#: the frame wide, so what the box gives up is the frame's empty sides and a few rows.
SHIFT_ROOM_BELOW_PX = 60
#: What the left column holds above the maps on the focus screen, the tallest, at the stand's
#: window width (measured, #911): the header row 46, the button 48 + 10, a two-line focus line
#: 34 + 10 and the *Whole plate* row 31 + 10 make 189, and 7 px of room: ``LEFT_ABOVE_NO_CARD_PX``.
#: The request card (``REQUEST_CARD_PX``, measured at ``tool-focus-short``: its panel's box,
#: the headline 1.3em, two steps, the press and a why line, each with the 2 px margin of
#: ``CARD_LINE_MARGIN`` and the panel's 4 px of padding) replaces the one-line question; and
#: the condenser's row, 31 with its 10 margin, and its outcome line, two lines of 34 and a
#: margin (a dry run's 150 characters), which ``CONDENSER_ROW_PX`` adds (m5 §31.1, measured at
#: 1280 x 800 and 1280 x 620), and the one line ``Files: <folder>`` (short: the folder's last
#: two parts) that ``FILES_LINE_PX`` adds (m5 §33 D3, #950: the line took 10 px of the 31, and
#: a folder whose two parts are long wraps it to a second line, which the rest of the room
#: takes). With the maps it must fit the stand's window, which a test pins; ``/ui-check``
#: reads the real boxes (``tool-focus-condenser``: the maps start where the constant says,
#: less the outcome line a dry run's short sentence does not need).
CONDENSER_ROW_PX = 85
FILES_LINE_PX = 16
LEFT_ABOVE_NO_CARD_PX = 196
REQUEST_CARD_PX = 118
LEFT_ABOVE_MAPS_PX = (
    LEFT_ABOVE_NO_CARD_PX + REQUEST_CARD_PX + CONDENSER_ROW_PX + FILES_LINE_PX
)
#: The window of the stand PC: a 1280 x 800 window gave a page 620 high (m5 §17.2 D12).
SHORT_WINDOW_PX = 620
#: What the warning line takes above the two halves while it says something (#1169): a line of
#: the page's font and the pane's margins around it, 27.1 px for one line, measured on the page.
#: ``FRAME_BELOW_PX`` does not count it, since the page mostly says nothing; the frame gives it up
#: while it does (``warning_room_px``). The server has no measure of the browser's wrapping, so a
#: line longer than ``WARNING_CHARS_PER_LINE`` counts as two, three and so on: the stand's window
#: is 1280 px wide, and a count one line too high only makes the frame 17 px smaller.
WARNING_LINE_PX = 17
WARNING_MARGIN_PX = 10
WARNING_CHARS_PER_LINE = 150

#: The maps' figure names, by which ``/ui-check`` finds the one it taps (D22).
BIG_MAP_NAME = "smc-tool-big-map"
PLATE_MAP_NAME = "smc-tool-plate"
WELL_MAP_NAME = "smc-tool-well"

#: The Z buttons, in µm: the operator focuses by eye with them (the drive bar's steps).
JOG_STEPS_UM = (10, 1, -1, -10)
#: The XY arrows' steps, in µm, and the one chosen at first (timelapse §4.5 D62): 5 mm crosses a
#: 24-well plate's well in four presses, 100 um centres one. None above ``[safety] max_jog_um``.
ARROW_STEPS_UM = (100.0, 1000.0, 5000.0)
ARROW_STEP_FIRST_UM = 1000.0
#: The class name by which ``/ui-check`` and the tests find the step's select.
ARROW_STEP_NAME = "smc-tool-arrow-step"
#: The title of the ended screen when the plate's place is lost (D60); ``PLACE_LOST`` is under it.
PLACE_LOST_TITLE: Final = "The plate's place is not known any more"

#: What the lines say where the recipe's own words do not reach (the plate screen's card, when
#: no question waits, is ``smc.ui.tool.CHOOSE_AND_CLICK``).
NO_WELLS_YET = "Click the wells to scan on the map, then go on."
#: The list's first entry while nothing named the plate, and the line of a press that finds it so.
CHOOSE_THE_PLATE = "Choose the plate"
PLATE_NOT_NAMED = "Choose the plate in the list first: nothing has named it yet."
#: A press or a lock drawn for a question that is no longer the one that waits (FM-169).
QUESTION_CHANGED = (
    "The question changed while this page was open: read the screen again."
)
#: The second button at another well's plane question, and its CSS name (m5 §30.13.8 D89).
FOCUS_AGAIN_NAME = "smc-tool-focus-again"
FOCUS_AGAIN_LABEL = "Focus {first} again"
#: A *Save* drawn for a choice that another tab replaced: nothing is written (m5 §34 D1).
CHOICE_CHANGED = (
    "The choice of the fields changed while this page was open: read the screen again."
)
NO_FRAME_YET = "Press Live to see the cells"
#: The image's title on the going screen until the stand takes a frame (D15).
GOING_NO_FRAME = "The frames appear here as the stand takes them"
#: How to judge a focus on the frame (#885, D20): under the button on the focus screen only.
FOCUS_HINT = (
    "Enlarge fills the window: turn the mouse wheel over the cells until single pixels "
    "show, focus with the Z buttons under the frame, then Reduce and go on."
)
DONE_FALLBACK = "The recipe is done."
#: The choice of recipe on the plate screen (timelapse D35): a select of the recipes' titles while
#: the run document holds no timeline, the line that says which one it follows after. The class
#: name is how ``/ui-check`` finds the select.
RECIPE_LINE: Final = "Recipe: {title}"
RECIPE_SELECT_NAME = "smc-tool-recipe"
#: The width of the recipe select, and of the line that takes its place once the first stamp
#: fixes the recipe (m5 §38 D3.2).
RECIPE_SELECT_PX = 300
#: The done screen's link to the time-lapse's root companion (timelapse D33).
COMPANION_LABEL: Final = "Time-lapse companion (for Fiji)"
DONE_DRY_RUN = "A dry run ends after the focus map: it takes no frame, so the rest needs the stand."

#: The plate's folder (m5 §33): the row on the plate screen, the line that says where the plate
#: is written on the others, and the done screen's list path with *Copy*.
LABEL_USE_FOLDER: Final = "Use this folder"
LABEL_COPY: Final = "Copy"
FOLDER_LABEL: Final = "Folder for this plate's files, on this PC"
FILES_LINE: Final = "Files: {folder}"
WRITTEN_TO: Final = "Written to {folder}"
#: The widgets' class names, by which ``/ui-check`` finds them (m5 §33 D13).
FOLDER_INPUT_NAME = "smc-tool-folder"
FOLDER_BUTTON_NAME = "smc-tool-use-folder"
FOLDER_LINE_NAME = "smc-tool-folder-line"
#: The light button under a refused folder's line that takes the folder the refusal suggests
#: (m5 §38 D3.3, #1072's F4): ``Use <the suggestion's last component>``.
SUGGESTION_NAME = "smc-tool-folder-suggestion"
SUGGESTION_LABEL: Final = "Use {name}"
LIST_PATH_NAME = "smc-tool-list-path"
COPY_BUTTON_NAME = "smc-tool-copy"
#: *Copy*'s code, run in the browser with the disabled input as ``path``: the clipboard's API
#: where the page is a secure context (``localhost``, measured in headless Chromium), and
#: ``execCommand`` on a hidden text area where it is not (a page served on a PC's address),
#: which was written and not run (m5 §33.1). One constant, so that a test reads both.
COPY_CODE: Final = (
    "const text = path.value;\n"
    "if (navigator.clipboard && window.isSecureContext) {\n"
    "  navigator.clipboard.writeText(text);\n"
    "} else {\n"
    "  const area = document.createElement('textarea');\n"
    "  area.value = text;\n"
    "  area.style.position = 'fixed';\n"
    "  area.style.opacity = '0';\n"
    "  document.body.appendChild(area);\n"
    "  area.select();\n"
    "  document.execCommand('copy');\n"
    "  document.body.removeChild(area);\n"
    "}\n"
)

#: The image's two views on the focus and going screens, offered once the map's scan builds
#: the wells' mosaics (m5 §30.11 D45): the frames as they come, or the well being scanned.
FRAMES_VIEW = "Frames"
WELL_VIEW = "Well"
RIGHT_VIEWS = (FRAMES_VIEW, WELL_VIEW)
#: The widgets' class names, by which ``/ui-check`` finds them (the maps' names are figures').
RIGHT_VIEW_NAME = "smc-tool-right-view"
MOSAIC_WELL_NAME = "smc-tool-mosaic-well"
MOSAIC_BACK_NAME = "smc-tool-mosaic-back"
MOSAIC_BACK_LABEL = "Back to the well"
#: The condenser's select, by which ``/ui-check`` finds it (m5 §31 D12).
CONDENSER_SELECT_NAME = "smc-tool-condenser"
#: The warning line, by which ``/ui-check`` reads that no line of trouble is up (m5 §45 D3).
WARNING_LINE_NAME = "smc-tool-warning"
#: The fixed width of the condenser row's text: ``_prose`` stretches to the width, and a stretched
#: text pushed the select to the far end of the row (the prototype of m5 §31.1).
CONDENSER_LABEL_PX = 90
CONDENSER_SELECT_PX = 150
#: The well's title (D45): how many of its planned fields are on it, while it is imaged and once
#: it is finished; a finished well says how many are missing, and whether the red boxes show them.
MOSAIC_TITLE = "{well}: {placed} of {planned} fields"
MOSAIC_IMAGING_TITLE = "{well} (imaging): {placed} of {planned} fields"
MOSAIC_MISSING = "{count} missing"
MOSAIC_MISSING_OUTLINED = "{count} missing, outlined in red"
MOSAIC_CLICK_HINT = "click a field to open its frame"
#: What the marks screen's title says instead: a click there marks an object or takes a mark
#: off, never opens a frame (m5 §45 D7).
MOSAIC_MARK_HINT = "click to add an object, click a circle to remove it"
#: The note under the title for a camera that sits off the stage's axes (#1048): the frames are
#: turned back by its matrix, so the tiles' edges are tilted and the picture is right. From half a
#: degree, which is 13 µm across a 1412 px frame at 1.1 µm (a staircase of two canvas pixels at
#: the 10x). A one-line title holds about 90 characters at 545 px, so the sentence has a line of
#: its own (``ImageView.show``'s ``note``).
MOSAIC_TILT_NOTE_FROM_DEG = 0.5
MOSAIC_TILTED = "Camera {deg:.1f}° off the stage's axes: each frame is turned back, so its edges tilt"
#: The image's title in *Well* before the first frame of the well arrived.
MOSAIC_NO_PICTURE = "The well appears when its first frame arrives"
#: A click's answers (D43): the field's frame whole, or why nothing changed.
MOSAIC_FIELD_TITLE = (
    "{name} at full resolution: {width} x {height} {dtype}; Back to the well returns"
)
MOSAIC_NO_FIELD = "no field under the click"

#: The marks screen (timelapse D27, D49): the Drive toggle, what a tap off every mark says
#: while Drive is armed, and the colour of a mark's circle on the mosaic (light on the mosaic's
#: greys), cyan for an object to image and amber (D53) for one that is not ticked.
DRIVE_LABEL = "Drive (a click on a mark moves the stage there)"
DRIVE_ON = "Drive is on: click a mark to go to it"
GOING_TO_MARK = "Going to {name}"
#: How the session's refusal of a change of the marks ends (``StandSession._write_marks``):
#: words that promise an end, which the marks screen's line drops once nothing runs (D69).
_MARK_WHEN_IT_ENDS: Final = ": mark when it ends"
MARK_SPOT_COLOUR = "#00c8ff"
MARK_UNTICKED_COLOUR = "#ffb000"
#: The visits (D52): what an end of the list says (*Previous* and *Next* do not wrap). Their
#: labels are the field editor's, which name the keys (timelapse §4.6 D65); the status line's
#: other words are ``smc.ui.marks``'.
FIRST_MARK = "{name} is the first one"
LAST_MARK = "{name} is the last one"
#: The sheet of cards in the left column (D53, §4.6 D64): the line over it, a card's checkbox
#: and button, and what a card says when its well has no picture. The classes are what
#: ``/ui-check`` finds.
TICKED_LINE = "{k} of {n} ticked: the time-lapse images them in this order"
CARD_TICK = "{name}: image it"
CARD_GO = "Go to {name}"
CARD_NO_PICTURE = "no picture of {well}"
PREVIOUS_NAME = "smc-tool-previous"
NEXT_NAME = "smc-tool-next"
SHEET_NAME = "smc-tool-sheet"
#: The sheet's scrolling box, which ``SheetScroll`` finds (timelapse §4.8 D80).
SHEET_BOX_NAME = "smc-tool-sheet-box"
CARD_NAME = "smc-card"
CURRENT_CARD_NAME = "smc-current"
#: The cards' width is the thumbnail's and a margin.
CARD_WIDTH_PX = THUMB_PX + 30
#: The sheet scrolls on its own, so that forty-eight cards do not push the page down (D53), and
#: takes what the window leaves under the marks screen's controls, 250 px at least (timelapse
#: §4.6 D64). Set whole and never changed (FM-161, FM-337). Panel's ``max_height`` with
#: ``scroll`` bounds nothing: it resolves to ``min(300px, 100%)`` (measured: 2150 px of 48
#: cards), so the bound is in the style.
SHEET_STYLES: Final = {
    "max-height": "max(250px, calc(100vh - 380px))",
    "overflow-y": "auto",
}

#: The choice screen (m5 §34, #947). The left column is ``CHOICE_LEFT_PX`` wide, a column of its
#: own shown in place of the screens' (§34.2 D9): the right half takes the rest of the window.
CHOICE_LEFT_PX = 360
#: The editor's eight buttons stand in two rows of four in that column (m5 §39 D1): each this wide,
#: with a margin of 2 px and, inside, a side padding of 2 px (Panel's 12 px of each side made the
#: widest label, ``Take again (T)``, 101 px). Four and their margins are the column's width, so
#: the width is fixed: a stretched one ran to x 366 of 360 and overlapped two buttons.
EDIT_BUTTON_PX = 86
_EDIT_BUTTON_SHEET = ".bk-btn { padding-left: 2px; padding-right: 2px; }"
#: The widgets' class names, by which ``/ui-check`` finds them.
BAND_INPUT_NAME = "smc-tool-band"
CHOOSE_AGAIN_NAME = "smc-tool-choose-again"
CHOICE_WELL_NAME = "smc-tool-choice-well"
CHOICE_LAYERS_NAME = "smc-tool-choice-layers"
#: The field editor's classes (m5 §36): *Look at the fields at the 40x* and its buttons.
WALK_BUTTON_NAME = "smc-tool-walk"
EDIT_NAME = "smc-tool-edit"
#: The editor's actions that edit the field: refused while the clicks are the cells' (m5 §41 D4).
_FIELD_EDIT_ACTIONS: Final = frozenset(
    {"delete", "add", "left", "right", "up", "down", "undo", "redo"}
)
#: The editor's well picture is an ``ImageView`` too, whose figure is named ``IMAGE_FIGURE_NAME``
#: by default: two models of one name make BokehJS's ``get_model_by_name`` throw, and
#: ``/ui-check`` reads the image by that name on every screen of the tool. It gets its own.
EDIT_MAP_NAME = "smc-tool-edit-map"
#: The plugin whose ``route`` record is the list made of the proposal (m5 §36.2 D2).
FIELDS_EDIT = FieldsEditPlugin.name
#: The texts, ASCII (FM-20), ``um`` for micrometres as the folder's lines write them.
BAND_LABEL = "Band left out along the wall (um)"
CHOOSE_AGAIN_LABEL = "Choose again"
#: The band in use, read from the latest ``route`` record (D3): the stand's own value says where it
#: was measured, any other says it was changed.
BAND_IN_USE_MEASURED = (
    "In use: {band:g} um, measured on the Ti2-E's 10x frames of 2026-11-24"
)
BAND_IN_USE_CHANGED = "In use: {band:g} um, changed from the stand's {stand:g} um"
#: Why *Choose again* waits when nothing runs: the typed band is the one in use.
BAND_SAME = "Type another band first: this one is in use."
BAND_NOT_TYPED = "Type the band first, a number of um."
#: A choice being made (D5): the selector reports nothing until it returns, so the line says the
#: time so far and the last choice's, and not a bar it cannot fill.
CHOOSING = (
    "Choosing the fields again with a band of {band:g} um: {elapsed} so far; the last "
    "choice took {last}. STOP ends it once the selector has read the wells."
)
CHOOSING_FIRST = (
    "Choosing the fields again with a band of {band:g} um: {elapsed} so far. STOP ends "
    "it once the selector has read the wells."
)
#: The counts over every well (D6) and one well's option of the select: a plural is said as
#: one (``1 field``), and a well with no stop says so.
CHOICE_COUNTS = "At {band:g} um: {fields} holding {objects} in {wells}"
WELL_OPTION = "{well}: {fields}, {objects}"
WELL_NO_FIELD = "{well}: no field"
#: The picture's title (D5, D7): the choice drawn, the same while a new one is made, or the band
#: alone when the last choice did not end done.
CHOICE_TITLE = "{well}: the choice at {band:g} um"
CHOICE_TITLE_AGAIN = "{well}: the choice at {band:g} um, being made again at {new:g} um"
CHOICE_TITLE_FIRST = "{well}: the fields are being chosen at {new:g} um"
CHOICE_TITLE_NONE = "{well}: no field is chosen at {band:g} um"
NO_MOSAIC = (
    "{well}: no mosaic of this well was kept; the fields are drawn on its outline"
)
#: A scan the document cannot load draws no picture: the title says why, in the loader's words.
CHOICE_NOT_DRAWN = "{well}: the choice cannot be drawn: {why}"
LAYERS_LEGEND = (
    "orange: the band left out; cyan: the objects found; green: the {scan} fields; "
    "yellow: the route and its order"
)
#: Which shift the list adds (D8), from ``nis_export``'s own rule: the fields are chosen in the
#: map objective's frame. The left column is the same in both views of the choice (m5 §37 D1), so
#: neither line names what only one of them draws: the shift view draws no cell and no field.
SHIFT_ADDED = (
    "The fields are chosen on the {map} frames; the list adds the shift measured on this plate, "
    "({dx:+.1f}, {dy:+.1f}) um, so that {scan} images the same places."
)
SHIFT_NOT_ADDED = (
    "The fields are chosen on the {map} frames; the list adds no shift: {line}. In "
    "NIS-Elements the cells may lie off the centre of their fields."
)
ZOOM_HINT = "Wheel: zoom in to the mosaic's own pixels ({um:.1f} um each); Enlarge: the whole window"
#: The done screen's line (D10): the band the list was saved with, and when it is not the stand's.
BAND_SAVED = "The list was saved with a band of {band:g} um{changed}"
BAND_SAVED_CHANGED = ", changed from the stand's {stand:g} um"
#: The picture of the screens that have no map's name for the objective (a profile that names none).
NO_OBJECTIVE_NAME = "the scan objective"

#: A line wraps at the window's width, with an unbroken path folded too (the bench's rule).
_WRAP_STYLES = {"white-space": "pre-wrap", "overflow-wrap": "anywhere"}
#: The same, in the page's own font and with no margin of a ``<pre>`` (a line is prose here).
_PROSE_SHEET = (
    "pre { white-space: pre-wrap; overflow-wrap: anywhere; font-family: inherit; "
    "font-size: inherit; margin: 0; }"
)

#: A failure of a handler that is not an operator's mistake, cut so that it stays a line.
_FAILURE_TEXT_CHARS = 300

_ASK_KEY_LOCK = "focus-map"
#: The questions of ``well-planes`` (m5 §30.13 D63), one per well: ``well-plane <well>``.
_ASK_PREFIX_PLANE = "well-plane "


def shows_the_lock(ask: str | None) -> bool:
    """Whether the question ``ask`` offers *Lock the autofocus* (m5 §30.13 D63).

    The focus at the map objective, where the operator locks it (``focus-map``), and each
    well's plane, where a focus by hand or a knob turned needs the lock first: the Z buttons
    move a drive the relock undoes (#839). At every other question the autofocus is not the
    operator's to lock.
    """
    return ask == _ASK_KEY_LOCK or (ask or "").startswith(_ASK_PREFIX_PLANE)


def shows_the_hint(ask: str | None) -> bool:
    """Whether the focus screen says how to focus with the Z buttons at the question ``ask`` (m5 §30.15 D106).

    Where the card says to focus with Live and the Z buttons (``focus-map``, ``focus-scan``,
    the version 6 question of a left-out well) the hint says how to judge it. At a
    ``well-plane <well>`` question the autofocus is locked and the card says to turn the knob
    (§30.13 D63): the Z buttons move a drive the relock undoes (#839), so a hint that tells to
    focus with them would contradict the card. At ``find-plate`` nothing is focused: the card
    says to bring a well under the objective (timelapse §4.5 D58).
    """
    return ask != FIND_PLATE and not (ask or "").startswith(_ASK_PREFIX_PLANE)


def shows_the_arrows(ask: str | None) -> bool:
    """Whether the question ``ask`` offers the XY arrows (timelapse §4.5 D62): ``find-plate`` only.

    Everywhere else the recipe drives XY, and a stage moved by hand would be focused or
    marked where nothing expects it.
    """
    return ask == FIND_PLATE


def shows_focus_again(ask: str | None, first: str | None) -> bool:
    """Whether the question ``ask`` offers *Focus {first} again* (m5 §30.13.8 D89).

    Another well's plane only: what may be wrong there is the first well's focus, the
    reference every other well is measured from (Ti2-E 2026-12-15, F11), and the button is
    the way back to it. At the first well's own question going back is going on, and at
    every other question there is no reference to take again.
    """
    if first is None or not (ask or "").startswith(_ASK_PREFIX_PLANE):
        return False
    return (ask or "")[len(_ASK_PREFIX_PLANE) :] != first


#: What ``_mosaic_drawn`` holds once the well's words (no picture yet) are on the image.
_NO_WELL = (0, "", 0, False)


def _link(text: str) -> str:
    """The link to the bench, in a new tab: a constant and the text it says, escaped."""
    return (
        f'<a href="{BENCH_URL}" target="_blank" rel="noopener">{html.escape(text)}</a>'
    )


def _prose(text: str = "", **kwargs: Any) -> TextPane:
    """A line in the page's font, as words: the bench's escaping ``TextPane`` with the ``<pre>``'s monospace taken off (FM-139, FM-271).

    A line the stand or a tool wrote may hold ``<``, ``&`` or a TeX delimiter: a ``TextPane``
    sends it as the characters it holds on every Panel, and no Markdown is read in it (a
    ``1.`` or a ``#`` at its start stays itself). Only the family is the page's own: the
    ``<pre>`` of Panel's ``Str`` is monospace by the browser's default.
    """
    styles = {**_WRAP_STYLES, **kwargs.pop("styles", {})}
    kwargs.setdefault("sizing_mode", "stretch_width")
    return TextPane(
        text,
        styles=styles,
        stylesheets=[_PROSE_SHEET],
        **kwargs,
    )


def _say(pane: TextPane, text: str) -> None:
    """Put ``text`` on a line made by ``_prose``, as words, and take no height while it is empty."""
    pane.object = text
    pane.visible = bool(text)


def warning_room_px(text: str) -> int:
    """The pixels the warning line takes above the two halves while it says ``text``, ``0`` for none (#1169).

    The line keeps the text's own breaks (a ``<pre>``'s ``pre-wrap``: a connect's diagnosis is
    several lines) and wraps the long ones, so both are counted.
    """
    if not text:
        return 0
    lines = sum(
        max(1, math.ceil(len(line) / WARNING_CHARS_PER_LINE))
        for line in text.split("\n")
    )
    return lines * WARNING_LINE_PX + WARNING_MARGIN_PX


def _set_options(select: Any, options: tuple[tuple[str, str], ...]) -> None:
    """Write a select's ``(label, value)`` options so that the browser gets them whatever changed.

    Param takes a dict whose keys only changed places for no change, so Panel would send
    nothing and the browser would keep the old order (timelapse §4.6 D70: the marks screen's
    plate order over the scan's), while ``N`` and ``P`` walk the server's (FM-161, FM-384). That
    is the one change the watchers miss, so the trigger is for it alone: on an empty
    ``options`` a trigger recurses in a widget that a document holds, which is every widget of
    a served page (m5 §45 D3, FM-400).
    """
    offered = dict(options)
    reordered = bool(offered) and select.options == offered
    select.options = offered
    if reordered:
        select.param.trigger("options")


#: The CSS name of the header row, which ``/ui-check`` reads the height of (``header row:``): a
#: pixel more there moves every screen down, and only its map's ``NO`` said so (#1179).
HEADER_ROW_NAME = "smc-tool-header"
#: The chip's CSS name and its width (the longest words, ``smc is waiting for you``, at 1em bold),
#: and the name of the two panels that say the request or the work.
MODE_CHIP_NAME = "smc-tool-mode"
MODE_CHIP_PX = 210
STATE_PANEL_NAME = "smc-tool-state-panel"
#: The rail's CSS name (m5 §38 D2), and the class of the element inside it that holds its words,
#: which ``/ui-check`` reads as ``rail:`` (a host's own text is empty: the words are in its shadow root).
RAIL_NAME = "smc-tool-rail"
RAIL_WORDS_NAME = "smc-tool-rail-words"
#: The class of the time on the rail's bar line (m5 §40 D4), which ``/ui-check`` reads as
#: ``rail time:``; the done screen draws none.
RAIL_TIME_NAME = "smc-tool-rail-time"
#: What the element's ``title`` says of the time: what was timed, when, and what is not in it.
RAIL_TIME_TITLE = (
    "smc's own work, as timed in the run of {date} on this stand. "
    "The time you take is not in it."
)
#: The margin of each line of the card and of the working panel, ``(vertical, horizontal)`` px.
CARD_LINE_MARGIN = (2, 10)


def _rail_styles() -> dict[str, str]:
    """The rail's whole ``styles`` dict: the same keys at every draw (FM-161)."""
    return {"overflow": "hidden", "color": NEUTRAL}


def _rail_html(
    words: str,
    parts: Sequence[RailPart],
    current: str,
    time_words: str = "",
    time_title: str = "",
) -> str:
    """The rail's markup: its words on one line, whole in the element's ``title`` where the ellipsis cuts them, and under them one segment for each step (m5 §38 D2), with the time left to the right of the bar (m5 §40 D4).

    A done step is drawn in the done colour, the current one in ``current`` (the chip's colour),
    and a step not reached in ``RAIL_LEFT``. The words are escaped, never markup (FM-139): a
    recipe's step title is a recipe author's text. Every style is written out at every draw, so
    that a segment that goes from ``now`` to ``done`` changes its colour with ``TRANSITION``.
    No ``time_words`` (the done screen) draws no element for them, and the bar has the line.
    """
    colours = {"done": MODE_LOOK["done"][0], "now": current, "left": RAIL_LEFT}
    segments = "".join(
        '<span style="flex: 1 1 0; height: 6px; border-radius: 2px; '
        f'background-color: {colours[part]}; transition: {TRANSITION};"></span>'
        for part in parts
    )
    titled = f' title="{html.escape(time_title)}"' if time_title else ""
    left = (
        f'<span class="{RAIL_TIME_NAME}"{titled} style="font-size: {SMALL_EM}; '
        f'color: {QUIET}; white-space: nowrap;">{html.escape(time_words)}</span>'
        if time_words
        else ""
    )
    return (
        f'<div class="{RAIL_WORDS_NAME}" title="{html.escape(words)}" '
        f'style="font-size: {LEAD_EM}; white-space: nowrap; overflow: hidden; '
        f'text-overflow: ellipsis;">{html.escape(words)}</div>'
        # 1 px, not 3: the time's text is taller than the bar, and at 3 px the rail pushed the
        # header row from 41.1 to 42.1 px, so every screen moved down (m5 §40.1).
        '<div style="display: flex; gap: 8px; align-items: center; margin-top: 1px;">'
        f'<div style="display: flex; gap: 2px; flex: 1 1 0; min-width: 0;">{segments}'
        f"</div>{left}</div>"
    )


def _chip_styles(mode: ToolMode) -> dict[str, str]:
    """The chip's whole ``styles`` dict for ``mode``: every key, at every draw (FM-161)."""
    colour, text, _tint = MODE_LOOK[mode]
    return {
        **_WRAP_STYLES,
        "background": colour,
        "color": text,
        "font-weight": "bold",
        "text-align": "center",
        "padding": "6px 10px",
        "border-radius": "14px",
        "transition": TRANSITION,
    }


def _panel_styles(mode: ToolMode | None) -> dict[str, str]:
    """A panel's border and tint for ``mode``, or none for ``None``; the same keys either way (FM-161).

    A browser keeps an inline key that a changed dict dropped, so a panel that went from the
    request's tint to nothing would keep the tint: the neutral look says each key out.
    """
    if mode is None:
        return {
            "border-left": "6px solid transparent",
            "background": "transparent",
            "padding": "0px",
            "border-radius": "0px",
            "transition": TRANSITION,
        }
    colour, _text, tint = MODE_LOOK[mode]
    return {
        "border-left": f"6px solid {colour}",
        "background": tint,
        "padding": "4px 10px",
        "border-radius": "4px",
        "transition": TRANSITION,
    }


class _StatePanel:
    """The request card and the working panel: one widget, drawn two ways (m5 §30.15 D99, D103).

    The card is the question that waits as the operator reads it: the headline, the steps
    numbered, the closing press of the one button, and why. The working panel is the recipe's
    line while it runs, whether the stand moves, and a bar with the progress and the time it
    has run. A Panel object is in one place only (FM-174), so the left column and the choice
    screen's column each have an instance. Every line is a ``TextPane`` (FM-139), and every
    ``styles`` dict is written whole at every draw, never patched (FM-161).
    """

    def __init__(self) -> None:
        # Panel's default margin of a pane is 5 px a side above and below: four panes of a card
        # then take 40 px of nothing, which the stand's 620 px window cannot spare (§30.15 D107).
        self.headline = _prose(margin=CARD_LINE_MARGIN)
        self.steps = _prose(margin=CARD_LINE_MARGIN)
        self.press = _prose(margin=CARD_LINE_MARGIN)
        self.why = _prose(margin=CARD_LINE_MARGIN)
        self.still = _prose(margin=CARD_LINE_MARGIN)
        self.bar = pn.indicators.Progress(
            value=-1,
            active=True,
            bar_color="primary",
            sizing_mode="stretch_width",
            height=12,
            margin=(4, 10),
            visible=False,
        )
        self.words = _prose(margin=CARD_LINE_MARGIN)
        self.panel = pn.Column(
            self.headline,
            self.steps,
            self.press,
            self.why,
            self.still,
            self.bar,
            self.words,
            sizing_mode="stretch_width",
            visible=False,
            css_classes=[STATE_PANEL_NAME],
            styles=_panel_styles(None),
        )

    def show_card(self, card: RequestCard) -> None:
        """Draw ``card``: the steps numbered from 1 and the press numbered after them."""
        self.panel.styles = _panel_styles("waiting")
        self.headline.styles = {
            **_WRAP_STYLES,
            "font-size": HEADLINE_EM,
            "font-weight": "bold",
        }
        self.steps.styles = {**_WRAP_STYLES, "font-size": STEP_EM}
        self.press.styles = {
            **_WRAP_STYLES,
            "font-size": STEP_EM,
            "font-weight": "bold",
        }
        self.why.styles = {**_WRAP_STYLES, "font-size": SMALL_EM, "color": QUIET}
        _say(self.headline, card.headline)
        _say(
            self.steps,
            "\n".join(f"{n}. {step}" for n, step in enumerate(card.steps, 1)),
        )
        _say(self.press, f"{len(card.steps) + 1}. {card.press}" if card.press else "")
        _say(self.why, card.why)
        self._no_work()
        self.panel.visible = True

    def show_work(
        self, headline: str, still: str, percent: int | None, words: str
    ) -> None:
        """Draw the working panel: ``percent`` of the bar, ``None`` for one that cannot say how far (an indeterminate bar)."""
        self.panel.styles = _panel_styles("working")
        self.headline.styles = {
            **_WRAP_STYLES,
            "font-size": LEAD_EM,
            "font-weight": "normal",
        }
        self.still.styles = {**_WRAP_STYLES, "font-weight": "bold"}
        self.words.styles = {**_WRAP_STYLES, "color": QUIET}
        _say(self.headline, headline)
        for card_line in (self.steps, self.press, self.why):
            _say(card_line, "")
        _say(self.still, still)
        self.bar.value = -1 if percent is None else max(0, min(100, percent))
        self.bar.active = True
        self.bar.visible = True
        _say(self.words, words)
        self.panel.visible = True

    def hide(self) -> None:
        """Draw nothing: the screen has no request and nothing running."""
        self.panel.styles = _panel_styles(None)
        for line in (
            self.headline,
            self.steps,
            self.press,
            self.why,
            self.still,
            self.words,
        ):
            _say(line, "")
        self.bar.visible = False
        self.panel.visible = False

    def _no_work(self) -> None:
        """The working panel's lines are not the card's: they say nothing while a card is drawn."""
        _say(self.still, "")
        _say(self.words, "")
        self.bar.visible = False


def _unreadable_line(reason: str) -> str:
    """Why the run document could not be read, on one line: the words of the note under the button and of a press that is refused for it."""
    return " ".join(f"run document: {reason}".split())


def _without_the_step_count(recipe: RecipeLine) -> str:
    """The recipe's line as the going panel says it: its ``Step k of n, `` taken off, the step's title and the detail kept.

    The rail says where the recipe is (m5 §38 D2); the line saying it again was the going
    screen's alone. A line that does not start with the prefix (a recipe of a third party) is
    said whole.
    """
    return recipe.text.removeprefix(f"Step {recipe.step} of {recipe.steps}, ")


def _sentence(recipe: RecipeLine | None, fallback: str) -> str:
    """The recipe's last line as a sentence: its ``Step n of m, title:`` prefix taken off (it means nothing at the end), the first letter capital.

    ``fallback`` is said when the page holds no line, or the line has nothing but the prefix.
    """
    if recipe is None:
        return fallback
    text = recipe.text.removeprefix(
        f"Step {recipe.step} of {recipe.steps}, {recipe.title}: "
    )
    if not text:
        return fallback
    sentence = text[:1].upper() + text[1:]
    # The recipe's lines have no final stop: this is a finished screen's sentence (§30.9 D26).
    return sentence if sentence.endswith((".", "!", "?")) else sentence + "."


def _mosaic_title(picture: WellPicture, *, marks: bool = False) -> str:
    """The well's title: its fields on it, and, once it is finished, how many are missing and whether the red boxes show them (D41, D45).

    A well restored from a run document without its plan knows how many fields are missing and
    not where: it says the count and does not claim an outline (unknown beats guessed).
    """
    values = {
        "well": picture.well,
        "placed": picture.placed,
        "planned": picture.planned,
    }
    if picture.imaging:
        return MOSAIC_IMAGING_TITLE.format(**values)
    notes = [MOSAIC_TITLE.format(**values)]
    absent = picture.planned - picture.placed
    if absent > 0:
        notes.append(
            (MOSAIC_MISSING_OUTLINED if picture.missing else MOSAIC_MISSING).format(
                count=absent
            )
        )
    notes.append(MOSAIC_MARK_HINT if marks else MOSAIC_CLICK_HINT)
    return "; ".join(notes)


def _mosaic_note(picture: WellPicture) -> str:
    """The camera's tilt as the line under the well's title when the frames' edges lie off the stage's axes by half a degree or more, else ``""`` (#1048).

    The picture is not changed: the note says why the tiles' edges are tilted, so that nobody
    takes the picture for wrong or the plate's turn for uncorrected. A matrix that cannot say
    (``nan``) gives no note. It is the view's second title, so a click's sentence, which goes
    on the first, leaves it where it is.
    """
    tilt = abs(frame_tilt_deg(picture.matrix_um_per_px))
    if not tilt >= MOSAIC_TILT_NOTE_FROM_DEG:
        return ""
    return MOSAIC_TILTED.format(deg=tilt)


def _pixel_um(matrix: Matrix2) -> float:
    """The camera's pixel size from its matrix (``um_per_px`` per axis, turned and mirrored): the square root of the determinant's size.

    A field's frame is read back from a file that says no pixel size, and the matrix is what the
    scan measured; a matrix that is not finite gives ``nan``, which the image view takes for
    "unknown" and draws in pixels.
    """
    (a, b), (c, d) = matrix
    return math.sqrt(abs(a * d - b * c))


def _last_event(timeline: RecipeTimeline | None) -> RecipeEvent | None:
    """The timeline's latest stamp, or ``None``."""
    return None if timeline is None or not timeline.events else timeline.events[-1]


def _last_own_event(
    timeline: RecipeTimeline | None, step: str | None
) -> RecipeEvent | None:
    """The latest stamp of the step itself (no action): how it began or ended."""
    if timeline is None or step is None:
        return None
    for event in reversed(timeline.events):
        if event.step == step and event.action is None:
            return event
    return None


def _list_path(doc: RunDocument, folder: Path) -> str:
    """The NIS list's full path, as NIS-Elements's file dialog takes it, or nothing (m5 §33 D9).

    The folder of the plate joined with the ``nis-export`` record's ``file`` (relative, as
    recorded), or that file as written when it is absolute (an ``out`` the expert typed on the
    bench). Nothing when there is no record, when it did not end ``done``, when it is a dry
    run's (no list is written) or when its result does not validate: the path of a file that
    may not be there is not offered.
    """
    record = doc.stages.get("nis-export")
    if (
        record is None
        or record.status is not StageStatus.done
        or record.dry_run
        or record.result is None
    ):
        return ""
    try:
        result = NisExportResult.model_validate(record.result)
    except ValidationError:
        return ""
    return _file_path(result.file, folder)


@dataclasses.dataclass(frozen=True, slots=True)
class _RouteRecord:
    """What a refresh read of the document's latest ``route`` record: how it stands, the band it was made with, and its result when it is usable (m5 §34 D3, D12).

    ``result`` is the validated ``RouteResult`` of a record that ended ``done`` and is usable
    for this stand, and ``None`` for any other (a choice stopped, failed or running, a record
    stale or made on another profile, a result this smc does not read): the layers are drawn
    from a result only (FM-125). ``key`` is what tells the layers' drawing that the record is
    another one (D12): a re-run starts and ends, and each is a new key.
    """

    status: StageStatus
    started_utc: datetime
    finished_utc: datetime | None
    band_um: float
    result: RouteResult | None
    #: The edits of the fields at the 40x the result holds (m5 §36.2 D14): their count and the
    #: last one's ``utc``, so that a list edited since a tab drew is another key.
    edits: tuple[int, datetime | None] = (0, None)

    @property
    def key(self) -> tuple[Any, ...]:
        return (self.status, self.started_utc, self.finished_utc, self.edits)

    @classmethod
    def of(
        cls, record: StageRecord, result: RouteResult | None, doc: RunDocument
    ) -> _RouteRecord:
        return cls(
            status=record.status,
            started_utc=record.started_utc,
            finished_utc=record.finished_utc,
            band_um=band_of(record.params),
            result=result,
            edits=_edits_key(doc),
        )


def _neighbour(
    route: RouteResult, visit: FieldVisit | None, *, forward: bool
) -> str | None:
    """The field after (``forward``) or before the visited one in the list's order (D9); ``None`` past an end.

    From a point off every field, or a field the list no longer holds, it is the first field
    of the visit's well, or of the list.
    """
    names = [p.name for p in route.positions]
    if not names:
        return None
    if visit is None or visit.name not in names:
        well = None if visit is None else visit.well
        in_well = [p.name for p in route.positions if p.well == well]
        return (in_well or names)[0]
    k = names.index(visit.name) + (1 if forward else -1)
    return names[k] if 0 <= k < len(names) else None


def _edits_key(doc: RunDocument) -> tuple[int, datetime | None]:
    """The edits of the fields as the choice's key holds them: how many are made, and the last one's ``utc``."""
    edits = doc.field_edits
    if edits is None or not edits.done:
        return (0, None)
    return (len(edits.done), edits.done[-1].utc)


def _route_record(doc: RunDocument) -> StageRecord | None:
    """The latest ``route`` record that is the selector's proposal: ``fields-edit``'s is the list made of it (m5 §36.2 D2)."""
    return doc.provider("route", excluding=FIELDS_EDIT)


def _count(n: int, noun: str) -> str:
    """``n`` and its noun, in the singular for one: ``1 field``, ``40 fields``."""
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _mmss(seconds: float) -> str:
    """A time as ``m:ss``: the minutes a choice takes at the Ti2-E are the unit it is told in (D5)."""
    whole = max(0, int(seconds))
    return f"{whole // 60}:{whole % 60:02d}"


def _shift_value(well: str, side: WallSide) -> str:
    """The value of the edge select's option: the well and the side, the two that name an edge of the record (m5 §37 D7)."""
    return f"{well} {side}"


def _well_option(well: str, fields: int, objects: int) -> str:
    """One well's entry of the choice's select (D6): its fields and the objects they hold, or that it has none."""
    if fields == 0:
        return WELL_NO_FIELD.format(well=well)
    return WELL_OPTION.format(
        well=well, fields=_count(fields, "field"), objects=_count(objects, "object")
    )


def _overlays_of(choice: WellChoice) -> list[Overlay]:
    """A well's layers as the image view takes them, bottom to top: the band, the objects, the fields with their order and the route (m5 §34.2 D7).

    The order numbers are drawn in the route's colour over the fields' outlines, as the
    legend says; the layers' names are the toggles' (``CHOICE_LAYERS``).
    """
    return [
        Overlay("Band", "ring", BAND_COLOUR, (choice.band_outer, choice.band_inner)),
        Overlay("Cells", "points", CELL_COLOUR, tuple((p,) for p in choice.cells)),
        Overlay(
            "Fields",
            "outlines",
            FIELD_COLOUR,
            choice.fields,
            texts=tuple(str(n) for n in choice.orders),
            text_colour=ROUTE_COLOUR,
        ),
        Overlay("Route", "path", ROUTE_COLOUR, (choice.route,)),
    ]


class ToolView:
    """One browser session's view of the operator's tool over the server's one page (D2).

    It holds view state only: the page is the server's and a tab that closes ends nothing
    (FM-146), a second view draws what the first changed (FM-151), and every handler reads the
    state again on the server before it acts (FM-169).
    """

    layout: Any

    def __init__(self, page: PlatePage) -> None:
        self.page = page
        #: The page's journal of the actions, taken once, so that no tick reads it (m5 §44 D5).
        self._journal = page.journal
        #: The place last told to the journal, with the plate's count it was told for.
        self._placed: tuple[int, Place] | None = None
        #: Whether the warning line said, for this plate, that the actions are not recorded.
        self._journal_said = False
        # Set here too, before the editor is built: a press's place reads it (``_place``).
        self._editing = False
        #: What this stand lacks of the recipe the tool follows, and that recipe's title, as the
        #: last ``_state_of`` read them (m5 §35 D6): the card and the ended screen's lead are
        #: drawn from them, so that a tick reads no more than the profile and the autofocus's
        #: capability (FM-145) and a card says what this tick read (FM-326).
        self._lacks: tuple[str, ...] = ()
        self._lacks_title = ""
        #: The activities that never drive the stand (m5 §30.15 D104), read once from the
        #: plugins' own ``offline`` attribute: the working panel says *the stand does not move*
        #: of these and of no other.
        self._offline = page.session.offline_tools()
        #: The clock the working panel's time is read against, UTC. The timeline's stamps are
        #: the worker's and this is the server's; a test sets it.
        self._now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
        #: When this tab first saw the stand being opened, ``None`` when it is not: the time
        #: the working panel counts for a connect (m5 §45 D5).
        self._connecting_since: datetime | None = None
        #: The run document this view's state is of: a new plate (any tab's) changes the page's,
        #: and the view forgets what it kept of the last one (``_forget_the_document``, #858).
        self._run_doc = page.run_doc
        #: What the last refresh read; the tick draws from them and re-reads them on an event.
        self.state: ToolState | None = None
        self._status: PageStatus | None = None
        self._timeline: RecipeTimeline | None = None
        #: The last finished run's times of the recipe this view follows, read at the last
        #: refresh, never at a tick (m5 §40 D3, FM-145); ``None`` when none can be used.
        self._kept: RecipeTimes | None = None
        #: What this view drew last as ``tool_mode`` without the halt, and the identity of the
        #: last mode that was not ``working``: the two facts a turn is told from (m5 §40 D6).
        self._last_mode: ToolMode | None = None
        self._rested: str | None = None
        #: The browser's half of *your turn*: the tab's title, the sound and the notification.
        self.turn_notice = TurnNotice()
        self._view: PlateView | None = None
        self._seen: tuple[Any, ...] | None = None
        # When *Start a new plate* was pressed over a tool that could go on (timelapse D76).
        self._new_plate_armed_s: float | None = None
        self._seen_frame: int | None = None
        self._shown: ToolScreen | None = None
        #: A press on the focus screen that found Live going: the ticks end Live once its worker
        #: holds no action, and run the recipe at the first one that finds nothing going (D6,
        #: #1090). Never a wait in a handler.
        self._go_on_after_live = False
        #: The same for *Focus {first} again* (m5 §30.13.8 D89): the press is carried out by
        #: ``_follow_live`` as a focus again, not as the recipe's *Run*.
        self._again_after_live = False
        self._syncing_plate = False
        self._syncing_recipe = False
        #: The question the last tick drew, as ``(step, ask)``: a press or a lock is refused
        #: when the question that waits now is another (a tab that fell behind, FM-169).
        self._drawn: tuple[str | None, str | None] | None = None
        #: The focus question whose picture the image view holds, as ``(step, ask)``. It is not
        #: ``_drawn``: a tick of the going screen between two draws of the same question (a
        #: press the worker refused) overwrites that one, and the picture is still the question's.
        self._focus_question: tuple[str | None, str | None] | None = None
        #: The stamps' count and the ended activities' count at the last press that ran the
        #: recipe: when the activity has ended with the stamps unchanged, the worker refused.
        self._press: tuple[int, int] | None = None
        #: The engage answer's number before this view's last *Lock the autofocus* press, until
        #: a newer answer is said or found locked (#1134).
        self._lock_press: int | None = None
        #: The failed lock this view's warning line says, as ``(number, text)`` of its answer,
        #: until a later engage locked (from any view) or another line took its place (#1169).
        self._lock_said: tuple[int, str] | None = None
        #: Whether this view's warning line has said, for this plate, that the corrections are
        #: not saved as labels (m5 §42.1 D8).
        self._labels_said = False
        #: Whether this view's *Connect the stand* in the middle of a recipe has not yet ended
        #: (#1177): the press that is not the recipe's, whose outcome no screen draws.
        self._connect_pressed = False
        #: Whether the handler that runs wrote the warning line itself (``_warn``).
        self._warned = False
        #: Why the run document could not be read at the last refresh, or nothing.
        self._unreadable = ""
        #: The run's end's notes (m5 §30.12 D57), read from the document the last refresh read:
        #: the done screen draws them at every tick and the document is not read again for them.
        self._done_notes: tuple[str, ...] = ()
        #: What the time-lapse recipe calls the end of a time-lapse that took no image, read
        #: with the document (timelapse §4.9 D87); ``None``: the step's own title.
        self._ended_as: str | None = None
        #: The time-lapse's root companion, run-relative and POSIX, when the record ended ``done``
        #: and the file is on the disk (timelapse D33): the done screen links it.
        self._companion: str | None = None
        #: The NIS list's full path, read from the same document (m5 §33 D9): empty without a
        #: list (a dry run, a record that did not end done).
        self._list_path = ""
        #: The folder in use as the input last showed it (m5 §33 D3): the tick sets the input's
        #: value only when the folder in use differs from it, so that a tick never overwrites
        #: what is being typed (FM-145, FM-151).
        self._folder_drawn: str | None = None
        #: The marks of a running scan (D17): the count drawn, ``None`` while no scan runs
        #: (the next refresh draws the record), and the fields, which a redraw keeps.
        self._imaged_drawn: int | None = None
        self._imaged_fields: tuple[MapField, ...] = ()
        #: The well the stage was last over (D18), kept off the wells, and the well the zoom
        #: frames now: the zoom is framed again (a reset) only when the two differ.
        self._zoom_well: str | None = None
        self._zoom_framed: str | None = None
        #: The focus question's last frame, and whether the going screen drew one since: a
        #: press the worker refused shows the going screen for a tick, and the question
        #: coming back keeps the picture the operator focused on.
        self._focus_frame: Frame | None = None
        self._going_drew = False
        #: The frame the image view drew last in *Frames*, taken off with the picture: coming back
        #: from *Well* shows it again, or the screen's words when there is none.
        self._last_frame: Frame | None = None
        #: The right half's view (D45): the frames, the well's picture, or one field's frame
        #: opened by a click. Per view, never the page's (FM-151), and forgotten with the
        #: document. ``_mosaic_well`` is the well drawn and ``_mosaic_chosen`` whether the
        #: operator chose it (until then it follows the well being imaged); ``_mosaic_drawn`` is
        #: the builder's run, the well, its count of placed fields and whether it was imaged as
        #: drawn, so that a well is drawn again only when it changed (FM-145); ``_mosaic_run`` is
        #: the builder this view follows and ``_mosaic_switched`` the one whose end it dealt with
        #: (D46); ``_mosaic_read`` whether it has read the page's mosaics before, so that a view
        #: opened after the scan does not switch to the well; ``_mosaic_options`` what the well
        #: select holds, and ``_mosaic_error`` the last failure of the well's drawing, said once.
        self._right: Literal["frames", "well", "field"] = "frames"
        self._mosaic_well: str | None = None
        self._mosaic_chosen = False
        self._mosaic_drawn: tuple[int, str, int, bool] | None = None
        #: Whether the well's title drawn is the marks screen's (m5 §45 D7): the same well on
        #: another screen is drawn again for its title.
        self._mosaic_marking = False
        self._mosaic_run: int | None = None
        self._mosaic_switched: int | None = None
        self._mosaic_read = False
        self._mosaic_options: tuple[tuple[str, str], ...] = ()
        self._mosaic_error = ""
        self._syncing_right = False
        self._syncing_well = False
        #: The marks drawn on the well's picture: the picture is drawn again when they change
        #: (timelapse D27), as when its count of placed fields does.
        self._spots_drawn: tuple[Spot, ...] = ()
        #: The mark a drive was started to, until a tick finds the drive over and says its
        #: end (``_follow_drive``).
        self._driving: str | None = None
        #: The sheet of cards (timelapse D53): what it was last built from, so that a tick that
        #: finds the marks, their ticks, the current mark and the pictures as they were touches
        #: nothing (FM-145), and each card's PNG with what it was cut from, kept while the
        #: picture, the mark's point and the flips are the same.
        self._sheet_key: tuple[Any, ...] | None = None
        self._thumbs: dict[str, tuple[Any, float, float, MapFlips, bytes]] = {}
        #: The choice screen's state (m5 §34), all of one document and forgotten with it
        #: (``_forget_the_document``). ``_route`` is the latest ``route`` record as the last
        #: refresh read it, ``_route_good`` the last one that was usable (a re-run replaces the
        #: record with a running one and then with its own end, and the picture keeps the last
        #: choice's layers meanwhile, D5), ``_route_problem`` why the latest is not usable and
        #: ``_choice_s`` how long the last choice took. ``_cells_stamp`` is when the ``cells``
        #: record ended, the other half of the key the scan is read again for (D12).
        self._route: _RouteRecord | None = None
        self._route_good: _RouteRecord | None = None
        self._route_problem: str | None = None
        self._choice_s: float | None = None
        self._cells_stamp: datetime | None = None
        #: The scan the layers are drawn from, read once per key, or why it could not be.
        self._choice_scan: Scan | None = None
        self._choice_scan_key: tuple[Any, ...] | None = None
        self._choice_scan_error = ""
        #: The well drawn and whether the operator chose it (until then the first with a stop),
        #: what the select holds, what the last drawing was of (``_choice_drawn``) and the layers'
        #: names the picture carries (``_choice_names``), the band the input was last filled with,
        #: and the last failure of the drawing, said once.
        self._choice_well: str | None = None
        self._choice_well_chosen = False
        self._choice_options: tuple[tuple[str, str], ...] = ()
        self._choice_drawn: tuple[Any, ...] | None = None
        self._choice_names: frozenset[str] = frozenset()
        self._band_drawn: float | None = None
        self._choice_error = ""
        self._syncing_choice_well = False
        #: The choice screen's second view, *The shift* (m5 §37, #1056): the latest
        #: ``objective-shift`` record as the last refresh read it (``_shift_result``, parsed again
        #: only when its stamps change, ``_shift_key``), whether the right half shows its overlay
        #: (``_shift_view``), the edge drawn as ``(well, side)`` and whether the operator chose
        #: it, whether the frames are drawn without the shift (``_shift_without``), the options
        #: the select holds, and what the last drawing was of (``_shift_drawn``). All of one
        #: document and of one view of it, forgotten with the document and on leaving the
        #: screen (FM-151); every write of the three widgets is under ``_syncing_shift``.
        self._shift_result: ObjectiveShiftResult | None = None
        self._shift_key: tuple[Any, ...] | None = None
        self._shift_view = False
        self._shift_edge: tuple[str, WallSide] | None = None
        self._shift_edge_chosen = False
        self._shift_without = False
        self._shift_options: tuple[tuple[str, str], ...] = ()
        self._shift_by_value: dict[str, tuple[str, WallSide]] = {}
        self._shift_drawn: tuple[Any, ...] | None = None
        self._syncing_shift = False
        #: Set while the tool writes the band's input itself (a tick that finds a new band in
        #: use): the input's handler is the tick's own next line, and run by the write it would
        #: take the line of the last press away (``_guarded``).
        self._writing_the_band = False
        #: The ``route`` record the choice screen was drawn from, as its key: a press of *Save*
        #: finds the record again on the server and is refused when another tab made a new
        #: choice meanwhile (the list is written from the latest record, FM-169).
        self._choice_route_key: tuple[Any, ...] | None = None

        #: The stand's state in one line (m5 §38 D3.7): in the page's sans-serif and its small,
        #: quiet face, stretched and wrapping in its own width. No ``XY`` and no ``Z`` in it: the
        #: tool's maps show the stage by their cross, and the numbers are the bench's.
        self.strip = _prose(styles={"font-size": SMALL_EM, "color": QUIET})
        self.stop_button = pn.widgets.Button(label="STOP", color="danger")
        self.resume_button = pn.widgets.Button(label="Resume", visible=False)
        self.bench_link = pn.pane.HTML(_link(BENCH_LINK), margin=(10, 10))
        self.message = _prose(
            styles={"color": WARNING}, css_classes=[WARNING_LINE_NAME]
        )
        self.message.visible = False
        #: The same words under the enlarged picture, which covers the line above (m5 §43 D3):
        #: the first of the image view's ``below``, shown only while the view is enlarged.
        self.enlarged_line = _prose(styles={"color": WARNING})
        self.enlarged_line.visible = False
        #: The state in words, first in the header row, on every screen (m5 §30.15 D98): the
        #: header is the one place that no screen replaces.
        self.mode_chip = TextPane(
            MODE_WORDS["waiting"],
            width=MODE_CHIP_PX,
            align="center",
            margin=(5, 10, 5, 5),
            styles=_chip_styles("waiting"),
            stylesheets=[_PROSE_SHEET],
            css_classes=[MODE_CHIP_NAME],
        )
        #: Where the recipe is, on every screen (m5 §38 D2): its words and one segment for each
        #: step, after the chip in the header row. An HTML pane, not a text pane: no ``pre``
        #: joins the panes, which ``/ui-check`` counts from the strip, the first of them.
        self.rail = pn.pane.HTML(
            "",
            width=RAIL_PX,
            align="center",
            margin=(2, 10),
            styles=_rail_styles(),
            css_classes=[RAIL_NAME],
        )
        #: What the left column says first: the request card where smc asks, the working panel
        #: while the recipe runs (m5 §30.15 D99, D103). ``lead`` is left for the ended screen's
        #: one line, which no card replaces.
        self.state_panel = _StatePanel()
        self.lead = _prose(styles={"font-size": LEAD_EM})
        self.button = pn.widgets.Button(
            label=LABEL_CONNECT,
            color="primary",
            sizing_mode="stretch_width",
            max_width=ACTION_MAX_PX,
            height=48,
        )
        self.note = _prose()
        self.note.visible = False
        self.focus_line = _prose()
        self.focus_line.visible = False
        # The condenser's row on the focus screen (m5 §31 D6): the text, the select of its
        # positions and *Set condenser*, then one line for the outcome (D7). Hidden until the
        # focus screen finds a stand with a condenser. The text has a width of its own: a
        # ``_prose`` stretches and would push the select to the far end of the row.
        self._condenser_labels: tuple[str, ...] = ()
        self._condenser_follow = CondenserFollow()
        self.condenser_label = TextPane(
            CONDENSER_TITLE,
            width=CONDENSER_LABEL_PX,
            align="center",
            styles=_WRAP_STYLES,
            stylesheets=[_PROSE_SHEET],
        )
        self.condenser_select = pn.widgets.Select(
            options={},
            width=CONDENSER_SELECT_PX,
            css_classes=[CONDENSER_SELECT_NAME],
        )
        self.condenser_button = pn.widgets.Button(label=SET_CONDENSER)
        self.condenser_row = pn.Row(
            self.condenser_label,
            self.condenser_select,
            self.condenser_button,
            visible=False,
        )
        self.condenser_line = _prose()
        self.condenser_line.visible = False
        # The marks screen's rows (timelapse D27, §4.6 D65, D69): Drive (per tab, FM-151, and
        # disarmed after each drive) with Previous and Next on one row, the keys, and the one
        # status line.
        self.drive_toggle = pn.widgets.Toggle(label=DRIVE_LABEL, value=False)
        # The visits (timelapse D52): Next and Previous take the stage to the mark after or
        # before the current one, in the order the sheet shows and the time-lapse images in.
        self.previous_button = pn.widgets.Button(
            label=EDIT_PREVIOUS_LABEL, width=110, css_classes=[PREVIOUS_NAME]
        )
        self.next_button = pn.widgets.Button(
            label=EDIT_NEXT_LABEL, width=110, css_classes=[NEXT_NAME]
        )
        # One row at the stand's 1280 px; a narrower window wraps it, rather than the
        # column hiding *Next* under the picture.
        self.visit_row = pn.Row(
            self.drive_toggle,
            self.previous_button,
            self.next_button,
            styles={"flex-wrap": "wrap"},
        )
        self.mark_keys_line = _prose(MARK_KEYS_LINE)
        self.mark_note = _prose()
        #: The last action's words on the status line (D69), ``""`` when the line says where
        #: the stage is. They hold only while what they were said about holds (§4.8 D81):
        #: ``_mark_said`` is the activity, the current mark and the halt when they were said,
        #: and ``_mark_words_passing`` says they go with the activity (*Going to*, *Still going
        #: to*, a refusal that says ``mark when it ends``).
        self._mark_words = ""
        self._mark_words_passing = False
        self._mark_said: tuple[str | None, str | None, bool] = (None, None, False)
        self.marks_screen = pn.Column(
            self.visit_row,
            self.mark_keys_line,
            self.mark_note,
            sizing_mode="stretch_width",
            visible=False,
        )
        # The sheet (D53, §4.6 D64): one card of a thumbnail, a checkbox and a button per mark,
        # in the order of the visits, in the left column under the marks screen's controls. It
        # scrolls on its own: a plate may hold 48.
        self.ticked_line = _prose()
        self.sheet = pn.FlexBox(
            css_classes=[SHEET_NAME], flex_wrap="wrap", sizing_mode="stretch_width"
        )
        self.sheet_box = pn.Column(
            self.ticked_line,
            self.sheet,
            sizing_mode="stretch_width",
            styles=SHEET_STYLES,
            css_classes=[SHEET_BOX_NAME],
            visible=False,
        )
        # The browser's half of the sheet's scroll: the current card into view (§4.8 D80).
        self.sheet_scroll = SheetScroll(box=SHEET_BOX_NAME)

        # The recipe (timelapse D35): chosen before the first press writes a stamp, then said.
        # The titles are the keys the operator reads; the names are what the page is told.
        self.recipe_select = pn.widgets.Select(
            label=RECIPE_LABEL,
            options={recipe.title: recipe.name for recipe in RECIPES},
            value=page.recipe().name,
            width=RECIPE_SELECT_PX,
            css_classes=[RECIPE_SELECT_NAME],
        )
        # The select's own width, so that *Plate* and *Clear the wells* keep their places when the
        # line takes the select's (m5 §38 D3.2, F3): a stretched line pushed them to the right edge.
        self.recipe_line = _prose(
            align="end", width=RECIPE_SELECT_PX, sizing_mode="fixed"
        )
        self.recipe_line.visible = False
        # The page's plate is a placeholder until something names it: the list says so, and
        # choosing the plate it already shows is a change from the placeholder entry.
        self.plate_select = pn.widgets.Select(
            label="Plate",
            options={
                CHOOSE_THE_PLATE: "",
                **{key: key for key in sorted(useq.registered_well_plate_keys())},
            },
            value=page.plate if page.plate_chosen else "",
            width=200,
        )
        self.clear_button = pn.widgets.Button(
            label="Clear the wells", align="end", width=140
        )
        # The plate's folder (m5 §33 D3): the first row of the plate screen, the folder in use in
        # a text input (its ``value_input`` is what a press reads: ``value`` only follows when
        # the field loses focus), and one line under it of its own, red on a refusal. Never the
        # page's warning line: a handler that returns normally clears that one (FM-311).
        self.folder_input = pn.widgets.TextInput(
            label=FOLDER_LABEL,
            value=str(page.plate_folder),
            value_input=str(page.plate_folder),
            sizing_mode="stretch_width",
            css_classes=[FOLDER_INPUT_NAME],
        )
        self.folder_button = pn.widgets.Button(
            label=LABEL_USE_FOLDER,
            align="end",
            disabled=True,
            css_classes=[FOLDER_BUTTON_NAME],
        )
        self.folder_line = _prose(css_classes=[FOLDER_LINE_NAME])
        self.folder_line.visible = False
        #: The folder a refusal suggested, and the button that takes it: one press types it into
        #: the input and runs *Use this folder*'s own handler, so that the check runs again and
        #: nothing is made without it. Drawn only while the last outcome of the row is a refusal
        #: that carried a suggestion (``_say_folder``).
        self._folder_suggestion: Path | None = None
        # No vertical margin: the button takes 31 px under the red line and not 41, so that the
        # map under it still ends inside the stand's 800 px window after a refusal (measured by
        # ``/ui-check``'s ``tool-folder-refused``: 809 px with Panel's 5 px, 799 without).
        self.suggestion_button = pn.widgets.Button(
            label=SUGGESTION_LABEL.format(name=""),
            align="start",
            margin=(0, 10),
            visible=False,
            css_classes=[SUGGESTION_NAME],
        )
        #: On the focus, going and ended screens the plate's folder in one line, short on the
        #: first two (m5 §33 D3); the done screen has its own (``written_line``).
        self.files_line = _prose()
        self.files_line.visible = False
        self.wells_line = _prose()
        # No toolbar, no colour bar and no axes on the tool's maps (D9, D19): the operator taps
        # wells and follows the stage, in the wells' names, not in stage micrometres.
        self.big_map = PlateMap(
            height_px=BIG_MAP_PX,
            tools_visible=False,
            axes_visible=False,
            name=BIG_MAP_NAME,
        )
        # The whole plate and the zoom share the left half with the words: their titles (the
        # plate's long words) are the large map's to say.
        # Side by side under one *Whole plate* of the tool's own, so the two maps draw none.
        self.plate_map = PlateMap(
            height_px=PLATE_MAP_PX,
            tools_visible=False,
            title_visible=False,
            axes_visible=False,
            name=PLATE_MAP_NAME,
            whole_plate=False,
        )
        self.well_map = PlateMap(
            height_px=WELL_MAP_PX,
            tools_visible=False,
            title_visible=False,
            axes_visible=False,
            name=WELL_MAP_NAME,
            whole_plate=False,
        )
        self.whole_plate_button = pn.widgets.Button(label=WHOLE_PLATE_LABEL)
        # No padding round the picture: the well's choice fills the screen's free height (m5 §34
        # D9, measured: 564 px of an inner height of 620 with Bokeh's default). Every picture of
        # the tool is drawn as large as its box allows, since the figure is one (``ImageView``).
        self.image_view = ImageView(
            height_px=FRAME_MIN_PX,
            enlargeable=True,
            fit_window_below_px=FRAME_BELOW_PX,
            range_padding=0.0,
            room_below_px=SHIFT_ROOM_BELOW_PX,
        )
        self.image_view.clear(NO_FRAME_YET)
        # The strip is under the enlarged image, so the enlarged bar has a STOP of its own
        # (ADR-0006 principle 4, the bench's m5 §24.2 D3), shown only while enlarged.
        self.image_stop_button = pn.widgets.Button(
            label="STOP", color="danger", visible=False
        )
        # The image's two views, the well's choice and the way back from a field (D45): all
        # hidden until the session builds a mosaic, so the bar is the same as before without one.
        self.right_view = pn.widgets.RadioButtonGroup(
            options=list(RIGHT_VIEWS),
            value=FRAMES_VIEW,
            visible=False,
            align="start",
            css_classes=[RIGHT_VIEW_NAME],
        )
        self.mosaic_well = pn.widgets.Select(
            label="",
            options={},
            visible=False,
            width=150,
            align="start",
            css_classes=[MOSAIC_WELL_NAME],
        )
        self.mosaic_back = pn.widgets.Button(
            label=MOSAIC_BACK_LABEL,
            visible=False,
            align="start",
            css_classes=[MOSAIC_BACK_NAME],
        )
        self.live_button = pn.widgets.Button(label="Live")
        self.end_live_button = pn.widgets.Button(label=LABEL_END_LIVE)
        self.z_buttons = {
            step: pn.widgets.Button(label=f"Z {step:+d}") for step in JOG_STEPS_UM
        }
        self.lock_button = pn.widgets.Button(label="Lock the autofocus", visible=False)
        #: The XY arrows of ``find-plate`` (timelapse §4.5 D62), each with the way it drives.
        holder = page.session.profile.holder
        self._arrow_ways = dict(xy_arrows(holder.right, holder.back))
        self.arrow_buttons = {
            name: pn.widgets.Button(label=name) for name in self._arrow_ways
        }
        limit_um, _z_limit_um = page.jog_limits_um()
        offered = tuple(s for s in ARROW_STEPS_UM if s <= limit_um) or (limit_um,)
        steps = _steps(offered, limit_um)
        self.arrow_step = pn.widgets.Select(
            label="",
            options=steps,
            value=_default_step(steps, ARROW_STEP_FIRST_UM),
            width=110,
            align="center",
            css_classes=[ARROW_STEP_NAME],
        )
        #: Beside the one button at another well's plane question only (m5 §30.13.8 D89): the
        #: way back to the first well's focus, which every other well is measured from.
        self.focus_again_button = pn.widgets.Button(
            label=FOCUS_AGAIN_LABEL,
            visible=False,
            sizing_mode="stretch_width",
            height=48,
            css_classes=[FOCUS_AGAIN_NAME],
        )
        self.ended_title = _prose(styles={"font-weight": "bold"})
        self.ended_outcome = _prose()
        self.ended_link = pn.pane.HTML(_link(OPEN_THE_BENCH), margin=(10, 10))
        self.done_line = _prose()
        #: What the run's end leaves to the operator, one line each (m5 §30.12 D57): the wells
        #: left out of the list and why, the shift not measured, the focus to make in
        #: NIS-Elements. A ``_prose`` line, not Markdown: a well's or an objective's name is
        #: sent as the characters it holds (FM-139).
        self.done_notes = _prose()
        self.done_link = pn.pane.HTML("", margin=(5, 10))
        #: Where the plate was written, and the list's full path in a disabled input with *Copy*
        #: (m5 §33 D9): NIS-Elements's file dialog takes the pasted path. The link stays what it
        #: is, a copy to the browser's download folder.
        self.written_line = _prose()
        self.written_line.visible = False
        self.list_path_input = pn.widgets.TextInput(
            label="The list for NIS-Elements",
            value="",
            disabled=True,
            sizing_mode="stretch_width",
            css_classes=[LIST_PATH_NAME],
        )
        self.copy_button = pn.widgets.Button(
            label=LABEL_COPY, align="end", css_classes=[COPY_BUTTON_NAME]
        )
        self.copy_button.js_on_click(
            args={"path": self.list_path_input}, code=COPY_CODE
        )
        self.list_row = pn.Row(
            self.list_path_input,
            self.copy_button,
            sizing_mode="stretch_width",
            visible=False,
        )
        #: The done screen's own button (D7, #858): not the one button, which stays hidden on
        #: ``done``, and not in ``ToolState``; its state is drawn from ``status.running``.
        self.new_plate_button = pn.widgets.Button(
            label=LABEL_NEW_PLATE,
            color="primary",
            sizing_mode="stretch_width",
            max_width=ACTION_MAX_PX,
            height=48,
        )
        #: The same on the ended screen of a stand whose XY restarts (timelapse §4.5 D62): beside
        #: the one button, and in its place when the plate's place is lost. A button of its own,
        #: since a Panel object is in one place only (FM-174).
        self.ended_new_plate_button = pn.widgets.Button(
            label=LABEL_NEW_PLATE,
            visible=False,
            sizing_mode="stretch_width",
            max_width=ACTION_MAX_PX,
            height=48,
        )
        #: What the done screen says of the choice it saved (D10), above the notes.
        self.band_saved_line = _prose()
        self.band_saved_line.visible = False
        # The choice screen (m5 §34): a column of its own, with its own question, button and note
        # (a Panel object is in one place only, FM-174: the screens' are in the hidden column),
        # the band's input and *Choose again*, and the lines that say what the picture shows.
        self.choice_panel = _StatePanel()
        self.choice_button = pn.widgets.Button(
            label=LABEL_SAVE_LIST,
            color="primary",
            sizing_mode="stretch_width",
            max_width=ACTION_MAX_PX,
            height=48,
        )
        self.choice_note = _prose()
        self.choice_note.visible = False
        self.band_input = pn.widgets.FloatInput(
            label=BAND_LABEL,
            value=WALL_MARGIN_UM,
            start=0.0,
            end=MAX_BAND_UM,
            step=BAND_STEP_UM,
            sizing_mode="stretch_width",
            css_classes=[BAND_INPUT_NAME],
        )
        self.choose_again_button = pn.widgets.Button(
            label=CHOOSE_AGAIN_LABEL,
            disabled=True,
            sizing_mode="stretch_width",
            css_classes=[CHOOSE_AGAIN_NAME],
        )
        self.band_line = _prose()
        self.choice_line = _prose()
        self.shift_line = _prose()
        #: ``N`` and ``P`` go through the wells of the select (timelapse §4.6 D67), said while
        #: there are two of them and the select is shown.
        self.choice_keys_line = _prose(CHOICE_KEYS_LINE)
        self.choice_keys_line.visible = False
        # The field editor at the 40x (m5 §36): a mode of the choice screen, its own column shown in
        # place of the choice's, the 40x frame on the right half and the well's picture on top.
        self.walk_button = pn.widgets.Button(
            label=WALK_LABEL,
            sizing_mode="stretch_width",
            css_classes=[WALK_BUTTON_NAME],
        )
        self._build_the_editor()
        self.choice_column = pn.Column(
            self.choice_panel.panel,
            self.choice_button,
            self.choice_note,
            self.walk_button,
            self.band_input,
            self.choose_again_button,
            self.band_line,
            self.choice_line,
            self.shift_line,
            self.choice_keys_line,
            width=CHOICE_LEFT_PX,
            visible=False,
        )
        # The well's select and the layers' toggles are in the image's bar, shown with the choice
        # picture, on the choice screen and, read only, on the done one (D6, D7, D10); the legend
        # and the zoom's hint are under the figure.
        self.choice_well = pn.widgets.Select(
            label="",
            options={},
            visible=False,
            width=210,
            align="start",
            css_classes=[CHOICE_WELL_NAME],
        )
        self.choice_layers = pn.widgets.CheckButtonGroup(
            options=list(CHOICE_LAYERS),
            value=list(CHOICE_LAYERS),
            visible=False,
            align="start",
            css_classes=[CHOICE_LAYERS_NAME],
        )
        # The second view of the choice's picture (m5 §37 D1, D3, D7): the switch between *The
        # fields* and *The shift*, the edge's select and the toggle that takes the shift off the
        # frames. Hidden until the screen offers them; each Panel object is in one place only, the
        # image's bar, and the well select and layers of the fields' view are hidden in this one.
        self.shift_switch = pn.widgets.RadioButtonGroup(
            options=list(SHIFT_SWITCH),
            value=SHIFT_SWITCH[0],
            visible=False,
            align="start",
            css_classes=[SHIFT_SWITCH_NAME],
        )
        self.shift_edge = pn.widgets.Select(
            label="",
            options={},
            visible=False,
            width=300,
            align="start",
            css_classes=[SHIFT_EDGE_NAME],
        )
        self.shift_applied = pn.widgets.RadioButtonGroup(
            options=list(SHIFT_APPLIED),
            value=SHIFT_APPLIED[0],
            visible=False,
            align="start",
            css_classes=[SHIFT_APPLIED_NAME],
        )
        self.legend_line = _prose()
        self.legend_line.visible = False
        self.zoom_hint = _prose()
        self.zoom_hint.visible = False
        #: The edge's own line in the shift view (D5): its shift and match, or why it has none.
        self.shift_words = _prose()
        self.shift_words.visible = False
        self.choice_below = pn.Column(
            self.legend_line,
            self.zoom_hint,
            self.shift_words,
            sizing_mode="stretch_width",
        )

        for step in JOG_STEPS_UM:
            self.z_buttons[step].on_click(
                self._guarded(lambda event, dz=step: self.page.jog_z(float(dz)))
            )
        for name, arrow in self.arrow_buttons.items():
            arrow.on_click(self._guarded(lambda event, name=name: self.on_arrow(name)))
        self.previous_button.on_click(
            self._guarded(lambda event: self.on_mark_step(-1))
        )
        self.next_button.on_click(self._guarded(lambda event: self.on_mark_step(1)))
        self.big_map.on_tap(self._guarded(self.on_tap))
        self.whole_plate_button.on_click(
            self._guarded(lambda event: self.on_whole_plate())
        )
        self.condenser_button.on_click(self._guarded(lambda event: self.on_condenser()))
        self.stop_button.on_click(self._guarded(lambda event: self.page.stop()))
        self.image_stop_button.on_click(self._guarded(lambda event: self.page.stop()))
        self.image_view.on_enlarge(self._on_image_enlarged)
        self.resume_button.on_click(self._guarded(lambda event: self.on_resume()))
        self.button.on_click(self._guarded(lambda event: self.on_button()))
        for new_plate in (self.new_plate_button, self.ended_new_plate_button):
            new_plate.on_click(self._guarded(lambda event: self.on_new_plate()))
        self.folder_button.on_click(self._guarded(lambda event: self.on_use_folder()))
        self.suggestion_button.on_click(
            self._guarded(lambda event: self.on_suggestion())
        )
        # The button follows the text as it is typed, not at the next tick: the browser sends
        # ``value_input`` at each keystroke, and a press that comes before the tick would find a
        # button still drawn disabled (the press is read on the server anyway, FM-169).
        self.folder_input.param.watch(
            self._guarded(lambda event: self._on_folder_typed(event)), "value_input"
        )
        self.live_button.on_click(self._guarded(lambda event: self.on_live()))
        # One tap on the image, two meanings: the editor's frame (m5 §36.2 D8) or the well's mosaic.
        self.image_view.on_tap(self._guarded(self._on_image_tap))
        self.right_view.param.watch(
            self._guarded(lambda event: self.on_right_view(event.new)), "value"
        )
        self.mosaic_well.param.watch(
            self._guarded(lambda event: self.on_mosaic_well(event.new)), "value"
        )
        self.mosaic_back.on_click(self._guarded(lambda event: self.on_mosaic_back()))
        self.end_live_button.on_click(
            self._guarded(lambda event: self.page.live(False))
        )
        self.lock_button.on_click(self._guarded(lambda event: self.on_lock()))
        self.focus_again_button.on_click(
            self._guarded(lambda event: self.on_focus_again())
        )
        self.clear_button.on_click(self._guarded(lambda event: self.on_clear()))
        self.plate_select.param.watch(
            self._guarded(lambda event: self.on_choose_plate(event.new)), "value"
        )
        self.recipe_select.param.watch(
            self._guarded(lambda event: self.on_choose_recipe(event.new)), "value"
        )
        self.choice_button.on_click(self._guarded(lambda event: self.on_button()))
        self.choose_again_button.on_click(
            self._guarded(lambda event: self.on_choose_again())
        )
        # *Choose again* follows the typed number as it is committed, not at the next tick: a
        # press that comes before the tick would find the button drawn disabled (the press is
        # read on the server anyway, FM-169).
        self.band_input.param.watch(
            self._guarded(
                lambda event: self._draw_choose_again(),
                muted=lambda: self._writing_the_band,
            ),
            "value",
        )
        self.choice_well.param.watch(
            self._guarded(lambda event: self.on_choice_well(event.new)), "value"
        )
        self.choice_layers.param.watch(
            self._guarded(lambda event: self.on_choice_layers(event.new)), "value"
        )
        self.shift_switch.param.watch(
            self._guarded(lambda event: self.on_shift_switch(event.new)), "value"
        )
        self.shift_edge.param.watch(
            self._guarded(lambda event: self.on_shift_edge(event.new)), "value"
        )
        self.shift_applied.param.watch(
            self._guarded(lambda event: self.on_shift_applied(event.new)), "value"
        )
        # The warning line is above both halves, and the frame's box is sized from the window:
        # while it says something, the frame gives up its height, so that the row under it
        # stays in the window (#1169). Every writer of the line goes through ``object``. Not
        # ``_guarded``: the guard of a handler takes the line away, which would undo the write.
        self.message.param.watch(
            lambda event: self.image_view.make_room_above(warning_room_px(event.new)),
            "object",
        )
        # And the enlarged view's copy of the line follows it (m5 §43 D3), not ``_guarded``
        # for the same reason.
        self.message.param.watch(lambda event: self._draw_enlarged_line(), "object")

        self.plate_screen = pn.Column(
            pn.Row(self.folder_input, self.folder_button, sizing_mode="stretch_width"),
            self.folder_line,
            self.suggestion_button,
            pn.Row(
                self.recipe_select,
                self.recipe_line,
                self.plate_select,
                self.clear_button,
            ),
            self.big_map.panel(),
            self.wells_line,
            sizing_mode="stretch_width",
        )
        # The Z row is the image view's ``below``: it stays under the frame when the view is
        # enlarged, where the operator focuses (D20). Nothing else goes there (D14).
        self.controls = pn.Row(
            self.live_button,
            self.end_live_button,
            *self.z_buttons.values(),
            self.lock_button,
            visible=False,
        )
        #: Under the Z row, and in the enlarged view with it: the light is looked for there too.
        self.arrows = pn.Row(
            *self.arrow_buttons.values(), self.arrow_step, visible=False
        )
        # The two screens that end the recipe's work say it by their border and tint (m5 §30.15
        # D105): a step that did not finish is ``stopped``, a finished recipe ``done``. Nothing
        # else in them changes.
        self.ended_screen = pn.Column(
            self.ended_title,
            self.ended_outcome,
            self.ended_link,
            sizing_mode="stretch_width",
            visible=False,
            styles=_panel_styles("stopped"),
        )
        self.done_screen = pn.Column(
            self.done_line,
            self.band_saved_line,
            self.done_notes,
            self.written_line,
            self.list_row,
            self.done_link,
            self.new_plate_button,
            sizing_mode="stretch_width",
            visible=False,
            styles=_panel_styles("done"),
        )
        # Two halves (D13): each Panel object in one place only (FM-174). The left column
        # holds the words and the button on every screen, then the screen's own rows; the
        # right one the image, shown on the focus and going screens only, and hidden it gives
        # the left the page's width. The two maps are side by side under the one *Whole
        # plate* (D24) and hidden with it.
        self.maps = pn.Column(
            self.whole_plate_button,
            pn.Row(
                self.plate_map.panel(),
                self.well_map.panel(),
                sizing_mode="stretch_width",
            ),
            sizing_mode="stretch_width",
            visible=False,
        )
        # The one button and *Focus {first} again* side by side (m5 §30.13.8 D89): the second
        # is hidden at every other question, and the first then takes the row's width.
        # ADR-0016's sentence beside the one button of the first screen (m5 §44 D8), only
        # where the actions are recorded: ``_draw`` shows it.
        self.journal_told = _prose(
            JOURNAL_TOLD,
            styles={"font-size": SMALL_EM, "color": QUIET},
            align="center",
            visible=False,
        )
        self.button_row = pn.Row(
            self.button,
            self.focus_again_button,
            self.ended_new_plate_button,
            self.journal_told,
            sizing_mode="stretch_width",
        )
        self.left = pn.Column(
            self.state_panel.panel,
            self.lead,
            self.button_row,
            self.files_line,
            self.focus_line,
            self.condenser_row,
            self.condenser_line,
            self.note,
            self.plate_screen,
            self.ended_screen,
            self.done_screen,
            # Above the maps, which stay last (D24): Drive and the sheet stay in the stand's
            # 620 px window, where the maps take what is left under them (§4.6 D64: the sheet
            # is here, so that nothing but Live is under the mosaic).
            self.marks_screen,
            self.sheet_box,
            self.maps,
            sizing_mode="stretch_width",
        )
        self.right = pn.Column(
            self.image_view.panel(
                toolbar=[
                    self.right_view,
                    self.mosaic_well,
                    self.mosaic_back,
                    self.shift_switch,
                    self.choice_well,
                    self.choice_layers,
                    self.shift_edge,
                    self.shift_applied,
                    self.image_stop_button,
                ],
                below=[
                    self.enlarged_line,
                    self.controls,
                    self.arrows,
                    self.cells_row,
                    self.choice_below,
                ],
            ),
            sizing_mode="stretch_width",
            visible=False,
        )
        # The choice's column is a sibling of the screens' own, and one of the two is shown (D9).
        self.layout = pn.Column(
            pn.Row(
                self.mode_chip,
                self.rail,
                self.strip,
                self.resume_button,
                self.stop_button,
                self.bench_link,
                sizing_mode="stretch_width",
                css_classes=[HEADER_ROW_NAME],
            ),
            self.message,
            # Hidden: the keys' listener on the page's document (m5 §36.2 D9).
            self.keys,
            # Hidden: the tab's title, the sound and the notification (m5 §40 D7).
            self.turn_notice,
            # Hidden: the sheet's scroll to the current card (timelapse §4.8 D80).
            self.sheet_scroll,
            # ``min_width=0``: Panel sums the children's fixed widths into a row's minimum, the
            # two hidden columns' 360 px each and the plate row's 300 + 200 + 140 included, and
            # that 1360 px made every screen wider than the stand's 1280 px window (#1072, F1,
            # m5 §38 D1.5, measured by the probe of §38.4). Only the visible columns take room.
            pn.Row(
                self.left,
                self.choice_column,
                self.edit_column,
                self.right,
                sizing_mode="stretch_width",
                min_width=0,
            ),
            sizing_mode="stretch_width",
        )

    # --- handlers -----------------------------------------------------------------------

    def _guarded(
        self, fn: Callable[..., object], *, muted: Callable[[], bool] | None = None
    ) -> Callable[..., None]:
        """``fn`` as Panel and Bokeh should call it: under the document lock, and never raising (FM-98, FM-171).

        A refusal of the page (``RuntimeError``: another activity goes, the page is closed;
        ``ValueError``: a well that is not on the plate) is the line, as text. Anything else is
        a defect: logged with its traceback, and the line keeps its type and a cut of its words
        only, so that no exception outlives the handler (FM-98). ``Exception`` only, so that
        Ctrl-C passes.

        ``muted`` says when the handler is not to run at all: a widget the tool writes itself
        calls its own handler, and that call would take away, as a press that worked, the line
        a refusal left on the page.
        """

        @functools.wraps(fn)
        def run(*args: Any, **kwargs: Any) -> None:
            if muted is not None and muted():
                return
            self._warned = False
            # The press the actions belong to, and what the page refuses of it (m5 §44 D5).
            with self._journal.pressed(self._place()):
                try:
                    with pn.io.unlocked():
                        fn(*args, **kwargs)
                except (RuntimeError, ValueError) as exc:
                    _say(self.message, str(exc))
                    self._journal.refused(str(exc))
                except Exception as exc:
                    log.exception("a handler of the operator's tool failed")
                    text = str(exc)
                    if len(text) > _FAILURE_TEXT_CHARS:
                        text = text[:_FAILURE_TEXT_CHARS] + "\N{HORIZONTAL ELLIPSIS}"
                    failed = (
                        f"that action failed on the page: {type(exc).__name__}: {text}"
                        " (see the server's log)"
                    )
                    _say(self.message, failed)
                    self._journal.refused(failed)
                else:
                    # The next press that works takes the line away, unless the handler that
                    # just ran wrote one itself and returned (a refusal is a line, not a raise).
                    if not self._warned:
                        _say(self.message, "")

        return run

    def _warn(self, text: str, *, pressed: bool = True) -> None:
        """Say ``text`` on the warning line from a handler that then returns: ``_guarded`` keeps it.

        ``pressed`` is ``False`` for a line that is news of an earlier press or of a drawing,
        which the journal does not count as this press's refusal (m5 §44 D5).
        """
        self._warned = True
        _say(self.message, text)
        if pressed:
            self._journal.refused(text)

    def _place(self) -> Place:
        """Where this view is, for the journal (m5 §44 D5): the screen drawn and its question."""
        screen: str = self._shown or "plate"
        if screen == "choice" and self._editing:
            screen = "fields"
        step, ask = self._drawn or (None, None)
        return Place("tool", screen, step, ask)

    def _tell_the_place(self) -> None:
        """Tell the journal where this view is when that changes, or a new plate's journal begins."""
        placed = (self._journal.generation, self._place())
        if placed != self._placed:
            self._placed = placed
            self._journal.shown(placed[1])

    def _report_the_journal(self) -> None:
        """Say once, on a free warning line, that the actions are not recorded (m5 §44 D4).

        Once a plate and a view, as the labels' line (``_report_the_labels``).
        """
        if self._journal_said or self.message.object:
            return
        problem = self._journal.problem
        if problem:
            self._journal_said = True
            self._warn(problem, pressed=False)

    def _on_image_enlarged(self, enlarged: bool) -> None:
        """Show the image's STOP while the view covers the window, where the header's is not in view (D20), and the line under the picture (m5 §43 D3).

        Not through ``_guarded``: a change of screen reduces the view (D21), and the guard
        would take away the warning line the same tick wrote. It writes under the lock
        (FM-171), and raises nothing.
        """
        with pn.io.unlocked():
            self.image_stop_button.visible = enlarged
        self._draw_enlarged_line()

    def _draw_enlarged_line(self) -> None:
        """The warning line's words under the enlarged picture, or in the editor the visit's problem when there are none; written whole at every call, a cleared line included (FM-161)."""
        text = ""
        if self.image_view.enlarge_toggle.value:
            text = str(self.message.object or "")
            if not text and self._editing:
                visit = self.page.field_visit()
                text = "" if visit is None else visit.problem
        with pn.io.unlocked():
            _say(self.enlarged_line, text)

    def _read(self) -> tuple[PageStatus, RecipeTimeline | None, ToolState]:
        """The status, the run document's timeline and the state they make, read now: what a press acts on (FM-169)."""
        status = self.page.status()
        doc, _unreadable = self.page.session.document()
        _result, problem = self._route_of(doc)
        return status, doc.recipe, self._state_of(status, doc.recipe, problem)

    def _state_of(
        self,
        status: PageStatus,
        timeline: RecipeTimeline | None,
        route_problem: str | None,
    ) -> ToolState:
        """The state the status, the timeline and the route's usability make, with the two facts only the view holds: whether this process ran the recipe and what this stand lacks of it (D30, m5 §35 D6).

        ``route_problem`` is why the latest ``route`` record cannot be listed, ``None`` when it
        can: the choice screen's button waits on it (m5 §34 D2). The lacks are read here, at
        every read and every tick, for the recipe the timeline fixes or the one chosen: the
        profile and the autofocus's capability, no file and no device (FM-145), and never kept
        across a Connect, since a reconnected stand may be another device.
        """
        recipe = self.page.recipe_for(timeline)
        if recipe is None:
            # A timeline of a recipe this smc does not know (a newer smc wrote it): the tool
            # cannot read where it stands, and offers nothing for it (timelapse D34).
            self._lacks, self._lacks_title = (), ""
            return ToolState("ended", None, None, None)
        self._lacks = self.page.session.recipe_lacks(recipe)
        self._lacks_title = recipe.title
        return tool_state(
            recipe,
            timeline,
            connected=status.connected,
            dry_run=status.dry_run,
            running=status.running,
            recipe_pressed=status.recipe is not None,
            lacking=bool(self._lacks),
            marked=any(mark.ticked for mark in self.page.marks()),
            route_problem=route_problem,
            place_lost=self.page.session.place_lost(recipe, timeline),
        )

    def _new_plate_offered(self, state: ToolState) -> bool:
        """Whether the ended screen offers *Start a new plate* (timelapse §4.5 D62): on a stand whose XY restarts, where a plate shown wrong or a place lost has no other way out.

        Not where the stand lacks what the recipe needs: a new plate would lack it too. One
        rule for the button drawn and the press judged (FM-169).
        """
        return (
            state.screen == "ended"
            and self.page.session.profile.holder.xy_restarts_at_power_on
            and not self._lacks
        )

    def _place_lost(self, state: ToolState) -> bool:
        """Whether the ended screen is the lost place's (D60), from what the last refresh read."""
        recipe = self.page.recipe_for(self._timeline)
        return (
            state.screen == "ended"
            and recipe is not None
            and self.page.session.place_lost(recipe, self._timeline)
        )

    def _route_of(self, doc: RunDocument) -> tuple[RouteResult | None, str | None]:
        """The latest ``route`` record's result and why it cannot be used, from ``doc``: one of the two is ``None`` (m5 §34 D2).

        The words are the run document's own for a record that is missing, did not end ``done``
        (a choice stopped or failed), is stale or was made on another profile, and the first
        problem of a result this smc does not read (FM-125): what the recipe's own check of the
        step ``choice`` refuses on (``unusable("route")``), so the button and the recipe agree.
        """
        # The proposal with the edits of the fields at the 40x applied (m5 §36.2 D3, D14): the
        # list shown is the list ``fields-edit`` saves, and an edit it would refuse blocks Save.
        return self.page.session.field_list(doc)

    def on_button(self) -> None:
        """The one button: the recipe's own *Run*, after the things a press may need first.

        The state is read again here, on the server: the button the browser draws disabled still
        calls this (FM-169), and another tab may have moved the recipe since the last tick.
        What a press is, in the order the cases are told apart:

        * nothing to press (a stale tab on a screen with no button): nothing happens;
        * a halted stand, or another activity going: the line says so and nothing is written (a
          halted stand would otherwise be answered for, and the answer would stand);
        * a question that is no longer the one this tab drew: the line says so, and the tab
          draws the one that waits (an answer is for the question the operator read);
        * a closed stand in the middle of the recipe: the page's *Connect*. The recipe's own
          ``Connect`` is its first step, done long ago, and *Run* would answer the question that
          waits with no focus behind it before failing on the closed stand;
        * Live going at the focus question or the marks': the press is only kept. ``_follow_live``
          ends Live once its worker holds no action (a lock just asked for would be dropped,
          #1090), which is this press's own tick when it holds none, and the recipe goes on at
          the first tick that finds nothing going, never by a wait here (D6);
        * *Begin*, a held stand and a document with no stamp: the plate's question is posted
          and nothing is answered (``_post_the_question``, D29);
        * the plate screen: the plate must have been named in the list, and wells chosen.
        """
        status, timeline, state = self._read()
        if state.label is None:
            return
        if status.halted:
            self._warn(SCAN_HALTED)
            return
        if state.blocked:
            self._warn(state.blocked)
            return
        if self._drawn is not None and self._drawn != (state.step, state.ask):
            self._warn(QUESTION_CHANGED)
            self.refresh()
            self.tick()
            return
        if (
            state.screen == "choice"
            and self._drawn is not None
            and self._route_key_now() != self._choice_route_key
        ):
            # Another tab chose again since this one drew: the list is written from the latest
            # ``route`` record, and the operator would save a choice he did not see (m5 §34 D1).
            self._warn(CHOICE_CHANGED)
            self.refresh()
            self.tick()
            return
        if (
            state.label == LABEL_CONNECT
            and state.step != self.page.recipe().steps[0].key
        ):
            self.page.connect()
            self._connect_pressed = True
        elif state.label == LABEL_BEGIN:
            # A held stand and a document with no stamp: only the question is posted, and
            # nothing is answered; the helper holds its own guards (D29, #858).
            self._post_the_question()
        elif state.screen in ("focus", "marks") and self.page.is_live:
            # The latest press is the one carried out: a focus again pressed before is dropped.
            self._again_after_live = False
            self._go_on_after_live = True
        else:
            if state.screen == "plate" and state.label == LABEL_PLATE_ON:
                if not self.page.plate_chosen:
                    self._warn(PLATE_NOT_NAMED)
                    return
                if not self.page.selection:
                    self._warn(NO_WELLS_YET)
                    return
                # The folder is checked again with the wells now chosen, before the answer is
                # stamped (m5 §33 D8): it may have dropped, filled or become read-only since it
                # was chosen. The sentence is said outside the handler that caught it (FM-98).
                refused = ""
                try:
                    self.page.check_folder_for_the_wells()
                except PlateFolderError as exc:
                    refused = str(exc)
                if refused:
                    self._warn(refused)
                    return
            self._run_recipe(timeline)
        self.tick()

    def _run_recipe(self, timeline: RecipeTimeline | None) -> None:
        """The recipe's own *Run*, and the counts that tell a press that wrote nothing (``_report_a_refusal``).

        The ended activities are counted before the click: a refusal can end the worker before
        this method returns, and a count read after it would never see the end.
        """
        stamps = 0 if timeline is None else len(timeline.events)
        ended = self.page.activities_ended
        self.page.run_recipe()
        self._press = (stamps, ended)

    def on_new_plate(self) -> None:
        """*Start a new plate*: the next run document in a dated folder, the stand held, and the plate's question on the screen (#858).

        The state is read again here, on the server (FM-169): a press that finds another screen
        (a double press, a second tab behind the one that pressed, a button drawn before the
        recipe moved) does nothing but draw where the page is, with no line and no second plate.
        The page's own refusal (an activity goes, the folder could not be made) is the line.
        The view reads the new document before it asks the question, because forgetting the last
        document also forgets the count a press keeps (``_press``).

        On a stand whose XY restarts the ended screen offers it too (timelapse §4.5 D62). A halted
        stand there is resumed first: the new plate's question could not be posted. There, when
        a stopped or failed tool could still be continued, the first press says which one and
        starts nothing, and a second within ``CONFIRM_S`` starts the plate (§4.5.5 D76).
        """
        status, _timeline, state = self._read()
        if state.screen != "done" and not self._new_plate_offered(state):
            self.refresh()
            self.tick()
            return
        if state.screen == "ended" and status.halted:
            self._warn(SCAN_HALTED)
            return
        left = self.page.session.checkpoint_left() if state.screen == "ended" else None
        if left is not None:
            now = self._monotonic()
            armed = self._new_plate_armed_s
            if armed is None or now - armed > CONFIRM_S:
                self._new_plate_armed_s = now
                self._warn(NEW_PLATE_LEAVES.format(tool=tool_title(left[0])))
                return
        self._new_plate_armed_s = None
        self.page.new_plate()
        self.refresh()
        # The question of the new plate is smc's to post: the press was *Start a new plate*.
        with unrecorded():
            self._post_the_question()
        self.tick()

    def on_use_folder(self) -> None:
        """*Use this folder*: the plate in hand is written to the folder typed in the row (m5 §33 D5).

        The state is read again here, on the server (FM-169): a press that finds another screen
        (a stale tab, a second tab behind the one that pressed) does nothing but draw where the
        page is. The text is the input's ``value_input`` as typed, since ``value`` only follows
        when the field loses focus. The page's check refuses a folder in one sentence, which is
        the row's own red line and never the page's warning line (FM-311); the page's other
        refusals (an activity goes, the recipe has begun, the switch itself) are that line, as
        every handler's (``_guarded``). The sentence is said after the handler that caught it
        (FM-98). A success reads the new document, says where the plate goes and the free
        space, and posts the plate's question on it for a held stand with nothing going: the
        document is a new, empty one (``_post_the_question``, as *Start a new plate*).
        """
        _status, _timeline, state = self._read()
        if state.screen != "plate":
            self.refresh()
            self.tick()
            return
        before = self.page.run_doc
        refused = ""
        suggestion: Path | None = None
        try:
            self.page.choose_plate_folder(self.folder_input.value_input)
        except PlateFolderError as exc:
            refused = str(exc)
            suggestion = exc.suggestion
        if refused:
            self._say_folder(refused, refused=True, suggestion=suggestion)
            return
        self.refresh()
        found = self.page.last_folder_check
        if self.page.run_doc == before:
            self._say_folder(FOLDER_SAME)
        elif found is None or found.free_bytes is None:
            self._say_folder(FOLDER_USED_BARE.format(folder=self.page.plate_folder))
        else:
            said = FOLDER_USED.format(
                folder=found.path, free=human_bytes(found.free_bytes)
            )
            self._say_folder(f"{said} {found.note}" if found.note else said)
        # The press was *Use this folder*: the question of the plate is smc's to post.
        with unrecorded():
            self._post_the_question()
        self.tick()

    def _say_folder(
        self, text: str, *, refused: bool = False, suggestion: Path | None = None
    ) -> None:
        """The row's own line: red for a refusal, in the page's colour for the words of a success.

        The suggestion button is drawn with a refusal that carried a folder to suggest and with
        no other outcome: a success, the same folder, a refusal with nothing to suggest and a
        new document each take it away with the line it belonged to (m5 §38 D3.3).
        """
        self.folder_line.styles = {
            **_WRAP_STYLES,
            "color": WARNING if refused else NEUTRAL,
        }
        _say(self.folder_line, text)
        self._folder_suggestion = suggestion if refused else None
        shown = self._folder_suggestion
        if shown is not None:
            self.suggestion_button.label = SUGGESTION_LABEL.format(name=shown.name)
        self.suggestion_button.visible = shown is not None

    def on_suggestion(self) -> None:
        """*Use <the suggested folder>*: type the folder the refusal suggested and press *Use this folder* (m5 §38 D3.3, #1072's F4).

        The suggestion is the one the last refusal carried and the page checks it again, as any
        folder: a press that finds none (another outcome came first) does nothing. Both the
        input's ``value`` and its ``value_input`` are set, as ``_draw_folder`` does (FM-341):
        the press reads the second.
        """
        suggestion = self._folder_suggestion
        if suggestion is None:
            return
        typed = str(suggestion)
        self.folder_input.value = typed
        self.folder_input.value_input = typed
        self.on_use_folder()

    def _on_folder_typed(self, event: Any) -> None:
        """Enable *Use this folder* as soon as the text differs from the folder in use (``_draw_folder`` does it at each tick too).

        Guarded like every handler (FM-171). A keystroke also takes the page's warning line
        away, as a press that works does: the operator is correcting what it said.
        """
        self._draw_folder_button()

    def _draw_folder_button(self) -> None:
        """*Use this folder*: waiting while the text is the folder in use or an activity goes, with the words a press would be refused with (FM-169: it still calls)."""
        status = self._status
        if status is not None and status.running is not None:
            why = f"{status.running} is running"
        elif self.folder_input.value_input.strip() == str(self.page.plate_folder):
            why = FOLDER_SAME
        else:
            why = ""
        self.folder_button.disabled = bool(why)
        self.folder_button.description = why or None

    def _post_the_question(self) -> None:
        """Run the recipe's own *Run* once on the fresh document: its first question is then on the screen, as after *Connect the stand* (D6).

        Without it the plate button takes two presses on every plate after the first: the stand
        is held, so the recipe's ``Connect`` is a no-op and the first press only *posts* the
        plate's question, which the second would answer unread. The question carries the turns
        it names (FM-14), so it is posted and never answered: the run stops at the ask. It is the
        one place that posts a question on a fresh document, called by *Start a new plate* and
        by the *Begin* press of a held stand that was not posted to (D29; never by a tick, which
        would stamp a document with no press behind it), and only for a stand that is held,
        not halted, with nothing running and a document that holds no stamp: any other state is
        the operator's to choose from the screen (the closed stand's first press is *Connect
        the stand*, which posts it with the connect).
        """
        status = self.page.status()
        if not status.connected or status.halted or status.running is not None:
            return
        doc, unreadable = self.page.session.document()
        if unreadable is not None:
            # A held or unparsable document reads as an empty one, whose first screen says
            # *Begin*: the press posts nothing, and says why where a refusal is said (FM-311,
            # FM-229; before *Begin* this press ran the recipe, whose refusal said it).
            self._warn(_unreadable_line(unreadable))
            return
        timeline = doc.recipe
        if timeline is not None and timeline.events:
            return
        self._run_recipe(timeline)

    def on_lock(self) -> None:
        """*Lock the autofocus*: engage it, at the question that offers it only (FM-169).

        The button is drawn at the first focus question; a tab that fell behind still draws it
        at the next question, where the autofocus is not the operator's to lock. The engage ends
        later, on a thread of its own or on Live's, and the focus screen draws no outcome of the
        strip: the press is kept, and ``tick`` says how it ended (``_report_the_lock``, #1134).
        """
        _status, _timeline, state = self._read()
        if not shows_the_lock(state.ask):
            self._warn(QUESTION_CHANGED)
            self.refresh()
            self.tick()
            return
        answer = self.page.engage_answer
        before = 0 if answer is None else answer.number
        self.page.autofocus(True)
        # After the call, so that a press refused with a raise (another activity goes) keeps
        # nothing: the number is read before it, so that an answer that came meanwhile counts.
        self._lock_press = before

    def on_arrow(self, name: str) -> None:
        """An XY arrow: one jog by the chosen step, at ``find-plate`` only (timelapse §4.5 D62, FM-169).

        ``PlatePage.jog_xy`` is the bench's: between two frames of Live, with the layer's jog
        limit and its refusals.
        """
        _status, _timeline, state = self._read()
        if state.screen != "focus" or not shows_the_arrows(state.ask):
            self._warn(QUESTION_CHANGED)
            self.refresh()
            self.tick()
            return
        way = self._arrow_ways[name]
        step_um = float(self.arrow_step.value)
        self.page.jog_xy(way[0] * step_um, way[1] * step_um)

    def on_focus_again(self) -> None:
        """*Focus {first} again*: the first well's focus taken again, at another well's plane question only (m5 §30.13.8 D89).

        The state is read again here, on the server (FM-169): a tab that fell behind still
        draws the button at a question where it means nothing, and a press there warns and
        redraws. Pressed during Live, the press is only kept, as the one button's is: the ticks
        end Live once its worker holds no action and focus again at the first one that finds
        nothing going (``_follow_live_again``). The page's session decides the rest and says
        what it refuses on the strip; a refusal that started nothing is said on the warning
        line too, where the operator looks.
        """
        status, _timeline, state = self._read()
        if state.screen != "focus" or not shows_focus_again(
            state.ask, self._first_well()
        ):
            self._warn(QUESTION_CHANGED)
            self.refresh()
            self.tick()
            return
        if status.halted:
            self._warn(SCAN_HALTED)
            return
        if self.page.is_live:
            self._go_on_after_live = False
            self._again_after_live = True
        else:
            self._focus_again_now()
        self.tick()

    def _focus_again_now(self) -> None:
        """Ask the page to focus the first well again, and say on the warning line a refusal that started nothing."""
        ended = self.page.activities_ended
        self.page.focus_first_again()
        status = self.page.status()
        if (
            status.running is None
            and self.page.activities_ended == ended
            and status.outcome
        ):
            # Nothing started: the session's refusal is the strip's outcome (``say``).
            self._warn(status.outcome)

    def _first_well(self) -> str | None:
        """The first well clicked: the reference of ``well-planes``, the recipe's restart subject (D94)."""
        selection = self.page.selection
        return selection[0] if selection else None

    def on_condenser(self) -> None:
        """*Set condenser*: the select's label, sent as it is, on the focus screen only (m5 §31 D2, D6, FM-169).

        The state is read again here, on the server: the button the browser draws belongs to
        the screen it was drawn for, and a tab that fell behind may press it on another. Pick,
        then press, with no confirmation: a condenser turn drives nothing towards the sample
        (m2 §14.2 D4). Whether it runs is the page's to say: a press while another activity
        goes is refused with that activity's name, and one during Live runs between two frames
        and does not end Live. The outcome is the line under the row, from the tick that follows.

        Raises:
            ValueError: Nothing is chosen on the select.
        """
        _status, _timeline, state = self._read()
        if state.screen != "focus":
            return
        label = self.condenser_select.value
        if label is None:
            raise ValueError("choose a condenser position first")
        self.page.condenser(str(label))
        self.tick()

    def on_tap(self, event: Any) -> None:
        """A tap on the large map: the well under it is chosen, or not, while the plate screen is drawn.

        The state is read again (FM-169): a tab whose map is hidden, or one drawn before the
        recipe went on, must not change the wells the worker reads at each step.
        """
        _status, _timeline, state = self._read()
        if state.screen != "plate":
            return
        well = self.big_map.well_at(float(event.x), float(event.y))
        if well is not None:
            self.page.toggle(well.name)
        self.refresh()
        self.tick()

    def on_resume(self) -> None:
        """*Resume*, in the header while the stand is halted: a STOP halts it, and *Try again* is refused until the halt is cleared.

        The page's own refusal (an activity goes) is the line. The button is the bench's, kept
        in the tool so that a STOP does not send the operator to the bench to clear it.
        """
        self.page.resume()
        self.tick()

    def on_whole_plate(self) -> None:
        """*Whole plate*: the zoom and the whole plate's map both framed on the whole plate (m5 §30.9 D24).

        The zoom shows the whole plate until the stage or the scan changes wells (it is framed
        again only on a change, ``_draw_cross``); the small map's wheel zoom is undone. Read
        again on the server, like every handler (FM-169): a tab whose maps are hidden does
        nothing.
        """
        _status, _timeline, state = self._read()
        if state.screen not in ("focus", "going", "marks"):
            return
        self.plate_map.frame_well(None)
        self.well_map.frame_well(None)

    def on_clear(self) -> None:
        """*Clear the wells*: the page's own way to empty the selection (the bench's *Wells* box emptied)."""
        _status, _timeline, state = self._read()
        if state.screen != "plate":
            return
        self.page.select_text("")
        self.refresh()
        self.tick()

    def on_choose_plate(self, name: str) -> None:
        """The plate chosen on the Select: the page's plate, which clears the wells of the old one.

        Choosing the entry that says *Choose the plate* names nothing, and the list goes back to
        what the page holds.
        """
        if self._syncing_plate:
            return
        _status, _timeline, state = self._read()
        if state.screen != "plate" or not name:
            # A stale tab, or a Select moved by hand mid-recipe: the plate is not changed
            # under a recipe that has registered it. The Select goes back to the page's.
            self._sync_plate()
            return
        self.page.choose_plate(name)
        self.refresh()
        self.tick()

    def _sync_plate(self) -> None:
        """Show the page's plate on the Select, or the entry that asks for one while nothing named it, without choosing it again."""
        shown = self.page.plate if self.page.plate_chosen else ""
        if self.plate_select.value == shown:
            return
        self._syncing_plate = True
        try:
            self.plate_select.value = shown
        finally:
            self._syncing_plate = False

    def on_choose_recipe(self, name: str) -> None:
        """The *Recipe* select: the page's choice, until the first stamp of the run document fixes it (timelapse D34, D35).

        The state is read again here, on the server (FM-169): a select moved on a screen that is
        not the plate's, or after a stamp was written (another tab pressed first), is refused in
        the page's words, and the select goes back to what the page holds. A choice is the page's
        and so every tab's: the other tabs draw it at their next tick.
        """
        if self._syncing_recipe:
            return
        _status, timeline, state = self._read()
        if state.screen != "plate":
            self._sync_recipe(timeline)
            return
        refused = self.page.choose_recipe(name)
        if refused:
            self._warn(refused)
            self._sync_recipe(timeline)
            return
        self.refresh()
        self.tick()

    def _sync_recipe(self, timeline: RecipeTimeline | None = None) -> None:
        """Show the recipe the page follows on the select, without choosing it again: the timeline's when the document holds one, else the page's choice."""
        chosen = self.page.recipe_for(timeline) or self.page.recipe_for(None)
        shown = "" if chosen is None else chosen.name
        if self.recipe_select.value == shown:
            return
        self._syncing_recipe = True
        try:
            self.recipe_select.value = shown
        finally:
            self._syncing_recipe = False

    # --- the right half's views (m5 §30.11 D43 to D48) -----------------------------------

    def on_live(self) -> None:
        """*Live*: the stand's frames, so the right half shows them and not the well (D46).

        Switched after the page took the press: a Live that is refused (another activity goes)
        leaves the view as it was.
        """
        self.page.live(True)
        if self._right != "frames":
            self._show_right("frames")

    def on_right_view(self, value: str) -> None:
        """The radio: *Frames* or *Well*, read again on the server (FM-169).

        A stale tab, or a radio moved on a screen that has no image, goes back to the view the
        tab holds. Choosing *Well* from a field's frame is the way back, as *Back to the well*.
        """
        if self._syncing_right:
            return
        _status, _timeline, state = self._read()
        wanted: Literal["frames", "well"] = "well" if value == WELL_VIEW else "frames"
        if state.screen not in ("focus", "going") or (
            wanted == "frames" and self._right == "frames"
        ):
            self._sync_right_view()
            return
        if wanted == "well" and self._right == "well":
            return
        self._show_right(wanted)
        self.tick()

    def on_mosaic_well(self, value: str | None) -> None:
        """The well select: that well, and it holds until the next scan (D45); read again on the server (FM-169)."""
        if self._syncing_well or not value:
            return
        _status, _timeline, state = self._read()
        mosaics = self.page.mosaics()
        if (
            state.screen not in ("focus", "going", "marks")
            or mosaics is None
            or value not in mosaics.wells()
        ):
            return
        self._pick_well(value)
        if self._right == "well":
            self._draw_well(mosaics)
        self.tick()

    def _pick_well(self, well: str) -> None:
        """Show ``well``'s picture, as the operator's choice, and no field's frame in place of it (D45, D52): what the well select and a visit to a mark share."""
        self._mosaic_well = well
        self._mosaic_chosen = True
        self._mosaic_drawn = None
        if self._right == "field":
            self._right = "well"
            self.mosaic_back.visible = False

    def on_mosaic_back(self) -> None:
        """*Back to the well*: the well again, after a field's frame (D45)."""
        _status, _timeline, state = self._read()
        if state.screen in ("focus", "going") and self._right == "field":
            self._show_right("well")
            self.tick()

    def on_mosaic_tap(self, x: float, y: float) -> None:
        """A click on the well's picture opens the field under it whole, or says in the title why nothing changed (D43).

        Read again on the server (FM-169): only *Well* takes a click, on the screens that show
        the image. The point is the drawn picture's (the view's data are its pixels times the
        canvas's ``um_per_px``); the flips are undone, and the stage point finds the last placed
        field whose frame holds it. The file is read here, on the server's loop, and the
        picture's own is left as it was when it cannot be: the sentence is the system's words
        without a path of this PC (FM-50, FM-125).
        """
        _status, _timeline, state = self._read()
        if state.screen not in ("focus", "going", "marks") or self._right != "well":
            return
        mosaics = self.page.mosaics()
        well = self._mosaic_well
        picture = None if mosaics is None or well is None else mosaics.picture(well)
        if mosaics is None or well is None or picture is None:
            return
        title = _mosaic_title(picture, marks=state.screen == "marks")
        stage_x, stage_y = picture_point(picture.canvas, self._flips(), x, y)
        if state.screen == "marks":
            self._on_mark_tap(well, stage_x, stage_y, self._radius_um(picture))
            return
        field = mosaics.field_at(well, stage_x, stage_y)
        if field is None:
            self.image_view.figure.title.text = f"{title}; {MOSAIC_NO_FIELD}"
            return
        run_dir = self.page.run_doc.parent
        try:
            image = read_field(run_dir, field)
            if image.ndim != 2:
                raise ValueError(f"it is not a 2-D image (shape {image.shape})")
            height, width = image.shape
            self.image_view.show(
                image,
                bit_depth=0,
                pixel_size_um=_pixel_um(picture.matrix_um_per_px),
                title=MOSAIC_FIELD_TITLE.format(
                    name=field.name, width=width, height=height, dtype=image.dtype
                ),
                max_side_px=STILL_MAX_SIDE_PX,
            )
        except Exception as exc:
            # A file of the run folder is data (FM-125): any failure is a line, by its words.
            words = words_of(exc, run_dir)
            log.warning("the field %s could not be opened (%s)", field.name, words)
            self.image_view.figure.title.text = f"{title}; {field.name}: {words}"
            return
        self._right = "field"
        self.mosaic_back.visible = True

    def _on_mark_tap(
        self, well: str, x_um: float, y_um: float, radius_um: float
    ) -> None:
        """A tap on the mosaic of the marks screen (timelapse D27): mark or unmark, or with Drive armed go to the mark.

        Drive off, the page adds or removes a mark and says which (``click_mark``). Drive
        armed, a tap on a mark drives the stage there and disarms Drive; a tap off every mark
        moves nothing and says so, unless a drive would be refused anyway (the standing line
        then says what comes first). While a drive goes a tap with Drive armed is dropped and
        said on the line, and Drive stays armed (§4.8 D81). A drive that is refused (Live
        goes, another activity, a closed stand: ``goto_mark`` raises the session's words) is
        the guard's line and leaves Drive armed: the operator clicks the mark again. A drive
        that starts is followed to its end (``_follow_drive``): the line then says where the
        stage is, or why the mark was not reached. The marks are read again on the server for
        both (FM-169).
        """
        if not self.drive_toggle.value:
            self._say_mark(self.page.click_mark(well, x_um, y_um, radius_um=radius_um))
            self.tick()
            return
        if self._say_still_going(self.page.running):
            return
        mark = mark_near(self.page.marks(), well, x_um, y_um, radius_um)
        if mark is None:
            self._say_mark(DRIVE_ON if self._free_to_drive() else "")
            return
        self.page.visit_mark(mark.name)
        self.drive_toggle.value = False
        self._driving = mark.name
        self._say_mark(GOING_TO_MARK.format(name=mark.name), of_the_drive=True)
        self.tick()

    def on_mark_step(self, step: Literal[-1, 1]) -> None:
        """*Next* (``step`` 1) or *Previous* (-1): the stage goes to the mark after or before the current one, in the order of the sheet (timelapse D52, D51).

        The marks are read again here, on the server (FM-169): the order a tab drew is not the
        document's now, and the current mark is the page's. At an end nothing moves and the
        line says which end it is; with no mark at all it says there is none. A visit the
        guard refuses (Live goes, another activity, a closed stand) is the page's line, and
        the current mark does not change (``PlatePage.visit_mark``). While a drive goes,
        nothing is queued and the line says so (``_say_still_going``). Every press on the
        marks screen asks the sheet to show the current card again, also one that changes
        nothing (§4.8 D80).
        """
        if self._shown == "marks" and self._say_unreadable():
            return
        status, _timeline, state = self._read()
        if state.screen != "marks":
            return
        self.sheet_scroll.presses += 1
        if self._say_still_going(status.running):
            return
        order = [m.name for m in ordered_marks(self.page.marks())]
        current = self.page.current_mark()
        target = neighbour(order, current, step)
        if target is not None:
            self._visit(target)
            return
        if not order:
            self._say_mark("")
        else:
            words = FIRST_MARK if step < 0 else LAST_MARK
            self._say_mark(words.format(name=current))

    def _say_unreadable(self) -> bool:
        """Whether the run document cannot be read, said on the marks screen's status line or else the warning line.

        An unreadable document reads as an empty one, whose screen is the plate's: a key or a
        button of the screen the tab shows would be dropped with no word, and the operator
        would believe it was taken (FM-24, FM-229).
        """
        _doc, unreadable = self.page.session.document()
        if unreadable is None:
            return False
        if self._shown == "marks":
            self._say_mark(_unreadable_line(unreadable))
        else:
            self._warn(_unreadable_line(unreadable))
        return True

    def _say_still_going(self, running: str | None) -> bool:
        """Whether a drive to a mark goes, whoever started it, and the line says so: a key, a button or a tap that comes meanwhile is dropped, not queued (timelapse §4.6 D66, m5 §36 D9)."""
        if running != GOTO_POINT:
            return False
        name = self.page.current_mark() or self._driving or "the mark"
        self._say_mark(BUSY.format(name=name), of_the_drive=True)
        return True

    def _free_to_drive(self) -> bool:
        """Whether a tap on a mark would start a drive now: nothing runs, and the stand is connected and not halted (§4.8 D81)."""
        status = self._status
        held = status is not None and (status.halted or not status.connected)
        return self.page.running is None and not held

    def _on_card_go(self, name: str) -> None:
        """A card's *Go to*: a visit, or while a drive goes dropped and said on the marks line, never on the warning line (§4.8 D81)."""
        if self._say_still_going(self.page.running):
            return
        self._visit(name)

    def _visit(self, name: str) -> None:
        """Take the stage to the mark ``name`` and show its well: Next, Previous and a card's *Go to* (timelapse D52, D53).

        Raises:
            ValueError: No mark of that name (another tab removed it): the guard says it.
            RuntimeError: The visit was refused (``PlatePage.visit_mark``).
        """
        mark = next((m for m in self.page.marks() if m.name == name), None)
        if mark is None:
            raise ValueError(f"{name} is not a mark of this plate")
        self.page.visit_mark(name)
        self._driving = name
        self._pick_well(mark.well)
        self._say_mark(GOING_TO_MARK.format(name=name), of_the_drive=True)
        self.tick()

    def _on_card_tick(self, name: str, ticked: bool) -> None:
        """A card's checkbox: tick or untick ``name`` on the server and say the line (timelapse D53).

        The session reads the marks again and refuses a mark that is gone (FM-169); the sheet is
        built again from the document at the next draw whatever the line says, so that a box
        the browser flipped for a refused tick is put back.
        """
        self._say_mark(self.page.tick_mark(name, ticked))
        self._sheet_key = None
        self.tick()

    def _on_mark_key(self, action: str) -> None:
        """An action of ``MARK_KEYS`` on the marks screen (timelapse §4.6 D66).

        ``leave`` is never dropped: no mark is current any more, Drive goes off and nothing
        moves. ``next`` and ``previous`` are the buttons'. ``keep`` and ``drop`` tick and
        untick the current mark and do not go on to the next one, and never remove a mark;
        with none current they write nothing and say the standing line (§4.8 D81).
        """
        if action == "leave":
            self.page.clear_current_mark()
            self.drive_toggle.value = False
            self._say_mark("")
            self.tick()
            return
        if action in ("next", "previous"):
            self.on_mark_step(1 if action == "next" else -1)
            return
        if self._say_still_going(self.page.status().running):
            return
        current = self.page.current_mark()
        if current is None or current not in {m.name for m in self.page.marks()}:
            self._say_mark("")
            # The view's marks are stale when another tab removed the current one.
            self.tick()
            return
        self._on_card_tick(current, action == "keep")

    def _on_well_key(self, press: KeyPress) -> None:
        """``N`` or ``P`` on the choice screen with the editor closed: the next or previous well of the well select, in its order (timelapse §4.6 D67).

        At an end nothing changes, as the editor's ``N`` at its last field. In *The shift*,
        whose well select is hidden, a key would change a well nobody sees: it does nothing.
        """
        action = WELL_KEYS.get(press.key)
        if action is None or self._shift_view:
            return
        step: Literal[-1, 1] = 1 if action == "next" else -1
        wells = [well for _label, well in self._choice_options]
        target = neighbour(wells, self._choice_well, step)
        if target is not None:
            self.on_choice_well(target)

    def _say_mark(self, words: str, *, of_the_drive: bool = False) -> None:
        """Keep the last action's words on the marks screen's one status line (timelapse §4.6 D69); ``""`` lets it say where the stage is again.

        ``of_the_drive`` marks *Going to* and *Still going to*, which the line drops once
        nothing runs, or once another activity runs: a drive that ended done leaves the line
        saying where the stage is. A refusal that says ``mark when it ends`` (a tick or a click
        while an activity goes) is dropped the same way, known by its own words and not by a
        status read, which an activity that ends during the press would get wrong. All words
        go when the current mark or the halt changes (§4.8 D81): another tab's visit, or a
        *Resume*, makes what they said untrue.
        """
        self._mark_words = words
        self._mark_words_passing = of_the_drive or words.endswith(_MARK_WHEN_IT_ENDS)
        self._mark_said = (
            self.page.running,
            self.page.current_mark(),
            self._status is not None and self._status.halted,
        )
        self._draw_mark_line()

    def _draw_mark_line(self) -> None:
        """The marks screen's one line: the last action's words, else where the stage is among the marks or what comes before ``N`` (D69, §4.8 D81).

        The stand's state is the last tick's (up to a second old), so that the line costs no
        status read.
        """
        status = self._status
        text = self._mark_words or mark_standing_line(
            self._view_marks(),
            self.page.current_mark(),
            running=None if status is None else status.running,
            halted=status is not None and status.halted,
            connected=status is None or status.connected,
            going_to=self._driving or "the mark",
        )
        if self.mark_note.object != text or self.mark_note.visible != bool(text):
            _say(self.mark_note, text)

    def _follow_mark_line(self, status: PageStatus, state: ToolState) -> None:
        """``_draw_mark_line`` for a tick on the marks screen: the words whose facts no longer hold go first."""
        if state.screen != "marks":
            return
        if self._mark_words and self._mark_words_are_over(status):
            self._mark_words, self._mark_words_passing = "", False
        self._draw_mark_line()

    def _mark_words_are_over(self, status: PageStatus) -> bool:
        """Whether what the line's words were said about no longer holds (timelapse §4.8 D81)."""
        running, current, halted = self._mark_said
        if current != self.page.current_mark() or halted != status.halted:
            return True
        if not self._mark_words_passing:
            return False
        # A recorded ``None`` (the drive ended before the words were kept) goes only when
        # nothing runs, else at the next activity's end.
        return status.running is None or (
            running is not None and status.running != running
        )

    def _forget_the_mark_line(self) -> None:
        """No action's words and no drive followed: a new document, or the screen left (D69)."""
        self._driving = None
        self._mark_words = ""
        self._mark_words_passing = False
        self._mark_said = (None, None, False)
        _say(self.mark_note, "")

    def _follow_drive(self, status: PageStatus) -> None:
        """Say why a drive to a mark did not get there, on the marks screen's line, at the first tick that finds it over (timelapse D27, §4.6 D69).

        The marks screen draws no outcome of the strip's, and a drive that failed after it
        started (a soft limit, an autofocus that stays on, a STOP) would leave *Going to* for
        a stage that did not go there. A drive that ended done says nothing: the line then
        says where the stage is (``drive_end_words``). Said once.
        """
        if self._driving is None or status.running is not None:
            return
        name, self._driving = self._driving, None
        words = drive_end_words(name, status.outcome, title=tool_title(GOTO_POINT))
        if words:
            self._say_mark(words)

    def _radius_um(self, picture: WellPicture) -> float:
        """``MARK_RADIUS_PX`` screen pixels in the picture's micrometres, at the zoom the browser shows (timelapse D27).

        The figure's width in screen pixels and its x range are the browser's, synchronised
        with the server. Before the browser has sent them (no layout yet, a test), the picture
        fitted into the view's least height stands for the zoom: a radius at least as large as
        the one drawn, never a click that cannot reach a mark.
        """
        figure = self.image_view.figure
        try:
            # Bokeh raises on a read-only property the browser never set (``UnsetValueError``,
            # a ``ValueError``): no layout yet.
            width_px = figure.inner_width
            start, end = figure.x_range.start, figure.x_range.end
        except ValueError:
            width_px = start = end = None
        if (
            isinstance(width_px, (int, float))
            and width_px > 0
            and isinstance(start, (int, float))
            and isinstance(end, (int, float))
            and math.isfinite(start)
            and math.isfinite(end)
            and end > start
        ):
            return MARK_RADIUS_PX * (end - start) / width_px
        canvas = picture.canvas
        extent_um = max(canvas.width_px, canvas.height_px) * canvas.um_per_px
        return MARK_RADIUS_PX * extent_um / FRAME_MIN_PX

    @staticmethod
    def _spot_look(mark: Mark, current: str | None) -> tuple[str, str]:
        """The text and the colour a mark's circle has: its name, in brackets while it is the current one, in cyan when it is ticked and in amber when it is not (timelapse D53)."""
        text = f"[{mark.name}]" if mark.name == current else mark.name
        colour = MARK_SPOT_COLOUR if mark.ticked else MARK_UNTICKED_COLOUR
        return text, colour

    def _spots_of(
        self, picture: WellPicture, marks: tuple[Mark, ...], current: str | None
    ) -> tuple[Spot, ...]:
        """The well's marks as circles on its drawn picture, each with its name (timelapse D27, D53)."""
        flips = self._flips()
        spots: list[Spot] = []
        for mark in marks:
            if mark.well != picture.well:
                continue
            row, col = drawn_point(picture.canvas, flips, mark.x_um, mark.y_um)
            text, colour = self._spot_look(mark, current)
            spots.append(Spot(row=row, col=col, colour=colour, text=text))
        return tuple(spots)

    def _flips(self) -> MapFlips:
        """How the maps face the operator, which the well's picture is drawn as (D39); none when the profile cannot say."""
        view = self._view
        return MapFlips() if view is None else (view.facing or MapFlips())

    def _sync_right_view(self) -> None:
        """Show the view this tab holds on the radio, without choosing it again."""
        shown = WELL_VIEW if self._right in ("well", "field") else FRAMES_VIEW
        if self.right_view.value == shown:
            return
        self._syncing_right = True
        try:
            self.right_view.value = shown
        finally:
            self._syncing_right = False

    def _show_right(self, view: Literal["frames", "well"]) -> None:
        """Make ``view`` the right half's: its radio, no way back from a field, and its picture (D45, D46).

        *Frames* shows the frame the view drew last, or the screen's words when it took it off;
        a frame the stand takes from now on is drawn by the frame tick. *Well* draws the well
        chosen, from nothing.
        """
        self._right = view
        self.mosaic_back.visible = False
        self._sync_right_view()
        if view == "well":
            self._mosaic_drawn = None
            self._draw_well(self.page.mosaics())
        elif self._last_frame is not None:
            self._show_frame(self._last_frame)
        else:
            self.image_view.clear(
                GOING_NO_FRAME if self._shown == "going" else NO_FRAME_YET
            )

    def _follow_mosaics(self, state: ToolState) -> None:
        """What a tick does for the wells' mosaics: the switch at the map's end, the controls, and the well when it changed (D45, D46).

        The page's mosaics are read once. A builder this view has not followed yet is a new
        scan: the choice of a well is over, and a view opened after the scan ended (it never
        saw it go) offers the well and does not switch to it. The first tick that finds the one
        it follows ended ``done`` switches once to the well, on the zoom's well when that has a
        picture, else the first scanned. The well is drawn again only when its count of placed
        fields, or whether it is imaged, changed (FM-145).
        """
        mosaics = self.page.mosaics()
        opened_late = not self._mosaic_read
        self._mosaic_read = True
        wells: tuple[str, ...] = ()
        imaging = None
        ended = None
        if mosaics is not None:
            ended = mosaics.ended()
            wells = mosaics.wells()
            imaging = mosaics.imaging()
            if state.screen == "marks":
                # The plate's order, the sheet's and *Next*'s (D51, timelapse §4.6 D70): the
                # builder's is the scan's, B3 before B2.
                wells = tuple(sorted(wells, key=well_sort_key))
            if mosaics.run_id != self._mosaic_run:
                self._mosaic_run = mosaics.run_id
                self._mosaic_chosen = False
                if opened_late and ended != "running":
                    self._mosaic_switched = mosaics.run_id
        self._choose_the_well(wells, imaging)
        if (
            mosaics is not None
            and wells
            and ended == "done"
            and self._mosaic_switched != mosaics.run_id
            # The choice's picture is the image's, drawn by ``_draw_choice``: the well's own
            # would draw over its layers.
            and state.screen not in ("choice", "done")
        ):
            self._mosaic_switched = mosaics.run_id
            self._mosaic_well = (
                self._zoom_well if self._zoom_well in wells else wells[0]
            )
            self._show_right("well")
        if state.screen == "marks":
            # The marks screen's right half is the well's mosaic, and Live's frames while Live
            # goes (timelapse D27): it follows Live, and offers no radio.
            wanted: Literal["frames", "well"] = (
                "frames" if self.page.is_live else "well"
            )
            if self._right != wanted:
                self._show_right(wanted)
        if state.screen == "marks" and wells and not self._mosaic_chosen:
            # Until the operator chooses a well (D70), the picture is the current mark's well
            # (a reload, a second tab: §4.8 D82), else the plate's first, where the sheet
            # starts, over the zoom's or the one the scan ended on.
            current = self.page.current_mark()
            well = next((m.well for m in self._view_marks() if m.name == current), None)
            self._mosaic_well = well if well in wells else wells[0]
        halves = state.screen in ("focus", "going", "marks")
        offered = halves and ended is not None and (ended == "running" or bool(wells))
        self.right_view.visible = offered and state.screen != "marks"
        self._sync_well_select(wells, imaging)
        in_well = self._right in ("well", "field")
        self.mosaic_well.visible = (
            (offered or (state.screen == "marks" and bool(wells)))
            and in_well
            and len(wells) >= 2
        )
        self.mosaic_back.visible = offered and self._right == "field"
        if halves and self._right == "well":
            self._draw_well(mosaics)

    def _choose_the_well(self, wells: tuple[str, ...], imaging: str | None) -> None:
        """The well drawn: the one being imaged until the operator chooses, else the one it was, the zoom's, or the first (D45)."""
        if not wells:
            return
        if not self._mosaic_chosen and imaging is not None:
            self._mosaic_well = imaging
        elif self._mosaic_well not in wells:
            self._mosaic_well = (
                self._zoom_well if self._zoom_well in wells else wells[0]
            )

    def _sync_well_select(self, wells: tuple[str, ...], imaging: str | None) -> None:
        """The select's options (the well imaged says so) and its value, written only when they changed, and without choosing (FM-145)."""
        options = tuple((f"{w} (imaging)" if w == imaging else w, w) for w in wells)
        self._syncing_well = True
        try:
            if options != self._mosaic_options:
                self._mosaic_options = options
                _set_options(self.mosaic_well, options)
            if self._mosaic_well is not None and (
                self.mosaic_well.value != self._mosaic_well
                and self._mosaic_well in wells
            ):
                self.mosaic_well.value = self._mosaic_well
        finally:
            self._syncing_well = False

    def _draw_well(self, mosaics: WellMosaics | None) -> None:
        """Draw the chosen well's picture with its red boxes, when what was drawn is not what it is now (D45, FM-145).

        The count of placed fields is asked first, without a copy: a well that is still costs
        nothing at the tick. While the well is imaged it is sent at the live stride (1000 px,
        7 ms), once finished whole (2000 px), once.
        """
        well = self._mosaic_well
        counted = None if mosaics is None or well is None else mosaics.count(well)
        if mosaics is None or well is None or counted is None:
            if self._mosaic_drawn != _NO_WELL:
                self._mosaic_drawn = _NO_WELL
                self._spots_drawn = ()
                self.image_view.clear(MOSAIC_NO_PICTURE)
            return
        # The marks are the view's, read with the document at a refresh (``_shared`` holds them),
        # never a read of the file here (FM-145).
        marks = tuple(m for m in self._view_marks() if m.well == well)
        current = self.page.current_mark()
        marking = self.state is not None and self.state.screen == "marks"
        # A tick, a visit and a removal each change how a circle looks (D53): the picture is
        # drawn again when any of them does, or when the screen changes what its title says a
        # click does, and only then.
        if (
            self._mosaic_drawn == (mosaics.run_id, well, *counted)
            and marking == self._mosaic_marking
            and tuple(self._spot_look(m, current) for m in marks)
            == tuple((spot.text, spot.colour) for spot in self._spots_drawn)
        ):
            return
        picture = mosaics.picture(well)
        if picture is None:
            return
        self._mosaic_drawn = (mosaics.run_id, well, picture.placed, picture.imaging)
        self._mosaic_marking = marking
        flips = self._flips()
        spots = self._spots_of(picture, marks, current)
        self._spots_drawn = spots
        self.image_view.show(
            drawn_grey(picture, flips),
            bit_depth=8,
            pixel_size_um=picture.canvas.um_per_px,
            boxes=missing_boxes(picture, flips),
            title=_mosaic_title(picture, marks=marking),
            note=_mosaic_note(picture),
            max_side_px=LIVE_MAX_SIDE_PX if picture.imaging else STILL_MAX_SIDE_PX,
            # The picture is the 8 bits the builder stretched, its dark grey the pixels no frame
            # reached: a second stretch by the view would turn that grey white (D39).
            stretch=False,
            spots=spots,
        )

    def _view_marks(self) -> tuple[Mark, ...]:
        """The marks of the document the last refresh read, every well's (timelapse D27, D28)."""
        view = self._view
        return () if view is None else view.marks

    # --- the field editor at the 40x (m5 §36) -------------------------------------------

    def _build_the_editor(self) -> None:
        """The editor's widgets, its state and its handlers (m5 §36.2 D1, D9): one of each per view (FM-151, FM-174)."""
        self._editing = False
        self._edit_bounds: tuple[float, float] = (0.0, 0.0)
        #: The frame drawn in the editor, the walk's times ``(key to image, move, frame)``, the
        #: map's key and what it was drawn with (for its clicks), and *Choose again* armed.
        self._edit_frame: Frame | None = None
        self._edit_frame_is_live = False
        self._edit_live_ended = False
        #: The list's key (``_RouteRecord.key``) the frame shown was drawn with.
        self._edit_drawn_key: tuple[Any, ...] | None = None
        #: Live's title and layers, kept for the visit and the list they were made for.
        self._edit_live_of: (
            tuple[FieldVisit, RouteResult | None, str, list[Overlay]] | None
        ) = None
        self._edit_times: list[tuple[float, float, float]] = []
        self._edit_timed: int | None = None
        self._edit_map_key: tuple[Any, ...] | None = None
        self._edit_map_of: tuple[Any, MapFlips, str] | None = None
        self._choose_again_armed_s: float | None = None
        self._monotonic: Callable[[], float] = time.monotonic
        # No toolbar over the well's picture: its nine icons say nothing to the operator, and the
        # wheel zoom is still the figure's active scroll (m5 §38 D3.4, F6). Its height follows the
        # window's, so that the buttons under it lie in the stand's 620 px window, and it draws no
        # scale bar, whose box would cover part of a 160 px high picture (m5 §39 D2, D3).
        self.edit_map = ImageView(
            height_px=EDIT_MAP_MIN_PX,
            fit_window_below_px=EDIT_MAP_BELOW_PX,
            fit_window_max_px=EDIT_MAP_PX,
            range_padding=0.0,
            toolbar_location=None,
            scale_bar=False,
        )
        self.edit_map.figure.name = EDIT_MAP_NAME
        self.edit_map.clear(TIME_TARGET)
        #: The editor's own card (FM-174: a panel is in one place), drawn at every refresh.
        self.edit_panel = _StatePanel()
        self.field_line = _prose()
        self.edit_problems_line = _prose()
        # The three lines the operator reads last, small and quiet as the card's why is.
        side_note = {"font-size": SMALL_EM, "color": QUIET}
        self.time_line = _prose(styles=dict(side_note))
        self.light_line = _prose(styles=dict(side_note))
        self.edit_focus_line = _prose(styles=dict(side_note))
        _say(self.edit_focus_line, FOCUS_LINE)

        def button(label: str, action: str) -> Any:
            made = pn.widgets.Button(
                label=label,
                width=EDIT_BUTTON_PX,
                margin=(2, 2),
                css_classes=[EDIT_NAME],
                stylesheets=[_EDIT_BUTTON_SHEET],
            )
            made.on_click(
                self._guarded(lambda event: self.on_action(action, shift=False))
            )
            return made

        self.edit_buttons = {
            "previous": button(EDIT_PREVIOUS_LABEL, "previous"),
            "next": button(EDIT_NEXT_LABEL, "next"),
            "delete": button(DELETE_LABEL, "delete"),
            "add": button(ADD_LABEL, "add"),
            "undo": button(UNDO_LABEL, "undo"),
            "redo": button(REDO_LABEL, "redo"),
            "retake": button(RETAKE_LABEL, "retake"),
            "live": button(LIVE_LABEL, "live"),
        }
        # A group of buttons, not a select: a focused select keeps the arrows (the key listener
        # sends none from a ``SELECT``), so a step once picked nudged nothing (m5 §39 D5). Panel
        # draws no label for the group: its words are a line of their own on its left.
        self.nudge_step = pn.widgets.RadioButtonGroup(
            options={f"{step:g} um": step for step in NUDGE_STEPS_UM},
            value=DEFAULT_NUDGE_UM,
            margin=(5, 10, 5, 0),
        )
        self.edit_save_button = pn.widgets.Button(
            label=SAVE_LABEL,
            color="primary",
            sizing_mode="stretch_width",
            max_width=ACTION_MAX_PX,
            height=48,
        )
        self.back_button = pn.widgets.Button(
            label=BACK_LABEL, sizing_mode="stretch_width", css_classes=[EDIT_NAME]
        )
        self._build_the_cells_row()
        b = self.edit_buttons
        # The order of a screen that asks (m5 §38 D3.4): the card, the one action and the way
        # back, so that both lie in the stand's 620 px window (they were at y 813 and 871 of
        # 800); then the picture, the field and the two rows of buttons; the problems' line over
        # the step, read before Save while the step is a setting (§39 D4); the side lines last.
        self.edit_column = pn.Column(
            self.edit_panel.panel,
            self.edit_save_button,
            self.back_button,
            self.edit_map.panel(),
            self.field_line,
            pn.Row(
                b["previous"],
                b["next"],
                b["delete"],
                b["add"],
                sizing_mode="stretch_width",
                margin=0,
            ),
            pn.Row(
                b["undo"],
                b["redo"],
                b["retake"],
                b["live"],
                sizing_mode="stretch_width",
                margin=0,
            ),
            self.edit_problems_line,
            # No margin between the two: the words need 159 px on one line and 151 were left
            # to them at Panel's own margins, so they wrapped and the step's row ran to y 618
            # of the 620 (measured, #1150).
            pn.Row(
                _prose(STEP_LABEL, align="center", margin=(5, 0, 5, 10)),
                self.nudge_step,
                sizing_mode="stretch_width",
                margin=0,
            ),
            self.time_line,
            self.light_line,
            self.edit_focus_line,
            width=CHOICE_LEFT_PX,
            visible=False,
        )
        # One listener a view (m5 §36 D9): the keys of the editor, of the marks screen and of
        # the choice's wells; the server acts by the screen it reads (``on_key``).
        self.keys = KeyListener(
            keys=list(dict.fromkeys([*EDIT_KEYS, *MARK_KEYS, *WELL_KEYS]))
        )
        self.keys.on_key(self._guarded(self.on_key))
        self.walk_button.on_click(self._guarded(lambda event: self.on_walk()))
        self.back_button.on_click(self._guarded(lambda event: self.on_back()))
        self.edit_save_button.on_click(self._guarded(lambda event: self.on_button()))
        self.edit_map.on_tap(self._guarded(self.on_map_tap))

    def _build_the_cells_row(self) -> None:
        """The one row under the 40x frame: *Cells*, *All right* and what the model said (m5 §41 D4, D10)."""
        #: The clicks are the cells' in the mode: one of the view's own (FM-151), off when the
        #: editor opens. ``_cells_drawn`` is what the boxes and the line were last drawn from.
        self._cells_mode = False
        self._cells_drawn: tuple[Any, ...] | None = None
        self.cells_button = pn.widgets.Toggle(
            label=CELLS_LABEL,
            width=EDIT_BUTTON_PX,
            margin=(2, 2),
            css_classes=[EDIT_NAME],
            stylesheets=[_EDIT_BUTTON_SHEET],
        )
        # The key sets the toggle too: its own watcher then finds the mode already there.
        self.cells_button.param.watch(
            self._guarded(
                lambda event: self.on_action("cells", shift=False),
                muted=lambda: self.cells_button.value == self._cells_mode,
            ),
            "value",
        )
        self.accept_button = pn.widgets.Button(
            label=ACCEPT_LABEL,
            width=EDIT_BUTTON_PX,
            margin=(2, 2),
            css_classes=[EDIT_NAME],
            stylesheets=[_EDIT_BUTTON_SHEET],
        )
        self.accept_button.on_click(
            self._guarded(lambda event: self.on_action("accept", shift=False))
        )
        self.cells_line = _prose(align="center", margin=(2, 8))
        self.cells_row = pn.Row(
            self.cells_button,
            self.accept_button,
            self.cells_line,
            sizing_mode="stretch_width",
            margin=0,
            visible=False,
        )

    def _edit_route(self) -> RouteResult | None:
        """The list the editor walks: the proposal with the edits, as the last refresh read it (D3)."""
        good = self._route_good
        return None if good is None else good.result

    def on_walk(self) -> None:
        """*Look at the fields at the 40x*: the editor, and a visit of the first field of the well the select names (D1).

        Read again on the server (FM-169): off the question, or with no usable list, nothing
        opens. The session refuses the rest (a dry run, Live, an activity) in its words.
        The visit is stamped here, before the reads below, so that the first field's time
        is the time from the press (D13).
        """
        asked_s = self._monotonic()
        _status, _timeline, state = self._read()
        self.refresh()
        route = self._edit_route()
        if state.screen != "choice" or route is None or not route.positions:
            self._warn(NOT_AT_THE_FIELDS)
            return
        if FIELDS_EDIT not in self.page.session.registry().plugins:
            self._warn(NO_FIELDS_EDIT)
            return
        well = self._choice_well
        first = next((p for p in route.positions if p.well == well), route.positions[0])
        self._editing = True
        self._edit_frame = None
        self._edit_live_of = None
        self._edit_times = []
        self._edit_timed = None
        self._edit_map_key = None
        self._set_cells_mode(False)
        self._cells_drawn = None
        self.image_view.clear(TIME_TARGET)
        # Before the first visit, so that its frame goes to the model (m5 §41 D1, D3).
        self.page.start_cells()
        self._ask(lambda: self.page.visit_field(first.name, asked_s=asked_s))
        self.tick()

    def on_back(self) -> None:
        """*Back to the band* (``Escape``): the choice's column and picture again, nothing lost (D1)."""
        self._leave_the_editor()
        self.tick()

    def _leave_the_editor(self) -> None:
        self._editing = False
        self._edit_frame = None
        self._edit_live_of = None
        self._edit_map_key = None
        self._choice_drawn = None
        self._cells_drawn = None
        self.edit_column.visible = False
        self.cells_row.visible = False
        self._draw_enlarged_line()

    def _set_cells_mode(self, on: bool) -> None:
        """Turn the cells mode on or off, the button and the card with it."""
        self._cells_mode = on
        self.cells_button.value = on
        self._draw_edit_card()

    def _draw_edit_card(self) -> None:
        """The editor's card in the mode this view is in (m5 §43 D4): per view (FM-151), at the press of ``C`` as at the tick."""
        self.edit_panel.show_card(EDIT_CARD_CELLS if self._cells_mode else EDIT_CARD)

    def _draw_cells(self) -> None:
        """The boxes of the frame's cells and the line under it, drawn when they changed, and only then (m5 §41 D9, FM-145).

        Read from the session's memory at the frame tick. Only the frame of the editor's visit
        has them: a Live frame shows none. The picture is not sent again (``set_boxes``).
        """
        frame = self._edit_frame
        cells = None
        if frame is not None and not self._edit_frame_is_live:
            found = self.page.field_cells()
            if found is not None and found.proposal.number == frame.number:
                cells = found
        key = (
            self._cells_mode,
            None if cells is None else (cells.proposal, cells.check, cells.before),
        )
        if key == self._cells_drawn:
            return
        self._cells_drawn = key
        if cells is None or frame is None:
            self.image_view.set_boxes(())
        else:
            check = cells.check
            classes = cells.proposal.classes if check is None else check.classes
            shown = shown_cells(cells, pixel_size_um=frame.pixel_size_um)
            self.image_view.set_boxes(cell_boxes(shown, classes))
        _say(self.cells_line, cells_line(cells, mode=self._cells_mode))

    def _cells_seen(self, number: int) -> bool:
        """The classes of frame ``number`` are drawn: a click or *All right* judges only what was on screen."""
        drawn = None if self._cells_drawn is None else self._cells_drawn[1]
        if drawn is None:
            return False
        proposal, check, _before = drawn
        return proposal.number == number and (
            check is not None or proposal.state == "done"
        )

    def _cells_unseen(self, number: int) -> str:
        """Why the classes of frame ``number`` cannot be judged from what is drawn; ``""`` when they can (m5 §41 D5).

        The answer may have come since the last frame tick: it is drawn now and judged at
        the next press, never before the user could see it.
        """
        if self._cells_seen(number):
            return ""
        self._draw_cells()
        drawn = None if self._cells_drawn is None else self._cells_drawn[1]
        if drawn is not None and drawn[0].state == "failed":
            return cells_line(FieldCells(*drawn), mode=False)
        return NOT_YET

    def _accept_cells(self) -> None:
        """*All right* (``V``): every class of the frame shown is right (m5 §41 D5)."""
        frame = self._edit_frame
        if frame is None:
            return
        if self.page.is_live or self._edit_frame_is_live:
            self._warn(NO_LIVE_CELLS)
            return
        unseen = self._cells_unseen(frame.number)
        if unseen:
            self._warn(unseen)
            return
        refusal = self.page.accept_cells(frame_number=frame.number)
        if refusal:
            self._warn(refusal)
        self._draw_cells()

    def _ask(self, call: Callable[[], None]) -> None:
        """Make one of the session's calls; a refusal it said on the strip, with nothing started, is said on the warning line too."""
        ended = self.page.activities_ended
        call()
        status = self.page.status()
        if (
            status.running is None
            and self.page.activities_ended == ended
            and status.outcome
        ):
            self._warn(status.outcome)

    def on_key(self, press: KeyPress) -> None:
        """A key, by the screen: the editor's table in the editor, the wells' on the choice screen, the marks' on the marks screen (m5 §36.2 D9, timelapse §4.6 D66, D67).

        Outside the editor the screen is read again on the server (FM-169): a tab whose screen
        changed under it acts on what is there now, and a key of another screen's table does
        nothing.
        """
        if self._editing and self._shown == "choice":
            action = EDIT_KEYS.get(press.key)
            if action is not None:
                self.on_action(action, shift=press.shift)
            return
        table = {"choice": WELL_KEYS, "marks": MARK_KEYS}.get(self._shown or "", {})
        if press.key in table and self._say_unreadable():
            return
        _status, _timeline, state = self._read()
        if state.screen == "choice":
            self._on_well_key(press)
        elif state.screen == "marks":
            mark_action = MARK_KEYS.get(press.key)
            if mark_action is not None:
                self._on_mark_key(mark_action)

    def on_action(self, action: str, *, shift: bool) -> None:
        """One action of the table, from a key or a button: dropped while a field goes (D9)."""
        if not self._editing:
            return
        if action == "back":
            self.on_back()
            return
        if action == "cells":
            # It moves nothing, so it is taken while a field goes.
            self._set_cells_mode(not self._cells_mode)
            self._draw_cells()
            return
        # ``running`` and not ``status()``: a status reads the stand (133 to 464 ms at the
        # Ti2-E), which would come before the stamp of the visit this key asks for (D13).
        if self.page.running == FIELD_ACTIVITY:
            visit = self.page.field_visit()
            going = (visit.name if visit is not None else None) or "the field"
            self._warn(BUSY.format(name=going))
            return
        if action == "accept":
            self._accept_cells()
            return
        if action == "live":
            self.page.live(not self.page.is_live)
            return
        if self._cells_mode and action in _FIELD_EDIT_ACTIONS:
            # Here they would be read as the cell's (m5 §41 D4).
            self._warn(CELLS_MODE_ON)
            return
        route = self._edit_route()
        visit = self.page.field_visit()
        if route is None:
            self._warn(NOT_AT_THE_FIELDS)
            return
        name = None if visit is None else visit.name
        if action in ("next", "previous"):
            target = _neighbour(route, visit, forward=action == "next")
            if target is not None:
                self._ask(lambda: self.page.visit_field(target))
        elif action == "delete":
            if name is None:
                self._warn(OFF_FIELD)
                return
            self._ask(lambda: self.page.delete_field(name))
        elif action == "add":
            self._ask(self.page.add_field_here)
        elif action in ("left", "right", "up", "down"):
            if name is None:
                self._warn(OFF_FIELD)
                return
            step = float(self.nudge_step.value) * (SHIFT_STEPS if shift else 1)
            dx, dy = nudge_delta(
                cast("Side", action), step, matrix=route.matrix_um_per_px
            )
            self._ask(lambda: self.page.recentre_field(name, dx, dy, frame_number=None))
        elif action == "undo":
            self._ask(self.page.undo_field_edit)
        elif action == "redo":
            self._ask(self.page.redo_field_edit)
        elif action == "retake":
            self._ask(self.page.retake_field)
        self.tick()

    def _on_image_tap(self, x: float, y: float) -> None:
        """The image's tap: the editor's frame in the editor, the well's mosaic elsewhere (D8)."""
        if self._editing and self._shown == "choice":
            self.on_frame_tap(x, y)
        else:
            self.on_mosaic_tap(x, y)

    def on_frame_tap(self, x: float, y: float) -> None:
        """A click in the 40x frame: that point becomes the field's centre (D8); in the cells mode, the cell's (m5 §41 D4).

        One matrix for the editor's geometry, the proposal's: a frame of another shape is shown,
        and its clicks are refused (``SHAPE_DIFFERS``). The frame's number goes with the click,
        so a click on a frame the stage has left is refused by the session (``FRAME_CHANGED``).
        """
        route = self._edit_route()
        frame = self._edit_frame
        visit = self.page.field_visit()
        if route is None or frame is None or visit is None:
            return
        if self.page.running == FIELD_ACTIVITY:
            self._warn(BUSY.format(name=visit.name or "the field"))
            return
        # A Live frame is drawn in the editor (D11) but an edit is made on the visit's frame
        # only: say so in the editor's words rather than the session's FRAME_CHANGED, whose
        # "click on the new one" points at a frame that is not there.
        if self.page.is_live:
            self._warn(NO_LIVE_CELLS if self._cells_mode else END_LIVE_FIRST)
            return
        if self._edit_frame_is_live:
            self._warn(NO_LIVE_CELLS if self._cells_mode else LIVE_FRAME_CLICK)
            return
        if self._cells_mode:
            # Never a move: a box's edges are in the frame's pixels, so no half pixel is
            # taken off as for a field's centre.
            unseen = self._cells_unseen(frame.number)
            if unseen:
                self._warn(unseen)
                return
            scale = frame.pixel_size_um if frame.pixel_size_um > 0 else 1.0
            refusal = self.page.click_cell(
                y / scale, x / scale, frame_number=frame.number
            )
            if refusal:
                self._warn(refusal)
            self._draw_cells()
            return
        height, width = frame.image.shape
        if (height, width) != route.image_shape_px:
            self._warn(
                SHAPE_DIFFERS.format(
                    h=height,
                    w=width,
                    H=route.image_shape_px[0],
                    W=route.image_shape_px[1],
                )
            )
            return
        name = visit.name
        if name is None:
            self._warn(OFF_FIELD)
            return
        scale = frame.pixel_size_um if frame.pixel_size_um > 0 else 1.0
        # The view draws pixel ``c`` over ``[c, c + 1)``: its centre is ``c + 0.5``.
        dx, dy = click_delta(
            x / scale - 0.5,
            y / scale - 0.5,
            matrix=route.matrix_um_per_px,
            image_shape_px=route.image_shape_px,
        )
        number = frame.number
        self._ask(lambda: self.page.recentre_field(name, dx, dy, frame_number=number))
        self.tick()

    def on_map_tap(self, x: float, y: float) -> None:
        """A click on the well's picture: a field visits it; off every field the stage goes there (D8)."""
        drawn = self._edit_map_of
        route = self._edit_route()
        if not self._editing or drawn is None or route is None:
            return
        if self.page.running == FIELD_ACTIVITY:
            visit = self.page.field_visit()
            self._warn(BUSY.format(name=(visit.name if visit else None) or "the field"))
            return
        canvas, flips, well = drawn
        stage_x, stage_y = picture_point(canvas, flips, x, y)
        name = field_at(route, well, stage_x, stage_y)
        if name is not None:
            self._ask(lambda: self.page.visit_field(name))
        else:
            self._ask(lambda: self.page.visit_point(well, stage_x, stage_y))
        self.tick()

    def _edit_frame_tick(self) -> None:
        """The frame tick in the editor: the visit's frame drawn when its number changes, and only then (D10, FM-145).

        While Live goes, the newest frame is drawn instead, with the visit's layers: the
        operator turns the stand's focus knob under it (D11), and on the rough stand the 40x
        is sharp only near the plane (#1070), so a pane held on the visit's frame would be a
        stale picture that nothing names as such. Once Live has ended, its last frame stays,
        titled so (``LIVE_ENDED_TITLE``), until T takes the field's frame again.

        Live's last frame is often one that no tick drew: Live's thread takes frames faster
        than the tick, so one lands between the last tick and the end of Live. It is drawn
        as Live's last frame all the same; otherwise the pane kept the Live title, with
        Live ended, until T (#1135, met on Windows' CI).
        """
        visit = self.page.field_visit()
        frame = self.page.frame()
        if visit is None or frame is None:
            return
        drawn = self._edit_frame
        if self.page.is_live:
            if drawn is None or drawn.number != frame.number:
                self._draw_edit_frame(visit, frame, live=True)
            return
        if (
            drawn is not None
            and self._edit_frame_is_live
            and frame.number != visit.frame_number
        ):
            if not self._edit_live_ended or drawn.number != frame.number:
                self._draw_edit_frame(visit, frame, live=True, ended=True)
            return
        # A frame drawn as Live's last one that turns out to be the visit's (T's frame, read
        # before the visit named it) is drawn again as the field's.
        if (
            drawn is not None
            and drawn.number == frame.number
            and not self._edit_frame_is_live
        ):
            return
        if visit.frame_number is None or frame.number != visit.frame_number:
            return
        self._draw_edit_frame(visit, frame)

    def _draw_edit_frame(
        self,
        visit: FieldVisit,
        frame: Frame,
        *,
        live: bool = False,
        ended: bool = False,
    ) -> None:
        """The 40x frame with *Others* and *Allowed*, titled with the field and its state (D10), and the time (D13).

        The title and the layers are the list's as the last refresh read it, which the frame
        tick can run before: ``_draw_editor`` draws the frame again when the list changed since
        (``_edit_drawn_key``), so that a field just moved does not stay *as proposed*.

        A Live frame (``live``) is drawn with the same layers, its title says Live (``ended``:
        that Live has ended), and it adds no key-to-image time: no key asked for it. Live keeps
        its stride unless the view is enlarged, as on the focus screen (D15). Its title and
        layers are made once per visit and list, not at each frame: the title reads the
        document (``_proposal_positions``), which the frame tick must not do ten times a second
        (FM-145).
        """
        self._edit_frame = frame
        self._edit_frame_is_live = live
        route = self._edit_route()
        good = self._route_good
        self._edit_drawn_key = None if good is None else good.key
        if live:
            self._edit_live_ended = ended
            kept = self._edit_live_of
            if kept is None or kept[0] is not visit or kept[1] is not route:
                kept = (
                    visit,
                    route,
                    self._field_title(route, visit),
                    self._edit_layers(route, visit, frame),
                )
                self._edit_live_of = kept
            words = LIVE_ENDED_TITLE if ended else LIVE_TITLE
            self.image_view.show(
                frame.image,
                bit_depth=frame.bit_depth,
                pixel_size_um=frame.pixel_size_um,
                title=words.format(title=kept[2]),
                max_side_px=STILL_MAX_SIDE_PX
                if self.image_view.enlarge_toggle.value
                else LIVE_MAX_SIDE_PX,
                overlays=kept[3],
            )
            self._last_frame = frame
            # ``show`` empties the boxes, and a Live frame has none.
            self._cells_drawn = None
            self._draw_cells()
            return
        if self._edit_timed != frame.number:
            self._edit_timed = frame.number
            self._edit_times.append(
                (self._monotonic() - visit.asked_s, visit.move_s, visit.frame_s)
            )
        overlays = self._edit_layers(route, visit, frame)
        self.image_view.show(
            frame.image,
            bit_depth=frame.bit_depth,
            pixel_size_um=frame.pixel_size_um,
            title=self._field_title(route, visit),
            max_side_px=STILL_MAX_SIDE_PX,
            overlays=overlays,
        )
        self.image_view.set_overlays_visible({o.name for o in overlays})
        self._last_frame = frame
        _say(self.time_line, time_line(self._edit_times))
        # ``show`` emptied the boxes: drawn again, or the classes of this frame when they came.
        self._cells_drawn = None
        self._draw_cells()

    def _edit_layers(
        self, route: RouteResult | None, visit: FieldVisit, frame: Frame
    ) -> list[Overlay]:
        """*Others* and *Allowed* in ``frame``'s pixels, around the visit (D10); none without a list."""
        if route is None:
            return []
        scan = self._choice_scan_of()
        geometry = None if scan is None else scan.geometry.get(visit.well)
        good = self._route_good
        edge = (
            outline_of(geometry, margin_um=self._edit_bounds[0])
            if geometry is not None and good is not None
            else []
        )
        shift = None if scan is None else self._list_offset(scan, route)[0]
        return list(
            frame_layers(
                route,
                visit,
                shift,
                edge,
                pixel_size_um=frame.pixel_size_um,
            )
        )

    def _field_title(self, route: RouteResult | None, visit: FieldVisit) -> str:
        """D10's title: the field, its place in the list and its state."""
        if route is None or visit.name is None:
            return f"{visit.well}: {STATE_NOT_A_FIELD}"
        names = [p.name for p in route.positions]
        if visit.name not in names:
            return f"{visit.name}: {STATE_NOT_A_FIELD}"
        stop = route.positions[names.index(visit.name)]
        proposal = {p.name: p for p in self._proposal_positions()}
        before = proposal.get(visit.name)
        if before is None:
            state = STATE_ADDED
        elif (before.x_um, before.y_um) != (stop.x_um, stop.y_um):
            state = STATE_MOVED.format(
                dx=stop.x_um - before.x_um, dy=stop.y_um - before.y_um
            )
        else:
            state = STATE_PROPOSED
        return FIELD_TITLE.format(
            name=visit.name,
            k=names.index(visit.name) + 1,
            n=len(names),
            well=visit.well,
            state=state,
        )

    def _proposal_positions(self) -> tuple[Any, ...]:
        """The selector's own stops, as the document holds them now (D2): what *moved* and *added* are told from."""
        doc, _unreadable = self.page.session.document()
        record = _route_record(doc)
        if record is None:
            return ()
        try:
            return RouteResult.model_validate(record.result).positions
        except ValidationError:
            return ()

    def _draw_editor(
        self,
        status: PageStatus,
        scan: Scan | None,
        good: _RouteRecord | None,
        flips: MapFlips,
    ) -> None:
        """The editor's column: the well's picture, the field's line and the lines under the buttons (D7, D10, D12)."""
        route = None if good is None else good.result
        visit = self.page.field_visit()
        running = status.running == FIELD_ACTIVITY
        self._draw_edit_card()
        self._draw_enlarged_line()
        for widget in (*self.edit_buttons.values(), self.back_button):
            widget.disabled = False
        self.edit_save_button.disabled = running or self._route_problem is not None
        if route is None or scan is None:
            _say(self.field_line, self._route_problem or "")
            return
        problems = field_problems(
            route,
            {w: g for w, g in scan.geometry.items()},
            # The band and the excluded centre fields-edit judges with at Save (D7): the
            # choice screen's own ``band_of`` reads 800 um of a record that names none.
            band_um=self._edit_bounds[0],
            exclude_centre_um=self._edit_bounds[1],
        )
        _say(self.edit_problems_line, problems_line(problems))
        if visit is None:
            _say(self.field_line, "")
        elif visit.name is None:
            _say(self.field_line, OFF_FIELD)
        else:
            names = [p.name for p in route.positions]
            _say(
                self.field_line,
                FIELD_LINE.format(
                    name=visit.name,
                    k=names.index(visit.name) + 1 if visit.name in names else 0,
                    n=len(names),
                    well=visit.well,
                )
                + (f"; {visit.problem}" if visit.problem else ""),
            )
        if visit is not None:
            # From the visit and the page's memory, not a stand read: this runs at each tick.
            _say(
                self.light_line,
                light_line(visit.channel, visit.auto_shutter, live=self.page.is_live),
            )
        if not self._edit_times:
            _say(self.time_line, TIME_TARGET)
        # The frame tick may have drawn the visit's frame before this refresh read the list its
        # visit changed (a move, a delete, an add): its title and layers are drawn again with it.
        shown = self._edit_frame
        if (
            shown is not None
            and visit is not None
            and not self._edit_frame_is_live
            and shown.number == visit.frame_number
            and good is not None
            and good.key != self._edit_drawn_key
        ):
            self._draw_edit_frame(visit, shown)
        self._draw_edit_map(scan, route, problems, visit, flips, good)

    def _draw_edit_map(
        self,
        scan: Scan,
        route: RouteResult,
        problems: tuple[FieldProblem, ...],
        visit: FieldVisit | None,
        flips: MapFlips,
        good: _RouteRecord | None,
    ) -> None:
        """The well's picture with *Band*, *Fields* and *Stage*, drawn again when the list, the visit or the well changed, and only then (D10, FM-145)."""
        well = visit.well if visit is not None and visit.well else self._choice_well
        geometry = None if well is None else scan.geometry.get(well)
        if well is None or geometry is None or good is None:
            return
        key = (
            good.key,
            well,
            None if visit is None else (visit.name, visit.reached_um),
            (flips.x, flips.y),
        )
        if key == self._edit_map_key:
            return
        self._edit_map_key = key
        mosaics = self.page.mosaics()
        shown = None if mosaics is None else mosaics.picture(well)
        canvas = (
            shown.canvas if shown is not None else canvas_of(geometry, EDIT_MAP_PX * 2)
        )
        grey = (
            drawn_grey(shown, flips)
            if shown is not None
            else np.full(
                (canvas.height_px, canvas.width_px), UNPLACED_GREY, dtype=np.uint8
            )
        )
        stage = None
        if visit is not None and visit.reached_um is not None:
            shift = self._list_offset(scan, route)[0]
            stage = (
                visit.reached_um
                if shift is None
                else (visit.reached_um[0] - shift[0], visit.reached_um[1] - shift[1])
            )
        overlays = map_layers(
            canvas,
            flips,
            geometry,
            route,
            problems,
            well=well,
            band_um=self._edit_bounds[0],
            current=None if visit is None else visit.name,
            stage_um=stage,
        )
        self.edit_map.show(
            grey,
            bit_depth=8,
            pixel_size_um=canvas.um_per_px,
            title=well,
            max_side_px=STILL_MAX_SIDE_PX,
            stretch=False,
            overlays=overlays,
        )
        self.edit_map.set_overlays_visible({o.name for o in overlays})
        self._edit_map_of = (canvas, flips, well)

    # --- the choice screen (m5 §34) ----------------------------------------------------

    def _route_key_now(self) -> tuple[Any, ...] | None:
        """The key of the latest ``route`` record as the document holds it now, read on the server: what a press of *Save* compares with the choice the screen was drawn from (FM-169)."""
        doc, _unreadable = self.page.session.document()
        record = _route_record(doc)
        if record is None:
            return None
        return (
            record.status,
            record.started_utc,
            record.finished_utc,
            _edits_key(doc),
        )

    def on_choose_again(self) -> None:
        """*Choose again*: ``route`` again with the band typed, at the choice's question only (m5 §34 D4).

        The state is read again here, on the server (FM-169): the button the browser draws
        enabled belongs to the screen it was drawn for, and a tab that fell behind may press it
        after the list was saved. The page's session decides the rest and says what it
        refuses (a band that is not a number of 0 to ``MAX_BAND_UM``, an activity that goes);
        a refusal that started nothing is said on the warning line too, where the operator
        looks, not on the strip alone.

        A band that is the one in use, with a usable choice, starts nothing and says so
        (``BAND_SAME``): the button is open for it, so that a typed number and the press that
        commits it are one gesture (``_draw_choose_again``).

        Raises:
            ValueError: The input holds no number.
        """
        _status, _timeline, state = self._read()
        if state.screen != "choice":
            self.refresh()
            self.tick()
            return
        typed = self.band_input.value
        if typed is None:
            raise ValueError(BAND_NOT_TYPED)
        if typed == self._band_in_use() and self._route_problem is None:
            self._warn(BAND_SAME)
            return
        # Edits of the fields go with the choice they were made on (m5 §36.2 D14): the first
        # press says so and starts nothing, a second within ``CONFIRM_S`` throws them away. The
        # count is read on the server; the session refuses again if edits came meanwhile.
        edits, _unreadable = self.page.field_edits()
        made = 0 if edits is None else len(edits.done)
        drop = False
        if made:
            now = self._monotonic()
            armed = self._choose_again_armed_s
            if armed is None or now - armed > CONFIRM_S:
                self._choose_again_armed_s = now
                self._warn(CHOOSE_AGAIN_DROPS.format(n=made))
                return
            drop = True
        self._choose_again_armed_s = None
        ended = self.page.activities_ended
        if drop:
            self.page.choose_again(float(typed), drop_edits=True)
        else:
            self.page.choose_again(float(typed))
        status = self.page.status()
        if (
            status.running is None
            and self.page.activities_ended == ended
            and status.outcome
        ):
            # Nothing started: the session's refusal is the strip's outcome (``say``).
            self._warn(status.outcome)
        self.tick()

    def on_choice_well(self, value: str | None) -> None:
        """The well select of the choice's picture: that well, and it holds until the document changes (m5 §34 D6, FM-151).

        Read again on the server (FM-169): a tab whose select is hidden does nothing. It is
        the same on the done screen, where the choice is read only but each well can be looked at.
        """
        if self._syncing_choice_well or not value:
            return
        _status, _timeline, state = self._read()
        if state.screen not in ("choice", "done") or value not in {
            well for _label, well in self._choice_options
        }:
            return
        self._choice_well = value
        self._choice_well_chosen = True
        self._choice_drawn = None
        self.tick()

    def on_choice_layers(self, value: list[str]) -> None:
        """A layer ticked or unticked: shown or hidden, the picture stays (m5 §34 D7); per tab, so nothing of the page is read."""
        if self._shown in ("choice", "done"):
            self.image_view.set_overlays_visible(set(value))

    def _band_in_use(self) -> float:
        """The band of the choice the screen stands on, read from the latest ``route`` record at the last refresh (D3).

        A choice being made again keeps the last choice's band (its layers are on the picture);
        a latest record that did not end done says its own, and the stand's when there is none.
        """
        latest, good = self._route, self._route_good
        if latest is None:
            return WALL_MARGIN_UM
        if latest.status is StageStatus.running and good is not None:
            return good.band_um
        return latest.band_um

    def _draw_choose_again(self) -> None:
        """*Choose again*: waiting while an activity goes and while no number is typed, with the words a press would be refused with (FM-169: it still calls).

        It is **not** disabled for the band in use: a number being typed reaches the server
        only when the input loses its focus, which is the mouse-down on this button, and a
        button drawn disabled at that moment swallows the click (measured by ``/ui-check``'s
        ``tool-choice-band``: the first press committed the number and started nothing). A press
        with the band in use is answered on the warning line instead (``on_choose_again``).
        """
        status = self._status
        typed = self.band_input.value
        if status is not None and status.running is not None:
            why = f"{status.running} is running"
        elif typed is None:
            why = BAND_NOT_TYPED
        else:
            why = ""
        self.choose_again_button.disabled = bool(why)
        self.choose_again_button.description = why or None

    def _choice_picture_shown(self, screen: ToolScreen, status: PageStatus) -> bool:
        """Whether the right half holds the choice's picture: always on the choice screen, and on the done one when a usable choice was listed (D10, and not in a dry run, which lists none)."""
        if screen == "choice":
            return True
        return screen == "done" and not status.dry_run and self._route_good is not None

    def _choice_scan_of(self) -> Scan | None:
        """The scan the layers are drawn from, read with ``load_scan`` once per ``(cells record's end, route record's end)`` and not at a tick that finds both the same (D12, FM-145).

        A document that does not load leaves its words (the run folder scrubbed, FM-50) for the
        picture's title, and the picture is not drawn. A file of the run folder is data (FM-125):
        any failure is a line and a log, never an exception of the tick.
        """
        good = self._route_good
        key = (
            self.page.run_doc,
            self._cells_stamp,
            None if good is None else good.finished_utc,
        )
        if key == self._choice_scan_key:
            return self._choice_scan
        self._choice_scan_key = key
        self._choice_scan = None
        self._choice_scan_error = ""
        try:
            self._choice_scan = load_scan(self.page.run_doc)
        except Exception as exc:
            words = words_of(exc, self.page.run_doc.parent)
            log.warning("the scan of the choice could not be read (%s)", words)
            self._choice_scan_error = words
        return self._choice_scan

    def _choice_wells(
        self, scan: Scan | None, result: RouteResult | None
    ) -> tuple[str, ...]:
        """The wells of the select: the scan-plan's, in its order (D6); the route's own when the scan cannot be read."""
        if scan is not None:
            return tuple(scan.wells)
        if result is None:
            return ()
        return tuple(dict.fromkeys(stop.well for stop in result.positions))

    def _choose_the_choice_well(
        self, wells: tuple[str, ...], counts: Mapping[str, tuple[int, int]]
    ) -> None:
        """The well drawn: the operator's while it is in the plan, else the first well with a stop (D6)."""
        if not wells:
            self._choice_well = None
            return
        if self._choice_well_chosen and self._choice_well in wells:
            return
        self._choice_well_chosen = False
        self._choice_well = next(
            (well for well in wells if counts.get(well, (0, 0))[0] > 0), wells[0]
        )

    def _sync_choice_well(
        self,
        wells: tuple[str, ...],
        counts: Mapping[str, tuple[int, int]],
        *,
        listed: bool,
    ) -> None:
        """The select's options (each well says its fields and objects once a choice exists) and its value, written only when they changed and without choosing (FM-145)."""
        options = tuple(
            (_well_option(well, *counts[well]) if listed else well, well)
            for well in wells
        )
        self._syncing_choice_well = True
        try:
            if options != self._choice_options:
                self._choice_options = options
                _set_options(self.choice_well, options)
            if (
                self._choice_well is not None
                and self.choice_well.value != self._choice_well
            ):
                self.choice_well.value = self._choice_well
        finally:
            self._syncing_choice_well = False

    def _choice_line(
        self,
        status: PageStatus,
        counts: Mapping[str, tuple[int, int]],
    ) -> str:
        """The line under the band: the choice being made and for how long, why the last one cannot be listed, or what the choice holds (D5, D6)."""
        latest, good = self._route, self._route_good
        if status.running == "route":
            running = (
                latest
                if latest is not None and latest.status is StageStatus.running
                else None
            )
            typed = self.band_input.value
            band = (
                running.band_um
                if running is not None
                else float(typed if typed is not None else WALL_MARGIN_UM)
            )
            elapsed = _mmss(0.0 if status.clock is None else status.clock.elapsed_s)
            if self._choice_s is None:
                return CHOOSING_FIRST.format(band=band, elapsed=elapsed)
            return CHOOSING.format(
                band=band, elapsed=elapsed, last=_mmss(self._choice_s)
            )
        if self._route_problem is not None:
            return CHOICE_NOT_USABLE.format(why=self._route_problem)
        if good is None or good.result is None:
            return ""
        fields = sum(n for n, _ in counts.values())
        objects = sum(n for _, n in counts.values())
        in_wells = sum(1 for n, _ in counts.values() if n > 0)
        return CHOICE_COUNTS.format(
            band=good.band_um,
            fields=_count(fields, "field"),
            objects=_count(objects, "object"),
            wells=_count(in_wells, "well"),
        )

    def _draw_choice_safely(
        self, status: PageStatus, state: ToolState, *, picture: bool
    ) -> None:
        """``_draw_choice`` for a tick: a failure is a line and a log, said once, and costs the tick nothing else (FM-98, FM-62).

        The line is a warning (``_warn``): a press of the shift's select or toggle draws in its
        own tick, and ``_guarded`` would take away, as the line of a press that worked, the
        one that tick wrote, leaving a blank picture with no word of why.
        """
        try:
            self._draw_choice(status, state, picture=picture)
        except Exception as exc:
            text = f"the choice view failed: {type(exc).__name__}"
            if text != self._choice_error:
                self._choice_error = text
                log.exception("the choice screen of the operator's tool failed")
                self._warn(f"{text} (see the server's log)", pressed=False)
        else:
            self._choice_error = ""

    def _draw_choice(
        self, status: PageStatus, state: ToolState, *, picture: bool
    ) -> None:
        """What the choice screen and the done screen's right half say, from the records the last refresh read (m5 §34 D3 to D10).

        The left column's lines are the choice screen's alone. The select, the layers' toggles and
        the picture are on both, the done screen's read only (the band's input and *Choose
        again* are in the hidden column). A refresh is not made here (FM-145): the record
        was read with the document, the scan once per key, and the picture is drawn again only
        when the record, the well, the flips or the mosaic changed.
        """
        screen = state.screen
        if screen not in ("choice", "done"):
            return
        latest, good = self._route, self._route_good
        self._choice_route_key = None if latest is None else latest.key
        result = None if good is None else good.result
        scan = self._choice_scan_of() if picture else None
        wells = self._choice_wells(scan, result)
        counts = choice_counts(result, wells) if result is not None else {}
        self._choose_the_choice_well(wells, counts)
        self._sync_choice_well(wells, counts, listed=result is not None)
        self.choice_well.visible = picture and bool(wells)
        self.choice_layers.visible = picture
        # The second view's rule is the last word on the bar's visibility (m5 §37 D1): *The
        # shift* has its own select and toggle, and the fields' well select and layers are hidden.
        flips = self._flips()
        choices = self._shift_choices(screen, picture, flips)
        shift_view = self._sync_shift_widgets(choices)
        if shift_view:
            self.choice_well.visible = False
            self.choice_layers.visible = False
        if screen == "choice":
            self._draw_band(status, counts)
            listed = picture and len(wells) >= 2 and not shift_view
            _say(self.choice_keys_line, CHOICE_KEYS_LINE if listed else "")
        if screen == "choice" and self._editing:
            # The editor's right half is the 40x frame (m5 §36.2 D1): no select, no toggle of the
            # choice's picture, and the picture is drawn again on the way back.
            for widget in (
                self.choice_well,
                self.choice_layers,
                self.shift_switch,
                self.shift_edge,
                self.shift_applied,
            ):
                widget.visible = False
            # The choice picture's legend and zoom hint name its colours and its pixels, none of
            # which the 40x frame has (found by /ui-check's `tool-edit`); drawn again on the way back.
            for line in (self.legend_line, self.zoom_hint, self.shift_words):
                _say(line, "")
            self._choice_drawn = None
            self._draw_editor(status, scan, good, flips)
            return
        if picture and shift_view:
            self._draw_shift_picture(scan, good, flips)
        elif picture:
            self._draw_choice_picture(scan, latest, good)
        else:
            self._choice_drawn = None
            for line in (
                self.legend_line,
                self.zoom_hint,
                self.shift_line,
                self.shift_words,
            ):
                _say(line, "")
        _say(
            self.band_saved_line,
            self._band_saved(good) if picture and screen == "done" else "",
        )

    def _draw_band(
        self, status: PageStatus, counts: Mapping[str, tuple[int, int]]
    ) -> None:
        """The band's input and its lines on the choice screen: filled with the value in use when it changes and never over what is being typed (D3, FM-145)."""
        in_use = self._band_in_use()
        if self._band_drawn != in_use:
            self._band_drawn = in_use
            self._writing_the_band = True
            try:
                self.band_input.value = min(in_use, MAX_BAND_UM)
            finally:
                self._writing_the_band = False
        _say(
            self.band_line,
            BAND_IN_USE_MEASURED.format(band=in_use)
            if in_use == WALL_MARGIN_UM
            else BAND_IN_USE_CHANGED.format(band=in_use, stand=WALL_MARGIN_UM),
        )
        self.band_input.disabled = status.running is not None
        self._draw_choose_again()
        _say(self.choice_line, self._choice_line(status, counts))

    def _band_saved(self, good: _RouteRecord | None) -> str:
        """The done screen's line (D10): the band the list was saved with, and that it is not the stand's when it is not."""
        if good is None:
            return ""
        changed = (
            ""
            if good.band_um == WALL_MARGIN_UM
            else BAND_SAVED_CHANGED.format(stand=WALL_MARGIN_UM)
        )
        return BAND_SAVED.format(band=good.band_um, changed=changed)

    def _draw_choice_picture(
        self,
        scan: Scan | None,
        latest: _RouteRecord | None,
        good: _RouteRecord | None,
    ) -> None:
        """The well's mosaic with the choice over it, drawn again only when what it is made of changed (D7, D12, FM-145).

        What it is made of: the latest ``route`` record's ``(status, started, finished)``, the
        well, the flips, the scan read and the mosaic's count of fields. The layers of a
        choice being made again are the last choice's (``good``), and a choice that ended
        stopped or failed is the picture and the band alone. A picture that does not carry the
        layers it was drawn with (another writer cleared the view) is drawn again.
        """
        well = self._choice_well
        flips = self._flips()
        mosaics = self.page.mosaics()
        counted = None if mosaics is None or well is None else mosaics.count(well)
        key = (
            None if latest is None else latest.key,
            well,
            (flips.x, flips.y),
            self._choice_scan_key,
            None if mosaics is None or counted is None else (mosaics.run_id, *counted),
        )
        if (
            key == self._choice_drawn
            and self.image_view.overlay_names == self._choice_names
        ):
            return
        self._choice_drawn = key
        self._choice_names = frozenset()
        geometry = None if scan is None or well is None else scan.geometry.get(well)
        if scan is None or well is None or geometry is None:
            why = self._choice_scan_error or "the well is not in the scan's plan"
            self.image_view.clear(
                CHOICE_NOT_DRAWN.format(well=well or "the well", why=why)
            )
            for line in (
                self.legend_line,
                self.zoom_hint,
                self.shift_line,
                self.shift_words,
            ):
                _say(line, "")
            return
        result = None if good is None else good.result
        shown = None if mosaics is None else mosaics.picture(well)
        canvas = (
            shown.canvas if shown is not None else canvas_of(geometry, MOSAIC_MAX_PX)
        )
        if shown is not None:
            grey = drawn_grey(shown, flips)
            boxes = missing_boxes(shown, flips)
        else:
            grey = np.full(
                (canvas.height_px, canvas.width_px), UNPLACED_GREY, dtype=np.uint8
            )
            boxes = ()
        running = (
            latest
            if latest is not None and latest.status is StageStatus.running
            else None
        )
        overlays: list[Overlay]
        if good is not None and result is not None:
            drawn = well_choice(
                canvas,
                flips,
                geometry,
                result,
                scan.cells or (),
                well=well,
                band_um=good.band_um,
            )
            overlays = _overlays_of(drawn)
            title = CHOICE_TITLE.format(well=well, band=good.band_um)
            if running is not None:
                title = CHOICE_TITLE_AGAIN.format(
                    well=well, band=good.band_um, new=running.band_um
                )
        else:
            band = WALL_MARGIN_UM if latest is None else latest.band_um
            outer, inner = band_rings(canvas, flips, geometry, band_um=band)
            overlays = [Overlay("Band", "ring", BAND_COLOUR, (outer, inner))]
            title = (
                CHOICE_TITLE_FIRST.format(well=well, new=running.band_um)
                if running is not None
                else CHOICE_TITLE_NONE.format(well=well, band=band)
            )
        notes = [NO_MOSAIC.format(well=well) if shown is None else title]
        if shown is not None:
            absent = shown.planned - shown.placed
            if absent > 0:
                notes.append(
                    (
                        MOSAIC_MISSING_OUTLINED if shown.missing else MOSAIC_MISSING
                    ).format(count=absent)
                )
        self.image_view.show(
            grey,
            bit_depth=8,
            pixel_size_um=canvas.um_per_px,
            boxes=boxes,
            title="; ".join(notes),
            max_side_px=STILL_MAX_SIDE_PX,
            # The picture is the 8 bits the builder stretched, its dark grey the pixels no frame
            # reached: a second stretch by the view would turn that grey white (D39).
            stretch=False,
            overlays=overlays,
        )
        self.image_view.set_overlays_visible(set(self.choice_layers.value))
        self._choice_names = frozenset(overlay.name for overlay in overlays)
        self._mosaic_drawn = None
        self._spots_drawn = ()
        scan_name = (
            result.objective if result is not None else None
        ) or NO_OBJECTIVE_NAME
        _say(self.legend_line, LAYERS_LEGEND.format(scan=scan_name))
        _say(self.zoom_hint, ZOOM_HINT.format(um=canvas.um_per_px))
        _say(self.shift_words, "")
        _say(
            self.shift_line,
            "" if result is None else self._shift_line(scan, result),
        )

    def _list_offset(
        self, scan: Scan, result: RouteResult
    ) -> tuple[tuple[float, float] | None, str]:
        """The shift the list adds and the line that says why or why not: the list's own rule (``offset_for``), read from the scan's document, so that the screen and the list cannot disagree (D8)."""
        shift = self.page.session.slot(
            scan.document, "objective-shift", ObjectiveShiftResult, []
        )
        return offset_for(result, scan.result, shift)

    def _shift_line(self, scan: Scan, result: RouteResult) -> str:
        """Which shift the list adds, from the list's own rule so that the screen and the list cannot disagree (D8)."""
        offset, line = self._list_offset(scan, result)
        found = scan.result.objective or NO_OBJECTIVE_NAME
        imaged = result.objective or NO_OBJECTIVE_NAME
        if offset is None:
            return SHIFT_NOT_ADDED.format(map=found, line=line)
        # A shift that rounds to zero is "+0.0", never "-0.0": the sign of a zero is no
        # information (measured on the demo: "(-0.0, +0.0) um"). Adding 0.0 turns -0.0 into 0.0.
        return SHIFT_ADDED.format(
            map=found,
            scan=imaged,
            dx=round(offset[0], 1) + 0.0,
            dy=round(offset[1], 1) + 0.0,
        )

    def _leave_the_choice(self) -> None:
        """The right half goes back to what the other screens make of it: no layer, no choice's select or toggles, no line of the choice (leaving the choice and the done screen)."""
        self._choice_drawn = None
        self._choice_names = frozenset()
        self._mosaic_drawn = None
        self._spots_drawn = ()
        self.choice_well.visible = False
        self.choice_layers.visible = False
        self._forget_the_shift_view()
        for line in (self.legend_line, self.zoom_hint, self.shift_line):
            _say(line, "")
        _say(self.band_saved_line, "")
        self.image_view.clear(NO_FRAME_YET)

    # --- the choice screen's second view: the shift's two frames overlaid (m5 §37, #1056) -----

    def _read_shift(self, doc: RunDocument) -> None:
        """Keep the latest usable ``objective-shift`` record for the second view, read with the document and parsed again only when its stamps change (D6, FM-145).

        What a stage record is: its status, its start and its end, and whether this stand
        can use it (a record gone stale or made on another profile reads as none). A new
        record is another measure: the operator's edge and toggle were of the last one and the
        picture is drawn again (FM-151).
        """
        session = self.page.session
        provider = doc.provider("objective-shift")
        key = (
            None
            if provider is None
            else (
                provider.status,
                provider.started_utc,
                provider.finished_utc,
                session.unusable(doc, "objective-shift"),
            )
        )
        if key == self._shift_key:
            return
        self._shift_key = key
        self._shift_edge_chosen = False
        self._shift_without = False
        self._shift_drawn = None
        self._shift_result = (
            None
            if key is None
            else session.slot(doc, "objective-shift", ObjectiveShiftResult, [])
        )

    def _shift_choices(
        self, screen: ToolScreen, picture: bool, flips: MapFlips
    ) -> tuple[EdgeChoice, ...]:
        """The edges the second view offers: those of a texture record with a well, on the choice screen only (D1).

        Hidden, not disabled, when there is nothing to show: with no record, a skipped step or a
        walls' record, the left column's line already says that the list is not corrected and why
        (m5 §34 D8), and a view that cannot be drawn is no button to press. Not on the done
        screen (read only, §34 D10) and not in a dry run, which never reaches the question.
        """
        result = self._shift_result
        if screen != "choice" or not picture or result is None:
            return ()
        if result.measured_from != "texture":
            return ()
        return edge_choices(result, flips)

    def _sync_shift_widgets(self, choices: tuple[EdgeChoice, ...]) -> bool:
        """Show the switch, the select and the toggle the view needs and write their values from the state; whether the right half is the shift's.

        With nothing to offer the view ends and the three are hidden. Every write is under
        ``_syncing_shift`` and only when it changes (FM-145): a select being opened or a value
        being typed is never overwritten by a tick, and the watchers do nothing for our own
        writes. Leaving the second view forces the fields' picture to be drawn again, since its
        key would otherwise find itself unchanged over a view that holds the shift's.
        """
        self._syncing_shift = True
        try:
            if not choices:
                if self._shift_view:
                    self._shift_view = False
                    self._choice_drawn = None
                    self._choice_names = frozenset()
                self._shift_drawn = None
                self._shift_edge = None
                self._shift_edge_chosen = False
                self._shift_by_value = {}
                self._shift_options = ()
                if self.shift_switch.value != SHIFT_SWITCH[0]:
                    self.shift_switch.value = SHIFT_SWITCH[0]
                for widget in (self.shift_switch, self.shift_edge, self.shift_applied):
                    widget.visible = False
                self._make_room_below()
                return False
            keys = [(c.well, c.side) for c in choices]
            if not (self._shift_edge_chosen and self._shift_edge in keys):
                self._shift_edge_chosen = False
                first = default_edge(choices)
                self._shift_edge = None if first is None else (first.well, first.side)
            options = tuple((c.label, _shift_value(c.well, c.side)) for c in choices)
            self._shift_by_value = {
                _shift_value(c.well, c.side): (c.well, c.side) for c in choices
            }
            if options != self._shift_options:
                self._shift_options = options
                self.shift_edge.options = dict(options)
            edge = self._shift_edge
            assert edge is not None
            value = _shift_value(*edge)
            if self.shift_edge.value != value:
                self.shift_edge.value = value
            wanted = SHIFT_SWITCH[1] if self._shift_view else SHIFT_SWITCH[0]
            if self.shift_switch.value != wanted:
                self.shift_switch.value = wanted
            drawn = SHIFT_APPLIED[1] if self._shift_without else SHIFT_APPLIED[0]
            if self.shift_applied.value != drawn:
                self.shift_applied.value = drawn
            has_shift = any(c.has_shift for c in choices if (c.well, c.side) == edge)
            self.shift_switch.visible = True
            self.shift_edge.visible = self._shift_view
            self.shift_applied.visible = self._shift_view and has_shift
            self._make_room_below()
            return self._shift_view
        finally:
            self._syncing_shift = False

    def _draw_shift_picture(
        self, scan: Scan | None, good: _RouteRecord | None, flips: MapFlips
    ) -> None:
        """The two frames of the edge chosen, overlaid, drawn again only when the record, the edge, the toggle, the flips or the scan changed (D6, FM-145).

        The frames are read here, on the server's loop, once per key: a tick that finds the key
        unchanged reads nothing. ``draw_edge`` never raises for a record or a file: every failure
        is the edge's words, and a picture that is not drawn clears the view with its title.
        The left column's line is the list's own (``_shift_line``) and is said as the fields' view
        says it, from the same call, so that it does not go stale across a choice made again.
        """
        result = self._shift_result
        edge = self._shift_edge
        assert result is not None
        assert edge is not None
        key = (
            self._shift_key,
            edge,
            self._shift_without,
            (flips.x, flips.y),
            self._choice_scan_key,
        )
        if key == self._shift_drawn:
            return
        self._shift_drawn = key
        self._choice_names = frozenset()
        self._mosaic_drawn = None
        self._spots_drawn = ()
        route = None if good is None else good.result
        adds: tuple[float, float] | None = None
        if scan is not None and route is not None:
            adds = self._list_offset(scan, route)[0]
        picture = draw_edge(
            result,
            self.page.run_doc.parent,
            edge[0],
            edge[1],
            applied=not self._shift_without,
            flips=flips,
            list_adds_xy_um=adds,
        )
        if picture.image is None:
            self.image_view.clear(picture.title)
            _say(self.zoom_hint, "")
        else:
            self.image_view.show_colour(
                picture.image,
                pixel_size_um=picture.pixel_size_um,
                title=picture.title,
            )
            _say(self.zoom_hint, SHIFT_ZOOM_HINT.format(um=picture.pixel_size_um))
        _say(self.legend_line, legend_of(result))
        _say(self.shift_words, picture.words)
        _say(
            self.shift_line,
            "" if scan is None or route is None else self._shift_line(scan, route),
        )

    def _make_room_below(self) -> None:
        """The picture shorter while the shift's lines or the XY arrows are under it: one rule for both, so that neither takes the other's room at the next tick."""
        self.image_view.make_room_below(self._shift_view or bool(self.arrows.visible))

    def _forget_the_shift_view(self) -> None:
        """The second view's state and widgets back to the fields' (leaving the choice, a new document): FM-151.

        The record itself (``_shift_result``) is the document's and goes with it
        (``_forget_the_document``); the view, the edge, the toggle and the options are this
        tab's and go with the screen.
        """
        self._shift_view = False
        self._shift_edge = None
        self._shift_edge_chosen = False
        self._shift_without = False
        self._shift_drawn = None
        self._shift_by_value = {}
        self._syncing_shift = True
        try:
            self._shift_options = ()
            self.shift_edge.options = {}
            self.shift_switch.value = SHIFT_SWITCH[0]
            self.shift_applied.value = SHIFT_APPLIED[0]
        finally:
            self._syncing_shift = False
        for widget in (self.shift_switch, self.shift_edge, self.shift_applied):
            widget.visible = False
        self._make_room_below()
        _say(self.shift_words, "")

    def on_shift_switch(self, value: str) -> None:
        """*The fields* or *The shift*: the right half's view, kept until the screen or the document changes (D1, FM-151).

        Read again on the server (FM-169): a press from a tab whose screen is no longer the
        choice, or whose record offers no view, sets nothing and the tab is drawn again.
        """
        if self._syncing_shift:
            return
        _status, _timeline, state = self._read()
        offered = bool(self._shift_choices(state.screen, True, self._flips()))
        wanted = value == SHIFT_SWITCH[1]
        if offered and wanted != self._shift_view:
            self._shift_view = wanted
            self._shift_drawn = None
            # The fields' key would find itself unchanged over the shift's picture.
            self._choice_drawn = None
            self._choice_names = frozenset()
        self.tick()

    def on_shift_edge(self, value: str | None) -> None:
        """The edge drawn: the operator's choice holds until the record or the document changes (D7, FM-151)."""
        if self._syncing_shift or not value:
            return
        _status, _timeline, state = self._read()
        edge = self._shift_by_value.get(value)
        if state.screen == "choice" and self._shift_view and edge is not None:
            self._shift_edge = edge
            self._shift_edge_chosen = True
            self._shift_drawn = None
        self.tick()

    def on_shift_applied(self, value: str) -> None:
        """*With the shift* or *Without the shift*: the same frames as the stage read them, the proof that something was measured (D3)."""
        if self._syncing_shift:
            return
        _status, _timeline, state = self._read()
        if state.screen == "choice" and self._shift_view:
            self._shift_without = value == SHIFT_APPLIED[1]
            self._shift_drawn = None
        self.tick()

    # --- drawing ------------------------------------------------------------------------

    def _shared(self, status: PageStatus) -> tuple[Any, ...]:
        """What the page holds that every tab draws: compared at each tick, read again only when it changed (FM-151)."""
        page = self.page
        return (
            page.plate,
            page.plate_chosen,
            page.orientation,
            page.selection,
            page.refs,
            page.capture_objectives,
            page.walls,
            page.current,
            page.activities_ended,
            page.preset,
            # A new stamp of the timeline moves the recipe's line with it.
            status.recipe,
            # Any tab's choice of recipe: the times kept are of one recipe (m5 §40 D3).
            page.recipe_for(None),
            status.connected,
            # Any tab's new plate (#858): every tab draws the new document and forgets the last.
            page.run_doc,
            # The place found places the map (timelapse §4.5 D57), and a Disconnect loses it.
            page.session.plate_centre_um,
            # A mark placed or removed, by any tab (timelapse D27, D28): one ``stat`` of the
            # document, the marks read again only when it changed (``StandSession.marks``).
            page.marks(),
        )

    def _forget_the_document(self) -> None:
        """Forget what this view kept of the last run document: a press, the questions and frames drawn, the marks and the zoom (#858).

        Each is state *of a document*: a press count that compared the new timeline's stamps with
        the old one's, the question a picture was of, the scan's marks and the well the zoom
        followed would all draw the last plate on the next one. The view's own widgets and the
        screen it shows are redrawn from the new document by the refresh that follows, and
        every tab does it at its own tick (FM-151). ``_unreadable`` is not here: that refresh
        writes it, from the new document, whichever way it reads.
        """
        self._run_doc = self.page.run_doc
        self._press = None
        self._lock_press = None
        self._labels_said = False
        self._journal_said = False
        # A turn is one run's: the next document's first screen is no turn of the last one's.
        self._kept = None
        self._last_mode = None
        self._rested = None
        # The last plate's notes are not the next one's, even if its document cannot be read.
        self._done_notes = ()
        self._ended_as = None
        self._companion = None
        self._list_path = ""
        # The row shows the new document's folder at the next draw, whatever was typed, and its
        # line says nothing of the last plate's choice (m5 §33 D3, FM-151).
        self._folder_drawn = None
        self._say_folder("")
        self._drawn = None
        self._focus_question = None
        self._focus_frame = None
        self._last_frame = None
        self._going_drew = False
        self._go_on_after_live = False
        self._again_after_live = False
        self._imaged_drawn = None
        self._imaged_fields = ()
        self._zoom_well = None
        self._zoom_framed = None
        # The right half goes back to the frames, with no well chosen and no scan followed: the
        # next plate's mosaics are another document's (D48, FM-151).
        self._right = "frames"
        self._mosaic_well = None
        self._mosaic_chosen = False
        self._mosaic_drawn = None
        self._mosaic_run = None
        self._mosaic_switched = None
        self._mosaic_options = ()
        self._mosaic_error = ""
        self._spots_drawn = ()
        # Drive is a choice made on one plate's marks (timelapse D27), and the sheet is built from
        # one plate's marks and pictures (D53).
        self.drive_toggle.value = False
        self._forget_the_mark_line()
        _say(self.ticked_line, "")
        self._sheet_key = None
        self._thumbs.clear()
        self.sheet.objects = []
        self.sheet_scroll.target = ""
        self._syncing_well = True
        try:
            self.mosaic_well.options = {}
        finally:
            self._syncing_well = False
        self.right_view.visible = False
        self.mosaic_well.visible = False
        self.mosaic_back.visible = False
        self._sync_right_view()
        # The choice is one plate's too (m5 §34 D12, FM-151): its records, the scan read for
        # them, the well and the layers the operator chose, the band last filled in.
        self._route = None
        self._route_good = None
        self._route_problem = None
        self._choice_s = None
        self._cells_stamp = None
        self._choice_scan = None
        self._choice_scan_key = None
        self._choice_scan_error = ""
        self._choice_well = None
        self._choice_well_chosen = False
        self._choice_drawn = None
        self._choice_names = frozenset()
        self._choice_route_key = None
        self._band_drawn = None
        self._choice_error = ""
        self._syncing_choice_well = True
        try:
            self._choice_options = ()
            self.choice_well.options = {}
            self.choice_layers.value = list(CHOICE_LAYERS)
        finally:
            self._syncing_choice_well = False
        self.choice_well.visible = False
        self.choice_layers.visible = False
        # The second view is the document's too: its record, the edge chosen and the toggle.
        self._shift_result = None
        self._shift_key = None
        self._forget_the_shift_view()
        for line in (
            self.legend_line,
            self.zoom_hint,
            self.shift_line,
            self.band_saved_line,
        ):
            _say(line, "")

    def refresh(self) -> None:
        """Read the run document again: the timeline, and the view the maps are drawn from."""
        if self.page.run_doc != self._run_doc:
            self._forget_the_document()
        status = self.page.status()
        doc, unreadable = self.page.session.document()
        if unreadable is None:
            self._seen = self._shared(status)
            self._timeline = doc.recipe
            self._unreadable = ""
            section = self.page.session.profile.recipe
            recipe = self.page.recipe_for(doc.recipe)
            self._kept = (
                None if recipe is None else self.page.session.recipe_times(recipe)
            )
            if recipe is not None and recipe.name == PLATE_TO_TIMELAPSE.name:
                # The time-lapse writes no list: its end says where it is and what it assumed.
                self._done_notes = timelapse_notes(doc)
                self._ended_as = timelapse_ended_title(doc)
                self._companion = self._companion_on_disk(doc)
            else:
                self._ended_as = None
                self._done_notes = done_notes(
                    doc,
                    map_objective=section.map_label,
                    scan_objective=section.scan_objective,
                )
                self._companion = None
            self._list_path = _list_path(doc, self.page.plate_folder)
            self._read_route(doc)
            self._read_shift(doc)
        else:
            # A document a sync client or a virus scanner holds reads as an empty one, whose
            # timeline is the first screen: the screen already drawn stays, the words say why,
            # and the next tick reads again, since nothing was recorded as seen (FM-24).
            self._seen = None
            self._unreadable = _unreadable_line(unreadable)
        self._view = self.page.view()
        self._sync_plate()
        if self._shown is not None:
            self._draw_map(self._shown, reset_frame=False)

    def _read_route(self, doc: RunDocument) -> None:
        """Keep what ``doc`` says of the ``route`` record, for the choice screen (m5 §34 D3, D12).

        Read with the document at a refresh, never at a tick (FM-145): the latest record's
        status, start, end and band, its result when it is usable, why it is not when it is
        not, and when the ``cells`` record ended. A re-run replaces the record, first with a
        running one: the last usable record is kept in memory, so that the picture keeps the
        last choice's layers while the next is made, and how long the last choice took, which
        the running record no longer says. A record that did not end done, or is not usable,
        leaves no choice to keep.
        """
        result, problem = self._route_of(doc)
        self._route_problem = problem
        cells = doc.provider("cells")
        self._cells_stamp = None if cells is None else cells.finished_utc
        self._edit_bounds = proposal_bounds(doc)
        record = _route_record(doc)
        if record is None:
            self._route = None
            self._route_good = None
            return
        read = _RouteRecord.of(record, result, doc)
        self._route = read
        if result is not None:
            self._route_good = read
            if read.finished_utc is not None:
                took = (read.finished_utc - read.started_utc).total_seconds()
                self._choice_s = max(0.0, took)
        elif record.status is not StageStatus.running:
            self._route_good = None

    def _route_run_unseen(self, status: PageStatus) -> bool:
        """Whether a choice goes that the last refresh did not read: its running record says the band it is made with (D5)."""
        return status.running == "route" and (
            self._route is None or self._route.status is not StageStatus.running
        )

    def tick(self) -> None:
        """The periodic callback's body: the strip, the screen, the button, the lines and the cross.

        It reads ``status()`` and, when a shared state changed, the document once (``refresh``);
        never the view at each tick (FM-145). A choice that began since the last read is the
        one exception, read once for its running record. A press that waits for Live to end is
        carried out here, once, and before the lock's end is said (``_own_lock_did_not_come``).
        """
        status = self.page.status()
        self._status = status
        if (
            self._view is None
            or self._shared(status) != self._seen
            or self._route_run_unseen(status)
        ):
            self.refresh()
        state = self._state_of(status, self._timeline, self._route_problem)
        self.state = state
        self.strip.object = status_line(status, position=False)
        self.resume_button.visible = status.halted
        ran = self._follow_live(status, state)
        self._draw(status, state)
        self._draw_marks(status)
        self._draw_cross(status)
        self._draw_mosaics(state)
        self._draw_sheet(state)
        self._follow_drive(status)
        # After the drive's end: its words, or the line saying where the stage is (D69).
        self._follow_mark_line(status, state)
        self._report_the_lock()
        self._report_the_connect(status)
        if not ran:
            # The status above is from before the recipe this tick ran: its line would be an
            # earlier press's, said as this one's, and the press forgotten. The next tick reads
            # a fresh status and says the recipe's own line, once (D31).
            self._report_a_refusal(status)
        self._report_the_labels()
        self._report_the_journal()

    def _report_the_labels(self) -> None:
        """Say once, on a free warning line, that the corrections are not saved as labels (m5 §42.1 D8).

        Once a plate and a view. It waits for a free line rather than taking one: a refusal or
        a failed lock is about the press the operator just made, and this is not.
        """
        if self._labels_said or self.message.object:
            return
        problem = self.page.labels_problem()
        if problem:
            self._labels_said = True
            self._warn(problem, pressed=False)

    def _follow_live(self, status: PageStatus, state: ToolState) -> bool:
        """Carry out a press that found Live going, at the first tick that finds nothing going (D6); whether it ran the recipe.

        Live is ended here and not by the press, at the first tick at which its worker holds no
        action: what the operator pressed before is carried out before.
        The flag is dropped when the screen is no longer the focus one, when another activity
        than Live goes (another tab pressed first and the recipe runs already, and a second
        *Run* at its next question would answer it for an operator who never saw it), and when
        the stand is halted (a STOP pressed while Live ended is the operator's last word).
        It is dropped too, with Live left on, when the lock it waited for did not come: the
        question refuses an answer with no lock, and its words would take the place of the
        layer's, which say why (``_report_the_lock``, later in the same tick).
        *Focus {first} again* pressed during Live is carried out the same way, as a focus again
        (``_follow_live_again``).
        """
        if self._again_after_live:
            return self._follow_live_again(status, state)
        if not self._go_on_after_live:
            return False
        if (
            status.halted
            or state.screen not in ("focus", "marks")
            or status.running not in (None, LIVE_ACTIVITY)
        ):
            self._go_on_after_live = False
            return False
        if self.page.handed_to_live is not None:
            return False
        # After the read above and never before it: while Live goes, its worker keeps an engage's
        # answer before it gives the action up, so an engage no longer held has its answer here
        # and Live is not ended over a lock that failed between the two reads (FM-310).
        if self._own_lock_did_not_come():
            self._go_on_after_live = False
            return False
        if status.running is not None:
            # Ended for the press that waited, not turned off by the user: no line (m5 §44 D2).
            with unrecorded():
                self.page.live(False)
            return False
        self._go_on_after_live = False
        _status, timeline, fresh = self._read()
        if (
            fresh.screen in ("focus", "marks")
            and fresh.label is not None
            and not fresh.blocked
        ):
            self._guarded(lambda: self._run_recipe(timeline))()
            return True
        return False

    def _own_lock_did_not_come(self) -> bool:
        """Whether this view's last *Lock the autofocus* has ended, without a lock, and has not been said yet (D6, #1090).

        Told from ``reached`` and never from the words (FM-155). ``_report_the_lock`` forgets
        the press when it says how it ended, so it must come after ``_follow_live`` in a tick:
        before it, no answer would be this view's any more.
        """
        asked = self._lock_press
        if asked is None:
            return False
        answer = self.page.engage_answer
        return answer is not None and answer.number > asked and not answer.reached

    def _follow_live_again(self, status: PageStatus, state: ToolState) -> bool:
        """Carry out *Focus {first} again* pressed during Live, at the first tick that finds nothing going (m5 §30.13.8 D89).

        It ends Live as ``_follow_live`` does, once Live's worker holds no action. Dropped as
        there, and when the question is no longer another well's plane (another tab answered or
        focused again first): the state is read again before the press is carried out (FM-169).
        A lock that did not come does not drop it: a focus again needs none (D6).
        """
        if (
            status.halted
            or state.screen != "focus"
            or status.running not in (None, LIVE_ACTIVITY)
        ):
            self._again_after_live = False
            return False
        if self.page.handed_to_live is not None:
            return False
        if status.running is not None:
            with unrecorded():
                self.page.live(False)
            return False
        self._again_after_live = False
        _status, _timeline, fresh = self._read()
        if fresh.screen == "focus" and shows_focus_again(fresh.ask, self._first_well()):
            self._guarded(self._focus_again_now)()
            return True
        return False

    def _report_the_lock(self) -> None:
        """Say on the warning line how this view's *Lock the autofocus* ended, when it did not lock (#1134).

        The words are the layer's (``EngageAnswer.text``): the focus screen draws no outcome of
        the strip, so a lock that did not come read as a button that did nothing, with
        ``autofocus off`` on the strip. Only the view that pressed says it, once, and the line
        stays until the next press that works, as every warning, or until a later engage
        locked, from any view (``_withdraw_the_lock_line``). Through ``_warn``, so that
        the guard of a handler that ends in a tick keeps the line (FM-329).

        A *go on* that waited for that lock is dropped here too: an engage that ends later in
        a tick than ``_follow_live`` is said and forgotten by this method, and the next tick
        would find nothing against the press and run the recipe with no lock (D6, #1090).
        """
        answer = self.page.engage_answer
        self._withdraw_the_lock_line(answer)
        asked = self._lock_press
        if asked is None or answer is None or answer.number <= asked:
            return
        self._lock_press = None
        if not answer.reached:
            self._go_on_after_live = False
            self._warn(answer.text, pressed=False)
            self._lock_said = (answer.number, answer.text)

    def _withdraw_the_lock_line(self, answer: EngageAnswer | None) -> None:
        """Take away *did not lock* once a later engage locked: the bench's, or another tab's (#1169).

        Decided from ``reached`` of a newer answer, never from the strip's words (FM-155). Only
        the line this view wrote is taken: once another line, or none, is there, it is
        forgotten. ``answer`` is ``None`` while an engage is still going, and the line stays.
        """
        if self._lock_said is None:
            return
        number, text = self._lock_said
        if self.message.object != text:
            self._lock_said = None
        elif answer is not None and answer.number > number and answer.reached:
            self._lock_said = None
            _say(self.message, "")

    def _report_the_connect(self, status: PageStatus) -> None:
        """Say on the warning line how this view's *Connect* in the middle of a recipe ended, when the stand did not open (#1177).

        That press is ``PlatePage.connect`` and not the recipe's: it writes no stamp and no
        recipe line, and no screen of the tool draws the outcome of a ``connect``, so one that
        failed looked like a button that did nothing, and a stuck MTB showed neither its
        diagnosis nor its recovery commands. The words are the activity's, line for line (the
        pane is ``pre-wrap``, #1102); only the view that pressed says them, once, and the line
        stays until the next press that works, as every warning. Through ``_warn``, so that
        the guard of a handler that ends in a tick keeps the line (FM-329).
        """
        if not self._connect_pressed or status.running is not None:
            return
        self._connect_pressed = False
        if not status.connected and status.outcome:
            self._warn(status.outcome, pressed=False)

    def _report_a_refusal(self, status: PageStatus) -> None:
        """Say the recipe's line when the last press ended with no stamp written: the worker refused it.

        The worker refuses a click before it writes a stamp for a run document it cannot read,
        a timeline of another recipe version, a checkpoint the recipe would put out of date and
        a halted stand. The screen is drawn from the stamps, so it would not change, and the
        press would look dead. The line is the recipe's own words; it stays until the next
        press that works takes it away.

        The line is said through ``_warn``: a worker that ends before the click's own tick
        reads the status (a loaded machine) has its refusal said by that tick, inside the
        handler, whose guard clears the line of a press that worked: the press would look
        dead, and ``_press`` is forgotten here, so no later tick would say it (#941).
        """
        press = self._press
        if press is None or status.running is not None:
            return
        stamps, ended = press
        if self.page.activities_ended == ended:
            return
        self._press = None
        written = 0 if self._timeline is None else len(self._timeline.events)
        if written == stamps and status.recipe is not None:
            if self._lacks and status.recipe.text == lacks_line(
                self._lacks_title, self._lacks
            ):
                # The lacks card says it, in these words and with a way out: the same sentence
                # again, in red above it, would be said twice (m5 §38 D3.5, F5).
                return
            self._warn(status.recipe.text, pressed=False)

    def _draw(self, status: PageStatus, state: ToolState) -> None:
        screen = state.screen
        changed = screen != self._shown
        # A focus question the operator has not seen yet: another than the one the picture is
        # of, whether the screens between were drawn (the 40x one, after the map) or not (a slow
        # tick). The same question coming back (a refused press) keeps its picture.
        asked_anew = screen == "focus" and (
            self._focus_question != (state.step, state.ask)
        )
        previous = self._shown
        self._shown = screen
        if changed:
            # A new screen is never drawn under the enlarged frame (D21): an ended screen
            # after a STOP, or one another tab moved to, is drawn in the page.
            self.image_view.enlarge_toggle.value = False
            # The choice's picture and band are drawn again at a new screen (m5 §34), and what
            # the picture holds is the choice's alone: the screens that follow draw their own.
            self._choice_drawn = None
            self._band_drawn = None
            if previous in ("choice", "done") and screen not in ("choice", "done"):
                self._leave_the_choice()
        halves = screen in ("focus", "going", "marks")
        picture = self._choice_picture_shown(screen, status)
        # The choice screen's column is shown in place of the screens' own (D9): a visibility
        # switch, never a width changed on a live column (§30.8.1).
        if screen != "choice" and self._editing:
            # The question was answered (Save, another tab) or left: the editor goes with it.
            self._leave_the_editor()
        self.left.visible = screen != "choice"
        self.choice_column.visible = screen == "choice" and not self._editing
        self.edit_column.visible = screen == "choice" and self._editing
        self.cells_row.visible = screen == "choice" and self._editing
        self.plate_screen.visible = screen == "plate"
        self.ended_screen.visible = screen == "ended"
        self.done_screen.visible = screen == "done"
        self.right.visible = halves or picture
        self.controls.visible = screen in ("focus", "marks")
        self.arrows.visible = screen == "focus" and shows_the_arrows(state.ask)
        self._make_room_below()
        self.maps.visible = halves
        self.marks_screen.visible = screen == "marks"
        self.sheet_box.visible = screen == "marks"
        # The line's words are the marks screen's alone: left, they are not the next visit's.
        if changed and previous == "marks":
            self._forget_the_mark_line()
        _say(
            self.focus_line,
            FOCUS_HINT if screen == "focus" and shows_the_hint(state.ask) else "",
        )
        if asked_anew:
            # The frame the page holds when the question appears is the last field's, or the
            # last question's (the 10x Live frame at the 40x question), not the cells: it is not
            # drawn, the picture the view still holds from the last question is taken off, and
            # only a frame taken after it is drawn (``frame_tick``).
            self._skip_latest_frame()
            self._clear_frames(NO_FRAME_YET)
            self._focus_question = (state.step, state.ask)
            self._focus_frame = None
        elif changed and screen == "going":
            # The same rule on the going screen (D15): the latest frame is the operator's last
            # Live frame or the last step's last field; the first one the stand hands after it
            # is drawn, and each new one.
            self._skip_latest_frame()
            self._clear_frames(GOING_NO_FRAME)
            self._going_drew = False
        elif (
            changed
            and screen == "focus"
            and previous == "going"
            and not self._going_drew
        ):
            # The same question back after a tick of the going screen that drew nothing (a
            # press the worker refused): the picture is still the question's, or its words
            # when it had none, never the going screen's.
            self._last_frame = self._focus_frame
            if self._right == "frames":
                if self._focus_frame is not None:
                    self._show_frame(self._focus_frame)
                else:
                    self.image_view.clear(NO_FRAME_YET)
        if changed:
            self._draw_map(screen, reset_frame=True)
        selected = self.page.selection
        self.wells_line.object = (
            "Wells chosen: " + ", ".join(selected)
            if selected
            else "No well chosen yet."
        )
        self._draw_recipe()
        self._draw_state(status, state)
        self._draw_lead(status, state)
        self._draw_button(status, state)
        self._draw_controls(status, state)
        self._draw_condenser(status, state)
        self._draw_folder(state)
        if screen == "ended":
            self._draw_ended(status, state)
        elif screen == "done":
            self._draw_done(status)
        # The note under the button: that Live is ending, the run's outcome and the stop's
        # words, and why the run document could not be read while it cannot. The progress is
        # the working panel's (m5 §30.15 D103), not the note's.
        lines = [ENDING_LIVE] if self._ending_live(state) else []
        if screen == "going":
            lines += [line for line in (status.outcome, status.stop_note) if line]
        elif status.stop_note:
            lines.append(status.stop_note)
        _say(self.note, "\n".join(lines) or self._unreadable)
        _say(
            self.choice_note,
            (status.stop_note or self._unreadable) if screen == "choice" else "",
        )
        self._draw_choice_safely(status, state, picture=picture)
        self._drawn = (state.step, state.ask)
        self.journal_told.visible = self._journal.on and screen == "plate"
        if self._journal.on:
            self._tell_the_place()

    def _asked(self) -> tuple[AskText | None, str]:
        """The question that waits: its parts and its sentence, as the recipe wrote them into the timeline when it asked (m5 §30.15 D100).

        ``(None, "")`` when the timeline's last stamp is not a question. A question with no
        parts (an older document, a recipe of a third party) is its sentence alone (D102).
        """
        last = _last_event(self._timeline)
        if last is None or last.kind != "asked":
            return None, ""
        return last.ask, last.text

    def _ending_live(self, state: ToolState) -> bool:
        """Whether a press waits for Live to end: the focus and marks screens say so under the button (D6)."""
        return (self._go_on_after_live or self._again_after_live) and state.screen in (
            "focus",
            "marks",
        )

    def _elapsed_s(self) -> float | None:
        """How long the activity has run: from the timeline's last stamp, read at the last refresh, to the view's clock (m5 §30.15 D103).

        The last stamp is the action's own ``started`` or the answer that began the run; the
        recipe's ``RunClock.elapsed_s`` is the chain's and not reset for each action. ``None``
        when the timeline holds no stamp.
        """
        last = _last_event(self._timeline)
        if last is None:
            return None
        return (self._now() - last.utc).total_seconds()

    def _draw_state(self, status: PageStatus, state: ToolState) -> None:
        """The chip, and the card or the working panel of the screen (m5 §30.15 D98, D99, D103).

        The chip is the state in words on every screen; the card is where smc asks, in the
        column of the screen (the choice screen has its own, FM-174), and the working panel is
        where the recipe runs. Every other screen has neither. All of it is decided from the
        state, the question's parts and the plugins' ``offline`` flags, never from a line's
        words (FM-155), and drawn from what the last refresh read (FM-145, FM-151).
        """
        if status.running != CONNECT_ACTIVITY:
            self._connecting_since = None
        elif self._connecting_since is None:
            # The first tick that sees the connect: the panel counts its own time from here.
            self._connecting_since = self._now()
        mode = tool_mode(state, halted=status.halted)
        self.mode_chip.object = MODE_WORDS[mode]
        self.mode_chip.styles = _chip_styles(mode)
        self._draw_turn(state, mode, self._draw_rail(status, state, mode))
        screen = state.screen
        asked, text = self._asked()
        if self._lacks:
            # A stand that lacks something the recipe needs: the card names each lack and
            # there is no button (m5 §35 D6); the run document's stamp says what the operator
            # can still do about it.
            stamped = self._timeline is not None and bool(self._timeline.events)
            card = lacks_card(
                self._lacks_title,
                self._lacks,
                stamped=stamped,
                instead=None if stamped else self._recipe_to_choose_instead(),
            )
        else:
            card = request_card(
                asked,
                text,
                state,
                connected=status.connected,
                z_first=self._z_first(status, state),
            )
        left, other = self.state_panel, self.choice_panel
        if screen == "choice":
            left, other = other, left
        if screen in ("plate", "focus", "marks", "choice"):
            left.show_card(card)
        elif screen == "going" and self._connecting_since is not None:
            # The stand is being opened (m5 §45 D5): the recipe's line is the last press's,
            # and the time since the last stamp is not the connect's.
            opening_s = (self._now() - self._connecting_since).total_seconds()
            left.show_work(CONNECTING, "", None, progress_words(None, opening_s))
        elif screen == "going":
            progress = status.progress
            percent = (
                None
                if progress is None or not progress.total
                else round(100 * progress.done / progress.total)
            )
            # A step that does not move the stand has a pace of its own, and a scan inside a
            # well says nothing of the travel between two (m5 §40 D5, §17.10.3).
            left_s = (
                pace_left_s(progress.done, progress.total, status.clock)
                if progress is not None
                and progress.total
                and status.running in self._offline
                else None
            )
            left.show_work(
                _without_the_step_count(status.recipe)
                if status.recipe is not None
                else "Going on\N{HORIZONTAL ELLIPSIS}",
                still_line(status.running, self._offline),
                percent,
                progress_words(progress, self._elapsed_s(), left_s),
            )
        elif self._says_resume(status, state):
            left.show_card(halted_card(state))
        else:
            left.hide()
        other.hide()

    def _says_resume(self, status: PageStatus, state: ToolState) -> bool:
        """Whether the ended screen has the card of a STOP, which says *Resume* first (m5 §45 D4).

        Not on the screens with no button (a stand that lacks something, a place lost): there
        is nothing to press after *Resume* there, and their own words say the way out.
        """
        return state.screen == "ended" and status.halted and state.label is not None

    def _z_first(self, status: PageStatus, state: ToolState) -> AskText | None:
        """What the recipe asks before the plate goes on while the frame of Z is in doubt, on the plate screen alone (timelapse §4.9 D83).

        From the stand as read now and never from the stored question, so that it is gone
        after the turn and the new start. A dry run, which ends before the time-lapse, never
        shows it.
        """
        if state.screen != "plate" or not status.z_in_doubt or status.dry_run:
            return None
        recipe = self.page.recipe_for(self._timeline)
        if recipe is None or recipe.z_first is None:
            return None
        return recipe.z_first.format()

    def _draw_turn(self, state: ToolState, mode: ToolMode, words: str) -> None:
        """The tab's title, and a turn when this tab saw smc stop working (m5 §40 D6, D7).

        A turn is told from the mode without the halt, so that a STOP is a turn once the step
        has ended, not at the press and again at the end. ``turn`` is written at a turn only,
        and the same identity in every tab (the browser hears each once, D7). Every mode that
        is not ``working`` is remembered, so that a press refused with nothing stamped, or Live
        started and ended at a question, is no turn. A document that cannot be read tells none:
        the state drawn from the last good one may be older than the status it is judged with
        (FM-24).
        """
        self.turn_notice.page_title = TAB_TITLES[mode]
        if self._unreadable:
            return
        now_mode = tool_mode(state, halted=False)
        previous, self._last_mode = self._last_mode, now_mode
        if now_mode == "working":
            return
        identity = turn_id(now_mode, self._timeline)
        if previous == "working" and identity is not None and identity != self._rested:
            self.turn_notice.turn = [identity, TAB_TITLES[mode], words]
        self._rested = identity

    def _recipe_to_choose_instead(self) -> str | None:
        """The title of the first other recipe this stand can run, ``None`` when there is none (m5 §38 D3.5, F5).

        The lacks card tells the operator what to choose, not only that this recipe cannot run.
        Read at the tick, as the lacks themselves are (FM-145: the profile and the autofocus's
        capability, no file and no device).
        """
        for recipe in RECIPES:
            if recipe.title != self._lacks_title and not self.page.session.recipe_lacks(
                recipe
            ):
                return recipe.title
        return None

    def _draw_rail(self, status: PageStatus, state: ToolState, mode: ToolMode) -> str:
        """The rail: where the recipe is and how long is left of it, from the same status as the chip, drawn per tab (m5 §38 D2, §40 D4, FM-151).

        Before the run document's first stamp the words name the recipe the page follows (the
        select shows it) and its step count, and nothing says it has begun; after it, the step
        is the recipe line's. A process that never ran the recipe (a restart in the middle of
        it) has no line: the step is then read from where the document stands. The whole
        ``styles`` dict is written at every draw (FM-161). A line out of range, or a recipe
        this smc does not know, draws no rail: the words would be a guess, and the rail is not
        worth a tick that fails. The words drawn are returned, ``""`` for no rail: the
        notification of a turn says them.
        """
        timeline = self._timeline
        recipe = self.page.recipe_for(timeline)
        if recipe is None:
            self.rail.visible = False
            return ""
        stamped = timeline is not None and bool(timeline.events)
        line = status.recipe
        done = state.screen == "done"
        try:
            if not stamped:
                # The status's line may be an earlier document's: nothing of this one began.
                step, steps, step_title = None, len(recipe.steps), ""
            elif line is not None:
                step, steps, step_title = line.step, line.steps, line.title
            else:
                step, steps, step_title = self._rail_step(recipe, state, status)
            words = rail_words(recipe.title, steps, step, step_title, done=done)
            parts = rail_parts(steps, step, done=done)
        except ValueError:
            self.rail.visible = False
            return ""
        time_words, time_title = self._time_left(recipe, state, step, done=done)
        self.rail.styles = _rail_styles()
        self.rail.object = _rail_html(
            words, parts, MODE_LOOK[mode][0], time_words, time_title
        )
        self.rail.visible = True
        return words

    def _time_left(
        self, recipe: Recipe, state: ToolState, step: int | None, *, done: bool
    ) -> tuple[str, str]:
        """The time on the rail's bar line and the element's title, from the kept run (m5 §40 D4).

        What the current step has taken so far is read from the timeline's stamps, to the
        view's clock while the recipe goes: the clock of a wait is the operator's and is not
        counted. Kept times of another recipe or version, or a step out of the recipe's, are
        not used: ``time left not known yet``, with no title.
        """
        if done:
            return "", ""
        kept = self._kept
        keys = [s.key for s in recipe.steps]
        if (
            kept is None
            or (kept.recipe, kept.recipe_version) != (recipe.name, recipe.version)
            or (step is not None and not 1 <= step <= len(keys))
        ):
            return rail_time(None, done=False, wells=0, kept_wells=0), ""
        spent_s = 0.0
        if step is not None and self._timeline is not None:
            now = self._now() if state.screen == "going" else None
            spent_s = smc_seconds(self._timeline, now=now).get(keys[step - 1], 0.0)
        words = rail_time(
            time_left(keys, kept.seconds, step, spent_s),
            done=False,
            wells=wells_answered(self._timeline),
            kept_wells=kept.wells,
        )
        date = kept.ended_utc.astimezone().date().isoformat()
        return words, RAIL_TIME_TITLE.format(date=date)

    @staticmethod
    def _rail_step(
        recipe: Recipe, state: ToolState, status: PageStatus
    ) -> tuple[int, int, str]:
        """``(step, steps, step title)`` from where the document stands, for a process whose status holds no recipe line.

        The state's next step is the one the recipe is at, its key said as words (the ended
        screen's title does the same). A finished recipe is at its last step, a dry run's at the
        step it ends after.
        """
        steps = len(recipe.steps)
        keys = [step.key for step in recipe.steps]
        if state.step is not None:
            at = keys.index(state.step) + 1 if state.step in keys else 1
            return at, steps, state.step.replace("-", " ")
        ends = recipe.dry_run_ends_after
        if status.dry_run and ends is not None and ends in keys:
            return keys.index(ends) + 1, steps, ends.replace("-", " ")
        return steps, steps, ""

    def _draw_recipe(self) -> None:
        """The recipe on the plate screen: the select while the run document holds no timeline, the line that says which recipe it follows after (timelapse D35).

        Drawn from the timeline the last refresh read, so that a tick reads no file (FM-145): the
        first stamp fixes the recipe, and the select, which the operator could no longer use,
        gives way to the line. A timeline of a recipe this smc does not know says its name.
        """
        timeline = self._timeline
        if timeline is None:
            self._sync_recipe()
            self.recipe_select.visible = True
            _say(self.recipe_line, "")
            return
        recipe = self.page.recipe_for(timeline)
        title = (
            f"{timeline.recipe} v{timeline.version}" if recipe is None else recipe.title
        )
        self.recipe_select.visible = False
        _say(self.recipe_line, RECIPE_LINE.format(title=title))

    def _draw_lead(self, status: PageStatus, state: ToolState) -> None:
        """The ended screen's line above its button; every other screen's first line is the card or the working panel (``_draw_state``).

        The card of a STOP (``_says_resume``) stands there instead of the line.
        """
        if state.screen == "ended" and not self._says_resume(status, state):
            # A stand that lacks something the recipe needs says so, in the words of the card
            # and of ``smc recipes check`` (m5 §35 D4, D6); no press could change it.
            text = (
                lacks_line(self._lacks_title, self._lacks)
                if self._lacks
                else ""
                if self._place_lost(state)
                else "This step did not finish."
            )
        else:
            text = ""
        _say(self.lead, text)

    def _draw_button(self, status: PageStatus, state: ToolState) -> None:
        """The one button, from the state: its label, whether it is there, and why it waits; the choice screen's own button says the same (m5 §34 D2)."""
        waiting = ""
        if state.screen == "plate" and state.label == LABEL_PLATE_ON:
            if not self.page.plate_chosen:
                waiting = PLATE_NOT_NAMED
            elif not self.page.selection:
                waiting = NO_WELLS_YET
        # The words a press would be refused with, as the button's own (FM-169: it still calls).
        why = state.blocked or (SCAN_HALTED if status.halted else "") or waiting
        for button in (self.button, self.choice_button):
            button.visible = state.label is not None
            if state.label is not None:
                button.label = state.label
            button.disabled = bool(why)
            button.description = why or None
        running = status.running
        new_plate_waits = (f"{running} is running" if running is not None else "") or (
            SCAN_HALTED if status.halted else ""
        )
        self.ended_new_plate_button.visible = self._new_plate_offered(state)
        # Alone, it is the screen's one way on, and looks it.
        self.ended_new_plate_button.color = (
            "primary" if state.label is None else "default"
        )
        self.ended_new_plate_button.disabled = bool(new_plate_waits)
        self.ended_new_plate_button.description = new_plate_waits or None

    def _draw_controls(self, status: PageStatus, state: ToolState) -> None:
        """The focus screen's buttons: each as the stand lets it be pressed now, the lock at its question only."""
        connected = status.connected
        live = status.running == LIVE_ACTIVITY
        idle = status.running is None
        self.live_button.disabled = not connected or not idle
        self.end_live_button.disabled = not live
        for button in self.z_buttons.values():
            button.disabled = not connected or not (idle or live)
            # The marks screen's row is *Live* and *End Live* only: Z is the field's (D27).
            button.visible = state.screen == "focus"
        for arrow in self.arrow_buttons.values():
            arrow.disabled = not connected or not (idle or live)
        self.lock_button.visible = shows_the_lock(state.ask)
        self.lock_button.disabled = not connected or not (idle or live)
        first = self._first_well()
        again = state.screen == "focus" and shows_focus_again(state.ask, first)
        self.focus_again_button.visible = again
        if again:
            self.focus_again_button.label = FOCUS_AGAIN_LABEL.format(first=first)
        self.focus_again_button.disabled = not connected or not (idle or live)
        self.clear_button.disabled = state.screen != "plate"

    def _draw_condenser(self, status: PageStatus, state: ToolState) -> None:
        """The condenser's row, on the focus screen with a stand that has one and nowhere else (m5 §31 D4 to D7).

        The choices are read on a tick of the focus screen that finds a connected stand with
        none, as the bench reads its own again (#295), and dropped with the stand: a closed
        stand shows no row, and the next one is offered afresh (the select follows the stand's
        reading from the start, D3). The select follows a *changed* reading and never the
        operator's pick, so a pick the stand did not honour stays while the strip says where
        the condenser is. Both widgets are disabled as the Z buttons are (the stand is closed,
        or an activity other than Live goes); the page's refusal is the guard (FM-169). The
        line is the page's outcome when the condenser's own action wrote it (``condenser_outcome``)
        and empty on every other screen: display only, nothing is decided from its words (FM-155).
        """
        focus = state.screen == "focus"
        connected = status.connected
        if not connected and self._condenser_labels:
            self._offer_condenser(())
        elif focus and connected and not self._condenser_labels:
            labels = self.page.condenser_labels()
            if labels:
                self._offer_condenser(labels)
        self.condenser_row.visible = focus and bool(self._condenser_labels)
        if focus:
            target = self._condenser_follow.follow(
                status.condenser, self._condenser_labels
            )
            if target is not None:
                self.condenser_select.value = target
        usable = connected and status.running in (None, LIVE_ACTIVITY)
        self.condenser_select.disabled = not usable
        self.condenser_button.disabled = not usable
        _say(self.condenser_line, condenser_outcome(status.outcome) if focus else "")

    def _offer_condenser(self, labels: tuple[str, ...]) -> None:
        """Offer ``labels`` as the select's choices; a new list starts the follow again (m5 §31 D3)."""
        self._condenser_labels = labels
        self.condenser_select.options = {label or NO_LABEL: label for label in labels}
        self._condenser_follow.reset()

    def _draw_folder(self, state: ToolState) -> None:
        """The plate's folder where the screen says it (m5 §33 D3): the row on the plate screen, a line on the others.

        On the plate screen the input shows the folder in use **only when it changed** (another
        tab's switch, the first draw): a tick never overwrites what is being typed (FM-145,
        FM-151), and the button follows the text. On ``focus`` and ``going`` the line is one
        short line, because the tallest left column has one line to spare at 620 px (§30.8 D14);
        on ``ended`` it is the whole path, wrapped. The done screen's own ``written_line`` says it
        there (``_draw_done``).
        """
        folder = self.page.plate_folder
        if state.screen == "plate":
            shown = str(folder)
            if shown != self._folder_drawn:
                self._folder_drawn = shown
                # Both: Panel 1.9 (what Python 3.10 and 3.11 resolve) does not carry a ``value``
                # set by the server into ``value_input``, which the button and a press read; 1.10
                # and later do (FM-341).
                self.folder_input.value = shown
                self.folder_input.value_input = shown
            self._draw_folder_button()
        if state.screen in ("focus", "going", "marks"):
            text = FILES_LINE.format(folder=short_folder(folder))
        elif state.screen == "ended":
            text = FILES_LINE.format(folder=folder)
        else:
            text = ""
        _say(self.files_line, text)

    def _draw_ended(self, status: PageStatus, state: ToolState) -> None:
        """The step that did not finish: its title, the words it ended with and the way to the bench."""
        timeline = self._timeline
        if timeline is not None and self.page.recipe_for(timeline) is None:
            _say(self.ended_title, "A recipe this smc does not know")
            _say(
                self.ended_outcome,
                RECIPE_TIMELINE_UNKNOWN.format(
                    name=timeline.recipe, version=timeline.version
                ),
            )
            return
        if self._place_lost(state):
            _say(self.ended_title, PLACE_LOST_TITLE)
            _say(self.ended_outcome, PLACE_LOST)
            return
        recipe = status.recipe
        title = (
            recipe.title
            if recipe is not None and recipe.title
            else (state.step or "").replace("-", " ")
        )
        own = _last_own_event(self._timeline, state.step)
        ended = own.text if own is not None and own.kind == "ended" else ""
        outcome = ended or (status.outcome or "")
        if self._ended_as is not None and state.step == "timelapse":
            # D87: the headline says that nothing was imaged, and the outcome only why, in the
            # page's words: it may quote the layer (FM-254).
            title = self._ended_as
            why = page_words(outcome.partition(f"{title}: ")[2])
            outcome = why[:1].upper() + why[1:] if why else outcome
        _say(self.ended_title, title)
        _say(self.ended_outcome, outcome)

    def _draw_done(self, status: PageStatus) -> None:
        """The recipe's closing line, and the NIS list as a link when it is a file of the run folder.

        The line is the minutes and the operator's actions the timeline's stamps add up to
        (``timeline_summary``), not the recipe's own last line, which carries the step's
        prefix and the list's absolute path: the path is the link's. A dry run ends before the
        last step, with no total: its line is the recipe's, which says why the run ended there.
        """
        total = None if self._timeline is None else timeline_summary(self._timeline)
        recipe = status.recipe
        if status.dry_run:
            # The timeline of a dry run ends at the focus map, which is not the recipe's end.
            text = _sentence(recipe, DONE_DRY_RUN)
        elif total is not None and total.total_minutes is not None:
            actions = total.operator_actions
            text = (
                f"Done in {total.total_minutes:.1f} min, {actions} operator "
                f"action{'' if actions == 1 else 's'}."
            )
        else:
            text = _sentence(recipe, DONE_FALLBACK)
        _say(self.done_line, text)
        # Under the line and above the link (m5 §30.12 D57): the wells left out, the shift not
        # measured, the focus to make in NIS-Elements; none in a dry run, which writes no list.
        # In the page's words: a line may quote the layer (timelapse §4.9 D88, FM-254).
        notes = "\n".join(page_words(note) for note in self._done_notes)
        _say(self.done_notes, "" if status.dry_run else notes)
        # Where the plate was written, and the list's full path to paste into NIS-Elements's
        # open dialog (m5 §33 D9); a dry run writes the run document and the focus map but no
        # list, so it offers no path.
        _say(self.written_line, WRITTEN_TO.format(folder=self.page.plate_folder))
        path = "" if status.dry_run else self._list_path
        if self.list_path_input.value != path:
            self.list_path_input.value = path
        self.list_row.visible = bool(path)
        self.done_link.object = self._result_link()
        # The words a press would be refused with, as the button's own (FM-169: it still calls).
        running = status.running
        self.new_plate_button.disabled = running is not None
        self.new_plate_button.description = (
            None if running is None else f"{running} is running"
        )

    def _companion_on_disk(self, doc: RunDocument) -> str | None:
        """The time-lapse's root companion when its record ended ``done`` and the file is there; read at a refresh, never at a tick (FM-145).

        A companion the plugin could not write (a viewer holding it open, a share that dropped:
        the run goes on and says so) is no link: the route would answer a 404.
        """
        relative = timelapse_companion(doc)
        if relative is None:
            return None
        found = self.page.plate_folder.joinpath(*PurePosixPath(relative).parts)
        return relative if found.is_file() else None

    def _result_link(self) -> str:
        """The recipe's result as a link on the done screen: the time-lapse's companion for the time-lapse recipe, else the NIS list."""
        if self._companion is not None:
            return run_file_line(COMPANION_LABEL, PurePosixPath(self._companion))
        return self._nis_link()

    def _nis_link(self) -> str:
        """The list for NIS as a link to ``/run-files/`` when its file lies in the run folder, else nothing.

        ``files_html`` makes the link as the bench's *Where the files are* does and escapes every
        text in it; a file outside the folder it prints as text, which the tool does not echo:
        the route serves the run folder's files only, so a path outside is no link to offer.
        """
        view = self._view
        card = None if view is None else view.cards.get("nis-export")
        if card is None:
            return ""
        links = files_html({"nis-export": card}, self.page.run_doc.parent)
        return links if "<a href=" in links else ""

    def _map_of(self, screen: ToolScreen | None) -> tuple[PlateMap, ...]:
        """The maps a screen shows: the large one on the plate screen, the whole plate and the zoom on the focus and going screens."""
        if screen == "plate":
            return (self.big_map,)
        if screen in ("focus", "going", "marks"):
            return (self.plate_map, self.well_map)
        return ()

    def _zoom_target(self) -> str | None:
        """The well the zoom frames (D18): the stage's last well, else the page's first chosen one, else none (the whole plate).

        While smc asks the operator to show it a well (timelapse §4.5 D58), the zoom frames the
        well it asks for (m5 §45 D6): the stage's readback there is in no plate's frame yet.
        """
        if self.state is not None and shows_the_arrows(self.state.ask):
            return self._first_well()
        if self._zoom_well is not None:
            return self._zoom_well
        selected = self.page.selection
        return selected[0] if selected else None

    def _draw_map(self, screen: ToolScreen, *, reset_frame: bool) -> None:
        """Draw the maps the screen shows from the last view; ``reset_frame`` frames them, as the bench does on a change of screen.

        While a scan runs the marks are the ones drawn from its progress (D17), never the
        record's, which is an older scan's: a redraw (another tab's click, a new stamp)
        keeps them, as the bench's ``_draw_wells`` does.
        """
        shown = self._map_of(screen)
        view = self._view
        if not shown or view is None:
            return
        drawing = plate_drawing(view, label=None, frame_wells=())
        status = self._status
        if status is not None and status.running == "scan":
            drawing = dataclasses.replace(drawing, imaged=self._imaged_fields)
        for plate_map in shown:
            plate_map.draw(drawing)
        if reset_frame:
            # A map drawn while its screen was hidden is never framed (Bokeh: "could not set
            # initial ranges"), so the frame is asked for once the screen is the one shown.
            if screen == "plate":
                self.big_map.frame_well(None)
            else:
                self.plate_map.frame_well(None)
                self._zoom_framed = self._zoom_target()
                self.well_map.frame_well(self._zoom_framed)

    def _draw_marks(self, status: PageStatus) -> None:
        """The fields a running scan has imaged, on the whole plate and the zoom, only when the count changed (D17, FM-145).

        The rule is the bench's (``progress_imaged``). With no scan running nothing is drawn
        here and the count is forgotten: the next refresh draws the record's frames, and the
        next scan's first report is drawn from its own count, never over an older scan's.
        """
        view = self._view
        fields = progress_imaged(None if view is None else view.plan, status)
        if fields is None:
            self._imaged_drawn = None
            self._imaged_fields = ()
            return
        if len(fields) == self._imaged_drawn:
            return
        self._imaged_drawn = len(fields)
        self._imaged_fields = fields
        self.plate_map.draw_imaged(fields)
        self.well_map.draw_imaged(fields)

    def _draw_cross(self, status: PageStatus) -> None:
        """The stage's cross on the maps that are shown, labelled with the well it is over, and the zoom on the well being imaged (D18, D25).

        The cross and its label are the stage's own read. The zoom follows the stage's well
        too, except during a scan that has reported a field: then it is the well of the last
        field reported (``progress_field``), because the stage's read is one or two ticks old
        and the zoom was still on a well the stage crossed on its way, at the scan's first
        fields (measured, #911). Each is found once a tick (FM-145). Off every well the zoom
        keeps its well; it is framed again, which resets an operator's wheel zoom, only when
        the well changed, and only while it is shown (a map framed while hidden is never
        framed: the change of screen frames it).

        No cross on a map that nothing placed, or placed before the connection of a stand whose
        XY restarts (timelapse §4.5.5 D78), nor while the question is ``find-plate``
        (timelapse §4.5), where the place still held is the last plate's: the operator would
        drive the cross onto the well drawn, and the stage is anywhere but there. Nor does the
        zoom follow the stage then: it would name a well of the last plate's place.
        """
        view = self._view
        finding = self.state is not None and shows_the_arrows(self.state.ask)
        stage_well = (
            None
            if view is None or finding
            else well_under(view.wells, view.pose, status.xy_um)
        )
        label = "" if view is None else well_label(stage_well, view.pose)
        field = progress_field(None if view is None else view.plan, status)
        scan_well = (
            None
            if view is None or field is None
            else well_under(view.wells, view.pose, field)
        )
        well = scan_well if scan_well is not None else stage_well
        shown = self._map_of(self._shown)
        unplaced = finding or (
            view is not None
            and (view.pose.kind == "unplaced" or view.pose.hides_the_stage)
        )
        for plate_map in shown:
            plate_map.draw_cross(None if unplaced else status.xy_um, label)
        if well is not None:
            self._zoom_well = well
        if self.well_map in shown:
            target = self._zoom_target()
            if target != self._zoom_framed:
                self._zoom_framed = target
                self.well_map.frame_well(target)

    def _skip_latest_frame(self) -> None:
        """Count the page's latest frame as seen: only a frame taken after now is drawn."""
        latest = self.page.frame()
        self._seen_frame = None if latest is None else latest.number

    def _show_frame(self, frame: Frame) -> None:
        """Draw ``frame``, strided as the screen and the view want it (D15, D20).

        On the going screen the operator follows the scan: Live's stride. On the focus screen
        a frame is sent whole while the view is enlarged or Live is not going, so that a wheel
        zoom reaches one camera pixel a screen pixel; Live in the reduced view keeps its stride.
        """
        if self._shown in ("focus", "marks"):
            whole = bool(self.image_view.enlarge_toggle.value) or not self.page.is_live
            max_side_px = STILL_MAX_SIDE_PX if whole else LIVE_MAX_SIDE_PX
            if self._shown == "focus":
                self._focus_frame = frame
        else:
            max_side_px = LIVE_MAX_SIDE_PX
            self._going_drew = True
        self.image_view.show(
            frame.image,
            bit_depth=frame.bit_depth,
            pixel_size_um=frame.pixel_size_um,
            title=frame.summary,
            max_side_px=max_side_px,
        )
        self._last_frame = frame

    def _clear_frames(self, words: str) -> None:
        """Take the frames' picture off, saying ``words``: the image view only while the frames are what it shows.

        In *Well* the picture on the right is the well's and stays across the recipe's screens
        (D46); the frame it took off is forgotten either way, so that *Frames* shows the
        screen's words and not the last question's picture.
        """
        self._last_frame = None
        if self._right == "frames":
            self.image_view.clear(words)

    def _draw_sheet(self, state: ToolState) -> None:
        """The sheet of cards and the line over it, built again only when what they show changed (timelapse D52, D53, FM-145).

        What they show is the marks in the order of the visits with their ticks, the current
        mark, the pictures and the flips: the pictures are read once, in memory, and never a
        file (FM-145). A mark whose well has no picture has a card that says so; a mark another
        tab removed is gone from the sheet at the next tick, and a handler that fires for its
        card first reads the marks again (FM-169).
        """
        if state.screen != "marks":
            return
        marks = ordered_marks(self._view_marks())
        current = self.page.current_mark()
        if current not in {m.name for m in marks}:
            current = None
        mosaics = self.page.mosaics()
        flips = self._flips()
        pictures = None if mosaics is None else (mosaics.run_id, mosaics.wells())
        key = (
            tuple((m.name, m.ticked, m.x_um, m.y_um) for m in marks),
            current,
            pictures,
            flips,
        )
        if key == self._sheet_key:
            return
        self._sheet_key = key
        drawn: dict[str, Any] = {}
        cards = [self._card(m, m.name == current, mosaics, flips, drawn) for m in marks]
        names = {m.name for m in marks}
        self._thumbs = {
            name: kept for name, kept in self._thumbs.items() if name in names
        }
        self.sheet.objects = cards
        # The browser brings the current card into view when it changed (§4.8 D80).
        self.sheet_scroll.target = "" if current is None else mark_card_class(current)
        _say(
            self.ticked_line,
            TICKED_LINE.format(k=sum(m.ticked for m in marks), n=len(marks))
            if marks
            else "",
        )

    def _card(
        self,
        mark: Mark,
        is_current: bool,
        mosaics: WellMosaics | None,
        flips: MapFlips,
        drawn: dict[str, Any],
    ) -> pn.Column:
        """One mark's card: the crop of its well's picture, the checkbox that ticks it and the button that goes to it (timelapse D53).

        The handlers name the mark and read the document again when they run (FM-169): a card
        of a mark another tab removed does nothing but say so.
        """
        png = self._thumb_png(mark, mosaics, flips, drawn)
        picture: Any = (
            _prose(CARD_NO_PICTURE.format(well=mark.well), width=THUMB_PX)
            if png is None
            else pn.pane.PNG(png, width=THUMB_PX, height=THUMB_PX, margin=(0, 0, 4, 0))
        )
        tick = pn.widgets.Checkbox(
            label=CARD_TICK.format(name=mark.name), value=mark.ticked, width=THUMB_PX
        )
        # The same grey as Previous and Next: a "light" button is white on the card's white and
        # reads as a bare text (measured by /ui-check's `tool-marks`, #1068).
        go = pn.widgets.Button(label=CARD_GO.format(name=mark.name), width=THUMB_PX)
        name = mark.name
        tick.param.watch(
            self._guarded(lambda event: self._on_card_tick(name, bool(event.new))),
            "value",
        )
        go.on_click(self._guarded(lambda event: self._on_card_go(name)))
        # The current card's border is the mark's colour on the mosaic (D53): the same border,
        # transparent, on the others, so that no card moves when the current one changes.
        border = MARK_SPOT_COLOUR if is_current else "transparent"
        return pn.Column(
            picture,
            tick,
            go,
            width=CARD_WIDTH_PX,
            margin=4,
            # The current card also names its mark, which ``SheetScroll`` looks for (D80).
            css_classes=[
                CARD_NAME,
                *([CURRENT_CARD_NAME, mark_card_class(name)] if is_current else []),
            ],
            styles={"border": f"3px solid {border}", "border-radius": "4px"},
        )

    def _thumb_png(
        self,
        mark: Mark,
        mosaics: WellMosaics | None,
        flips: MapFlips,
        drawn: dict[str, Any],
    ) -> bytes | None:
        """The PNG of the crop of the mark's well's picture centred on it, from the picture in memory; ``None`` when the well has no picture (timelapse D53, FM-145).

        Kept by the mark's name while the picture, the mark's point and the flips are the same:
        a finished well's picture is one array, so a tick or a visit cuts nothing again.
        ``drawn`` holds the flipped pictures of this build, one per well.
        """
        picture = None if mosaics is None else mosaics.picture(mark.well)
        if picture is None:
            return None
        kept = self._thumbs.get(mark.name)
        if (
            kept is not None
            and kept[0] is picture.grey
            and kept[1:3] == (mark.x_um, mark.y_um)
            and kept[3] == flips
        ):
            return kept[4]
        if mark.well not in drawn:
            drawn[mark.well] = drawn_grey(picture, flips)
        crop = thumbnail(drawn[mark.well], picture.canvas, flips, mark.x_um, mark.y_um)
        buffer = io.BytesIO()
        Image.fromarray(crop).save(buffer, format="PNG")
        png = buffer.getvalue()
        self._thumbs[mark.name] = (picture.grey, mark.x_um, mark.y_um, flips, png)
        return png

    def _draw_mosaics(self, state: ToolState) -> None:
        """``_follow_mosaics`` for a tick: a failure of the well's drawing is a line and a log, said once, and costs the tick nothing else (FM-98).

        The same failure at each tick (once a second) is not logged again (FM-62).
        """
        try:
            self._follow_mosaics(state)
        except Exception as exc:
            text = f"the well view failed: {type(exc).__name__}"
            if text != self._mosaic_error:
                self._mosaic_error = text
                log.exception("the well view of the operator's tool failed")
                _say(self.message, f"{text} (see the server's log)")
        else:
            self._mosaic_error = ""

    def frame_tick(self) -> None:
        """The frame callback's body: the page's frame in the image view when it is new, on the focus and going screens only, and in *Frames*.

        It reads no status and no document (FM-145): ten times a second it asks the page for
        the latest frame and draws it when its number is not the one drawn. A frame that was
        the latest when the screen appeared is not drawn: it is the last field's or the last
        Live frame, not the cells or the scan. On the other screens no frame is read: the
        image is hidden, and a frame sent to it would cost the loop for nothing. In *Well*
        (or a field's frame) it returns before it reads one and leaves the number seen alone:
        coming back to *Frames* draws a frame taken meanwhile, by the same rule (D46).
        """
        if self._editing and self._shown == "choice":
            self._edit_frame_tick()
            self._draw_cells()
            return
        if self._shown not in ("focus", "going", "marks") or self._right != "frames":
            return
        frame = self.page.frame()
        if frame is None or frame.number == self._seen_frame:
            return
        self._seen_frame = frame.number
        self._show_frame(frame)


def build(page: PlatePage) -> Any:
    """One session's layout over the server's page, with its own periodic callbacks.

    The callbacks (the tick and the frame tick) belong to the session and Panel stops them with
    it; the page does not, so a closed or reloaded tab leaves a run, or a live view, going
    (FM-146), as the bench's does.
    """
    view = ToolView(page)
    view.tick()
    pn.state.add_periodic_callback(view.tick, period=TICK_MS)
    pn.state.add_periodic_callback(view.frame_tick, period=FRAME_TICK_MS)
    return view.layout
