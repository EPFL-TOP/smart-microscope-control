"""The plate page: Panel widgets over ``PlatePage`` (m3 §15, m5 §3, ADR-0006).

The only module besides the ``smc ui`` command that imports Panel and
Bokeh. It holds no decision: a tap, a button and a typed range each call the
controller, and an exception the controller raises for the operator's mistake is
shown as its message and kept as nothing else (FM-98). Four rules the page
keeps, each learned by measuring (m3 §15.3, #277):

* **The tick never rebuilds the view.** The periodic callback reads
  ``PlatePage.status()`` once a second and redraws the strip; the plate's wells
  are redrawn only when something changed them (a click, a typed range, a
  capture, the end of a run), because building 1536 wells takes 339 ms. The
  image is drawn by a callback of its own, every 0.1 s, that compares
  ``PlatePage.frame().number`` and reads nothing else: a frame is drawn only
  when its number is one the session has not drawn, whichever tab took it
  (FM-151), and a callback that sees the same number draws nothing (FM-145).
* **Bokeh models are touched only by server callbacks**, never by the run's
  worker thread, which only fills a queue.
* **A closed or reloaded tab does nothing.** The controller belongs to the
  server; a session's widgets and its periodic callback are the tab's.
* **A handler is registered through ``PlatePageView._handler``**: Panel runs one
  without the document lock when an event flushes a change it had queued (the
  Enter of a text field), and the page's own Bokeh models are then written
  outside the lock (FM-171). The periodic callbacks are locked and are not
  wrapped.
"""

from __future__ import annotations

import contextlib
import functools
import html
import json
import logging
import math
import mimetypes
import re
import shlex
import sys
import threading
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import panel as pn
import useq
from pydantic import BaseModel
from tornado.web import HTTPError, RequestHandler

from smc import __version__
from smc.hardware.capabilities import (
    Autofocus,
    Camera,
    ObjectiveTurret,
    XYStage,
    ZStage,
)
from smc.launcher import IDENTITY_APP, IDENTITY_PATH
from smc.plugins.presets import PresetError, PresetExistsError
from smc.plugins.slots import IMAGE_SIDES
from smc.plugins.slots.plate import PlateOrientation
from smc.ui import session as session_module
from smc.ui.controller import (
    CALIBRATE_FIELDS,
    NOT_CONNECTED,
    HeldCalibration,
    LoadedPreset,
    OffsetsStep,
    PageServerError,
    PageStatus,
    PlanCalibration,
    PlanLayer,
    PlatePage,
    PlateView,
    ResultCard,
    ScanEnd,
    ToolView,
    WellView,
    plan_calibration,
    stand_calibration,
)
from smc.ui.frames import SMOOTHING_FRAMES, Frame, FrameMean
from smc.ui.guide import (
    AUTOFOCUS_WORDS,
    CALIBRATE_LEAD,
    CALIBRATION_HOW_WINDOWS_NOTE,
    CELL_FOCUS_WORDS,
    CONDENSER_TITLE,
    COUNT_CELLS_DRY,
    COUNT_CELLS_LABEL,
    COVERAGE_WORDS,
    DRY_RUN_NO_FRAME,
    END_LIVE_LABEL,
    FILES_HEADING,
    MEASURE_AFTER_THE_SCAN,
    MEASURE_THE_TIME,
    NO_FILES_YET,
    OFFSETS_MEASURE_LABEL,
    OFFSETS_NOT_TURNED_BACK,
    OFFSETS_STALE,
    OFFSETS_TITLE,
    OTHER_WAYS_TO_REGISTER,
    PLATE_NOT_CHOSEN,
    RESULT_CHOICES,
    RESULT_NAMES,
    RESULT_TOOLS,
    RUN_ALL_LABEL,
    SCAN_CONTINUE,
    SCAN_MAP_RESUME_NOTE,
    SCAN_REPLACES,
    SCAN_START_AGAIN,
    SCREEN_LEADS,
    SCREEN_TITLES,
    SELECTOR_OBJECTS,
    SET_CONDENSER,
    STEPS,
    STOP_SEGMENT_AXES,
    CentreRow,
    CondenserFollow,
    KeptMap,
    NextStep,
    ResultRow,
    StepName,
    again_note,
    busy_note,
    calibrate_command_folder_note,
    calibrate_label,
    calibrate_position_unknown,
    calibrate_replaces,
    calibrate_stand_routed,
    calibrate_wait,
    calibration_at_its_position,
    calibration_failed,
    calibration_file,
    calibration_goes_to_a_document,
    calibration_held_line,
    calibration_how_text,
    calibration_light,
    calibration_missing_line,
    calibration_note_line,
    calibration_numbers_text,
    calibration_paths,
    calibration_read_line,
    calibrations_held_heading,
    capture_centre_label,
    capture_note,
    capture_wall_label,
    centre_rows,
    centres_text,
    chain_line,
    colour_bar_title,
    condenser_strip_part,
    continue_label,
    count_cells_note,
    drive_image_note,
    error_words,
    field_source_line,
    files_html,
    focus_map_lines,
    forget_label,
    frame_hint,
    goto_row_text,
    image_sides_note,
    known_text,
    lay_out_wait,
    live_cells_lines,
    map_title,
    needs_calibration,
    objective_in_place_line,
    objective_turn_confirmation,
    objects_hint,
    objects_labels,
    offsets_confirm_text,
    offsets_lead,
    offsets_lead_unread,
    offsets_others,
    offsets_plan_heading,
    offsets_run_line,
    offsets_written_line,
    opening_step,
    orientation_label,
    orientation_note,
    orientation_order,
    plain_default,
    plan_selection_note,
    plan_title,
    plate_from_line,
    plate_rows_note,
    preset_differences,
    preset_note_text,
    register_replace_note,
    registered_line,
    relock_note,
    result_row,
    results_left,
    run_all_wait,
    scan_actions_wait,
    scan_again_confirm,
    scan_end_lines,
    scan_lead,
    scan_lock_note,
    scan_progress_lines,
    scan_title,
    scan_wait,
    scanned_line,
    stage_label,
    stand_calibration_failed,
    step_button_label,
    step_states,
    turret_position,
    wall_touches_note,
    wells_from_line,
    wells_known_lines,
)
from smc.ui.image_view import LIVE_MAX_SIDE_PX, STILL_MAX_SIDE_PX, ImageView
from smc.ui.journal import JOURNAL_TOLD, Place
from smc.ui.plate_drawing import (
    MAP_CELLS_UP_TO,
    FieldShape,
    MapCell,
    MapField,
    MapFlips,
    MapMark,
    MapSide,
    MapStop,
    MapWell,
    PlateDrawing,
    cells_title,
)
from smc.ui.plate_map import PlateMap
from smc.ui.selection import (
    NOT_A_JSON_OBJECT,
    ORDER_LABEL,
    ROUTE_OWN_PARAMS,
    SELECT_LABEL,
    UNKNOWN_KEYS,
    AlgorithmChoice,
    algorithm_params_text,
    markdown_safe,
    options,
    params_from_text,
    stop_tip,
    summary_text,
)

__all__ = [
    "PlatePageView",
    "RunFileHandler",
    "TextPane",
    "build",
    "card_text",
    "next_step_text",
    "plate_drawing",
    "progress_field",
    "progress_imaged",
    "serve",
]

#: Names are drawn on a plate of at most this many wells; on more they are noise.
NAMES_UP_TO_WELLS = 96

#: How often the page reads the stand and the run, in milliseconds. A scan must not
#: be slowed by a status poll: ``Microscope.state()`` costs 0.4 ms idle and, while
#: another thread snaps, 133 ms median and 464 ms at most at the Ti2-E (#334, m3
#: §15.3). So during an activity the tick's ``PlatePage.status()`` reads no device:
#: it serves the latest stand read, which a daemon thread refreshes, and the status
#: read no longer holds the loop that takes the click on STOP (m3 §15.4). The tick's
#: other reads (the turret's labels while none were read, the light's capability) are
#: not guarded and touch no camera. A click or a button acts at once through its own
#: handler.
TICK_MS = 1000

#: How often the page looks for a new frame, in milliseconds. It matches
#: ``LIVE_PERIOD_S``: a faster callback would find no new frame, a slower one would
#: drop frames the camera took. It reads ``PlatePage.frame()`` and, once it has drawn
#: one, ``PlatePage.is_live`` (to move the cross only while Live runs, m5 §15 D1).
FRAME_TICK_MS = 100

#: How long ``serve`` waits for Panel's server to stop, in seconds.
SERVER_STOP_WAIT_S = 10.0

#: One slice of ``serve``'s waits, in seconds: what lets Ctrl-C through on Windows.
WAIT_SLICE_S = 0.1

#: How old the arm of *Start again* must be before a second click confirms it, in seconds
#: (m5 §17.12.11 D35): a double-click delivers both clicks within a fraction of a second, and the
#: second used to confirm the drop of a checkpoint the operator had not yet read about. Reading the
#: confirm line takes longer than this; a click younger than it is ignored and the arm stays.
SCAN_AGAIN_MIN_AGE_S = 1.0

DRIVE_TEXT = "DRIVE: the next click on a well moves the stage there"

#: What the drive line says after an armed click that fell on no well (#514 point 3): the click
#: spent Drive, and without a word the operator pressed it again not knowing why nothing moved.
DRIVE_MISSED = "No well was under that click, so nothing moved. Drive is off again."

#: The jog steps the Drive region offers, in µm (m5 §6.4): one jog per click, by a
#: step the operator chooses, never a number typed (a typo is how a stage leaves the
#: well). Only the steps up to the profile's jog limits are offered.
XY_STEPS_UM = (1.0, 10.0, 100.0, 1000.0)
Z_STEPS_UM = (0.5, 1.0, 5.0, 10.0, 50.0)

_XY_DEFAULT_UM = 100.0
_Z_DEFAULT_UM = 1.0

#: The pad is in the stage's axes, as ``smc stage`` (X right, Y up): a direction is the
#: sign of each axis. It is not the map's: on a stand whose map faces the operator with
#: an axis drawn backwards (the Ti2-E's both) an arrow takes the cross the other way on
#: the map, which D7 of m5 §26 leaves to the owner after the next walk.
_XY_DIRECTIONS = {
    "up": (0.0, 1.0),
    "left": (-1.0, 0.0),
    "right": (1.0, 0.0),
    "down": (0.0, -1.0),
}
_Z_DIRECTIONS = {"up": 1.0, "down": -1.0}

#: How an empty turret position is offered: a label too (FM-125), but one a select
#: cannot show as nothing.
NO_LABEL = "(no label)"

#: The step panel's width and the two figures' height (m5 §17.3, §17.12 D15). The design says
#: 460 px so that the strip, the step bar, both figures and the drive bar are on a 1280 x 800
#: window; measured by ``/ui-check``, 460 left the whole drive bar below the fold (#443), and 400
#: left its last control, the *Drive* toggle, 20 px below the fold once the bar was two columns
#: and two rows (#475, ``wells-selected``: y 788 to 820 of 800 with the header at 143 px). 360 is
#: the floor D15 allows, and it is not lowered again: ``test_both_figures_stay_in_the_model_tree_whatever_the_screen``
#: pins ``>= 360``.
STEP_PANEL_WIDTH_PX = 400
FIGURE_HEIGHT_PX = 360

#: The height the outcome line keeps while it is empty, in pixels: one line of a text pane.
#: Measured by ``/ui-check``'s ``header`` figure with and without a text (m5 §17.12 D15).
_RUN_LINE_PX = 17

#: The drive bar's widgets sit closer than Panel's default margin (5 px above, 10 px on each side):
#: two columns of them are 440 px at most (the image column at 1280 px), and with the default
#: the *Z step* select ran past the window (``/ui-check``, #475).
_DRIVE_MARGIN = (3, 4)

#: How many centre rows the Plate screen builds (m5 §17.4.2): the suggestion is three wells,
#: and a capture past them is text, never a widget built later (D5).
_CENTRE_SLOTS = 3

#: The step panel scrolls on its own, below the header: a screen taller than the window
#: scrolls inside the panel, and the map, the image and the header stay where they are
#: (m5 §17.3). Its max-height is the window's less the header's, which is **154 px** at
#: 1280 px wide with the outcome lines empty (the strip, the drive line, the connection line,
#: the step bar and its summaries), measured with ``scripts/dev/ui_snap.py``'s every state on
#: 2026-11-16 (Chromium, Panel 1.10.0). It was 137 px before the drive line took its height
#: (#514): measured on 2026-11-12, with 130 the panel ended 7 px below a 620 px window, and 3 px
#: more than the header is what 140 left. 157 leaves the same 3 px. A long outcome grows the
#: header and pushes the panel down: it is reported, not clipped (m5 §17.2 D12).
_STEP_PANEL_MAX_HEIGHT = "calc(100vh - 157px)"

#: The strip stays at the top of the window when the page scrolls: a white ground, so that
#: what scrolls under it is not read through it.
_STICKY_STRIP = {
    "position": "sticky",
    "top": "0",
    "z-index": "100",
    "background-color": "white",
}

#: The screen the expert view shows: today's regions, behind one switch (m5 §17.2 D4).
ScreenName = StepName | Literal["expert"]

#: The tool sections each screen lists (m5 §17.7): none. B1 listed today's sections on every
#: screen, provisionally, and B2 to B4 replaced each screen's list with its designed contents
#: (B2, #444; B3, #445; B4, #446): every screen's actions are its own buttons and rows, and the
#: tool sections stay in the expert view. Kept as a table so that a screen that lists one again
#: says it here.
_SCREEN_TOOLS: Mapping[StepName, tuple[str, ...]] = {
    "stand": (),
    "plate": (),
    "wells": (),
    "scan": (),
    "results": (),
}

#: The offsets block's two fields, in the words of m5 §18.2 D3 and D7 and, for the first, §18.6.3:
#: the page's own calibrations are listed above it, so the field is for the others and is optional.
_OFFSETS_CALIBRATIONS_LABEL = "Other calibration documents (optional), one path per line, in the order the turret turns"
_OFFSETS_CALIBRATIONS_PLACEHOLDER = (
    "leave empty to measure with the calibrations listed above"
)
#: The fields of the camera-calibration form that a click into an objective's own document sends
#: (m5 §18.6 D13, D19): the block's button, and the Stand screen's when it is routed. The
#: controller's own constant, since it is the one that drops every other pair.
_CALIBRATE_FIELDS = CALIBRATE_FIELDS
#: The title of the how-to card (m5 §18.6.3): the block's button is the way, a terminal the other.
_OFFSETS_HOW_TITLE = "Or make a document in a terminal"
_OFFSETS_SESSION_LABEL = "Session (goes into each offset's measured text; optional)"
_OFFSETS_SESSION_PLACEHOLDER = "session 3 (#NNN)"

#: The two fields of the tools that the Wells screen lists (m5 §17.4.3, D5): ``scan-plan``'s
#: coverage and ``scan``'s autofocus, as ``(tool, key)``. Each is the one instance the expert
#: view's section holds too.
_COVERAGE_FIELD = ("scan-plan", "coverage")
_AUTOFOCUS_FIELD = ("scan", "autofocus")

#: The Scan screen's field (m5 §25 D2): how the scan focuses on the cells, the one instance the
#: expert view's ``scan`` section holds too. ``focus_map`` is read for the line that names the
#: map (D3) and stays in the expert view.
_CELL_FOCUS_FIELD = ("scan", "cell_focus")
_FOCUS_MAP_FIELD = ("scan", "focus_map")

#: The width of a step's button and of the line under it in the step bar, in pixels.
_STEP_WIDTH_PX = 170

#: The two labels of the live button: ``_draw_buttons`` draws them and ``on_live`` reads
#: them, so that a click does what the button says (m5 §5.3, #287). The second is the
#: guide's, which ``busy_note`` quotes: the note and the button cannot differ (m5 §11.2).
_LIVE_LABEL = "Live"
_END_LIVE_LABEL = END_LIVE_LABEL

#: The *Smoothing* select's width (m5 §24.4): the options carry its name, so it has no label above
#: it, and 170 px of the image bar's 440 leave *Snap*, *Live* (or *End live*) and *Enlarge* in one
#: row. A labelled select of 110 px left the dark-frame note a column 60 px wide and twelve lines
#: high (measured, #679). 150 px, which fits `Smoothing: off`, cut `Smoothing: 4 frames` to
#: `Smoothing: 4 frame` under the arrow (Chromium 1255, macOS, ``/ui-check``-style session).
_SMOOTHING_WIDTH_PX = 170

#: The *Density of* select's width: with *Refresh* and *Whole plate* it fits the map's 440 px
#: column at 1280 px (m5 §24.5, measured with ``/ui-check``'s ``well-framed``).
_LABEL_SELECT_WIDTH_PX = 200

#: What the captures' note says while the buttons name no well (m5 §11.1).
_NO_WELL_NOTE = (
    "click a well on the map first: a capture records the well you clicked last"
)

NO_FRAME_TEXT = "no frame yet"

#: The *Preset* select's first option: no preset, which *Load* turns into a forget (m5 §10.6).
NO_PRESET = "(none)"

log = logging.getLogger("smc.ui")

#: The longest exception text a handler's failure line shows, in characters: the line
#: is for the operator, and the traceback with the whole text is in the server's log.
_FAILURE_TEXT_CHARS = 300

_WARNING = "#b45309"

#: A text pane that wraps: a path or an assumption longer than the column is read
#: whole, where a pane's own ``<pre>`` cut it at the column's edge (m5 §8.4). ``styles``
#: land on the pane's host and the ``<pre>`` inside its shadow root keeps its own
#: ``white-space`` (measured in Chromium, #252), so the same rule is given to the
#: ``<pre>`` through a stylesheet. Text, never markup (FM-139).
_WRAP_STYLES = {"white-space": "pre-wrap", "overflow-wrap": "anywhere"}
_WRAP_SHEET = "pre { white-space: pre-wrap; overflow-wrap: anywhere; }"
#: The sentence about the journal is prose in a narrow place: not the panes' monospace.
_JOURNAL_SHEET = (
    "pre { white-space: pre-wrap; overflow-wrap: anywhere; "
    "font-family: sans-serif; margin: 0; }"
)
#: A widget's label that is a sentence wraps in the 400 px panel instead of being cut (the browser
#: session of #501: the offsets field's label ran past the edge at 1280 x 800).
_LABEL_WRAP_SHEET = "label { white-space: normal; overflow-wrap: anywhere; }"
#: The width of the text panes of the step panel, inside its 400 px (m5 §17.3): every fixed
#: width placed in a screen is at most this, so that nothing runs past the panel's edge.
_TEXT_WIDTH = 370

#: The sides the selects offer are sides **on the image**, as the operator names a wall
#: (m5 §13.1): the controller maps them to the stage's with the camera calibration.
_SIDES = ("centre", *IMAGE_SIDES)
_WALL_SIDES = IMAGE_SIDES


def _um(value: float, digits: int) -> str:
    """A position in µm; the demo stage's ``-0.0`` is printed as ``0.0``, as the CLI does."""
    text = f"{value:.{digits}f}"
    return text[1:] if text.startswith("-") and float(text) == 0.0 else text


def status_line(status: PageStatus, *, position: bool = True) -> str:
    """The stand on one line: ``<stand> | XY (x, y) µm | Z z µm | objective | condenser <label> | autofocus | light | ...``.

    The stand's name comes first, where ADR-0006 puts it. ``position=False`` leaves out the
    ``XY`` and ``Z`` parts and nothing else: the operator's tool draws the stage as a cross on
    its maps, and the numbers are the bench's (m5 §38 D3.7, #1072's F12); STOP's note stays, and
    so do the words the walks wait on (``autofocus locked``, ``DRY RUN``, ``HALTED``). ``?`` is an unknown,
    never a zero; ``DRY RUN``, ``HALTED`` and ``moving`` are added only when they
    apply, and so is what STOP does not stop (FM-117). The condenser's part follows
    the objective's when the stand reads a condenser and is absent otherwise (m5
    §31 D1): a stand with none shows nothing, and a read that failed is a line of
    ``problems``. With the stand closed it is ``<stand> | not connected``, then
    ``DRY RUN`` when it applies, and nothing else: a row of ``?`` would read as a
    stand that does not answer.
    """
    if not status.connected:
        closed = [status.stand, "not connected"]
        if status.dry_run:
            closed.append("DRY RUN")
        return " | ".join(closed)
    parts = [status.stand]
    if position:
        parts.append(
            "XY ?"
            if status.xy_um is None
            else f"XY ({_um(status.xy_um[0], 1)}, {_um(status.xy_um[1], 1)}) µm"
        )
        parts.append("Z ?" if status.z_um is None else f"Z {_um(status.z_um, 2)} µm")
    parts.append(status.objective or "objective ?")
    condenser = condenser_strip_part(status.condenser)
    if condenser is not None:
        parts.append(condenser)
    parts.append(status.autofocus)
    parts.append(
        "light ?"
        if status.light_on is None
        else ("light on" if status.light_on else "light off")
    )
    if status.dry_run:
        parts.append("DRY RUN")
    if status.moving:
        parts.append(f"moving: {', '.join(status.moving)}")
    if status.halted:
        parts.append("HALTED")
    if status.stop_refused:
        parts.append(stop_refused_note(status.stop_refused, status.stop_segments_um))
    return " | ".join(parts)


def stop_refused_note(
    roles: Sequence[str], segments_um: Sequence[tuple[str, float]] = ()
) -> str:
    """What STOP does not do on this stand, in the words of the strip (FM-117, #514, m5 §17.12.12 D38).

    A stop the device refuses lets a move already sent run to its target, **unless** the
    profile cuts that role's moves into segments (``[safety] max_segment_um``,
    ``max_z_segment_um``, #507): then the rest of the move is never sent and STOP ends it at
    the end of the current segment. The strip says **that** a move is cut (``or to the end
    of its segment if cut``) and never by how much: it is always on screen, and the Ti2-E's
    three safety keys made the note three lines and moved the page when *Drive* was armed
    (#529). The sizes are the profile's and are said where they are acted on, by the note a
    STOP gives and by the Scan lead, through ``stop_segments_clause``; no size is typed here.
    ``segments_um`` says only whether a refused role is cut: a role cut but not refused has
    no refusal to speak of, and one the page has no axis for (``STOP_SEGMENT_AXES``) is not
    a cut the page speaks of.
    """
    head = f"STOP is refused by {', '.join(roles)} on this stand: "
    is_cut = any(
        role in roles and role in STOP_SEGMENT_AXES for role, _size_um in segments_um
    )
    if not is_cut:
        return head + "a move under way runs to its target"
    return head + (
        "a move under way runs to its target, or to the end of its segment if cut"
    )


def _a_connection_failed(outcome: str, stand: str) -> bool:
    """Whether the activity that ended last was a connect or a disconnect that did not succeed (m5 §17.12 D15).

    The controller's outcomes begin ``connect:`` and ``disconnect:``; a success says
    ``<stand> connected`` or ``<stand> released``. The outcome stays until another activity
    starts, so the line goes with the next one.
    """
    if outcome.startswith("connect:"):
        return f"connect: {stand} connected" not in outcome
    if outcome.startswith("disconnect:"):
        return f"disconnect: {stand} released" not in outcome
    return False


def run_text(status: PageStatus) -> str:
    """The run: its progress as ``done/total message``, its outcome and what the last stop did."""
    lines: list[str] = []
    if status.running is not None:
        progress = status.progress
        if progress is None:
            lines.append(f"{status.running} is running")
        else:
            counted = (
                str(progress.done)
                if progress.total is None
                else f"{progress.done}/{progress.total}"
            )
            lines.append(f"{status.running}: {counted} {progress.message}".rstrip())
    tail = [text for text in (status.outcome, status.stop_note) if text is not None]
    if status.outcome is not None and "\n" in status.outcome:
        # A failed Connect keeps its lines, and a stuck MTB's end on commands pasted as they
        # are: nothing goes after them, so the STOP's note goes above (#1102).
        tail.reverse()
    return "\n".join(lines + tail)


def card_text(card: ResultCard | None, *, stand: str | None = None) -> str:
    """A result card as plain text, for a ``TextPane``: a result's words are never markup (FM-139).

    The header is ``<status> <when_utc> UTC``, then `` on <profile>`` when the
    record was made on another stand than ``stand`` (when ``stand`` is not
    known, the profile is always told: a card never claims it is this stand's),
    then `` (dry run)``, then `` (stale)`` when the record read an input that has
    been produced again since; the result's lines follow, indented by two spaces,
    then its files the same way (``in the run document`` for a ``done`` card that
    names none, so that every result says where it is, m5 §8.4), then one
    ``assumed:`` line for each assumption and the record's error.
    """
    if card is None:
        return ""
    header = f"{card.status} {card.when_utc} UTC"
    if card.profile != stand:
        header += f" on {card.profile}"
    if card.dry_run:
        header += " (dry run)"
    if card.stale:
        header += " (stale)"
    lines = [header, *(f"  {line}" for line in card.lines)]
    if card.files:
        lines += [f"  {entry}" for entry in card.files]
    elif card.status == "done":
        lines.append("  in the run document")
    lines += [f"assumed: {text}" for text in card.assumed]
    if card.error is not None:
        lines.append(f"error: {card.error}")
    return "\n".join(lines)


def next_step_text(step: NextStep | None, *, windows: bool | None = None) -> str:
    """The next step as plain text, for a ``TextPane``: never markup (FM-139).

    With a tool, its name, then each line of ``why`` indented by two spaces and the
    command last. Without one (the workflow is done, or no plugin fills the slot),
    the lines of ``why`` as they are. ``""`` before the first read.

    ``command`` is quoted for a POSIX shell (``shlex.join``), and ``cmd.exe`` and
    PowerShell 5.1 read quotes differently from each other, so no one quoting is
    right for a Windows PC (FM-175): a page served there says so under the line, and
    the button, which makes the same call, is the way on. ``windows`` is ``None`` for
    "the PC this runs on" and is given by a test (m5 §8.8.6).
    """
    if step is None:
        return ""
    if step.plugin is None:
        return "\n".join(step.why)
    lines = [step.plugin, *(f"  {line}" for line in step.why)]
    lines.append(f"  command: {step.command}")
    note = posix_quoting_note(windows)
    if note:
        lines.append(f"  {note}")
    return "\n".join(lines)


#: What a page served on Windows says under a command it shows (FM-175, m5 §8.8.6).
_POSIX_QUOTING_NOTE = (
    "that line is quoted for a POSIX shell (bash, zsh); PowerShell and "
    "cmd.exe read quotes differently: press the button, which makes the "
    "same call"
)


def posix_quoting_note(windows: bool | None = None) -> str:
    """The note that a command is quoted for a POSIX shell, on a Windows page; ``""`` elsewhere.

    One text for every command the page prints for pasting: the next step's, and the
    *Command* disclosure under a Stand or Plate screen's button (m5 §17.2 D8), which
    replaced the next step there. ``windows`` is ``None`` for "the PC this runs on" and is
    given by a test.
    """
    return (
        _POSIX_QUOTING_NOTE
        if (sys.platform == "win32" if windows is None else windows)
        else ""
    )


# Panel is skipped by mypy (pyproject), so its base class is Any on every PC.
class TextPane(pn.pane.Str):  # type: ignore[misc]
    """A ``Str`` pane that shows its text as the words it is, never as HTML (FM-271).

    Panel 1.9.5, 1.10.0 and 1.11.1 build a ``Str`` as ``'<pre>' + str(obj) + '</pre>'`` with no
    escape of the text, and the browser parses that: a ``<b>`` is an element,
    ``from_run_doc=<its run document>`` loses the words between the brackets (an unknown
    element swallows them) and an ``<img src=x onerror=...>`` is live. A turret label, a path,
    a tool's failure and a record's ``assumed`` line all come from the stand or from a person,
    so every text pane of the page is this one
    (``test_the_page_builds_its_panes_from_text_pane_bokeh_and_the_one_html_pane``).

    The escape is where Panel builds the ``<pre>``, through ``super()``: Panel's wrapper, its
    own transport escape and, on Panel 1.10 and later, the raw copy its streaming reads are
    kept. It is made **only when Panel's ``Str`` does not make it**: Panel 1.9.6, 1.10.2 and
    1.11.2 escape the text themselves, and a text escaped twice shows ``&lt;b&gt;`` to the
    operator (read in Chromium on 1.11.2, #740). ``_panel_escapes_str`` measures which it is.
    ``.object`` keeps the raw text, so the page's ``.object = text`` and every test that reads
    it are unchanged. ``html.escape`` is FM-139's one function, quotes included. ``None`` and
    ``""`` are left alone: there is nothing to escape, and Panel's blank ``<pre> </pre>`` keeps
    the height of an empty line. ``_transform_object`` is a private method of Panel's ``Str``;
    a test names it and Panel's version, and the render path was measured on Panel 1.9.5,
    1.9.6, 1.10.0, 1.10.1, 1.10.2, 1.11.0, 1.11.1 and 1.11.2.

    The model also says ``disable_math``: Bokeh hands the text of a ``Str``'s model to MathJax
    when it is loaded (the CDN, with the PC online), which set a ``$$`` pair as a formula and
    swallowed the words between two of TeX's inline delimiters, whose characters a Windows
    path can hold (Chromium 159, #657).
    """

    # `Str` has priority 0 and panes of equal priority are tried newest first, so a subclass
    # with the same one would take `pn.panel(obj)` from `Str` for an object no pane claims.
    priority = -1

    def _transform_object(self, obj: Any) -> Any:
        if obj is None or (isinstance(obj, str) and obj == ""):
            sent = super()._transform_object(obj)
        else:
            text = str(obj)
            sent = super()._transform_object(
                text if _panel_escapes_str() else html.escape(text)
            )
        return {**sent, "disable_math": True}


#: The text the page puts through Panel's own ``Str`` to see whether it escapes: the five
#: characters HTML reads as markup, so that an escape of some of them only is not taken for one.
_STR_PROBE = "<&>\"'"


def _str_sends(method: Any) -> str:
    """The HTML that ``Str``'s ``_transform_object`` ``method`` builds for the probe, as a browser reads it.

    ``method`` is called on a ``TextPane`` of its own and never on a live one: Panel 1.10 and
    later keep the last text of the pane they build (``_raw_html``) for their streaming reads,
    and a probe through a live pane would overwrite it. ``method`` is Panel's function and not
    ``TextPane``'s, so the probe's pane only lends it ``self``. The transport escape is undone
    once, as the browser does.
    """
    return html.unescape(method(TextPane(_STR_PROBE), _STR_PROBE)["object"])


@functools.cache
def _method_escapes(method: Any) -> bool:
    return _str_sends(method) == "<pre>" + html.escape(_STR_PROBE) + "</pre>"


def _panel_escapes_str() -> bool:
    """Whether the installed Panel's ``Str`` escapes the text it puts in its ``<pre>`` (FM-283, #740).

    Panel 1.9.6, 1.10.2 and 1.11.2 do (a security release, GHSA-fwj9-wv8q-h7x9: a ``Str`` ran
    the markup of its text); 1.9.5, 1.10.0 and 1.11.1 do not. ``panel>=1.9,<2`` allows every
    one of them, and the patched ones are spread over three lines of releases, so no bound
    separates the two and a version number is not what is asked: the method is. ``False`` for
    any answer but exactly ``html.escape``'s, so that a Panel this page does not know is
    escaped by the page (the safe side: the text is never markup, at worst it shows an
    entity). The answer is kept for the method object, which a test that replaces the method
    changes.
    """
    return _method_escapes(pn.pane.Str._transform_object)


def _live_cells_text(status: PageStatus | None) -> str:
    """The Scan screen's counts of the cells found as the scan goes, or why the latest scan counted none (m5 §27.2 D5).

    The latest worker's lines while the page keeps one, else ``live_off``, else nothing. The
    bound said for the finish is the controller's, read at each call as the controller reads
    it. Plain text for a ``TextPane``: a model's message is data (FM-139).
    """
    if status is None:
        return ""
    live = status.live
    if live is None:
        return status.live_off
    return "\n".join(
        live_cells_lines(
            live.snapshot,
            scanning=live.scanning,
            finish_timeout_s=session_module.LIVE_FINISH_TIMEOUT_S,
        )
    )


def _wrapped_text(
    text: str = "",
    extra: dict[str, str] | None = None,
    *,
    width: int | None = _TEXT_WIDTH,
) -> Any:
    """A text pane whose lines wrap at its width, with ``extra`` styles added to the wrapping ones."""
    return TextPane(
        text,
        styles={**_WRAP_STYLES, **(extra or {})},
        width=width,
        stylesheets=[_WRAP_SHEET],
    )


def _steps(steps: tuple[float, ...], limit_um: float) -> dict[str, float]:
    """The steps up to ``limit_um``, as a select's options; the smallest one when none is.

    A profile whose limit is under every step still offers the smallest one, and
    the layer's refusal then says why (m5 §6.4).
    """
    offered = [step for step in steps if step <= limit_um] or [steps[0]]
    return {f"{step:g} µm": step for step in offered}


def _default_step(options: dict[str, float], preferred: float) -> float:
    """``preferred`` when it is offered, else the largest step offered."""
    values = list(options.values())
    return preferred if preferred in values else max(values)


def _map_well(well: WellView, label: str | None) -> MapWell:
    """A well of the view as the map draws it: its density of ``label`` (``nan``: unknown) and its hover's text."""
    value = (
        math.nan
        if label is None or well.per_mm2 is None or label not in well.per_mm2
        else well.per_mm2[label]
    )
    return MapWell(
        name=well.well,
        center_um=well.center_um,
        size_um=well.size_um,
        circular=well.circular,
        rotation_deg=well.rotation_deg,
        selected=well.selected,
        value=value,
        tip=_tip(well, label),
    )


def _outline(well: WellView) -> tuple[float, float, float, float]:
    """The box a well occupies on the map, ``(x0, y0, x1, y1)`` in stage µm, for the frame (m5 §17.12 D16).

    A square well is turned with the plate, so its box is the turned rectangle's; a round one
    has the same box whatever the turn. The map's model holds the rule (``MapWell.outline``).
    """
    return _map_well(well, None).outline()


def _layer_shape(shape: FieldShape | None, fov_um: tuple[float, float]) -> FieldShape:
    """A layer's camera, or the plan's ``fov_um`` with no turn when it has none (m5 §24.5 D13): what the map drew before."""
    if shape is not None:
        return shape
    return FieldShape(width_um=fov_um[0], height_um=fov_um[1], angle_deg=0.0)


def progress_imaged(
    plan: PlanLayer | None, status: PageStatus
) -> tuple[MapField, ...] | None:
    """The fields a running scan has imaged, from its progress: the bench's rule of m5 §17.10.2, shared with the tool (§30.8 D17).

    ``None`` while no scan runs: the drawing's own layer (the record's frames) stands. Else
    the plan's first ``done`` fields with the plan's camera and no frame. The scan visits the
    plan's fields in the plan's order (measured: the reports' names are the plan's), so the
    first ``done`` are the ones with a frame, a failed field counted as visited. A continued
    scan's ``done`` counts the checkpoint's fields (the controller adds them back), so the
    marks start from them. A **dry run** takes no frame, whatever the progress says, so it
    marks none; nor does a report of another plugin, or a plan whose fields are not drawn
    (past ``MAP_FIELDS_UP_TO``, FM-140). It reads its two arguments only (FM-145).
    """
    if status.running != "scan":
        return None
    if plan is None:
        return ()
    done = _fields_reported(plan, status)
    # A field drawn from the progress has no frame to show yet (D13): a click on it selects
    # as on its well.
    shape = _layer_shape(plan.field_shape, plan.fov_um)
    return tuple(MapField(x_um, y_um, shape) for x_um, y_um in plan.fields[:done])


def _fields_reported(plan: PlanLayer, status: PageStatus) -> int:
    """How many of the plan's drawn fields the scan that runs has reported, 0 for a dry run or another plugin's report (``progress_imaged``'s rule, shared with ``progress_field``)."""
    progress = status.progress
    if progress is None or progress.plugin != "scan" or status.dry_run:
        return 0
    return min(max(progress.done, 0), len(plan.fields))


def progress_field(
    plan: PlanLayer | None, status: PageStatus
) -> tuple[float, float] | None:
    """The centre, in stage µm, of the last field a running scan has reported: the well being imaged, which the stand's own read is late to say (m5 §30.9 D25, #911).

    ``status()`` serves the stand's position from the last stored read while an activity runs
    and starts a read in the background, so a tick's position is one or two ticks old (measured
    at the first fields of a scan: the zoom was still on a well the stage crossed on its way).
    The scan's own report is never late. ``None`` when no scan runs, for a dry run (it takes no
    frame and reports nothing), before the first field, for another plugin's report and for a
    plan whose fields are not drawn (past ``MAP_FIELDS_UP_TO``, FM-140): the caller then keeps
    to the stage's read. It reads its two arguments only (FM-145).
    """
    if status.running != "scan" or plan is None:
        return None
    done = _fields_reported(plan, status)
    return plan.fields[done - 1] if done >= 1 else None


def plate_drawing(
    view: PlateView, *, label: str | None, frame_wells: Sequence[str]
) -> PlateDrawing:
    """What the map draws of ``view``, with the density of ``label`` and D16's ``frame_wells`` (m5 §24.5 D14).

    The wells with their density, selection and hover; the plan's fields with the plan's
    camera; the usable scan's frames at their readbacks with the scan's camera and their
    index (D13); the route's stops with what the selector said of each (m5 §21 D10); the
    stand's sides; the title that says how far the wells can be trusted (m5 §15 D4) and the
    plan's size (m5 §14.3). Names are drawn up to ``NAMES_UP_TO_WELLS`` wells. The pitch is
    the plate's, from ``useq`` as the controller's sides use it.
    """
    plan = view.plan
    fields: tuple[MapField, ...] = ()
    imaged: tuple[MapField, ...] = ()
    if plan is not None:
        planned = _layer_shape(plan.field_shape, plan.fov_um)
        taken = _layer_shape(plan.frame_shape, plan.fov_um)
        fields = tuple(MapField(x_um, y_um, planned) for x_um, y_um in plan.fields)
        imaged = tuple(
            MapField(f.x_um, f.y_um, taken, well=f.well, name=f.name, frame=f.index)
            for f in plan.frames
        )
    spacing_mm = useq.WellPlate.from_str(view.plate).well_spacing
    return PlateDrawing(
        wells=tuple(_map_well(well, label) for well in view.wells),
        pitch_um=max(spacing_mm) * 1000.0,
        fields=fields,
        imaged=imaged,
        route=tuple(
            MapStop(
                order=stop.order,
                well=stop.well,
                x_um=stop.x_um,
                y_um=stop.y_um,
                tip=stop_tip(
                    name=stop.name,
                    order=stop.order,
                    score=stop.score,
                    measures=dict(stop.measures),
                ),
            )
            for stop in view.route
        ),
        sides=tuple(
            MapSide(side.x_um, side.y_um, side.text, side.angle_deg)
            for side in view.sides
        ),
        frame_wells=tuple(frame_wells),
        title=map_title(view.plate, view.pose) + plan_title(view.plan),
        colour_title=colour_bar_title(label),
        names_visible=len(view.wells) <= NAMES_UP_TO_WELLS,
        # The ranges run backwards so that the map faces the operator; the data above stay
        # the stage's µm, and nothing is converted (m5 §26 D1).
        flips=view.facing or MapFlips(),
        marks=tuple(MapMark(m.name, m.x_um, m.y_um) for m in view.marks),
    )


def _tip(well: WellView, label: str | None) -> str:
    """What a hover says of a well: its name, and the counts and density when there are some."""
    if well.counts is None:
        return well.well
    found = []
    for name, count in well.counts.items():
        density = None if well.per_mm2 is None else well.per_mm2.get(name)
        found.append(
            f"{name}: {count}"
            if density is None
            else f"{name}: {count} ({density:.1f}/mm²)"
        )
    return f"{well.well} — " + ", ".join(found)


@dataclass(frozen=True, slots=True)
class _CentreSlot:
    """One of the Plate screen's three centre rows: built once, rewritten by ``refresh()`` (m5 §17.2 D5).

    ``text`` is the row's sentence, ``goto_button`` and ``capture_button`` its two actions,
    ``note`` what the last drive to this well came to (``goto_row_text``) and ``capture_note``
    a note on its capture, in the warning colour: a reason common to every row is not here but
    in the one note above the rows (m5 §17.12 D19). ``box`` is the column that holds them,
    hidden when the plate has no such row.
    """

    text: Any
    goto_button: Any
    capture_button: Any
    note: Any
    capture_note: Any
    box: Any


@dataclass(frozen=True, slots=True)
class _AtPosition:
    """The turret position of an objective and the document the page holds there (m5 §18.6 D12, D19).

    ``position`` is ``None`` when the page's copy of the labels does not name one; ``held`` is the
    view's document at it, ``usable`` when it has no problem, and ``same`` when it is a usable
    one of the objective asked about (the one a new calibration replaces).
    """

    position: int | None
    held: HeldCalibration | None
    usable: bool
    same: bool


@dataclass(frozen=True, slots=True)
class _ResultRow:
    """One of the Results screen's five rows: built once, rewritten by the redraws (m5 §17.4.5, §17.11.2).

    ``state`` is the state line, ``button`` is *Run* or *Again* (its label follows the
    tool), ``wait`` what it waits for, ``hint`` what the choices of another row ask of this
    one (the cells row's: the detector the route's selector reads, #931) and ``replaces``
    what *Again* makes out of date, each hidden while empty. ``from_lines`` say where each
    choice's value comes from, by key;
    ``command`` and ``command_note`` are the tool's call and the Windows note under it, in
    the closed ``card``, which also holds the tool's own fields for ``RESULT_CHOICES``
    (the same instances as the accordion's, D5). ``box`` is the column the screen lists.
    """

    state: Any
    button: Any
    wait: Any
    hint: Any
    replaces: Any
    from_lines: dict[str, Any]
    command: Any
    command_note: Any
    card: Any
    box: Any


@dataclass(frozen=True, slots=True)
class _AlgorithmWidgets:
    """What the route row draws for one of ``route``'s two algorithm names: its Select, summary, note and groups (m5 §21, D1 to D8).

    ``select`` is ``tool_fields["route"][kind]`` (one instance, the expert view's too), its
    value ``""`` for the tool's default. ``carrier`` is the key of the JSON text that holds
    the chosen algorithm's parameters (``selector_params`` or ``orderer_params``): the text is
    the truth, a preset and a run carry it, and the group's fields edit it. ``fields`` are, by
    algorithm name, the fields of each one that has any: ``route``'s own two for an algorithm of
    ``ROUTE_OWN_PARAMS`` (the same instances as under *Advanced*), a ``TextInput`` per row of its
    ``Params`` for any other. ``groups`` hold them, one column each, only the chosen one visible.
    """

    kind: str
    carrier: str
    default_name: str
    select: Any
    summary: Any
    note: Any
    choices: tuple[AlgorithmChoice, ...]
    groups: dict[str, Any]
    fields: dict[str, dict[str, Any]]


class _NoFields(BaseModel):
    """The parameters of an algorithm that takes none in its JSON text: every key it holds is one it does not take."""


class PlatePageView:
    """One session's widgets over one controller; every handler is a method the tests call.

    The attributes are the widgets and sources a test reads. Nothing here keeps
    an exception, and nothing runs on a thread but Bokeh's server loop.
    """

    def __init__(self, page: PlatePage) -> None:
        self.page = page
        #: The page's journal of the actions, taken once, so that no tick reads it (m5 §44 D5).
        self._journal = page.journal
        self._view: PlateView | None = None
        self._running: str | None = None
        self._blocked: dict[str, str] = {}
        self._problems_view: tuple[str, ...] = ()
        self._problems_status: tuple[str, ...] = ()
        self._seen_state: tuple[Any, ...] | None = None
        # The number of the frame this session last drew, and the stand's name the
        # tick last read (a result card names a profile only when it is another).
        self._seen_frame: int | None = None
        # Whether Live ran when that frame was drawn: the view's stride and the cross follow it.
        self._frame_live = False
        # What the frame last drawn says of its light (``frame_hint``): dark, saturated or
        # nothing, computed when the frame's number changes and drawn under the image (m5 §24.4).
        self._frame_hint = ""
        # This tab's mean of Live's last frames, or ``None`` with smoothing off (m5 §24.4): the
        # view's own, made from the frames this tab draws and never given back to the controller,
        # whose frame is the camera's (FM-281). Built by ``_on_smoothing``.
        self._mean: FrameMean | None = None
        self._camera_lacks: str | None = None
        self._stand: str | None = None
        # The cross has two writers (m5 §15 D1): the tick, from the stand's status once a
        # second, and the frame tick, from each Live frame ten times a second. The flag
        # says the frames hold it: set by the frame tick when it draws a frame's position
        # while Live runs, cleared by the tick when Live is not running. ``_cross_xy`` is
        # the position last drawn, so that a redraw of the view relabels the cross
        # without reading the stand again.
        self._cross_from_frames = False
        self._cross_xy: tuple[float, float] | None = None
        self._tools = page.tools()
        # The next step the last redraw drew: the button runs this one, never a step
        # computed at the click (m5 §8.5). And the selection the *Wells* box stands
        # for, with the guard that keeps an echo of it from selecting again.
        self._next_drawn: NextStep | None = None
        # The well the capture buttons were last drawn for: a capture records this
        # one or nothing, never the controller's ``current`` of the moment (FM-177).
        self._capture_well: str | None = None
        self._wells_shown: tuple[str, ...] = ()
        self._echoing = False
        self._next_tool: str | None = None
        # The Preset region (m5 §10.6). What a load put in every field, with the
        # loaded preset it belongs to: another tab's fields are its own, and its note
        # compares them with what the preset would have put. ``_filling`` keeps the
        # field watchers quiet while a load assigns dozens of fields, so that the note
        # is drawn once, after the last. ``_preset_armed`` holds the name an
        # overwrite waits for, in a tuple.
        self._preset_expected: dict[str, dict[str, str]] = {}
        self._expected_of: LoadedPreset | None = None
        self._filling = False
        self._preset_armed: tuple[str] | None = None
        # The Scan screen's *Start again* (m5 §17.12 D17): the scan end its first click armed
        # for, per view (D6: a second tab never inherits it). The second click runs the scan
        # afresh only while the view's ``scan_end`` is still this one; a change of screen, of
        # the scan end or any other button drops it (FM-172: one click never drops a
        # checkpoint). ``_again_armed_at`` is when the first click armed, on ``_clock``
        # (``time.monotonic``; a plain attribute so that a test moves it): a second click
        # younger than ``SCAN_AGAIN_MIN_AGE_S`` is a double-click and is ignored (D35).
        self._again_armed: ScanEnd | None = None
        self._again_armed_at: float | None = None
        self._clock: Callable[[], float] = time.monotonic
        # The Plate screen (m5 §17.4.2): the centre rows and the registration the last
        # redraw drew. A button runs what was drawn, never what would be computed at the
        # click (#287, FM-177). The drive's answer is the controller's, on the row of the well
        # it names (``PageStatus.goto_answer``), so every tab draws the same (FM-151).
        self._rows_drawn: tuple[CentreRow, ...] = ()
        self._register_drawn: tuple[tuple[str, ...], str | None] = ((), None)

        # The Wells and Scan screens (m5 §17.10): the last status the tick read, for the
        # texts ``refresh()`` redraws (it never reads the stand, #333), and how many of the
        # plan's fields the map shows as imaged *from the progress*: ``None`` while it shows
        # the run document's record. Per view (D6, FM-151): another tab draws its own.
        self._status: PageStatus | None = None
        self._imaged_drawn: int | None = None
        # The cells on the map (m5 §27.2 D7), per view (FM-151): the generation of the worker
        # whose cells the layer holds and how far they were asked for (``cells_since``'s index)
        # and drawn, or the end of the cells record whose file the layer holds. ``None`` for
        # neither. The dry run the check was last drawn for (the first tick draws it).
        self._cells_generation: int | None = None
        self._cells_index = 0
        self._cells_drawn = 0
        self._cells_from_file: datetime | None = None
        self._count_cells_dry: bool | None = None
        # The worker whose scan's end this view has redrawn for while its counting went on.
        self._scan_ended_drawn: int | None = None
        # The Results screen (m5 §17.11): the rows the last redraw drew and the tools it
        # found left, so that a button's wait is drawn from what the rows said and not from
        # a second reading, and how many tools of the chain the tick last saw ended. All
        # per view (D6, FM-151): another tab draws its own, from the shared status.
        self._results_drawn: dict[str, ResultRow] = {}
        self._results_left: tuple[str, ...] = ()
        self._chain_ended = 0
        # Whether the commands say they are quoted for a POSIX shell: ``None`` is the PC this
        # runs on (FM-175); a test sets it, as ``next_step_text`` takes ``windows=``.
        self._windows: bool | None = None
        # The offsets block (m5 §18): the objectives the first click armed, per view (D4, FM-151:
        # another tab arms its own); the step its field's last read drew; the lines of the
        # preview as drawn, which *Write* sends back for the controller to compare (D7); the
        # wait that came from the documents and the turret, which the tick cannot redraw because
        # it reads nothing (FM-145); and how the latest result ended, for the line after a run.
        self._offsets_armed: tuple[str, ...] | None = None
        # The objective the *Calibrate the camera* button names, per view (m5 §18.6 D12, FM-151:
        # another tab draws its own, FM-177: the click sends this label, drawn with the button's).
        self._calibrate_for: str | None = None
        # The same for the Stand screen's *Calibrate the camera* (m5 §18.6 D19): the tick's
        # objective, written by ``_draw_stand`` and sent by the click, because the destination of
        # the calibration is chosen for the label the button showed (FM-151, FM-177).
        self._stand_calibrate_for: str | None = None
        # *Lay out the fields*' command (m5 §18.6 D26): the pairs the controller gave at the last
        # redraw (``None`` when it refused them) and the calibration document the command was drawn
        # with, so that the tick draws it again from these when the document the Wells screen's
        # note names has changed, and reads neither the run document nor the stand (FM-145, FM-151).
        self._layout_pairs: list[str] | None = None
        self._layout_path_drawn: Path | None = None
        # The documents the page held at the last redraw of the block, and the line for a folder
        # it could not look into: the wait beside *Measure the offsets* was read for them, and
        # says nothing true once either changes (FM-247, m5 §18.6 D22).
        self._held_drawn: tuple[tuple[HeldCalibration, ...], str | None] = ((), None)
        self._offsets_step_drawn: OffsetsStep | None = None
        self._offsets_shown: tuple[str, ...] = ()
        self._offsets_wait = ""
        self._offsets_card_status: str | None = None

        # The plate map is a component of its own (m5 §24.5): the page builds one and feeds it a
        # drawing made from the controller's view, as a notebook feeds one from a run folder.
        # Its sources, renderers and annotations keep the page's names (D14): the tests and
        # ``/ui-check`` read them, and the figure is in the model tree for as long as the page
        # is (FM-174). The figure's own title is hidden: it cuts a sentence at its width (at
        # 440 px the caveat was clipped, ``/ui-check``, #443), and a pane above it wraps the
        # same words (``_draw_wells``).
        self.plate_map = PlateMap(height_px=FIGURE_HEIGHT_PX, title_visible=False)
        plate_map = self.plate_map
        self.figure = plate_map.figure
        self.frame_source = plate_map.frame_source
        self.frame_renderer = plate_map.frame_renderer
        self.wells_source = plate_map.wells_source
        self.fields_source = plate_map.fields_source
        self.imaged_source = plate_map.imaged_source
        self.route_source = plate_map.route_source
        self.route_points = plate_map.route_points
        self.stage_source = plate_map.stage_source
        self.side_source = plate_map.side_source
        self.a1_source = plate_map.a1_source
        self.names = plate_map.names
        self.cross_label = plate_map.cross_label
        self.mapper = plate_map.mapper
        self.colour_bar = plate_map.colour_bar
        self.hover = plate_map.hover
        # The imaged layer as the page last drew it (m5 §17.10.2, D13): the record's frames, or
        # a scan's progress while one runs, which a redraw keeps (a refresh during a scan must
        # not draw an older scan's record over it).
        self._imaged_fields: tuple[MapField, ...] = ()
        # What a select-mode tap changed, for the double-click it may be the first click of
        # (m5 §24.5 D10): the selection and ``current`` from before it, ``None`` after any other
        # tap. No clock: every ``DoubleTap`` comes after its own ``Tap`` (measured).
        self._tap_undo: tuple[tuple[str, ...], str | None] | None = None
        plate_map.on_tap(self._handler(self.on_tap))
        plate_map.on_double_tap(self._handler(self.on_double_tap))
        self.map_title_text = _wrapped_text(
            width=None, extra={"font-weight": "bold", "font-size": "12px"}
        )
        self.map_title_text.sizing_mode = "stretch_width"

        # The camera's frame is the image view's (m5 §24.3): a component of its own, which a
        # notebook builds too. ``image_figure`` and ``image_source`` stay as its figure and its
        # source: the tests and ``/ui-check`` read them, and the figure is in the model tree for
        # as long as the page is (FM-174). *Enlarge* is offered here, where there is a window
        # to cover.
        self.image_view = ImageView(
            height_px=FIGURE_HEIGHT_PX, enlargeable=True, title=NO_FRAME_TEXT
        )
        self.image_figure = self.image_view.figure
        self.image_source = self.image_view.source

        # The outcome lines under the strip take no height while their text is empty
        # (m5 §17.3): ``_hide_when_empty`` is registered for each below, so the rule is
        # one, wherever the text is set.
        #
        # Each wraps at the window's width: an outcome is a sentence (``plate-orientation
        # done ...; assumed: turned 180° ...`` is 200 characters) and ran past the right
        # edge, its end unreadable (``/ui-check`` ``turned``, #443). Text, never
        # Markdown (FM-139).
        self.message = self._outcome_line({"color": _WARNING})
        self.problems_text = self._outcome_line({"color": _WARNING})
        # One line, wrapped when a refused STOP makes it long: it shares the strip's row
        # with the four buttons, which keep their width.
        self.status_text = _wrapped_text(width=None)
        self.status_text.sizing_mode = "stretch_width"
        # The one outcome line that always takes its height, empty or not: an outcome that
        # comes and goes pushed the page down and up by a line each time (the owner's walk,
        # #431 finding 11; m5 §17.12 D15). A second line (a stop note) grows it.
        self.run_text = self._outcome_line()
        self.run_text.visible = True
        self.run_text.min_height = _RUN_LINE_PX
        # The drive line takes its height too, empty or not: it came with the toggle, and the
        # map moved down by a line under the click the operator had aimed before arming (the
        # Ti2-E rehearsal, #514 point 3). Its words are the toggle's, not its visibility.
        self.drive_text = self._outcome_line({"color": _WARNING})
        self.drive_text.visible = True
        self.drive_text.min_height = _RUN_LINE_PX
        # No vertical margin: the line costs the 17 px of its text and not the 27 of a pane
        # with Panel's 5 px above and below, which the header and the drive bar's budget
        # (D15) cannot spare.
        self.drive_text.margin = (0, 10)
        self.checklist_text = TextPane("")
        self.captures_text = TextPane("")
        # The run document's path heads its checklist; a path is as long as the
        # folder it is in, so it wraps (m5 §8.4).
        self.run_document_text = _wrapped_text(
            f"Run document  {page.run_doc}", {"font-weight": "bold"}, width=None
        )
        # ADR-0006's head of the tools column: the tool the run document needs next.
        self.next_text = _wrapped_text()
        self.next_note = _wrapped_text(extra={"color": _WARNING})
        self.next_button = pn.widgets.Button(
            label="Run", color="primary", visible=False
        )

        self.plate_select = pn.widgets.Select(
            label="Plate",
            options=sorted(useq.registered_well_plate_keys()),
            value=page.plate,
        )
        # What the page asks while nothing named the plate (m5 §11.3): the note says
        # what the 96-well is, and the button confirms it. Both visible only then.
        #
        # In the plain colour: it asks a question the operator answers, and the Plate screen
        # shows nothing in the warning colour before a capture (m5 §17.4.2, #431's walk).
        self.plate_note = _wrapped_text()
        self.plate_confirm_button = pn.widgets.Button(label="", color="primary")
        # Which way the plate lies (m5 §16 D2): beside the plate menu, worded from the
        # stand's sides, and the only place it is said (no tool's form offers it). The
        # choices are A1's corner, the usual pose first, which is also where the page
        # starts (m5 §26 D3, D4).
        holder = page.holder
        self.orientation_select = pn.widgets.Select(
            label="Plate lies",
            options={
                orientation_label(value, holder.back, holder.right): value
                for value in orientation_order(holder.back, holder.right)
            },
            value=page.orientation,
        )
        # Under the menu, when the map is not drawn as the operator faces the plate: the
        # stand names no side, or names them on the axes the map does not draw (§26 D2).
        note = orientation_note(holder.back, holder.right)
        self.orientation_note = _wrapped_text(note)
        self.orientation_note.visible = bool(note)
        # Set while ``refresh`` re-syncs the select, so its watcher starts no run.
        self._syncing_orientation = False
        # The map's bar holds the select, *Refresh* and *Whole plate* in the map's 440 px column
        # (m5 §24.5 D14): at Panel's default 300 px the bar ran 65 px past the column, and
        # *Whole plate* was under the image's bar, where no click reached it (``/ui-check``
        # ``well-framed``, #680). A class name is a word or two.
        self.label_select = pn.widgets.Select(
            label="Density of", options=[], value=None, width=_LABEL_SELECT_WIDTH_PX
        )
        self.drive_toggle = pn.widgets.Toggle(
            label="Drive (click moves the stage)",
            value=False,
            width=210,
            margin=_DRIVE_MARGIN,
            align="end",
        )
        # What the last drive to a well came to, beside the toggle the operator pressed
        # (m3 §5.5 D7, #431 finding 4): a refusal, what it goes to, then the run's end.
        # The controller's, so every tab draws the same (FM-151); text, never Markdown.
        self.goto_text = self._outcome_line()
        self.side_select = pn.widgets.Select(
            label="Drive to (wall as on the image)",
            options=list(_SIDES),
            value="centre",
            width=200,
            margin=_DRIVE_MARGIN,
        )
        self.select_input = pn.widgets.TextInput(
            label="Wells", placeholder="A1:D6, C*, all"
        )
        self.refresh_button = pn.widgets.Button(label="Refresh", align="end")
        self.stop_button = pn.widgets.Button(label="STOP", color="danger")
        # The strip is under the enlarged image (m5 §24.2 D3), so the enlarged bar has a STOP
        # of its own: the same call through the same guard, shown only while the view is
        # enlarged. Two instances of one button are allowed (§17.2 D5).
        self.image_stop_button = pn.widgets.Button(
            label="STOP", color="danger", visible=False
        )
        self.resume_button = pn.widgets.Button(label="Resume", visible=False)
        self.capture_centre_button = pn.widgets.Button(label="Capture centre")
        self.capture_wall_button = pn.widgets.Button(label="Capture wall")
        self.capture_side_select = pn.widgets.Select(
            label="Wall, as on the image", options=list(_WALL_SIDES), value="left"
        )
        self.forget_button = pn.widgets.Button(label="Forget")
        # Why the three buttons above are disabled with no well: wrapped, as a tool's note.
        self.capture_note = _wrapped_text(extra={"color": _WARNING})
        # What each side of the image is on the stage, from the camera calibration (m5
        # §13.2): informative, so not in the warning colour, and it disables nothing.
        self.image_note = _wrapped_text()
        # `plate-walls`' own captures (m5 §12.5): the centres only, in its section. Widgets
        # of their own, never the registration's placed twice: a Panel widget placed
        # twice in one layout is drawn once, so the second place would be empty and
        # nothing would fail. `_draw_captures` sets both sets from the one `current`.
        self.walls_capture_button = pn.widgets.Button(label="Capture centre")
        self.walls_forget_button = pn.widgets.Button(label="Forget")
        self.walls_capture_note = _wrapped_text(extra={"color": _WARNING})
        self.walls_captures_text = TextPane("")
        self.walls_touches_note = _wrapped_text()
        self.snap_button = pn.widgets.Button(label="Snap")
        self.live_button = pn.widgets.Button(label=_LIVE_LABEL)
        # The mean of Live's last frames, for the screen only (m5 §24.4): off by default, this
        # tab's own. The options carry the name (no label), and the value is the number of
        # frames, 0 for off. Not in ``_layout``: its watcher is registered below, with the others.
        self.smoothing_select = pn.widgets.Select(
            options={
                "Smoothing: off": 0,
                **{f"Smoothing: {n} frames": n for n in SMOOTHING_FRAMES},
            },
            value=0,
            width=_SMOOTHING_WIDTH_PX,
        )
        # A note on the frame (the dark and saturated hints are 43 to 70 characters) is the first
        # line under the figure, above the drive bar: beside *Snap* and *Live* it shared the bar
        # with *Smoothing* and *Enlarge* and was left a column 60 px wide and twelve lines high,
        # which pushed the figure down by 150 px (measured, #679; before that, unwrapped, it put
        # *Enlarge* at x 1452 of a 1280 px window, #631). An outcome line takes no height while
        # it is empty: an empty pane under the figure took 27 px of the enlarged canvas.
        self.snap_note = self._outcome_line({"color": _WARNING})
        # ADR-0006's *Connect* (m5 §7.3): the one line that says why every control
        # that needs the stand is disabled while it is closed.
        self.connect_button = pn.widgets.Button(label="Connect")
        self.disconnect_button = pn.widgets.Button(label="Disconnect")
        self.connection_text = self._outcome_line()
        # The recipe's line (m5 §28.2 D11): in the sticky header, where the expert sees where
        # the operator's tool is in the recipe whichever screen the bench shows. It is an outcome
        # line that takes no height while it is empty: a row of its own would make the header
        # a line taller on every screen, and ``_STEP_PANEL_MAX_HEIGHT`` rests on its measured
        # height. The recipe runs from the tool at ``/``, which took the button away (#782,
        # m5 §30 D7). The line is text, never markup (FM-139): a plugin's outcome quotes a path.
        self.recipe_text = self._outcome_line()

        # Every handler goes through `_handler` (the document lock, a failure is a line).
        for pane in (
            self.connection_text,
            self.message,
            self.problems_text,
            self.goto_text,
            self.snap_note,
            self.recipe_text,
        ):
            pane.param.watch(self._handler(self._hide_when_empty), "object")
        self.connect_button.on_click(self._handler(lambda event: self.on_connect()))
        self.disconnect_button.on_click(
            self._handler(lambda event: self.on_disconnect())
        )
        self.plate_select.param.watch(
            self._handler(lambda event: self.on_choose_plate(event.new)), "value"
        )
        # Registered after the choice's own watcher, so that the note reads the plate
        # the page holds by then.
        self.plate_select.param.watch(
            self._handler(lambda event: self._draw_preset_note()), "value"
        )
        self.orientation_select.param.watch(
            self._handler(lambda event: self.on_choose_orientation(event.new)), "value"
        )
        self.label_select.param.watch(
            self._handler(lambda event: self._draw_wells()), "value"
        )
        self.drive_toggle.param.watch(
            self._handler(
                lambda event: setattr(
                    self.drive_text, "object", DRIVE_TEXT if event.new else ""
                )
            ),
            "value",
        )
        # The *Wall* select names the side on *Capture wall*: redrawn at once, not at
        # the next tick, so the label never says a side the press will not record.
        self.capture_side_select.param.watch(
            self._handler(lambda event: self._draw_captures()), "value"
        )
        self.select_input.param.watch(
            self._handler(lambda event: self.on_select_text(event.new)), "value"
        )
        self.select_input.param.watch(
            self._handler(lambda event: self._draw_preset_note()), "value"
        )
        self.plate_confirm_button.on_click(
            self._handler(lambda event: self.on_confirm_plate())
        )
        self.refresh_button.on_click(self._handler(lambda event: self.on_refresh()))
        self.next_button.on_click(self._handler(lambda event: self.on_next()))
        self.stop_button.on_click(self._handler(lambda event: self.on_stop()))
        self.image_stop_button.on_click(self._handler(lambda event: self.on_stop()))
        self.image_view.on_enlarge(self._handler(self._on_image_enlarged))
        self.resume_button.on_click(self._handler(lambda event: self.on_resume()))
        self.capture_centre_button.on_click(
            self._handler(lambda event: self.on_capture("centre"))
        )
        self.capture_wall_button.on_click(
            self._handler(lambda event: self.on_capture("wall"))
        )
        self.forget_button.on_click(self._handler(lambda event: self.on_forget()))
        self.walls_capture_button.on_click(
            self._handler(lambda event: self.on_capture("centre"))
        )
        self.walls_forget_button.on_click(self._handler(lambda event: self.on_forget()))
        self.snap_button.on_click(self._handler(lambda event: self.on_snap()))
        self.live_button.on_click(self._handler(lambda event: self.on_live()))
        self.smoothing_select.param.watch(
            self._handler(lambda event: self._on_smoothing(event.new)), "value"
        )
        self._build_drive()
        self._build_presets()
        self._build_stand_plate()
        self._build_wells_scan()
        self._build_offsets()
        self._build_steps()

        self.tool_runs: dict[str, Any] = {}
        self.tool_fields: dict[str, dict[str, Any]] = {}
        # The route row's two algorithm choices, by kind (m5 §21): built with the row, empty
        # for a kind with no algorithm. Set while the page itself writes a group's fields or
        # the JSON text they edit, so that neither direction calls the other (D4).
        self._algorithms: dict[str, _AlgorithmWidgets] = {}
        self._syncing_algorithms = False
        # The focus map the page kept, read by ``refresh()`` and never by the tick (m5 §25 D3,
        # FM-145): the Scan screen's focus lines are drawn from it.
        self._kept_map: KeptMap | None = None
        # Each field's default as ``describe_params`` prints it, by ``(tool, key)``.
        self._field_defaults: dict[tuple[str, str], str] = {}
        self.tool_notes: dict[str, Any] = {}
        self.tool_cards: dict[str, Any] = {}
        self.layout = self._layout()
        self.refresh()
        # The page opens on the step the run document and the connection suggest (m5
        # §17.5), once: afterwards only the operator changes the screen (D2). Before the
        # first render, so that no model of the screen it replaces was ever built.
        self.show_step(opening_step(self._step_states))
        self.tick()

    @property
    def wells_renderer(self) -> Any:
        """The map's wells glyph, a circle or a rect: swapped by the map with the plate's wells (D14)."""
        return self.plate_map.wells_renderer

    # --- layout ---------------------------------------------------------------

    def _build_drive(self) -> None:
        """The Drive region's widgets (m5 §6.4): each one calls the controller's action.

        A button's disabled state is a courtesy, not a guard: a click on a disabled
        Panel button still calls its handler on the server (measured), so the
        controller's refusals are what keeps the stand still.
        """
        page = self.page
        xy_limit_um, z_limit_um = page.jog_limits_um()
        xy_steps = _steps(XY_STEPS_UM, xy_limit_um)
        z_steps = _steps(Z_STEPS_UM, z_limit_um)
        self.xy_step_select = pn.widgets.Select(
            label="XY step",
            options=xy_steps,
            value=_default_step(xy_steps, _XY_DEFAULT_UM),
            width=110,
            margin=_DRIVE_MARGIN,
        )
        self.z_step_select = pn.widgets.Select(
            label="Z step",
            options=z_steps,
            value=_default_step(z_steps, _Z_DEFAULT_UM),
            width=90,
            margin=_DRIVE_MARGIN,
        )
        self.jog_buttons = {
            direction: pn.widgets.Button(label=label, width=50, margin=_DRIVE_MARGIN)
            for direction, label in (
                ("up", "↑"),
                ("left", "←"),
                ("right", "→"),
                ("down", "↓"),
            )
        }
        self.z_buttons = {
            "up": pn.widgets.Button(label="Z +", width=50, margin=_DRIVE_MARGIN),
            # A minus sign, as wide as the plus: a hyphen reads as a dash.
            "down": pn.widgets.Button(
                label="Z \N{MINUS SIGN}", width=50, margin=_DRIVE_MARGIN
            ),
        }
        self.autofocus_on_button = pn.widgets.Button(
            label="Autofocus on", margin=_DRIVE_MARGIN
        )
        self.autofocus_off_button = pn.widgets.Button(
            label="Autofocus off", margin=_DRIVE_MARGIN
        )
        # Built once per session, while the stand may be closed: the tick reads the
        # labels again when the connection it sees changes (m5 §7.3).
        self._seen_connected = page.connected
        self._objective_labels = page.objective_labels()
        self.objective_select = pn.widgets.Select(
            label="Objective",
            options={label or NO_LABEL: label for label in self._objective_labels},
            width=220,
            margin=_DRIVE_MARGIN,
        )
        self.objective_button = pn.widgets.Button(
            label="Change objective", margin=_DRIVE_MARGIN, align="end"
        )
        # The condenser's row (m5 §31 D8): drawn when the stand has one. Pick, then press,
        # no confirmation (D2): the select follows the stand's reading when it changes and
        # never the operator's pick (D3), and a stand without a condenser shows nothing (D4).
        self._condenser_labels = page.condenser_labels()
        self._condenser_follow = CondenserFollow()
        self.condenser_select = pn.widgets.Select(
            label=CONDENSER_TITLE,
            options={label or NO_LABEL: label for label in self._condenser_labels},
            width=220,
            margin=_DRIVE_MARGIN,
        )
        self.condenser_button = pn.widgets.Button(
            label=SET_CONDENSER, margin=_DRIVE_MARGIN, align="end"
        )
        self.condenser_row = pn.Row(
            self.condenser_select,
            self.condenser_button,
            visible=bool(self._condenser_labels),
        )
        self.objective_confirm_text = TextPane(
            "", styles={"color": _WARNING, "white-space": "pre-wrap"}, width=380
        )
        self.objective_confirm_button = pn.widgets.Button(
            label="Turn the turret", color="danger"
        )
        self.objective_cancel_button = pn.widgets.Button(label="Cancel")
        self.objective_confirm = pn.Row(
            pn.Column(
                self.objective_confirm_text,
                pn.Row(self.objective_confirm_button, self.objective_cancel_button),
            ),
            visible=False,
        )
        self.light_on_button = pn.widgets.Button(label="Light on", margin=_DRIVE_MARGIN)
        self.light_off_button = pn.widgets.Button(
            label="Light off", margin=_DRIVE_MARGIN
        )
        self.drive_note = TextPane(
            "", styles={"color": _WARNING, "white-space": "pre-wrap"}, width=380
        )
        # What an arrow does to the image on this stand (m5 §13.2): the arrows are in
        # the stage's axes and stay so, the note says what they do to what is seen.
        self.drive_image_note = _wrapped_text(width=380)
        # The label the confirmation was armed with, in a tuple: an empty label is
        # one too (FM-125). The select follows the turret until the tick has read the
        # objective in place and set it, once; never after.
        self._armed: tuple[str] | None = None
        self._objective_shown = False

        for direction, button in self.jog_buttons.items():
            button.on_click(self._handler(self._jogger(direction)))
        for direction, button in self.z_buttons.items():
            button.on_click(self._handler(self._focuser(direction)))
        self.autofocus_on_button.on_click(
            self._handler(lambda event: self.on_autofocus(True))
        )
        self.autofocus_off_button.on_click(
            self._handler(lambda event: self.on_autofocus(False))
        )
        self.objective_button.on_click(self._handler(lambda event: self.on_objective()))
        self.condenser_button.on_click(self._handler(lambda event: self.on_condenser()))
        self.objective_confirm_button.on_click(
            self._handler(lambda event: self.on_objective_confirm())
        )
        self.objective_cancel_button.on_click(
            self._handler(lambda event: self.on_objective_cancel())
        )
        self.objective_select.param.watch(
            self._handler(lambda event: self._disarm()), "value"
        )
        self.light_on_button.on_click(self._handler(lambda event: self.on_light(True)))
        self.light_off_button.on_click(
            self._handler(lambda event: self.on_light(False))
        )

    def _jogger(self, direction: str) -> Callable[[Any], None]:
        def clicked(event: Any) -> None:
            self.on_jog(direction)

        return clicked

    def _focuser(self, direction: str) -> Callable[[Any], None]:
        def clicked(event: Any) -> None:
            self.on_z(direction)

        return clicked

    def _build_presets(self) -> None:
        """The *Preset* region's widgets (m5 §10.6): none reaches the stand, so none is ever disabled.

        Every button goes through ``_handler`` (FM-171) and carries its text as
        ``label=`` (FM-147). The select's options are read from the folders by
        ``refresh()`` and after a save, never by the tick (FM-151).
        """
        self.preset_select = pn.widgets.Select(
            label="Preset", options={NO_PRESET: ""}, value="", width=280
        )
        self.preset_load_button = pn.widgets.Button(label="Load", width=80)
        self.preset_name = pn.widgets.TextInput(
            label="Save as", placeholder="weekly", width=280
        )
        self.preset_save_button = pn.widgets.Button(label="Save", width=80)
        # Wrapped anywhere: the question names the file that exists, a path with no
        # space in it, which `pre-wrap` alone cut at the column's edge (/ui-check, FM-153).
        self.preset_confirm_text = _wrapped_text(extra={"color": _WARNING})
        self.preset_overwrite_button = pn.widgets.Button(
            label="Overwrite", color="danger"
        )
        self.preset_cancel_button = pn.widgets.Button(label="Cancel")
        self.preset_confirm = pn.Row(
            pn.Column(
                self.preset_confirm_text,
                pn.Row(self.preset_overwrite_button, self.preset_cancel_button),
            ),
            visible=False,
        )
        # Text, never Markdown (FM-139): a preset's name and path come from a file.
        self.preset_note = _wrapped_text("no preset loaded")
        self.preset_load_button.on_click(
            self._handler(lambda event: self.on_load_preset())
        )
        self.preset_save_button.on_click(
            self._handler(lambda event: self.on_save_preset())
        )
        self.preset_overwrite_button.on_click(
            self._handler(lambda event: self.on_preset_overwrite())
        )
        self.preset_cancel_button.on_click(
            self._handler(lambda event: self.on_preset_cancel())
        )
        # A new name asks nothing about the old one: the confirmation goes.
        self.preset_name.param.watch(
            self._handler(lambda event: self._disarm_preset()), "value"
        )

    def _preset_region(self) -> Any:
        """The head of the tools column: the preset the assay's choices come from, loaded and saved by name.

        Above the next step, because a preset is what the operator chooses before
        the first step.
        """
        return pn.Column(
            TextPane("Preset", styles={"font-weight": "bold"}),
            pn.Row(self.preset_select, self.preset_load_button),
            pn.Row(self.preset_name, self.preset_save_button),
            self.preset_confirm,
            self.preset_note,
        )

    def _build_stand_plate(self) -> None:
        """The widgets of the Stand and Plate screens, each action a button of its own (m5 §17.4.1, §17.4.2).

        A button holds no value, so these are second instances of what the strip and the
        tools' sections already offer, going through the same handlers and the same
        controller calls (D5); every one is registered through ``_handler`` (FM-171) and
        carries its text as ``label=`` (FM-147). A disabled button is a courtesy: the
        controller refuses each of these calls on its own (FM-169). Text is plain, never
        markup (FM-139): a well's name, a preset's name and a path come from outside.
        """
        stand = self.page.stand_name
        # The Stand screen: the stand line with a *Connect* of its own, what is known
        # about the stand, and the calibration offered only when it is missing.
        self.stand_text = _wrapped_text()
        self.stand_connect_button = pn.widgets.Button(label=f"Connect {stand}")
        self.known_block = _wrapped_text()
        # The numbers of the calibration of the objective in place and the file they are in,
        # under the known block and outside ``calibrate_box``: the box hides when the objective
        # needs no calibration, which is when the numbers are wanted most (m5 §23.2 D2). No
        # height while there is nothing to say (``_say``).
        self.calibration_numbers = _wrapped_text()
        self.calibration_numbers.visible = False
        self.calibrate_button = pn.widgets.Button(label="Calibrate the camera")
        self.calibrate_note = _wrapped_text()
        # What the last calibration said when it failed, kept where the operator works: the
        # strip's outcome is gone at the next activity (m5 §22.2 D1). Warning colour, and no
        # height while there is nothing to say (``_say``).
        self.calibrate_failed = _wrapped_text(extra={"color": _WARNING})
        self.calibrate_failed.visible = False
        self.calibrate_command = _wrapped_text()
        # Under each command, on a Windows page only: the line is quoted for a POSIX shell
        # (FM-175). Hidden, and taking no height, anywhere else.
        self.calibrate_command_note = _wrapped_text()
        self.calibrate_command_note.visible = False
        self.calibrate_box = pn.Column(
            self.calibrate_button,
            self.calibrate_note,
            self.calibrate_failed,
            pn.Card(
                self.calibrate_command,
                self.calibrate_command_note,
                title="Command",
                collapsed=True,
                sizing_mode="stretch_width",
            ),
        )
        # The Plate screen: where the plate comes from, three centre rows built once, the
        # captures past three as text, one *Register the plate* and what it came to.
        self.plate_from_text = _wrapped_text()
        # What holds for every row, said once above them (m5 §17.12 D19): a drive that goes, Live,
        # and what *Register the plate* uses while nothing is captured.
        self.rows_note = _wrapped_text()
        self.rows_note.visible = False
        self.centre_slots = [self._centre_slot(i) for i in range(_CENTRE_SLOTS)]
        # Why the rows are not the plate's far corners, when the stand's soft limits cut
        # them (m5 §19.2 D5): hidden, and taking no height, until it has something to say.
        self.reach_note = _wrapped_text()
        self.reach_note.visible = False
        self.other_captures = _wrapped_text()
        self.other_captures.visible = False
        self.register_button = pn.widgets.Button(
            label="Register the plate", color="primary"
        )
        self.register_wait = _wrapped_text()
        # What registering again would replace, said before the click (m5 §11.4, FM-172): the
        # tool's own section, which carried that note, is in the expert view only.
        self.register_replaces = _wrapped_text()
        self.register_replaces.visible = False
        self.register_command = _wrapped_text()
        self.register_command_note = _wrapped_text()
        self.register_command_note.visible = False
        self.register_card = pn.Card(
            self.register_command,
            self.register_command_note,
            title="Command",
            collapsed=True,
            sizing_mode="stretch_width",
            visible=False,
        )
        self.registered_block = _wrapped_text()
        self.registered_block.visible = False
        self.other_ways_text = _wrapped_text(OTHER_WAYS_TO_REGISTER)
        self.stand_connect_button.on_click(
            self._handler(lambda event: self.on_connect())
        )
        # Not the handler of the *Run camera-calibration* of the expert view's section (that one
        # stays ``on_run``: the expert's way into the run document): this button's destination is
        # chosen by the controller, for the label it showed (m5 §18.6 D19).
        self.calibrate_button.on_click(
            self._handler(lambda event: self.on_stand_calibrate())
        )
        self.register_button.on_click(self._handler(lambda event: self.on_register()))

    def _build_offsets(self) -> None:
        """The offsets block's widgets: one Card that measures the offsets between objectives (m5 §18.3).

        One instance, listed on the Plate screen and in the expert view (D1, D5 of §17.2), hidden
        until the plate is registered from its walls (D2). Every button goes through ``_handler``
        and carries its text as ``label=`` (FM-171, FM-147); every text is plain, since a label
        is the stand's and a path the operator's (FM-139); a disabled button is a courtesy and the
        controller refuses each call on its own (FM-169).
        """
        self.offsets_lead_text = _wrapped_text()
        self.objective_in_place_text = _wrapped_text()
        # The page's own calibrations (m5 §18.6): the documents it holds, what the operator does
        # before the button (said once), the button that names the objective in place and what
        # it waits for. All text and flags from the status and the last view (FM-145).
        self.calibrations_held_text = _wrapped_text()
        self.calibrations_held_text.visible = False
        # Said by ``_draw_offsets_view`` with the block, so that a page that does not offer it
        # carries none of its text (the dry-run states of ``/ui-check`` read that, m5 §18.6 D18).
        self.calibrate_lead_text = _wrapped_text()
        self.offsets_calibrate_button = pn.widgets.Button(
            label="Calibrate the camera at another objective"
        )
        self.offsets_calibrate_wait = _wrapped_text()
        self.offsets_calibrate_wait.visible = False
        self.calibrations_input = pn.widgets.TextAreaInput(
            label=_OFFSETS_CALIBRATIONS_LABEL,
            placeholder=_OFFSETS_CALIBRATIONS_PLACEHOLDER,
            rows=3,
            sizing_mode="stretch_width",
            # The label is a sentence (m5 §18.6.3): it wraps, and is not cut at the panel's edge.
            stylesheets=[_LABEL_WRAP_SHEET],
        )
        self.calibration_reads_text = _wrapped_text()
        self.calibration_reads_text.visible = False
        self.calibration_how_text = _wrapped_text()
        self.calibration_how_card = pn.Card(
            self.calibration_how_text,
            title=_OFFSETS_HOW_TITLE,
            collapsed=True,
            sizing_mode="stretch_width",
        )
        self.offsets_measure_button = pn.widgets.Button(
            label=OFFSETS_MEASURE_LABEL, color="primary"
        )
        self.offsets_wait_text = _wrapped_text()
        self.offsets_confirm_text = _wrapped_text(extra={"color": _WARNING})
        self.offsets_turn_button = pn.widgets.Button(
            label="Turn and measure", color="danger"
        )
        self.offsets_cancel_button = pn.widgets.Button(label="Cancel")
        self.offsets_confirm_box = pn.Column(
            self.offsets_confirm_text,
            pn.Row(self.offsets_turn_button, self.offsets_cancel_button),
            visible=False,
        )
        self.offsets_run_text = _wrapped_text()
        self.offsets_result_text = _wrapped_text()
        # Shown with the first result: before a run it asks for the session of numbers that do
        # not exist yet (the browser session of #382 found it).
        self.offsets_session_input = pn.widgets.TextInput(
            label=_OFFSETS_SESSION_LABEL,
            placeholder=_OFFSETS_SESSION_PLACEHOLDER,
            visible=False,
        )
        self.offsets_plan_text = _wrapped_text()
        self.offsets_write_button = pn.widgets.Button(
            label="Write these offsets", visible=False
        )
        self.offsets_write_note = _wrapped_text()
        for pane in (
            self.calibration_reads_text,
            self.offsets_wait_text,
            self.offsets_confirm_text,
            self.offsets_run_text,
            self.offsets_result_text,
            self.offsets_plan_text,
            self.offsets_write_note,
        ):
            pane.visible = False
        self.offsets_box = pn.Card(
            self.offsets_lead_text,
            self.objective_in_place_text,
            self.calibrations_held_text,
            self.calibrate_lead_text,
            self.offsets_calibrate_button,
            self.offsets_calibrate_wait,
            self.calibrations_input,
            self.calibration_reads_text,
            self.calibration_how_card,
            self.offsets_measure_button,
            self.offsets_wait_text,
            self.offsets_confirm_box,
            self.offsets_run_text,
            self.offsets_result_text,
            self.offsets_session_input,
            self.offsets_plan_text,
            self.offsets_write_button,
            self.offsets_write_note,
            title=OFFSETS_TITLE,
            collapsed=False,
            sizing_mode="stretch_width",
            visible=False,
        )
        self.offsets_calibrate_button.on_click(
            self._handler(lambda event: self.on_offsets_calibrate())
        )
        self.offsets_measure_button.on_click(
            self._handler(lambda event: self.on_offsets_measure())
        )
        self.offsets_turn_button.on_click(
            self._handler(lambda event: self.on_offsets_turn())
        )
        self.offsets_cancel_button.on_click(
            self._handler(lambda event: self.on_offsets_cancel())
        )
        self.offsets_write_button.on_click(
            self._handler(lambda event: self.on_offsets_write())
        )
        self.calibrations_input.param.watch(
            self._handler(self._on_calibrations_changed), "value"
        )
        self.offsets_session_input.param.watch(
            self._handler(lambda event: self._draw_offsets_plan()), "value"
        )

    def _build_wells_scan(self) -> None:
        """The widgets of the Wells and Scan screens, each action a button of its own (m5 §17.4.3, §17.4.4, §17.10, #445).

        As the Stand and Plate screens': a button holds no value, so each is a second
        instance of what the tool's section offers, going through the same handler and the
        same controller call (D5), registered through ``_handler`` (FM-171) and carrying its
        text as ``label=`` (FM-147). A disabled button is a courtesy: the controller refuses
        each of these calls on its own (FM-169). The two tool fields the Wells screen lists
        are the tools' own instances, built later with their sections (D5); the lines under
        them say where each value comes from (D7). Text is plain, never markup (FM-139): a
        well's name, a preset's name and a path come from outside. Every text pane that
        draws nothing is hidden and takes no height (``_say``, D12).
        """
        # The Wells screen.
        self.wells_from_text = _wrapped_text()
        self.coverage_from_text = _wrapped_text()
        self.autofocus_from_text = _wrapped_text()
        # What each of the two fields is, in plain words, above it (m5 §17.12 D20): the fields
        # are the tools' own and keep their names in the expert view.
        self.coverage_words = _wrapped_text(COVERAGE_WORDS)
        self.autofocus_words = _wrapped_text(AUTOFOCUS_WORDS)
        self.layout_button = pn.widgets.Button(
            label="Lay out the fields", color="primary"
        )
        self.layout_wait = _wrapped_text()
        self.layout_wait.visible = False
        # Before the click, which camera calibration the plan will use or assume (m5 §18.6 D26):
        # a note and never a wait, so no button is disabled by it, and it takes no height while
        # it says nothing.
        self.layout_calibration_text = _wrapped_text()
        self.layout_calibration_text.visible = False
        self.wells_known_block = _wrapped_text()
        # *Measure the time* (m5 §17.12 D18), under the known block while the plan has no
        # time: the chain of ``timing`` and ``scan-plan``, whose line is drawn under it.
        self.measure_time_button = pn.widgets.Button(
            label=MEASURE_THE_TIME, visible=False
        )
        self.measure_time_wait = _wrapped_text()
        self.measure_time_wait.visible = False
        self.wells_chain_text = _wrapped_text()
        self.wells_chain_text.visible = False
        # Under that line, after *Measure the time* with the autofocus not locked: how to lock
        # it again (m5 §20 D2). A note and never a wait: no button is disabled by it.
        self.wells_relock_text = _wrapped_text()
        self.wells_relock_text.visible = False
        self.wells_note = _wrapped_text()
        self.wells_note.visible = False
        self.layout_command = _wrapped_text()
        self.layout_command_note = _wrapped_text()
        self.layout_command_note.visible = False
        self.layout_card = pn.Card(
            self.layout_command,
            self.layout_command_note,
            title="Command",
            collapsed=True,
            sizing_mode="stretch_width",
            visible=False,
        )
        # The Scan screen: its title and lead name the plan's wells and fields, so they are
        # attributes now (``_draw_scan_screen``); the bar and the lines under it follow the
        # scan's progress and stay after it, and the result line follows the run document.
        self.scan_title_text = _wrapped_text(
            SCREEN_TITLES["scan"], {"font-weight": "bold"}
        )
        self.scan_lead_text = _wrapped_text(SCREEN_LEADS["scan"])
        # How the scan focuses on the cells, above the action (m5 §25 D2): the words, the scan's
        # own ``cell_focus`` field with its "from" line, and only while the field reads ``map``
        # the focus map line and the anchor line (D3). The field is the tool's instance (D5 of
        # §17.2); the pane that says nothing takes no height.
        self.cell_focus_words = _wrapped_text(CELL_FOCUS_WORDS)
        self.cell_focus_from_text = _wrapped_text()
        self.focus_map_text = _wrapped_text()
        self.focus_map_text.visible = False
        self.scan_button = pn.widgets.Button(label="Start the scan", color="primary")
        self.scan_wait_text = _wrapped_text()
        self.scan_wait_text.visible = False
        # The cells counted as the scan goes (m5 §27.2 D1): under *Start the scan* and its wait
        # line, which stay where §25 left them, checked when the view is built; in a dry run it
        # is disabled and unchecked. The line under it says the pairs the click will pass, and
        # is drawn with the screen, never on the tick. The counts go under the progress lines.
        self.count_cells_check = pn.widgets.Checkbox(
            label=COUNT_CELLS_LABEL, value=True
        )
        self.count_cells_note = _wrapped_text()
        self.count_cells_note.visible = False
        self.live_cells_text = _wrapped_text()
        self.live_cells_text.visible = False
        # Before the click: the scan's ``autofocus`` field wants a lock the stand does not
        # have (m5 §20 D3). A note and never a wait: *Start the scan* stays as it is.
        self.scan_lock_text = _wrapped_text()
        self.scan_lock_text.visible = False
        # What *Start the scan* would replace (``SCAN_REPLACES``), under it before the click.
        self.scan_replaces_text = _wrapped_text()
        self.scan_replaces_text.visible = False
        # A scan that ended stopped or failed (m5 §17.12 D17): what ended it, then, over a
        # checkpoint the page can continue, the two actions in place of *Start the scan* and
        # the one line under them (their wait, or what the second click of *Start again* drops).
        self.scan_end_text = _wrapped_text()
        self.scan_end_text.visible = False
        self.scan_continue_button = pn.widgets.Button(
            label=SCAN_CONTINUE, color="primary", visible=False
        )
        self.scan_again_button = pn.widgets.Button(
            label=SCAN_START_AGAIN, visible=False
        )
        self.scan_actions_text = _wrapped_text()
        self.scan_actions_text.visible = False
        # Under them, for a map scan's checkpoint: a resume keeps the focus the scan started
        # with and a fresh run takes the one the operator has now (m5 §25 D4, #682).
        self.scan_map_note = _wrapped_text()
        self.scan_map_note.visible = False
        self.scan_dry_note = _wrapped_text()
        self.scan_dry_note.visible = False
        self.scan_progress = pn.indicators.Progress(
            value=0, max=1, width=_TEXT_WIDTH, bar_color="primary", visible=False
        )
        self.scan_progress_text = _wrapped_text()
        self.scan_progress_text.visible = False
        self.scanned_block = _wrapped_text()
        self.scanned_block.visible = False
        self.scan_command = _wrapped_text()
        self.scan_command_note = _wrapped_text()
        self.scan_command_note.visible = False
        self.scan_card = pn.Card(
            self.scan_command,
            self.scan_command_note,
            title="Command",
            collapsed=True,
            sizing_mode="stretch_width",
            visible=False,
        )
        # The same handlers as the *Run scan-plan* and *Run scan* of the expert view's
        # sections: the pairs are the page's and the typed fields', read at the click.
        self.layout_button.on_click(self._handler(self._runner("scan-plan")))
        self.scan_button.on_click(self._handler(self._runner("scan")))
        self.scan_continue_button.on_click(
            self._handler(lambda event: self.on_scan_continue())
        )
        self.scan_again_button.on_click(
            self._handler(lambda event: self.on_scan_again(), keeps_scan_arm=True)
        )
        self.measure_time_button.on_click(
            self._handler(lambda event: self.on_measure_time())
        )

    def _build_results(self) -> None:
        """The Results screen's widgets: *Run all that are left*, a row for each tool and where the files are (m5 §17.4.5, §17.11.2, #446).

        Built with the screens, after the tools' sections, because a row's closed *Choices
        and command* holds the tool's own fields (D5: one instance, the accordion's too) and
        those are made with the sections. Every button goes through ``_handler`` (FM-171) and
        carries its text as ``label=`` (FM-147); a row's *Run* is the tool's own handler
        (``_runner``), so the pairs it sends are the page's and the typed fields', read at the
        click. A disabled button is a courtesy: the controller refuses each call on its own
        (FM-169). A tool that did not load has a row with no field and no card, which says so.
        Text is plain, never markup (FM-139): a class, a path and an outcome come from outside.
        A pane that says nothing is hidden and takes no height (``_say``, D12).
        """
        self.run_all_button = pn.widgets.Button(label=RUN_ALL_LABEL, color="primary")
        self.run_all_wait_text = _wrapped_text()
        self.run_all_wait_text.visible = False
        self.chain_text = _wrapped_text()
        self.chain_text.visible = False
        self.run_all_button.on_click(self._handler(lambda event: self.on_run_all()))
        self.result_rows: dict[str, _ResultRow] = {}
        for tool in RESULT_TOOLS:
            fields = self.tool_fields.get(tool, {})
            from_lines: dict[str, Any] = {}
            inside: list[Any] = []
            for key in RESULT_CHOICES.get(tool, ()):
                field = fields.get(key)
                if field is not None:
                    from_lines[key] = _wrapped_text()
                    inside += [field, from_lines[key]]
                    if tool == "route" and isinstance(field, pn.widgets.Select):
                        built = self._algorithm_widgets(key, field)
                        self._algorithms[key] = built
                        inside += [built.summary, built.note, *built.groups.values()]
            command = _wrapped_text()
            command_note = _wrapped_text()
            command_note.visible = False
            card = pn.Card(
                *inside,
                command,
                command_note,
                title="Choices and command",
                collapsed=True,
                sizing_mode="stretch_width",
                visible=False,
            )
            state = _wrapped_text()
            button = pn.widgets.Button(label="Run")
            wait = _wrapped_text()
            wait.visible = False
            hint = _wrapped_text()
            hint.visible = False
            replaces = _wrapped_text()
            replaces.visible = False
            button.on_click(self._handler(self._runner(tool)))
            box = pn.Column(
                _wrapped_text(RESULT_NAMES[tool], {"font-weight": "bold"}),
                state,
                button,
                wait,
                hint,
                replaces,
                card,
            )
            self.result_rows[tool] = _ResultRow(
                state,
                button,
                wait,
                hint,
                replaces,
                from_lines,
                command,
                command_note,
                card,
                box,
            )
        # Each chosen algorithm's summary and group, drawn once the row exists (m5 §21, D8).
        self._draw_algorithm_choices()
        self.files_heading = _wrapped_text(FILES_HEADING, {"font-weight": "bold"})
        # The one HTML pane of the page (m5 §17.12 D21): links to the files the run document
        # names, through the server's ``/run-files/`` route. ``files_html`` escapes every text
        # in it, and no other text of the page becomes markup (FM-139).
        self.files_text = pn.pane.HTML(
            f"<div>{NO_FILES_YET}</div>", width=_TEXT_WIDTH, margin=(5, 10)
        )

    def _algorithm_widgets(self, kind: str, select: Any) -> _AlgorithmWidgets:
        """The summary, the note and one group of fields for each algorithm of ``kind`` that has parameters (m5 §21, D2, D3).

        A group is a ``Column`` built once, only the chosen algorithm's visible
        (``_draw_algorithm_choices``). For an algorithm named in ``ROUTE_OWN_PARAMS`` it holds
        ``route``'s own fields (the instances of *Advanced*, so that a preset and a profile fill
        them as they fill every field); for any other, a ``TextInput`` per row of its ``Params``:
        the key as the label, the default as the placeholder (an empty field is the algorithm's
        default), the type and the notes as the description. The chosen algorithm's fields start
        from the JSON text the profile may suggest, and their watchers are registered after
        that, so that the build reads nothing half-built. Plain text only (FM-139): a summary, a
        key and a description are a third party's words.
        """
        typed_kind: Literal["selector", "orderer"] = (
            "selector" if kind == "selector" else "orderer"
        )
        choices = self.page.algorithms(typed_kind)
        route_fields = self.tool_fields["route"]
        carrier = f"{kind}_params"
        default_name = plain_default(self._field_defaults[("route", kind)])
        chosen = str(select.value) or default_name
        groups: dict[str, Any] = {}
        fields: dict[str, dict[str, Any]] = {}
        for choice in choices:
            if typed_kind == "selector" and choice.name in ROUTE_OWN_PARAMS:
                own = {
                    key: route_fields[key]
                    for key in ROUTE_OWN_PARAMS[choice.name]
                    if key in route_fields
                }
                if own:
                    fields[choice.name] = own
            elif choice.params:
                texts: dict[str, str] = {}
                if choice.name == chosen:
                    texts = params_from_text(
                        str(route_fields[carrier].value), choice.model
                    )[0]
                fields[choice.name] = {
                    key: pn.widgets.TextInput(
                        label=key,
                        placeholder=plain_default(default),
                        description=markdown_safe(f"{type_name}  {notes}".strip()),
                        value=texts.get(key, ""),
                    )
                    for key, type_name, default, notes in choice.params
                }
            if choice.name in fields:
                groups[choice.name] = pn.Column(
                    *fields[choice.name].values(), visible=False
                )
        summary = _wrapped_text()
        summary.visible = False
        note = _wrapped_text(extra={"color": _WARNING})
        note.visible = False
        built = _AlgorithmWidgets(
            kind, carrier, default_name, select, summary, note, choices, groups, fields
        )
        for name, group_fields in fields.items():
            if not self._is_own(kind, name):
                for widget in group_fields.values():
                    widget.param.watch(self._handler(self._on_field_changed), "value")
        self._draw_algorithm_notes(built)
        return built

    @staticmethod
    def _is_own(kind: str, name: str) -> bool:
        """Whether the algorithm's parameters are ``route``'s own fields (``most-cells``), not a ``Params`` of its own."""
        return kind == "selector" and name in ROUTE_OWN_PARAMS

    @staticmethod
    def _chosen_algorithm(widgets: _AlgorithmWidgets) -> str:
        """The name the Select stands for: the default's for ``""``."""
        return str(widgets.select.value) or widgets.default_name

    def _draw_algorithm_notes(self, widgets: _AlgorithmWidgets) -> None:
        """The note of the chosen algorithm's JSON text: a key it lacks, or a text that is not an object (D4).

        Drawn from the text as it is, and left alone by what the page writes itself: a problem a
        group's fields found (``_write_algorithm_text``) is the note until the next edit.
        """
        name = self._chosen_algorithm(widgets)
        choice = next((c for c in widgets.choices if c.name == name), None)
        if choice is None:
            self._say(widgets.note, "")
            return
        model: type[BaseModel] = (
            _NoFields if self._is_own(widgets.kind, name) else choice.model
        )
        _fields, unknown, problem = params_from_text(
            str(self.tool_fields["route"][widgets.carrier].value), model
        )
        if problem is not None:
            text = NOT_A_JSON_OBJECT.format(carrier=widgets.carrier, problem=problem)
        elif unknown:
            text = UNKNOWN_KEYS.format(
                carrier=widgets.carrier, keys=", ".join(unknown), name=name
            )
        else:
            text = ""
        self._say(widgets.note, text)

    def _follow_algorithm_choices(self, changed: Any) -> None:
        """What a change of the Select, of its JSON text or of one of its fields does to the other two (m5 §21, D4, D5).

        Skipped while the page itself writes (``_syncing_algorithms``): each direction would
        call the other. A load never comes here (``_filling``): it assigns every field as the
        preset holds it and fills the groups at its end (``_sync_algorithm_choices``).
        """
        if self._syncing_algorithms:
            return
        for widgets in self._algorithms.values():
            if changed is widgets.select:
                self._algorithm_chosen(widgets)
                return
            if changed is self.tool_fields["route"][widgets.carrier]:
                self._fill_algorithm_fields(widgets)
                return
            for name, fields in widgets.fields.items():
                if not self._is_own(widgets.kind, name) and any(
                    changed is widget for widget in fields.values()
                ):
                    self._write_algorithm_text(widgets, name)
                    return

    def _algorithm_chosen(self, widgets: _AlgorithmWidgets) -> None:
        """The operator chose another algorithm: what belonged to the old one goes (D5).

        The JSON text is emptied, and for the selector the fields of ``ROUTE_OWN_PARAMS``
        (``route`` refuses ``min_cells`` other than its default beside another selector, so it
        must not travel hidden); the new group starts from the empty text.
        """
        self._syncing_algorithms = True
        try:
            self.tool_fields["route"][widgets.carrier].value = ""
            if widgets.kind == "selector":
                for keys in ROUTE_OWN_PARAMS.values():
                    for key in keys:
                        if key in self.tool_fields["route"]:
                            self.tool_fields["route"][key].value = ""
            name = self._chosen_algorithm(widgets)
            if not self._is_own(widgets.kind, name):
                for widget in widgets.fields.get(name, {}).values():
                    widget.value = ""
            if widgets.kind == "selector":
                self._fill_labels_of(name)
        finally:
            self._syncing_algorithms = False
        self._say(widgets.note, "")

    def _fill_labels_of(self, selector: str) -> None:
        """The route's ``labels`` follow a selector that reads the objects of a detector: the class they have, a typed value kept (m5 §21, #931).

        ``route`` is refused with the record's class named when its ``labels`` are not among
        the record's classes, and the default ``single`` is not a class of the dark objects:
        choosing ``low-mag-survey`` fills the field with the class the detector gives (the
        JSON ``route`` parses), and choosing another selector takes back exactly what this
        filled. A value the operator typed is neither replaced nor emptied, so only a field
        that is empty or holds a selector's own text is touched. Only a choice comes here:
        loading a preset assigns the fields as the preset holds them (``_filling``), and a
        selector that the profile suggests at the build fills nothing (the hint says what to
        do).
        """
        labels = self.tool_fields["route"].get("labels")
        if labels is None:
            return
        held = str(labels.value)
        filled = {objects_labels(key) for key in SELECTOR_OBJECTS}
        if held != "" and held not in filled:
            return
        labels.value = objects_labels(selector)

    def _write_algorithm_text(self, widgets: _AlgorithmWidgets, name: str) -> None:
        """A group's field changed: the JSON text is written again, whole, from every field of the group (D4).

        A value the algorithm refuses is written as typed and its problem is the note, so that
        the run's refusal names the same key.
        """
        choice = next(c for c in widgets.choices if c.name == name)
        text, problem = algorithm_params_text(
            choice.model,
            {key: str(w.value) for key, w in widgets.fields[name].items()},
        )
        self._syncing_algorithms = True
        try:
            self.tool_fields["route"][widgets.carrier].value = text
        finally:
            self._syncing_algorithms = False
        self._say(widgets.note, problem or "")

    def _fill_algorithm_fields(self, widgets: _AlgorithmWidgets) -> None:
        """The JSON text changed and the page did not write it: the chosen group shows it, and the note says what it cannot (D4).

        Each key the text holds is its field's text and a field the text does not hold is
        emptied. The text is **not** rewritten: a key the algorithm lacks stays in it, because
        ``route`` refuses it in its own words, which a rewrite would hide.
        """
        name = self._chosen_algorithm(widgets)
        if not self._is_own(widgets.kind, name) and name in widgets.fields:
            choice = next(c for c in widgets.choices if c.name == name)
            texts = params_from_text(
                str(self.tool_fields["route"][widgets.carrier].value), choice.model
            )[0]
            self._syncing_algorithms = True
            try:
                for key, widget in widgets.fields[name].items():
                    widget.value = texts.get(key, "")
            finally:
                self._syncing_algorithms = False
        self._draw_algorithm_notes(widgets)

    def _sync_algorithm_choices(self) -> None:
        """After a load: each chosen group shows the text its preset put in the JSON field, and the page draws what it chose (D8)."""
        for widgets in self._algorithms.values():
            self._fill_algorithm_fields(widgets)
        self._draw_algorithm_choices()

    def _draw_algorithm_choices(self) -> None:
        """The summary of each chosen algorithm, whole, and which group is visible (m5 §21, D2, D8).

        Called at the end of the build, from a field's change and at the end of a load; the tick
        and ``refresh()`` do not call it (FM-145, FM-151): another tab's change comes through the
        shared preset and the shared run document, which this page draws as it does every field.
        """
        for widgets in self._algorithms.values():
            self._say(
                widgets.summary,
                summary_text(
                    str(widgets.select.value), widgets.choices, widgets.default_name
                ),
            )
            chosen = self._chosen_algorithm(widgets)
            for name, group in widgets.groups.items():
                group.visible = name == chosen

    def _centre_slot(self, index: int) -> _CentreSlot:
        """One centre row's widgets: its sentence, *Go to*, *Capture the centre of* (or *Redo*) and its note (m5 §17.4.2)."""
        text = _wrapped_text()
        goto_button = pn.widgets.Button(label="Go to")
        capture_button = pn.widgets.Button(label="Capture the centre")
        note = _wrapped_text()
        note.visible = False
        far = _wrapped_text(extra={"color": _WARNING})
        far.visible = False
        goto_button.on_click(self._handler(lambda event: self.on_goto_row(index)))
        capture_button.on_click(self._handler(lambda event: self.on_capture_row(index)))
        box = pn.Column(
            text, pn.Row(goto_button, capture_button), note, far, visible=False
        )
        return _CentreSlot(text, goto_button, capture_button, note, far, box)

    def _drive_bar(self) -> Any:
        """ADR-0006's *Drive*, under the image where Live is watched (m5 §17.3): a bar that wraps.

        The pad, the focus, the autofocus, the objective and the light of today's Drive
        region, plus the map's *Drive to* select and its *Drive (next click moves the
        stage)* toggle, which leave the map's controls: they are what the operator
        reaches for with the image in view, and in the old row the toggle was drawn over
        the preset's *Save as* (``/ui-check``, #431). A flex box wraps its groups at the
        image column's width, so no group runs past the window at 1280 px.
        """
        jog = self.jog_buttons
        pad = pn.Column(
            pn.Row(pn.Spacer(width=60), jog["up"]),
            pn.Row(jog["left"], jog["down"], jog["right"]),
        )
        # Two columns and two rows (m5 §17.12 D15): the pad and its step on the left; the
        # focus, the autofocus and the light on the right; then the objective on one row
        # and the drive on another, with the notes under them. The old flex box wrapped
        # nine groups into five lines and needed a scroll in every state (#452). Each
        # row is narrower than the image column (440 px at 1280): a group wider than the
        # column is not wrapped, it runs past the window (``/ui-check``, #443).
        pad_column = pn.Column(pad, self.xy_step_select)
        focus_column = pn.Column(
            pn.Row(self.z_buttons["up"], self.z_buttons["down"], self.z_step_select),
            pn.Row(self.autofocus_on_button, self.autofocus_off_button),
            pn.Row(self.light_on_button, self.light_off_button),
        )
        return pn.Column(
            pn.Row(pad_column, focus_column),
            pn.Row(self.objective_select, self.objective_button),
            self.objective_confirm,
            self.condenser_row,
            pn.Row(self.side_select, self.drive_toggle),
            self.goto_text,
            self.drive_image_note,
            self.drive_note,
            sizing_mode="stretch_width",
        )

    def _next_region(self) -> Any:
        """The head of the tools column: the tool the run document needs next, and one button for it (m5 §8.5)."""
        return pn.Column(
            TextPane("Next step", styles={"font-weight": "bold"}),
            self.next_text,
            self.next_button,
            self.next_note,
        )

    def _build_steps(self) -> None:
        """The step bar's widgets and the view's own state: the step shown and the expert switch (m5 §17.6).

        Both belong to the browser tab, not to the controller (D6): two tabs may show two
        screens, while what each draws is still the controller's (FM-151). A step's
        button is not disabled whatever the run document says: every step opens at any
        time (D2), and an action that cannot run says why beside itself.
        """
        self.step: StepName = "stand"
        self.expert = False
        self._step_states = step_states(
            (),
            connected=self.page.connected,
            stand=self.page.stand_name,
            preset=None,
            plate=self.page.plate,
            plan=None,
        )
        # Set while `show_*` re-syncs the switch, so that its watcher does not show again.
        self._syncing_expert = False
        self.step_buttons = {
            step: pn.widgets.Button(
                label=step_button_label(index, state),
                width=_STEP_WIDTH_PX,
                css_classes=["smc-step"],
                color="light",
            )
            for index, (step, state) in enumerate(
                zip(STEPS, self._step_states, strict=True), start=1
            )
        }
        # Text, never Markdown (FM-139): a preset's name is a file's.
        self.step_summaries = {
            step: _wrapped_text(width=_STEP_WIDTH_PX, extra={"font-size": "12px"})
            for step in STEPS
        }
        self.expert_toggle = pn.widgets.Toggle(
            label="Expert view", value=False, color="light", align="start"
        )
        self.continue_button = pn.widgets.Button(label="Continue", color="primary")
        # The panel that scrolls on its own (§17.3): the strip, the step bar and the
        # figures stay on screen while a long screen is read.
        self.step_panel = pn.Column(
            width=STEP_PANEL_WIDTH_PX,
            scroll=True,
            styles={"max-height": _STEP_PANEL_MAX_HEIGHT},
        )
        for step, button in self.step_buttons.items():
            button.on_click(self._handler(self._stepper(step)))
        self.expert_toggle.param.watch(
            self._handler(lambda event: self._on_expert_toggle(bool(event.new))),
            "value",
        )
        self.continue_button.on_click(self._handler(lambda event: self.on_continue()))

    def _stepper(self, step: StepName) -> Callable[[Any], None]:
        def clicked(event: Any) -> None:
            self.show_step(step)

        return clicked

    def _layout(self) -> Any:
        strip = pn.Row(
            self.connect_button,
            self.disconnect_button,
            self.status_text,
            self.resume_button,
            self.stop_button,
            sizing_mode="stretch_width",
        )
        # ADR-0016's sentence, in the same words as on the tool's first screen (m5 §44 D8),
        # only where the actions are recorded. Beside the steps' buttons and shown with the
        # first step: in that step's own column it pushed the lines of the camera's
        # calibration out of a 620 px window (#1077).
        self.journal_told: Any = None
        between: Any = pn.Spacer(sizing_mode="stretch_width")
        if self._journal.on:
            self.journal_told = TextPane(
                JOURNAL_TOLD,
                styles={**_WRAP_STYLES, "font-size": "11px"},
                stylesheets=[_JOURNAL_SHEET],
                sizing_mode="stretch_width",
            )
            between = pn.Column(self.journal_told, sizing_mode="stretch_width")
        step_bar = pn.Row(
            *(
                pn.Column(self.step_buttons[step], self.step_summaries[step])
                for step in STEPS
            ),
            between,
            self.expert_toggle,
            sizing_mode="stretch_width",
        )

        sections = {tool.name: self._tool_section(tool) for tool in self._tools}
        stages: dict[str, list[Any]] = {}
        for tool in self._tools:
            stages.setdefault(tool.stage, []).append(sections[tool.name])
        # Where each tool's stage is in the accordion, so that the next step can open it.
        self._stage_index = {
            tool.name: list(stages).index(tool.stage) for tool in self._tools
        }
        self.accordion = pn.Accordion(
            *((stage, pn.Column(*sections_)) for stage, sections_ in stages.items()),
            active=list(range(len(stages))),
        )
        self._build_screens(sections)

        # Neither figure is ever in a swapped list, and there are no tabs: a tab that is
        # not dynamic keeps a figure's view, but a figure that leaves the model tree has
        # its view destroyed, and bokehjs's DataRange1d keeps the bounds of every view it
        # has had, so the map was framed on the union of the plates it had drawn and
        # neither Reset nor Refresh took the old ones out (#297, FM-174). Both are
        # always on screen, side by side (m5 §17.2 D1). The map's own root: its bar (the
        # *Density of* select, *Refresh*, then *Whole plate*), the title and the figure, built
        # once (m5 §24.5 D14).
        map_column = self.plate_map.panel(
            toolbar=[self.label_select, self.refresh_button],
            above=[self.map_title_text],
        )
        # The image view's own root: its bar (the second STOP, *Snap*, *Live*, *Smoothing*, then
        # *Enlarge*), the figure, the note on the frame and the drive bar under it, so that the
        # arrows, Z and the light work while the view is enlarged over the window (m5 §24.2 D3,
        # §24.4). One root, built once.
        image_column = self.image_view.panel(
            toolbar=[
                self.image_stop_button,
                self.snap_button,
                self.live_button,
                self.smoothing_select,
            ],
            below=[self.snap_note, self._drive_bar()],
        )
        centre = pn.Row(map_column, image_column, sizing_mode="stretch_width")
        # One sticky header (m5 §17.2 D12): the strip, the outcome lines and the step bar
        # with its summaries. At 1280 x 800 the drive bar is partly below the fold
        # (``/ui-check``), and a page scrolled to reach it must not take STOP out of view
        # (ADR-0006: STOP is always offered), nor the step bar, which scrolled away on the
        # owner's walk while the strip held (#431): they stay on screen together. An
        # outcome line takes no height while it is empty. The recipe's line is one of them,
        # last before the step bar (m5 §28.3, §30 D7), so that the header keeps the height
        # ``_STEP_PANEL_MAX_HEIGHT`` rests on until the recipe has something to say.
        self.header = pn.Column(
            strip,
            self.connection_text,
            self.drive_text,
            self.run_text,
            self.message,
            self.problems_text,
            self.recipe_text,
            step_bar,
            sizing_mode="stretch_width",
            styles=_STICKY_STRIP,
        )
        return pn.Column(
            self.header,
            pn.Row(self.step_panel, centre, sizing_mode="stretch_width"),
            sizing_mode="stretch_width",
        )

    def _build_screens(self, sections: dict[str, Any]) -> None:
        """The lists the step panel shows, built once (m5 §17.2 D5, §17.6): never rewritten.

        Each screen is its title, its lead, its own regions and *Continue*. A value widget
        is one instance listed on every screen that shows it: only one list is rendered,
        and a swap keeps what was typed (measured, §17.2 D5). The Stand, Plate, Wells and
        Scan screens are designed (B2, #444, §17.4.1 and §17.4.2; B3, #445, §17.4.3 and
        §17.4.4): each holds its own buttons, none of the next step (the walk found *Run
        scan-plan* on the Plate screen) and none of the tool sections, which stay in the
        expert view; the Wells screen lists two of the tools' own fields, the same
        instances the accordion holds. So is Results (B4, #446, §17.4.5): *Run all that are
        left*, a row for each of its five tools (whose closed *Choices and command* holds
        the same instances too) and where the files are; the next step, the sections and the
        checklist are in the expert view only.
        """
        self._build_results()
        preset_region = self._preset_region()
        next_region = self._next_region()
        # The plate, where it comes from, which way it lies and the confirmation of the
        # placeholder: one container on the Plate screen and in the expert view.
        plate_controls = pn.Column(
            self.plate_select,
            self.plate_from_text,
            self.orientation_select,
            pn.Column(
                self.plate_confirm_button, self.plate_note, self.orientation_note
            ),
        )
        # The order is D12's: the stand line and the preset with its *Load* come first,
        # then what is known, then the calibration, so that the title, the lead and the
        # first action are on a 1280 x 620 page under the header.
        stand_region = pn.Column(self.stand_text, self.stand_connect_button)
        own: dict[StepName, list[Any]] = {
            "stand": [
                stand_region,
                preset_region,
                self.known_block,
                self.calibration_numbers,
                self.calibrate_box,
            ],
            "plate": [
                plate_controls,
                self.rows_note,
                *(slot.box for slot in self.centre_slots),
                self.reach_note,
                self.other_captures,
                self.register_button,
                self.register_wait,
                self.register_card,
                self.registered_block,
                # Under the result line it follows (the owner's walk, finding 10).
                self.register_replaces,
                self.other_ways_text,
                # Measured once per stand and not on the scan's path: after the way to
                # register and before *Continue*, hidden until the plate is from its walls.
                self.offsets_box,
            ],
            "wells": self._wells_region(),
            "scan": [
                *self._scan_focus_region(),
                self.scan_button,
                self.scan_wait_text,
                # The lock note stays beside the wait it qualifies (m5 §20 D3); the check that
                # counts the cells comes under both (§27.2 D1).
                self.scan_lock_text,
                self.count_cells_check,
                self.count_cells_note,
                self.scan_replaces_text,
                self.scan_end_text,
                self.scan_continue_button,
                self.scan_again_button,
                self.scan_actions_text,
                self.scan_map_note,
                self.scan_dry_note,
                self.scan_progress,
                self.scan_progress_text,
                self.live_cells_text,
                self.scanned_block,
                self.scan_card,
            ],
            # The action first, so that it is on the page without a scroll (§17.4.5); the
            # run document's path closes the list, before *Continue* (which is hidden here).
            "results": [
                self.run_all_button,
                self.run_all_wait_text,
                self.chain_text,
                *(row.box for row in self.result_rows.values()),
                self.files_heading,
                self.files_text,
                self.run_document_text,
            ],
        }
        # The Scan screen's title and lead name the plan's wells and fields: panes the page
        # rewrites (``_draw_scan_screen``), not the static text of the others.
        titles = {
            step: _wrapped_text(SCREEN_TITLES[step], {"font-weight": "bold"})
            for step in STEPS
        }
        leads = {step: _wrapped_text(SCREEN_LEADS[step]) for step in STEPS}
        titles["scan"], leads["scan"] = self.scan_title_text, self.scan_lead_text
        self.screens: dict[ScreenName, list[Any]] = {}
        for step in STEPS:
            self.screens[step] = [
                titles[step],
                leads[step],
                *own[step],
                *(sections[name] for name in _SCREEN_TOOLS[step] if name in sections),
                self.continue_button,
            ]
        # The expert view keeps the next step, the checklist and every tool section: what
        # the Results screen's rows replace (§17.4.5).
        self.screens["expert"] = [
            preset_region,
            next_region,
            self.offsets_box,
            plate_controls,
            self.select_input,
            self.accordion,
            self.run_document_text,
            self.checklist_text,
        ]

    def _scan_focus_region(self) -> list[Any]:
        """The Scan screen's focus block, above *Start the scan* (m5 §25 D2): the words, the ``cell_focus`` field, its "from" line and the focus map lines.

        The field is the ``scan`` tool's own instance (§17.2 D5, ``tool_fields``), the one the
        accordion holds too. A ``scan`` that did not load, or one with no such field (a
        third-party tool in its place), has none, and the block is left out with it: the lines
        under it would be about a field the screen does not show.
        """
        field = self.tool_fields.get(_CELL_FOCUS_FIELD[0], {}).get(_CELL_FOCUS_FIELD[1])
        if field is None:
            return []
        return [
            self.cell_focus_words,
            field,
            self.cell_focus_from_text,
            self.focus_map_text,
        ]

    def _wells_region(self) -> list[Any]:
        """The Wells screen's own widgets, in the order of m5 §17.4.3 (the action is above what is known).

        The *Wells* box, then the two tool fields with the line that says where each value
        comes from, the action, its wait, the note on the camera calibration the plan will
        use (m5 §18.6 D26), what is known about the plan, the note that the selection is not
        the plan's, and the *Command* disclosure. The two fields are the
        tools' own instances (D5, ``tool_fields``), the ones the accordion holds too: a tool
        that did not load has no field, and its line is left out with it.
        """
        listed: list[Any] = [self.select_input, self.wells_from_text]
        for (tool, key), words, line in (
            (_COVERAGE_FIELD, self.coverage_words, self.coverage_from_text),
            (_AUTOFOCUS_FIELD, self.autofocus_words, self.autofocus_from_text),
        ):
            field = self.tool_fields.get(tool, {}).get(key)
            if field is not None:
                listed += [words, field, line]
        return [
            *listed,
            self.layout_button,
            self.layout_wait,
            self.layout_calibration_text,
            self.wells_known_block,
            self.measure_time_button,
            self.measure_time_wait,
            self.wells_chain_text,
            self.wells_relock_text,
            self.wells_note,
            self.layout_card,
        ]

    def show_step(self, step: StepName) -> None:
        """Show ``step``'s screen; the expert view, if it is on, goes off first (m5 §17.2 D4)."""
        self.step = step
        self.expert = False
        self._sync_expert_toggle()
        self._show()

    def show_expert(self, on: bool) -> None:
        """Show the expert view, or the screen of the step the view keeps (m5 §17.2 D4)."""
        self.expert = on
        self._sync_expert_toggle()
        self._show()

    def _on_expert_toggle(self, on: bool) -> None:
        """The switch was pressed (or set by ``show_*``, which says so by ``_syncing_expert``)."""
        if not self._syncing_expert:
            self.show_expert(on)

    def _sync_expert_toggle(self) -> None:
        if self.expert_toggle.value == self.expert:
            return
        self._syncing_expert = True
        try:
            self.expert_toggle.value = self.expert
        finally:
            self._syncing_expert = False

    def on_continue(self) -> None:
        """*Continue to …*: the next step's screen; nothing after the last (a click on a hidden button still arrives)."""
        position = STEPS.index(self.step) + 1
        if position < len(STEPS):
            self.show_step(STEPS[position])

    def _show(self) -> None:
        """Put the screen in the step panel, as a copy of its list, and restyle the step bar.

        A copy: ``Column.objects`` takes the list it is given, and the screen's own must
        never be the one a later swap mutates (m5 §17.6).
        """
        screen: ScreenName = "expert" if self.expert else self.step
        # A change of screen is a reason to ask again (m5 §17.12 D17).
        self._again_armed = None
        label = continue_label(self.step)
        self.continue_button.label = label or ""
        self.continue_button.visible = label is not None
        self.step_panel.objects = list(self.screens[screen])
        # After the swap: a panel keeps the scroll of the screen it replaced, and the walk
        # opened Plate scrolled as far as Stand had been, its title out of view (m5 §17.3,
        # D12). Measured on Panel 1.10.0: a column scrolled in the browser reports its
        # position to the server, and setting 0 after its objects changed scrolls it back.
        self.step_panel.scroll_position = 0
        self._style_steps()
        if self.journal_told is not None:
            self.journal_told.visible = screen == "stand"
        if self._journal.on:
            self._journal.shown(Place("bench", screen))
        # The map frames what the screen is about: the plate, or the plan's wells (D16). A well
        # the operator framed stays framed (m5 §24.5 D12).
        self.plate_map.set_frame_wells(self._frame_wells())
        self._draw_cross(self._cross_xy)

    def _style_steps(self) -> None:
        """The step shown is the primary button, and the class ``/ui-check`` reads it by; none is while the expert view is on."""
        for step, button in self.step_buttons.items():
            shown = step == self.step and not self.expert
            button.color = "primary" if shown else "light"
            button.css_classes = (
                ["smc-step", "smc-step-shown"] if shown else ["smc-step"]
            )

    def _draw_steps(self) -> None:
        """The step bar's labels and summaries, from the run document and the connection (m5 §17.5).

        Read from ``guide.step_states`` and never from the step panel's list: a screen is
        not rewritten by a redraw, and the tick draws none of this (the stand's own
        status is not read to name it). A summary is also the button's tooltip.
        """
        view = self._view
        preset = self.page.preset
        self._step_states = step_states(
            () if view is None else view.checklist,
            connected=self.page.connected,
            stand=self.page.stand_name,
            preset=None if preset is None else preset.file.name,
            plate=self.page.plate,
            plan=None if view is None else view.plan,
        )
        for index, state in enumerate(self._step_states, start=1):
            button = self.step_buttons[state.step]
            button.label = step_button_label(index, state)
            button.description = state.summary or None
            self.step_summaries[state.step].object = state.summary
        self._style_steps()

    @staticmethod
    def _outcome_line(extra: dict[str, str] | None = None) -> Any:
        """A line under the strip: empty and hidden, wrapped at the window's width (m5 §17.3)."""
        line = _wrapped_text(extra=extra, width=None)
        line.sizing_mode = "stretch_width"
        line.visible = False
        return line

    def _hide_when_empty(self, event: Any) -> None:
        """An outcome line takes no height while its text is empty (m5 §17.3)."""
        event.obj.visible = bool(event.new)

    def _tool_section(self, tool: ToolView) -> Any:
        fields: dict[str, Any] = {}
        suggested = dict(tool.suggested)
        for name, type_name, default, notes in (*tool.key, *tool.advanced):
            description = f"{type_name}  {notes}".strip()
            if name in suggested:
                # The field starts with what the stand suggests, so that this tool's own
                # *Run* sends what the next step shows (m5 §8.3).
                description += f"\nsuggested by the profile: {tool.suggested_why}"
            # The placeholder is what an empty field means, not a value to type: a string
            # default comes without the quotes ``describe_params`` prints (finding 13 of the
            # walk), and the raw default is kept for the "from" lines (m5 §17.10.3).
            self._field_defaults[(tool.name, name)] = default
            chosen = self._algorithm_select(
                tool.name, name, default, description, suggested.get(name, "")
            )
            fields[name] = (
                chosen
                if chosen is not None
                else pn.widgets.TextInput(
                    label=name,
                    placeholder=plain_default(default),
                    description=description,
                    value=suggested.get(name, ""),
                )
            )
            # After the field has its first value: a change of any field redraws the
            # note, unless a load is assigning them all (m5 §10.6).
            fields[name].param.watch(self._handler(self._on_field_changed), "value")
        self.tool_fields[tool.name] = fields
        key_widgets = [fields[row[0]] for row in tool.key]
        advanced_widgets = [fields[row[0]] for row in tool.advanced]
        run = pn.widgets.Button(label=f"Run {tool.name}")
        run.on_click(self._handler(self._runner(tool.name)))
        self.tool_runs[tool.name] = run
        # Wrapped: the reason of a stage with a checkpoint names the command that
        # continues it, which a line cut at the column's edge would lose (#252). A
        # `white-space` in `styles` lands on the pane's host, and the `<pre>` inside
        # its shadow root keeps its own `pre` (measured in Chromium), so the rule
        # goes to the `<pre>` itself.
        note = TextPane(
            "",
            styles={"color": _WARNING},
            width=_TEXT_WIDTH,
            stylesheets=["pre { white-space: pre-wrap; }"],
        )
        self.tool_notes[tool.name] = note
        # Plain text, never Markdown: a result's words are not markup (FM-139). It wraps:
        # a file's path is as long as the folder it is in (m5 §8.4).
        card = _wrapped_text()
        self.tool_cards[tool.name] = card
        # Wrapped: a summary is a sentence, and the step panel is 400 px wide (m5 §17.3).
        parts: list[Any] = [_wrapped_text(tool.summary), *key_widgets]
        if tool.name == "plate-registration":
            parts += [
                pn.Row(self.capture_centre_button, self.forget_button),
                # One under the other: the wall button names the well and the side
                # (*Capture B2 wall at image left*) and the select is 300 px wide, which
                # together ran past the panel's edge (``/ui-check``, #443).
                pn.Column(self.capture_wall_button, self.capture_side_select),
                self.image_note,
                self.capture_note,
                self.captures_text,
            ]
        elif tool.name == "plate-walls":
            # The owner's path (m5 §12.1): the centres of two or three wells, recorded
            # where the operator reads the tool, above its Run. Not the wall captures:
            # the tool images the walls itself.
            parts += [
                pn.Row(self.walls_capture_button, self.walls_forget_button),
                self.walls_capture_note,
                self.walls_captures_text,
                self.walls_touches_note,
            ]
        if advanced_widgets:
            parts.append(pn.Card(*advanced_widgets, title="Advanced", collapsed=True))
        parts += [run, note, card]
        return pn.Column(TextPane(tool.name, styles={"font-weight": "bold"}), *parts)

    def _algorithm_select(
        self, tool: str, name: str, default: str, description: str, value: str
    ) -> Any:
        """``route``'s ``selector`` or ``orderer`` as a ``Select`` over the installed algorithms, or ``None`` to keep the text field (m5 §21, D1, D7).

        The value is a ``str`` as every field's is: ``""`` for the default entry (an empty
        field is the tool's default everywhere on the page) and the algorithm's name for any
        other. A suggestion that is not an option (the profile names an algorithm this PC lacks)
        is added before it is assigned (D6). With the default not installed there is still an
        entry for ``""``, so that the Select never shows an algorithm nobody chose.
        """
        if tool != "route" or name not in ("selector", "orderer"):
            return None
        kind: Literal["selector", "orderer"] = (
            "selector" if name == "selector" else "orderer"
        )
        choices = self.page.algorithms(kind)
        if not choices:
            return None
        default_name = plain_default(default)
        shown = options(choices, default_name)
        if "" not in shown.values():
            shown = {f"{default_name} (default, not installed)": "", **shown}
        select = pn.widgets.Select(
            label=SELECT_LABEL if kind == "selector" else ORDER_LABEL,
            options=shown,
            value="",
            description=description,
            sizing_mode="stretch_width",
        )
        self._ensure_option(select, value, installed={c.name for c in choices})
        select.value = value
        return select

    @staticmethod
    def _ensure_option(select: Any, name: str, installed: Collection[str] = ()) -> None:
        """Add the option ``<name> (not installed)`` when ``name`` is not a value of ``select``, once (m5 §21, D6, FM-264).

        A preset or the profile's suggestion may name an algorithm that is not installed on this
        PC, and what a widget library does with a value it was not given is its own affair
        (Panel 1.10.0 accepts it silently and draws it blank; older releases were not measured):
        the option is added **before** the assignment, so that the Select says what the preset
        says and ``route`` refuses it with the installed names. The one installed algorithm
        that is not an option's value is the default, whose entry is ``""``: named explicitly
        (``selector=most-cells``, a legal pair) it is an option of its own, never "not installed".
        """
        if name in select.options.values():
            return
        label = (
            f"{name} (default, named)"
            if name in installed
            else f"{name} (not installed)"
        )
        select.options = {**select.options, label: name}

    def _installed_names(self, select: Any) -> frozenset[str]:
        """The names of the algorithms installed for ``select``, when it is one of the route row's two."""
        return frozenset(
            choice.name
            for widgets in self._algorithms.values()
            if widgets.select is select
            for choice in widgets.choices
        )

    def _runner(self, plugin: str) -> Callable[[Any], None]:
        def clicked(event: Any) -> None:
            self.on_run(plugin)

        return clicked

    # --- handlers ---------------------------------------------------------------

    def _handler(
        self, fn: Callable[..., Any], *, keeps_scan_arm: bool = False
    ) -> Callable[..., None]:
        """``fn`` as Panel and Bokeh should call it: under the document lock, and never raising.

        Panel runs a handler without the session's lock when an event flushes a change
        it had queued: the Enter of a text field arrives with the field's change, and
        the watcher then writes the page's own Bokeh models (a ``ColumnDataSource``, a
        title) outside the lock, where Bokeh raises and the browser shows nothing
        (#277, FM-171). ``pn.io.unlocked()`` is what Panel's widgets use for each of
        their own writes; inside a locked callback it hands the events back to Bokeh,
        so it is safe for a tap and a click too. What a handler raises is a line of the
        page, not only a traceback in a console the operator does not read; ``Exception``
        only, so that Ctrl-C passes. The exception is formatted and kept nowhere
        (FM-98). Every handler the page registers goes through here.

        A click on any button but *Start again* (``keeps_scan_arm``) drops that button's
        arm first: what the operator does between the two clicks is a reason to ask again
        (m5 §17.12 D17, FM-172). A button's click only: a watcher of a value the tick
        rewrites (an outcome line's ``_hide_when_empty``) goes through here too, and would
        drop the arm at every tick.
        """

        @functools.wraps(fn)
        def run(*args: Any, **kwargs: Any) -> None:
            if (
                not keeps_scan_arm
                and args
                and isinstance(getattr(args[0], "obj", None), pn.widgets.Button)
            ):
                self._again_armed = None
            # The press the actions belong to (m5 §44 D5).
            with self._journal.pressed(self._place()):
                try:
                    # Looked up at call time: a test replaces it with a spy.
                    with pn.io.unlocked():
                        fn(*args, **kwargs)
                except Exception as exc:
                    log.exception("a handler of the plate page failed")
                    text = str(exc)
                    if len(text) > _FAILURE_TEXT_CHARS:
                        text = text[:_FAILURE_TEXT_CHARS] + "…"
                    self.message.object = (
                        f"that action failed on the page: {type(exc).__name__}: {text}"
                        " (see the server's log)"
                    )
                    # A click's alone: a watcher that fails at each tick is no press.
                    if args and isinstance(
                        getattr(args[0], "obj", None), pn.widgets.Button
                    ):
                        self._journal.refused(self.message.object)

        return run

    def _place(self) -> Place:
        """The step shown, or ``expert``, for the journal (m5 §44 D5); ``stand`` before the steps are built."""
        if getattr(self, "expert", False):
            return Place("bench", "expert")
        return Place("bench", getattr(self, "step", "stand"))

    def _try(self, action: Callable[[], object]) -> bool:
        """Run ``action``; an operator's mistake becomes the message, and nothing else is kept."""
        try:
            action()
        except (ValueError, RuntimeError, PresetError) as exc:
            self._refuse(str(exc))
            return False
        self.message.object = ""
        return True

    def _refuse(self, text: str) -> None:
        """Say why a press did nothing: the line, and the journal's (m5 §44 D5)."""
        self.message.object = text
        self._journal.refused(text)

    def on_tap(self, event: Any) -> None:
        """A tap on the map: show a scanned field's frame, select the well under it, or (drive mode) drive to it, once.

        A drive tap that falls on no well spends Drive all the same, and says so on the drive
        line (``DRIVE_MISSED``, #514 point 3): the refusal of a click that did reach a well is
        the message's, as it was. A tap in select mode clears an old answer of that line.

        With Drive off, a tap on a field the map drew with a frame shows that frame and
        selects nothing (m5 §24.5 D11); elsewhere it selects as before. A select-mode tap that
        changed the selection keeps what it was in ``_tap_undo``, for the double-click it may
        be the first click of (D10); every other tap empties it. The drive's path is the one
        it was: a drive is never undone.
        """
        drive = bool(self.drive_toggle.value)
        side = str(self.side_select.value)
        self._tap_undo = None
        before: tuple[tuple[str, ...], str | None] = ((), None)
        if not drive:
            field = self.plate_map.field_at(float(event.x), float(event.y))
            if field is not None:
                self.drive_text.object = ""
                self._show_field(field)
                return
            before = (self.page.selection, self.page.current)
        found: list[str | None] = []
        asked = self._try(
            lambda: found.append(
                self.page.click(float(event.x), float(event.y), drive=drive, side=side)
            )
        )
        if drive:
            # One click: an armed stage that stays armed after a mis-click is the danger.
            self.drive_toggle.value = False
            # After the toggle: its watcher empties the line, and the miss is the answer.
            if asked and found == [None]:
                self.drive_text.object = DRIVE_MISSED
        else:
            self.drive_text.object = ""
            if asked and self.page.selection != before[0]:
                self._tap_undo = before
        self.refresh()
        self.tick()

    def on_double_tap(self, event: Any) -> None:
        """A double-click on a well, after the map framed it: undo what its first click selected (m5 §24.5 D10).

        Bokeh delivers a double-click as a ``Tap`` then a ``DoubleTap``: the ``Tap`` has
        toggled the well already, and the operator asked to look at it, not to select it. A
        first click that drove, showed a field or selected nothing left nothing to undo; a
        drive is never repeated here.
        """
        undo = self._tap_undo
        self._tap_undo = None
        if undo is None:
            return
        selection, current = undo
        if self._try(lambda: self.page.restore_selection(selection, current)):
            self.refresh()
            self.tick()

    def _show_field(self, field: MapField) -> None:
        """Show a scanned field's frame, read from the run folder with its cells' boxes (m5 §24.5 D11).

        Never the camera's: the controller reads the file the scan wrote. A problem (the scan
        changed since the map was drawn, a file that cannot be read) clears the view and says
        why in its title. The camera's next frame replaces it, as it replaces a snap.
        """
        if field.frame is None:
            return
        answer = self.page.field_frame(field.well, field.name, field.frame)
        if answer.image is None or answer.problem is not None:
            self.image_view.clear(f"{field.well} {field.name}: {answer.problem}")
            return
        self.image_view.show(
            answer.image,
            bit_depth=0,
            pixel_size_um=answer.pixel_size_um,
            boxes=answer.boxes,
            title=answer.title,
            max_side_px=STILL_MAX_SIDE_PX,
        )

    def on_refresh(self) -> None:
        """The *Refresh* button: forget the last outcome, then read the run document and the stand again.

        Only the button forgets the strip's outcome (m5 §8.8.3): ``refresh()`` is also
        what every other handler and the end of a run call, and must not drop the
        outcome it is about to show. The tick then redraws the strip, so the old
        text is gone at once and not at the next period.
        """
        self.page.clear_outcome()
        self.refresh()
        self.tick()

    def on_select_text(self, text: str) -> None:
        """A typed range (``A1:D6``): the selection becomes exactly those wells.

        The box keeps what was typed: ``_wells_shown`` is the selection the box now
        stands for, so the redraw does not rewrite it. The box's own echo of a click
        (``_echo_wells``) comes back here, synchronously, and selects nothing: the
        ``_echoing`` guard alone stops it. A box the operator empties is a blank
        text, which clears the selection (m5 §8.8.5), and ``_wells_shown`` is then
        ``()``, so the next click is echoed again.
        """
        if self._echoing:
            return
        if self._try(lambda: self.page.select_text(text)):
            self._wells_shown = self.page.selection
        self.refresh()

    def on_next(self) -> None:
        """Run the next step the last redraw drew: its tool with its pairs, as shown.

        Never the step as it would be computed now, and never the tool's form: the
        operator runs the pairs they read (m5 §8.5, #287). A click on the disabled
        button still gets here (FM-169): the refusal is the controller's, as for
        every Run.
        """
        drawn = self._next_drawn
        if drawn is None or drawn.plugin is None:
            self._refuse("nothing to run: press Refresh")
            return
        plugin, params = drawn.plugin, list(drawn.params)
        self._try(lambda: self.page.run(plugin, params))
        self.tick()

    def _row(self, index: int) -> CentreRow | None:
        """The centre row ``index`` as the last redraw drew it, or ``None`` when it has none."""
        rows = self._rows_drawn
        return (
            rows[index] if 0 <= index < min(len(rows), len(self.centre_slots)) else None
        )

    def on_goto_row(self, index: int) -> None:
        """*Go to <well>* of centre row ``index``: ``PlatePage.goto`` of the well the row named when it was drawn (m5 §17.4.2, D10).

        The same call as a drive click, so before a registration it drives to the holder's
        estimate (#462) and refuses where the layer does. What it came to is drawn on the row of
        the well, from the controller's answer (``status().goto_answer``): a refusal beside the
        button, not in the header's line far from it (on the owner's walk a drive before the
        plate was registered moved nothing and said nothing, #431). A click on a disabled button
        still arrives here (FM-169): the refusal is the controller's. A click refused because
        an activity goes (a drive, Live) is the state's, which the one note above the rows
        already says, and the controller leaves the running drive's text as it was.
        """
        row = self._row(index)
        if row is None:
            self._refuse("nothing to go to: press Refresh")
            return
        # Both refusals are the controller's to say: the busy one by the note above the rows,
        # a refusal of the click's own by the answer it kept for this well.
        with contextlib.suppress(RuntimeError, ValueError):
            self.page.goto(row.well)
        self.message.object = ""
        self.tick()

    def on_capture_row(self, index: int) -> None:
        """*Capture the centre of <well>* (or *Redo*) of centre row ``index``: the well the row named when it was drawn.

        Never the controller's ``current``: the label names the well, and what the label
        said is what is recorded (FM-177). Accepted while Live runs, so that the operator
        centres in Live and captures there (D11); the controller refuses while another
        activity goes or the stage moves (FM-169).
        """
        row = self._row(index)
        if row is None:
            self._refuse("nothing to capture: press Refresh")
            return
        well = row.well
        self._try(lambda: self.page.capture_centre(well))
        self.refresh()

    def on_register(self) -> None:
        """*Register the plate*: ``plate-registration`` with the pairs the last redraw drew, as drawn (m5 §17.4.2, #287).

        Never pairs computed at the click: the operator runs what the *Command* disclosure
        shows, as ``on_next`` does. With a wait drawn there are no pairs, and the click, which
        a disabled button still delivers, says what the screen waits for (FM-169); a busy
        stand or a plate nothing named is the controller's refusal.
        """
        pairs, wait = self._register_drawn
        if not pairs:
            self._refuse(wait or "nothing to register: press Refresh")
            return
        self._try(lambda: self.page.run("plate-registration", list(pairs)))
        self.tick()

    def on_choose_plate(self, name: str) -> None:
        """Another plate: the selection and the captures of the old one are dropped."""
        if name == self.page.plate:
            return
        self._try(lambda: self.page.choose_plate(name))
        self.refresh()

    def on_choose_orientation(self, value: PlateOrientation) -> None:
        """The plate lies another way: the controller decides what that does (m5 §16 D4).

        On a registered plate it starts ``plate-orientation`` and the select shows the
        new value once that run ends (the refresh after it); a refusal is the outcome
        and the refresh puts the select back. A re-sync by ``refresh`` does nothing.
        """
        if self._syncing_orientation or value == self.page.orientation:
            return
        self._try(lambda: self.page.choose_orientation(value))
        self.refresh()

    def _well_the_buttons_name(self) -> str:
        """The well the capture buttons were drawn for, when it is still the controller's current well (FM-177).

        The label said ``B3``; another tab, or a click between two ticks, may have made
        ``B4`` current since. Recording ``B3``'s wall at the position the operator took
        for ``B4``'s is a wrong plate registration with nothing to show it, and
        recording what the label did not say is what the page must not do. Neither is
        safe, so the press records nothing and asks again; the redraw that follows
        shows the well it would record now.

        Raises:
            ValueError: No well was drawn, or ``current`` is another well now.
        """
        drawn, now = self._capture_well, self.page.current
        if drawn is None:
            raise ValueError("click a well on the map first")
        if now != drawn:
            raise ValueError(
                f"the well to record changed from {drawn} to "
                f"{'none' if now is None else now}: check the button, then press it again"
            )
        return drawn

    def on_confirm_plate(self) -> None:
        """The *The plate is a …* button: the plate shown is the one on the stage (m5 §11.3).

        ``choose_plate`` with the plate already shown confirms it and clears nothing:
        the captures made on the placeholder are the operator's and are kept. A click
        on a button that is hidden still arrives here (FM-169); confirming a plate
        already confirmed is harmless.
        """
        self._try(lambda: self.page.choose_plate(self.page.plate))
        self.refresh()

    def on_capture(self, kind: str) -> None:
        """Capture the stage position as the centre, or a wall, of the well the button names."""

        def capture() -> None:
            well = self._well_the_buttons_name()
            if kind == "centre":
                self.page.capture_centre(well)
            elif kind == "wall":
                self.page.capture_wall(well, str(self.capture_side_select.value))
            else:
                raise ValueError(f"cannot capture {kind!r}; capture a centre or a wall")

        self._try(capture)
        self.refresh()

    def on_forget(self) -> None:
        """Forget the captures of the well the button names."""

        def forget() -> None:
            self.page.forget(self._well_the_buttons_name())

        self._try(forget)
        self.refresh()

    def on_run(self, plugin: str) -> None:
        """Run a tool with what the page fills and the fields the operator typed."""

        def run() -> None:
            pairs = [*self.page.page_params(plugin), *self._typed(plugin)]
            if plugin == "scan":
                # *Start the scan* and the expert view's *Run scan* both come here: each counts
                # the cells while the check is on (m5 §27.2 D2).
                self.page.run(plugin, pairs, count_cells=self._count_cells())
            else:
                self.page.run(plugin, pairs)

        self._try(run)
        self.tick()

    def on_stand_calibrate(self) -> None:
        """The Stand screen's *Calibrate the camera*: the label the button showed, with what ``on_run`` sends (m5 §18.6 D19, FM-177).

        The click sends **the label the button showed** (``_stand_calibrate_for``, drawn by the
        tick with the note and the state), and the controller reads the turret again and decides
        where the calibration goes: into the objective's own document when the plate was
        registered under another objective, into the run document otherwise. The pairs are the
        ones ``on_run`` sends, and the controller drops all but the step and the settle for a
        document. The expert view's *Run camera-calibration* is not this button: it goes through
        ``on_run`` and writes the run document, as it always did.
        """
        expected = self._stand_calibrate_for or ""

        def run() -> None:
            self.page.calibrate_camera(
                expected,
                [
                    *self.page.page_params("camera-calibration"),
                    *self._typed("camera-calibration"),
                ],
            )

        self._try(run)
        self.tick()

    def on_run_all(self) -> None:
        """*Run all that are left*: the Results tools that loaded, each with the pairs its own *Run* sends (m5 §17.11.2).

        The pairs are read here, at the click, from the page's values and the fields the
        operator typed: the controller knows no widget. Which tools are left is the
        controller's to decide from the run document read now, so a list this tab drew before
        another one ran a tool can never run it again. A tool that did not load has a row that
        says so and is not passed. Whatever the controller refuses is the message, as a tool's
        own *Run* does.
        """
        tools = [tool for tool in RESULT_TOOLS if tool in self.tool_runs]

        def run_all() -> None:
            params = {
                tool: [*self.page.page_params(tool), *self._typed(tool)]
                for tool in tools
            }
            self.page.run_chain(tools, params)

        self._try(run_all)
        self.tick()

    def _scan_pairs(self) -> list[str]:
        """What *Start the scan* sends: the page's pairs and the scan's typed fields, read at the click."""
        return [*self.page.page_params("scan"), *self._typed("scan")]

    def _cells_pairs(self) -> list[str]:
        """The pairs *Run all that are left* would give ``cells`` now: the page's and the typed fields' (m5 §27.2 D2).

        A page pair that cannot be made is no page pair here: the cells settings never
        refuse the scan, and the ``cells`` stage after it says its own refusal.
        """
        try:
            page = self.page.page_params("cells")
        except ValueError:
            page = []
        return [*page, *self._typed("cells")]

    def _count_cells(self) -> list[str] | None:
        """``count_cells`` of a run of the scan: the cells pairs while the check is on, ``None`` otherwise (m5 §27.2 D2)."""
        return self._cells_pairs() if self.count_cells_check.value else None

    def on_scan_continue(self) -> None:
        """*Continue the scan*: the runner's resume of the scan's checkpoint, with what *Start the scan* would send (m5 §17.12 D17).

        The checks are the runner's (``check_ready(..., resume=True)``): fields changed since
        the stop are its refusal, said as the outcome. The page adds none of its own (D17), but
        the controller refuses it while the stand is halted, as the button's wait says.
        """
        self._try(
            lambda: self.page.run(
                "scan",
                self._scan_pairs(),
                resume=True,
                count_cells=self._count_cells(),
            )
        )
        self.tick()

    def on_scan_again(self) -> None:
        """*Start again*: the first click arms and says what the second drops; the second runs the scan afresh (m5 §17.12 D17, FM-172).

        The arm is the scan end the first click saw; the second click runs only while the
        view's scan end is still that one, and arms again otherwise (another tab continued
        the scan, a new end was drawn). ``afresh=True`` is passed here and nowhere else.

        A second click younger than ``SCAN_AGAIN_MIN_AGE_S`` is ignored: nothing runs, nothing
        is redrawn and the arm stays as the first click made it, so that the age is counted from
        that click (m5 §17.12.11 D35: a double-click delivered both).
        """
        view = self._view
        end = None if view is None else view.scan_end
        armed = self._again_armed
        if armed is None or end is None or armed != end:
            self._again_armed = end if end is not None and end.resumable else None
            self._again_armed_at = None if self._again_armed is None else self._clock()
            self._draw_wells_scan_buttons()
            return
        armed_at = self._again_armed_at
        if armed_at is not None and self._clock() - armed_at < SCAN_AGAIN_MIN_AGE_S:
            return
        self._again_armed = None
        self._try(
            lambda: self.page.run(
                "scan",
                self._scan_pairs(),
                afresh=True,
                count_cells=self._count_cells(),
            )
        )
        self.tick()

    def on_measure_time(self) -> None:
        """*Measure the time*: ``timing``, then the fields laid out again, as one chain (m5 §17.12 D18).

        Each tool with the pairs its own *Run* sends: the profile's suggestions are the
        fields' starting values, as *Calibrate the camera* sends ``camera-calibration``'s. The
        chain's rule (D14) runs ``scan-plan`` after ``timing``, since it reads the timings. The
        chain carries this button's name, so that the strip opens with *Measure the time* and not
        *Run all that are left*, and its line is drawn on this screen whichever tool comes
        first (m5 §17.12.11 D31).
        """
        tools = ("timing", "scan-plan")

        def measure() -> None:
            params = {
                tool: [*self.page.page_params(tool), *self._typed(tool)]
                for tool in tools
            }
            self.page.run_chain(tools, params, label=MEASURE_THE_TIME)

        self._try(measure)
        self.tick()

    def _typed(self, plugin: str) -> list[str]:
        """The ``key=value`` pairs of ``plugin``'s non-empty fields: what a run sends and a preset keeps."""
        return [
            f"{key}={widget.value.strip()}"
            for key, widget in self.tool_fields.get(plugin, {}).items()
            if widget.value.strip() != ""
        ]

    def on_connect(self) -> None:
        """*Connect*: open the profile's stand on the worker; the tick that sees it connected enables the controls."""
        self._try(self.page.connect)
        self.tick()

    def on_disconnect(self) -> None:
        """*Disconnect*: release the stand for another program; refused while an activity goes."""
        self._try(self.page.disconnect)
        self.tick()

    def on_stop(self) -> None:
        """STOP: always offered, a run or not; what it did is the stop note."""
        self.page.stop()
        self.tick()

    def on_resume(self) -> None:
        """Resume: clears the halt; refused while a run is going."""
        self._try(self.page.resume)
        self.tick()

    def on_snap(self) -> None:
        """Snap one frame; the tick that first sees the frame draws it, beside the map.

        A refusal (an activity is going) is the page's message, as for a run. The image
        is always on screen (m5 §17.2 D1), so a snap changes no screen (D2).
        """
        self._try(self.page.snap)
        self.tick()

    def on_live(self) -> None:
        """Start live, or end it.

        Which of the two is read from the label the button shows, not from the
        controller at the click (m5 §5.3, #287): a click does what the button says,
        and a button up to a second out of date must not do the opposite. A stale
        *End live* after a camera fault, with no live running, ends nothing and
        starts no new live on the camera that just failed (a live that another tab
        started meanwhile is ended, as the label says: ``live(False)`` ends the
        page's live, not the tab's); a stale *Live* in a second tab is the
        controller's refusal (``live is running``) and does not end the first
        tab's live. The tick that follows draws the label again. Ending is not STOP: the stand is
        not halted. A refusal is the page's message, as for a run.
        """
        starting = self.live_button.label != _END_LIVE_LABEL
        self._try(lambda: self.page.live(starting))
        self.tick()

    def on_jog(self, direction: str) -> None:
        """An arrow of the pad: one jog by the chosen step, in the stage's axes (FM-73)."""

        def jog() -> None:
            sign = _XY_DIRECTIONS.get(direction)
            if sign is None:
                raise ValueError(f"no jog {direction!r}; up, left, right or down")
            step = float(self.xy_step_select.value)
            self.page.jog_xy(sign[0] * step, sign[1] * step)

        self._try(jog)
        self.tick()

    def on_z(self, direction: str) -> None:
        """``Z +`` or ``Z -``: one focus jog by the chosen step; the layer's interlock applies."""

        def jog() -> None:
            sign = _Z_DIRECTIONS.get(direction)
            if sign is None:
                raise ValueError(f"no Z jog {direction!r}; up or down")
            self.page.jog_z(sign * float(self.z_step_select.value))

        self._try(jog)
        self.tick()

    def on_autofocus(self, on: bool) -> None:
        """Engage or disengage the autofocus."""
        self._try(lambda: self.page.autofocus(on))
        self.tick()

    def on_objective(self) -> None:
        """*Change objective*: arm the confirmation with the chosen label; nothing turns yet (FM-14)."""

        def arm() -> None:
            label = self.objective_select.value
            if label is None:
                raise ValueError("choose an objective first")
            self._armed = (str(label),)
            # The position the profile names for this objective, when it names one: the
            # turn sets it after the turret (m2 §14.2 D3), and the operator is told before
            # the click (m5 §31 D9). Today's text when none follows.
            self.objective_confirm_text.object = objective_turn_confirmation(
                str(label), self.page.condenser_for_objective(str(label))
            )
            self.objective_confirm.visible = True

        self._try(arm)

    def on_objective_confirm(self) -> None:
        """*Turn the turret*: the armed label, with ``confirm=True``; then disarmed.

        With nothing armed (a stale browser shows the button after a disarm), it
        turns nothing and says so.
        """
        armed = self._armed
        self._disarm()
        if armed is None:
            self._refuse("choose the objective again")
            self.tick()
            return
        self._try(lambda: self.page.objective(armed[0], confirm=True))
        self.tick()

    def on_objective_cancel(self) -> None:
        """*Cancel*: disarm; nothing turns."""
        self._disarm()

    def on_condenser(self) -> None:
        """*Set condenser*: the select's label, sent as it is; the press is the choice, there is no confirmation (m5 §31 D2).

        Whether it runs is the session's to say, whatever the button shows (FM-169): a press
        while a run goes is refused with the run's name, and a stand without a condenser says
        so in the outcome.
        """

        def press() -> None:
            label = self.condenser_select.value
            if label is None:
                raise ValueError("choose a condenser position first")
            self.page.condenser(str(label))

        self._try(press)
        self.tick()

    def on_light(self, on: bool) -> None:
        """Switch the light on or off."""
        self._try(lambda: self.page.light(on))
        self.tick()

    def _disarm(self) -> None:
        self._armed = None
        self.objective_confirm.visible = False

    # --- the offsets block (m5 §18) -----------------------------------------------------

    def on_offsets_calibrate(self) -> None:
        """*Calibrate the camera at <objective>*: the objective the button named, with the fields of the tool's form typed now (m5 §18.6 D12, D13).

        The click sends **the label the button showed** (``_calibrate_for``, drawn with the
        button's label), and the controller reads the turret again and runs only if it still
        reads it: the label was drawn up to a second ago, and another tab or the operator at the
        turret may have turned it since (FM-177). A button that named none sends an empty label,
        which the controller refuses. The fields are the Stand screen's button's **two** (``step_um``,
        ``settle_ms``), so that a stand that needs a settle has it here too: the form's advanced
        ``from_run_doc`` is not sent, since a reuse that the tool refuses (another objective's
        document) would already have replaced the position's usable document with a failed record
        (the review of #501). Nothing here turns the turret and nothing asks to confirm: the tool
        moves the stage a probe in X, one in Y and back (FM-14 is about turns). A disabled button
        still arrives here (FM-169); the controller's refusal is the message or the strip's outcome.
        """
        expected = self._calibrate_for or ""
        pairs = [
            pair
            for pair in self._typed("camera-calibration")
            if pair.partition("=")[0] in _CALIBRATE_FIELDS
        ]
        self._try(lambda: self.page.calibrate_objective(expected, pairs))
        self.tick()

    def on_offsets_measure(self) -> None:
        """*Measure the offsets*: read the documents and, when nothing waits, ask the question; nothing turns (m5 §18.2 D4, FM-14).

        The first of two clicks. It arms the objectives the documents name and draws the
        confirmation, which says where the turret turns, what to check and where it is left. The
        turn is the second click's (``on_offsets_turn``), and the controller compares what that
        click sends with what was armed here. A wait draws no confirmation.
        """
        self._offsets_disarm()
        step = self._read_offsets_step()
        if step.wait is not None:
            return
        status = self._status
        self._offsets_armed = step.targets
        self._say(
            self.offsets_confirm_text,
            offsets_confirm_text(
                None if status is None else status.objective, step.targets
            ),
        )
        self.offsets_confirm_box.visible = True

    def on_offsets_turn(self) -> None:
        """*Turn and measure*: the armed objectives, with the documents typed now; then disarmed (m5 §18.2 D4).

        What is armed is what the operator was asked about; ``measure_offsets`` reads the
        documents again and turns nothing unless they are still those objectives (FM-169). With
        nothing armed (a stale browser shows the button after a disarm) it is given none, and the
        controller's refusal says to choose the documents again.
        """
        armed = self._offsets_armed
        text = str(self.calibrations_input.value)
        self._offsets_disarm()
        self._try(lambda: self.page.measure_offsets(armed or (), text))
        self.tick()

    def on_offsets_cancel(self) -> None:
        """*Cancel*: drop the confirmation; nothing turns."""
        self._offsets_disarm()

    def on_offsets_write(self) -> None:
        """*Write these offsets*: the lines of the preview as drawn, with the session typed now (m5 §18.2 D7, FM-172).

        The controller computes the plan again and writes only when its lines are the ones
        drawn: a profile edited, a result produced again or a session typed since the preview
        was drawn is a refusal that says to look again, and nothing is written. A write draws the
        block again, so that it says what it did.
        """
        shown = self._offsets_shown
        session = str(self.offsets_session_input.value)
        self._try(lambda: self.page.write_offsets(session, shown))
        self.refresh()
        self.tick()

    def _on_calibrations_changed(self, event: Any) -> None:
        """An edit of the field: the confirmation is dropped and the documents are read again (m5 §18.2 D3, D4).

        The field sends its value when it loses focus or on Ctrl-Enter, not at each key. The read
        is a click's, never the tick's or ``refresh()``'s (FM-145).
        """
        self._offsets_disarm()
        self._read_offsets_step()

    def _offsets_disarm(self) -> None:
        self._offsets_armed = None
        self._say(self.offsets_confirm_text, "")
        self.offsets_confirm_box.visible = False

    def _read_offsets_step(self) -> OffsetsStep:
        """Read the typed documents, draw one line under the field for each and the wait beside the button; return the step.

        The wait is kept only when it comes from the documents and the turret: one that comes
        from the stand, the mode, the plate or an activity is the live reason of the button
        (``_draw_offsets_buttons``) and would be stale at the next tick.
        """
        text = str(self.calibrations_input.value)
        step = self.page.offsets_step(text)
        self._offsets_step_drawn = step
        # Under the field: the typed documents only. With an empty field the step's reads are the
        # page's own documents, which the list above the button already says (m5 §18.6 D16).
        typed = bool(calibration_paths(text))
        self._say(
            self.calibration_reads_text,
            "\n".join(
                read.problem
                or calibration_read_line(
                    read.path, read.objective, read.measured, read.reused
                )
                for read in step.reads
            )
            if typed
            else "",
        )
        live = self._blocked.get("objective-offsets") or self._running
        self._offsets_wait = "" if live else (step.wait or "")
        self._draw_offsets_buttons()
        return step

    # --- presets (m5 §10.6) --------------------------------------------------------

    def on_load_preset(self) -> None:
        """*Load*: the chosen preset's values in the plate, the wells and every field; ``(none)`` forgets it.

        A load is choosing the preset's values: every field of every tool is set to
        the preset's value, else the profile's suggestion, else empty, so the form
        shows what a fresh page with this preset shows, and a field typed before is
        replaced. The fields are set under ``_filling``, so the note is drawn once.
        A preset the plate's captures refuse to change the plate for is loaded all the
        same, its mismatch in the note (the controller's rule).
        """
        name = str(self.preset_select.value or "")
        if name == "":
            self.page.forget_preset()
            self._expected_of = None
            self._preset_expected = {}
            self._disarm_preset()
            self.message.object = ""
            self.refresh()
            return
        loaded: list[LoadedPreset] = []
        if not self._try(lambda: loaded.append(self.page.load_preset(name))):
            self._draw_preset_note()
            return
        self._fill_fields(loaded[0])
        # So that a Save after edits asks to overwrite this preset, not to make another.
        self.preset_name.value = loaded[0].file.name
        self._disarm_preset()
        self.refresh()

    def _fill_fields(self, loaded: LoadedPreset) -> None:
        """Every field of every tool set to what ``loaded`` gives it, and remembered as what the preset put there."""
        expected = self._expected_from(loaded)
        self._filling = True
        try:
            for tool, fields in self.tool_fields.items():
                for key, widget in fields.items():
                    if isinstance(widget, pn.widgets.Select):
                        # A name the preset gives that this PC lacks is shown (D6).
                        self._ensure_option(
                            widget, expected[tool][key], self._installed_names(widget)
                        )
                    widget.value = expected[tool][key]
        finally:
            # Always: a guard left up would stop the note following the edits.
            self._filling = False
        self._preset_expected = expected
        self._expected_of = loaded
        # With the guard down: the groups of the algorithms the load chose show the text it put
        # in their JSON fields, and the page draws them (m5 §21, D8).
        self._sync_algorithm_choices()

    def on_save_preset(self) -> None:
        """*Save*: the plate, the *Wells* box and the non-empty fields, under the name typed.

        An existing name arms the confirmation instead of replacing the file. Nothing
        is written for a value its tool refuses: the message says which.
        """
        name = str(self.preset_name.value).strip()
        if name == "":
            self._refuse("type a name to save the preset under")
            return
        self._save_preset(name, overwrite=False)

    def on_preset_overwrite(self) -> None:
        """*Overwrite*: save the armed name over the file that holds it, with the fields as they are now.

        With nothing armed (a stale tab shows the button after a cancel), or a name
        typed since, nothing is saved and the message says so.
        """
        armed = self._preset_armed
        self._disarm_preset()
        if armed is None:
            self._refuse("nothing to overwrite: press Save again")
            return
        if str(self.preset_name.value).strip() != armed[0]:
            self._refuse("the name changed: press Save again")
            return
        self._save_preset(armed[0], overwrite=True)

    def on_preset_cancel(self) -> None:
        """*Cancel*: nothing is overwritten."""
        self._disarm_preset()

    def _disarm_preset(self) -> None:
        self._preset_armed = None
        self.preset_confirm.visible = False

    def _save_preset(self, name: str, *, overwrite: bool) -> None:
        saved: list[LoadedPreset] = []
        exists: list[str] = []

        def save() -> None:
            fields = {tool: self._typed(tool) for tool in self.tool_fields}
            try:
                saved.append(
                    self.page.save_preset(
                        name, fields, str(self.select_input.value), overwrite=overwrite
                    )
                )
            except PresetExistsError as exc:
                # Text, never the error (FM-98).
                exists.append(str(exc))

        if not self._try(save):
            return
        if exists:
            self._preset_armed = (name,)
            self.preset_confirm_text.object = f"{exists[0]}: overwrite it?"
            self.preset_confirm.visible = True
            return
        self._disarm_preset()
        loaded = saved[0]
        # The saved preset is what the fields hold: nothing differs until they change.
        self._preset_expected = self._actual()
        self._expected_of = loaded
        self._offer_presets(selected=name)
        self.refresh()
        self.message.object = f"saved {name} to {loaded.file.path}"

    def _on_field_changed(self, event: Any) -> None:
        """A tool's field changed: the note says how the page differs from the preset, unless a load is filling them."""
        if self._filling:
            return
        self._follow_algorithm_choices(event.obj)
        self._draw_algorithm_choices()
        self._draw_preset_note()
        # *Calibrate the camera*, *Lay out the fields* and *Start the scan* run the same
        # fields: their commands follow them, and so do the lines that say where the Wells
        # screen's two values come from (m5 §17.10.3). A load draws them once, at its end.
        self._draw_calibrate_command()
        self._draw_field_lines()
        # The Wells screen's *Time* line follows the scan tool's autofocus field (m5
        # §17.10.3, #549), so it is drawn again here, from the status last drawn. The Scan
        # screen's focus map lines follow the ``cell_focus`` and ``focus_map`` fields the same way
        # (m5 §25 D3), and the Wells screen's *Time* line the first of them (D5).
        self._draw_wells_known(self._status)
        self._draw_focus_map()
        self._draw_layout_command()
        self._draw_scan_command()
        self._draw_result_lines()
        self._draw_result_commands()
        # The line under *Count the cells as the scan goes* names the cells fields (m5 §27.2 D1).
        self._draw_count_cells()

    def _actual(self) -> dict[str, dict[str, str]]:
        """What every tool's fields hold now, by tool and key."""
        return {
            tool: {key: str(widget.value) for key, widget in fields.items()}
            for tool, fields in self.tool_fields.items()
        }

    def _expected_from(self, loaded: LoadedPreset) -> dict[str, dict[str, str]]:
        """What a load of ``loaded`` puts in every field: its value, else the profile's suggestion, else ``""``."""
        expected: dict[str, dict[str, str]] = {}
        for tool in self._tools:
            given = loaded.fields.get(tool.name, {})
            suggested = dict(tool.suggested)
            expected[tool.name] = {
                key: given.get(key, suggested.get(key, ""))
                for key in self.tool_fields[tool.name]
            }
        return expected

    def _offer_presets(self, selected: str | None = None) -> None:
        """The select's options, read from the folders: a broken file is left out, its error is ``smc presets list``'s.

        Read by ``refresh()`` and after a save, never by the tick (FM-151). The
        choice stays when it is still offered.
        """
        options = {NO_PRESET: ""}
        for entry in self.page.presets():
            if entry.preset is not None:
                options[entry.name] = entry.name
        keep = selected if selected is not None else self.preset_select.value
        self.preset_select.options = options
        self.preset_select.value = keep if keep in options.values() else ""

    def _draw_preset_note(self) -> None:
        """The note under the region: the preset, what it could not apply, and how the page differs from it."""
        loaded = self.page.preset
        differences: tuple[str, ...] = ()
        if loaded is not None:
            expected = (
                self._preset_expected
                if self._expected_of is loaded
                else self._expected_from(loaded)
            )
            differences = (
                *preset_differences(expected, self._actual()),
                *self._page_differences(loaded),
            )
        self.preset_note.object = preset_note_text(loaded, differences)

    def _page_differences(self, loaded: LoadedPreset) -> tuple[str, ...]:
        """The two differences that are not a field's: the plate, and the wells a load selected."""
        found: list[str] = []
        applied = loaded.check.plate
        if applied is not None and applied != self.page.plate:
            found.append(f"plate: {self.page.plate} (the preset: {applied})")
        if loaded.selection is not None and self.page.selection != loaded.selection:
            found.append(
                f"wells: {len(self.page.selection)} selected "
                f"(the preset: {loaded.check.wells})"
            )
        return tuple(found)

    # --- drawing ------------------------------------------------------------------

    def tick(self) -> None:
        """The periodic callback's body: the strip, the run, the buttons and a new frame, never the view.

        It reads the stand once (``status()``) and redraws what depends on it. The
        plate's wells are redrawn by ``refresh`` when a run ends, not here, and
        the image only when the controller holds a frame this session has not drawn.
        """
        status = self.page.status()
        previous, self._running = self._running, status.running
        if status.stand != self._stand:
            # The first tick: the cards drawn by `refresh` did not know the stand.
            self._stand = status.stand
            self._draw_cards()
        if status.connected != self._seen_connected:
            self._follow_connection(status.connected)
        else:
            if status.connected and not self.objective_select.options:
                self._read_objectives_again()
            if status.connected and not self._condenser_labels:
                self._read_condenser_again()
        self._draw_connection(status)
        self._draw_stand(status)
        # The Wells and Scan screens, from this status and the last view: text only, the
        # tick reads nothing new (FM-145). The status is kept for ``refresh()``, which
        # redraws the same texts from the view it has just read and never reads the stand.
        self._status = status
        if status.dry_run != self._count_cells_dry:
            # The first tick: the check and its line need the page's dry run, which only a
            # status says (m5 §27.2 D1). Never again on a tick: a page's dry run is fixed.
            self._draw_count_cells()
        self._guarded(self._draw_wells_screen, status)
        self._guarded(self._draw_scan_screen, status)
        self._guarded(self._draw_offsets, status)
        self._draw_results_screen(status)
        self._draw_imaged(status)
        self._guarded(self._stream_cells, status)
        # How many tools of a chain have ended since the last tick (per view, D6): a tool's
        # end inside a chain changes the run document with no activity ending, so the rows
        # are read again for it (m5 §17.11.2). A chain that is gone, or a new one, is no end.
        chain = status.chain
        ended = 0 if chain is None else len(chain.ended)
        chain_moved = ended > 0 and ended != self._chain_ended
        self._chain_ended = ended
        self.status_text.object = status_line(status)
        self.run_text.object = run_text(status)
        self.goto_text.object = status.goto
        self._draw_recipe(status)
        self.resume_button.visible = status.halted
        self.stop_button.disabled = False
        # While Live runs and its frames hold the cross, the tick leaves it to them: a
        # frame's position is newer than the status read a moment ago. Outside Live the
        # flag is cleared and the status draws it, so the cross never stays at an older
        # position than the stage's after Live ends (m5 §15 D1).
        if not self.page.is_live:
            self._cross_from_frames = False
        if not self._cross_from_frames:
            self._draw_cross(status.xy_um)
        self._problems_status = status.problems
        if not self._objective_shown and status.objective in self._objective_labels:
            # Until it has, once: the select starts at the objective in place, and
            # the tick never moves it after (the strip says which one is in place).
            # A read that failed gives ``None``, which is no option: the next tick
            # tries again, so a first ``current()`` that raised does not leave
            # the select on its first option, with *Change objective* turning to
            # that one and not to the objective in place (#295).
            self._objective_shown = True
            self.objective_select.value = status.objective
        # The condenser's select, unlike the objective's, follows every *change* of the
        # reading (an objective turn sets the condenser, a hand turn, another tab's press)
        # and never the operator's pick (m5 §31 D3): a pick the stand did not honour stays
        # while the strip says where the condenser is.
        target = self._condenser_follow.follow(status.condenser, self._condenser_labels)
        if target is not None:
            self.condenser_select.value = target
        self._draw_problems()
        self._follow_frame(self._draw_frame())
        self._draw_buttons()
        self._draw_drive()
        if previous is not None and status.running is None:
            # The end of a run, a chain's last tool included: one redraw covers the end the
            # chain's count also reports in the same tick.
            self.refresh()
        elif (
            status.running is not None
            and status.live is not None
            and not status.live.scanning
            and status.live.generation != self._scan_ended_drawn
        ):
            # A counting scan's stage has ended and the activity is the counting's (m5 §27.2
            # D3): the scan's record is written, and the Scan screen must say this scan's end,
            # not the end and the result line of the one it replaced, for the minutes the
            # finish and `cells` take (FM-244). Once per worker, whichever tick sees it first.
            self._scan_ended_drawn = status.live.generation
            self.refresh()
        elif (
            chain_moved
            or self._shared_state() != self._seen_state
            or self._reads_again()
        ):
            # Another tab chose wells or a plate, or took a capture: the controller is
            # the server's, so a tab that does not redraw would run `scan-plan` with
            # wells it does not show. Reading five attributes is no view: the view is
            # rebuilt only when one of them changed. Or the run document that could not
            # be read at the last view reads now (D35).
            self.refresh()
        # The chain's line last: after the rows it is about have been redrawn (D20's note).
        self._draw_chain_line(status)

    def _draw_recipe(self, status: PageStatus) -> None:
        """The recipe's line, from this status (m5 §28.3, §30 D7): text only, the tick reads nothing new (FM-145).

        The line is the controller's, the same in every tab and in the operator's tool
        (FM-151), and empty until this process's first press there.
        """
        self.recipe_text.object = "" if status.recipe is None else status.recipe.text

    def _guarded(
        self, draw: Callable[[PageStatus | None], None], status: PageStatus | None
    ) -> None:
        """Run one screen's draw so that a raise in it is logged and the tick goes on (m5 §17.12.3, #470).

        ``tick()`` draws the Wells and Scan screens before the strip's text and the buttons: a raise
        in either skipped them, and the operator was left with a strip that said nothing and a STOP
        that did not follow the stand. The failure is logged with its traceback (the server's log),
        never kept, and the screen keeps what it drew last.
        """
        try:
            draw(status)
        except Exception:
            log.exception(
                "%s failed: the screen keeps what it drew last", draw.__name__
            )

    def _follow_connection(self, connected: bool) -> None:
        """The objective's choices of the stand now held, or none: read again when the connection changes.

        The select is set to the objective in place by the tick's own once-only
        step, armed again here; a confirmation armed for the old stand is dropped.
        """
        self._seen_connected = connected
        self._offer_objectives(self.page.objective_labels())
        self._offer_condenser(self.page.condenser_labels())

    def _read_condenser_again(self) -> None:
        """Read the condenser's labels again on a connected stand that offered none (m5 §31 D4).

        As the turret's (#295): a failed ``labels()`` at the build or at Connect left the row
        hidden for the life of the tab. The read is repeated while the choices are empty and
        offers them when it gives some; a stand with no condenser answers ``()`` with no
        device read and no log line, and a read that keeps failing is logged once by the
        session.
        """
        labels = self.page.condenser_labels()
        if labels:
            self._offer_condenser(labels)

    def _offer_condenser(self, labels: tuple[str, ...]) -> None:
        """Offer ``labels`` as the condenser select's choices, and draw the row only when there are some (m5 §31 D4).

        A new list of choices starts the follow again: the select was rebuilt and shows none of
        the reading yet (D3).
        """
        self._condenser_labels = labels
        self.condenser_select.options = {label or NO_LABEL: label for label in labels}
        self.condenser_row.visible = bool(labels)
        self._condenser_follow.reset()

    def _read_objectives_again(self) -> None:
        """Read the turret's labels again on a connected stand that offered none (#295).

        One failed ``labels()`` at the build, or at Connect, left the control
        disabled for the life of the tab. The tick reads again while the choices
        are empty, and offers them when the read gives some; a stand without a
        turret answers ``()`` without a device read and without a log line, and a
        read that keeps failing is logged once by the controller.
        """
        labels = self.page.objective_labels()
        if labels:
            self._offer_objectives(labels)

    def _offer_objectives(self, labels: tuple[str, ...]) -> None:
        """Offer ``labels`` as the select's choices, and let the tick set it to the objective in place.

        A confirmation armed for other choices is dropped.
        """
        self._objective_labels = labels
        self.objective_select.options = {label or NO_LABEL: label for label in labels}
        self._objective_shown = False
        self._disarm()

    def _draw_connection(self, status: PageStatus) -> None:
        """The *Connect* row: which of the two buttons applies, and a line only while a connect or a disconnect goes or after one failed.

        Both buttons are disabled while an activity goes (live included), so that
        Disconnect is never offered under a run; the controller refuses a click
        all the same (FM-169). While ``connect`` or ``disconnect`` is the activity
        the line says so: on a slow stand it would otherwise still say the stand is not
        connected beside a greyed-out button, and the page would look stuck (m5 §7.3, #305).
        After a connect that failed it says why the controls are disabled; at any other time
        it is empty and takes no height (m5 §17.12 D15: the line on every screen took 27 px
        of a 623 px page, and what Disconnect does is said once, on the Stand screen). It does
        not say that Connect opens the stand: after a login that did not return this process
        cannot log in again, and the outcome under the line says what to do (#1177).
        """
        busy = status.running is not None
        self.connect_button.disabled = busy or status.connected
        self.disconnect_button.disabled = busy or not status.connected
        outcome = status.outcome or ""
        if status.running == "connect":
            text = f"connecting {status.stand}…"
        elif status.running == "disconnect":
            text = f"disconnecting {status.stand}…"
        elif not status.connected and _a_connection_failed(outcome, status.stand):
            text = (
                f"{status.stand} is not connected, and the controls that need the "
                f"stand are disabled until it is"
            )
        else:
            # Neither goes nor failed: the strip says the stand is connected or not, and
            # what Disconnect does is on the Stand screen (m5 §17.12 D15).
            self.connection_text.object = ""
            return
        if status.dry_run:
            text += " (dry run)"
        self.connection_text.object = text

    def frame_tick(self) -> None:
        """The frame callback's body: draw the controller's frame when it is new, and the cross from it while Live runs.

        It reads no status and no view (FM-145): it runs ten times a second, and the
        stand's read and the run document's belong to ``tick``. It reads the controller's
        frame and, for a frame it has just drawn, whether Live runs: every ``Frame``
        carries the stage's position read right after its snap, so the cross follows the
        frames with no device read of its own (m5 §15 D1). Outside Live a frame is old by
        the time it is drawn (a snap's), and the cross stays where the tick put it; a frame
        with no position leaves the cross and the flag as they were.
        """
        self._follow_frame(self._draw_frame())

    def _follow_frame(self, frame: Frame | None) -> None:
        """Move the cross to the position of ``frame``, the frame just drawn, while Live runs.

        Both callbacks draw frames, so both call it: the tick sees a new frame first now and
        then, and a cross that only the frame tick moved would stay a frame behind the
        picture (the lag is one frame period, which a long exposure makes visible). ``None``
        is no new frame; a frame with no position, or one drawn when Live is not running (a
        snap's), moves nothing and leaves the flag as it was.
        """
        if frame is None or frame.xy_um is None or not self._frame_live:
            return
        self._cross_from_frames = True
        self._draw_cross(frame.xy_um)

    def _draw_cross(self, xy_um: tuple[float, float] | None) -> None:
        """Draw the cross at ``xy_um``, or none, with the label of the well it is over.

        The map sets ``stage_source`` in one place (``PlateMap.draw_cross``), so that ``x``,
        ``y`` and ``text`` are set at once and of one length (a closed stand gives three
        empty lists). The label is computed from the last drawn view, which is ``None``
        before the first refresh (the label is then empty): it never asks the controller for
        a new one (FM-145).

        No cross on a map that does not say where the stage is over it, on a stand whose XY
        restarts (``MapPose.hides_the_stage``, timelapse §4.5.5 D78): read from the view too.
        """
        self._cross_xy = xy_um
        view = self._view
        if view is not None and view.pose.hides_the_stage:
            self.plate_map.draw_cross(None, "")
            return
        label = "" if view is None else stage_label(view.wells, view.pose, xy_um)
        self.plate_map.draw_cross(xy_um, label)

    def _frame_wells(self) -> tuple[str, ...]:
        """The wells the map is framed on for the screen shown (m5 §17.12 D16): the plan's, or ``()`` for the plate.

        The Stand and Plate screens and the expert view frame the plate; the Wells, Scan and
        Results screens frame the wells of the plan the document holds, **even one that is not
        usable** (an out-of-date plan is still the wells the operator laid out), and the map
        frames the plate when none stands or none of its wells is on this plate. An operator's
        own zoom is Bokeh's, and stops the range following until the toolbar's *Reset* or
        *Whole plate*; nothing here overrides it. A well the operator framed with a
        double-click stays framed whatever this says (m5 §24.5 D12).
        """
        view = self._view
        if view is None or self.expert or self.step not in ("wells", "scan", "results"):
            return ()
        return view.frame_wells

    def _reads_again(self) -> bool:
        """Whether the run document that the last view could not read reads now (m5 §30.10 D35).

        A document a sync client holds, or a hand-edit left half written, gives an empty view
        and the line ``run document: ... could not be read``; nothing the tick compares
        changes when the file is mended, so the line and the empty map stayed until a click.
        The tick reads the document (one file, never the view) only while the view says it
        could not, and a view that had no problem reads nothing (FM-145). A document that
        reads is the signal to build the view again; its own failure is still the view's.
        """
        view = self._view
        if view is None or view.unreadable is None:
            return False
        return self.page.session.document()[1] is None

    def _shared_state(self) -> tuple[Any, ...]:
        """What the controller holds that every tab draws: compared, never rebuilt.

        ``activities_ended`` is there for the tab that did not start a tool: one that
        ends between two of its ticks is never seen running, and its result card,
        the checklist and the blocked tools are new all the same (FM-151).
        """
        page = self.page
        return (
            page.plate,
            # Another tab's confirmation of the placeholder changes the note, the
            # button and the tools' notes without changing the plate (FM-151).
            page.plate_chosen,
            # Another tab's choice on an estimate changes no attribute above and no
            # activity ends for it (FM-151); a turn's run does, and is here too.
            page.orientation,
            page.selection,
            page.refs,
            # Each centre's objective, which another tab's recapture changes with no change
            # to the centres themselves when the stage did not move (FM-151).
            page.capture_objectives,
            page.walls,
            # A connection makes them old on a stand whose XY restarts, and a recapture at the
            # same place makes one new with nothing above changed (timelapse §4.5 D60).
            page.captures_from_before,
            page.current,
            page.activities_ended,
            # The controller's loaded preset, by identity: another tab's load changes
            # the next step and the note without changing anything above (FM-151).
            page.preset,
            # The operator's tool starts the next plate in another run document (#858): a
            # bench open beside it draws the new document's checklist and header, not the
            # last plate's, with no reload. Nothing above changes for a plate the same size.
            page.run_doc,
            # The place the recipe found places the map, and a Disconnect loses it (timelapse
            # §4.5 D57).
            page.session.plate_centre_um,
            # A connection makes the registration one of before it, with no cross on its map
            # (timelapse §4.5.5 D78).
            page.session.places_count_from,
            # A mark the tool placed or removed ends no activity (timelapse D28): one ``stat`` a
            # tick, the marks read again only when the file changed (FM-145).
            page.marks(),
        )

    def _note_the_end_of_the_counting_scan_this_redraw_draws(self) -> None:
        """A redraw from a status with no activity going draws the end of the counting scan that status holds (#889).

        The page keeps the worker of the latest counting scan after it ends, and the next
        scan clears it **on its own thread**, a moment after ``run`` returns. A tick of the
        next activity (a click's own, ``on_scan_continue``) can still read that worker, over,
        beside a running activity: the tick then took it for the end of the counting scan
        going now and redrew (``tick``'s second branch), and a redraw that reads the record
        after the scan has written ``running`` loses the *Continue the scan* command's
        ``--resume``: one run in a few on a loaded runner (m5 §17.12.11). The worker's end is
        drawn by the redraw that ended its activity, so that redraw notes it here; the branch
        stays for the end that comes while ``cells`` runs, which no redraw has drawn.
        """
        status = self._status
        live = None if status is None else status.live
        if status is not None and status.running is None and live is not None:
            self._scan_ended_drawn = live.generation

    def refresh(self) -> None:
        """Read the run document again and redraw the map, the route and the checklist."""
        # Taken before the view is: a change made meanwhile is seen by the next tick.
        self._seen_state = self._shared_state()
        self._note_the_end_of_the_counting_scan_this_redraw_draws()
        view = self.page.view()
        self._view = view
        # The one place the kept focus map's file is read (m5 §25 D3): never by the tick (FM-145).
        self._kept_map = self.page.kept_focus_map()
        self._blocked = dict(view.blocked)
        self._problems_view = view.problems
        # The document the checklist below is of, which a new plate changes (#858).
        self.run_document_text.object = f"Run document  {self.page.run_doc}"
        labels = list(view.labels)
        self.label_select.options = labels
        if self.label_select.value not in labels:
            self.label_select.value = labels[0] if labels else None
        # The *Density of* menu has nothing to choose before a density exists, and was drawn
        # empty above the map from the Stand screen on (the owner's walk, D16).
        self.label_select.visible = bool(labels)
        if self.plate_select.value != view.plate:
            self.plate_select.value = view.plate
        if self.orientation_select.value != view.orientation:
            self._syncing_orientation = True
            try:
                self.orientation_select.value = view.orientation
            finally:
                self._syncing_orientation = False
        if self._running != "scan":
            # A scan that goes draws its imaged fields from its progress (``_draw_imaged``),
            # and this redraw, another tab's end of a run or a click, must not draw an older
            # scan's record over them (m5 §17.10.2): ``_draw_wells`` keeps the progress while
            # one goes. The end of the run calls this again, with no scan running: the layer is
            # then the record's.
            self._imaged_drawn = None
        self._draw_wells()
        self._echo_selection()
        self.checklist_text.object = "\n".join(
            {
                "ok": f"✓ {item.slot}",
                "not run": f"· {item.slot}",
                "unusable": f"✗ {item.slot}: {item.reason}",
            }[item.state]
            for item in view.checklist
        )
        refs = [f"{r.well} centre ({r.x_um:.1f}, {r.y_um:.1f})" for r in self.page.refs]
        walls = [
            f"{w.well} {w.side} wall ({w.x_um:.1f}, {w.y_um:.1f})"
            for w in self.page.walls
        ]
        self.captures_text.object = "\n".join([*refs, *walls]) or "no capture yet"
        # One read of each for the two texts: another tab may capture between two reads.
        centres, touches = self.page.refs, self.page.walls
        self.walls_captures_text.object = centres_text(centres)
        self.walls_touches_note.object = wall_touches_note(len(touches))
        # From the same view as the rest (FM-151); a calibration run from the page shows
        # after the run's own refresh. Each is text, with three cases (m5 §13.2).
        self.image_note.object = image_sides_note(view.camera_matrix)
        self.drive_image_note.object = drive_image_note(view.camera_matrix)
        self._draw_cards()
        self._draw_next()
        self._draw_steps()
        self._draw_problems()
        self._draw_plate_ask()
        self._draw_plate_screen()
        self._draw_offsets_view()
        self._draw_commands()
        self._draw_buttons()
        self._draw_count_cells()
        if self._status is not None:
            # Before the first tick there is no status; that tick draws both screens.
            self._guarded(self._draw_wells_screen, self._status)
            self._guarded(self._draw_scan_screen, self._status)
            self._draw_results_screen(self._status)
            self._draw_chain_line(self._status)
        self._draw_drive()
        # The options are read here and after a save, never by the tick (§10.6).
        self._offer_presets()
        self._draw_preset_note()

    def _echo_selection(self) -> None:
        """Show the selection in the *Wells* box when it is not the one the box stands for (m5 §8.5).

        A click on the map, another tab, a plate chosen or a run document read changes
        the selection without the box: it is then set to the wells, comma-separated.
        A range the operator typed stays as typed (``on_select_text`` records it).
        The assignment calls the box's watcher at once, so it runs under ``_echoing``,
        which makes ``on_select_text`` return before it selects the same wells again.
        """
        selection = self.page.selection
        if selection == self._wells_shown:
            return
        self._wells_shown = selection
        self._echoing = True
        try:
            self.select_input.value = ",".join(selection)
        finally:
            self._echoing = False

    def _draw_next(self) -> None:
        """Draw the view's next step: its text, its button, and its stage opened when the tool changed.

        The step is the one this redraw's ``view()`` built (FM-151); the tick never
        builds it. It opens the stage's card in the accordion but never closes one the
        operator opened.
        """
        view = self._view
        step = None if view is None else view.next_step
        self._next_drawn = step
        self.next_text.object = next_step_text(step)
        tool = None if step is None else step.plugin
        self.next_button.visible = tool is not None
        if tool is None:
            self._next_tool = None
            return
        self.next_button.label = f"Run {tool}"
        if tool != self._next_tool:
            self._next_tool = tool
            index = self._stage_index.get(tool)
            if index is not None:
                self.accordion.active = sorted({*self.accordion.active, index})

    def _draw_cards(self) -> None:
        """The result card under each tool, from the view: a result follows the run document, not the tick."""
        cards = {} if self._view is None else self._view.cards
        for name, pane in self.tool_cards.items():
            pane.object = card_text(cards.get(name), stand=self._stand)

    def _draw_frame(self) -> Frame | None:
        """Draw the controller's frame when it is one this session has not drawn, and return it; else ``None``.

        The extent drawn is the frame's own, whatever the picture is strided to:
        the view's ``dw`` and ``dh`` are its width and height (in micrometres when the
        camera knows its pixel size), not those of the strided picture (FM-136). The
        view flips its range, not the array, to put the camera's top row on top.
        """
        frame = self.page.frame()
        if frame is None or frame.number == self._seen_frame:
            return None
        self._seen_frame = frame.number
        # Read once for the frame, and kept for ``_follow_frame``: the view's stride and the
        # cross both depend on it, and the frame callback asks the controller for as little
        # as it can (FM-145).
        self._frame_live = self.page.is_live
        self._draw_image(frame)
        # Once for each new frame, never at a tick: 4.5 ms at 512 x 512 and 16.5 ms at the Prime
        # 95B's 1200 x 1200, on every other row and column past 1600 x 1600 (m5 §17.12 D22, FM-145).
        self._frame_hint = frame_hint(frame.image, frame.bit_depth)
        # ``_camera_lacks`` is the tick's last read: this callback asks the controller for the
        # frame and nothing else (FM-145), so a camera that is gone is the tick's to say.
        self.snap_note.object = self._camera_lacks or self._frame_hint
        return frame

    def _draw_image(self, frame: Frame) -> None:
        """Show ``frame`` through the image view: strided to Live's size while Live runs, as a snap is not.

        Whether Live runs is read at the draw (``_draw_frame``): a frame drawn just after
        Live ends may still be strided, which the next snap redraws (m5 §24.3). The page
        draws no box: a snap has no cells.

        With smoothing on, what is drawn is the mean of the last frames of this frame's
        series that this tab drew, and the title says how many (m5 §24.4). The mean is made
        here, into a new array, and goes to the view alone: the controller's frame, which a
        tool reads, is never touched (FM-281). It is called once for each frame number, so
        the mean is of distinct frames.
        """
        image = frame.image
        title = frame.summary
        if self._mean is not None:
            image = self._mean.add(frame)
            if self._mean.count > 1:
                title = f"{title}; mean of {self._mean.count} frames"
        self.image_view.show(
            image,
            bit_depth=frame.bit_depth,
            pixel_size_um=frame.pixel_size_um,
            title=title,
            max_side_px=LIVE_MAX_SIDE_PX if self._frame_live else STILL_MAX_SIDE_PX,
        )

    def _on_smoothing(self, frames: int) -> None:
        """A new mean for this tab (or none, with ``0``), drawn again at the next tick from the frame held.

        ``_seen_frame`` is forgotten so that the next tick draws the frame the controller holds
        again under the new setting: *off* shows the camera's frame at once, and a title that
        said ``mean of 4 frames`` stops saying it, instead of both waiting for a frame that
        may be a second away (m5 §24.4).
        """
        self._mean = FrameMean(frames) if frames else None
        self._seen_frame = None

    def _on_image_enlarged(self, enlarged: bool) -> None:
        """Show the enlarged bar's STOP while the view covers the window, where the strip's is not in view (m5 §24.2 D3)."""
        self.image_stop_button.visible = enlarged

    def _draw_wells(self) -> None:
        """Draw the map from the last view: one drawing, given to the map (m5 §24.5 D14).

        The drawing is ``plate_drawing``'s, for the *Density of* select and the screen's
        frame. While a scan goes, the imaged layer is the one the page last drew from the
        progress (``_draw_imaged``), never the record's, which is an older scan's (m5
        §17.10.2): a redraw (another tab's end of a run, a click) keeps it.
        """
        view = self._view
        if view is None:
            return
        drawing = plate_drawing(
            view, label=self.label_select.value, frame_wells=self._frame_wells()
        )
        if self._running == "scan":
            drawing = replace(drawing, imaged=self._imaged_fields)
        self._imaged_fields = drawing.imaged
        thinned = self._draw_cells_layer()
        if thinned:
            drawing = replace(drawing, title=f"{drawing.title}{thinned}")
        self.plate_map.draw(drawing)
        # Where the wells are drawn is only as good as the registration: the title says which
        # map it is (m5 §15 D4), wrapped above the figure, whose own title is hidden.
        self.map_title_text.object = drawing.title
        # The cross's label names a well of *this* view: a registration that moved the wells
        # relabels it now, from the position last drawn, and reads nothing (FM-145). After the
        # frame: the label's side is the frame's (D16).
        self._draw_cross(self._cross_xy)

    def _draw_cells_layer(self) -> str:
        """The map's cells on a redraw (m5 §27.2 D7): the file's, the worker's, or none; what the title adds.

        The cells file's merged cells when ``cells`` is usable and ended after the latest worker
        started (or there is none), replaced once per record and thinned (the title then says
        ``1 in <k>``); else the worker's, streamed by the tick from the start of a new
        generation; else none. ``map_cells()`` reads the file once for every session (FM-151),
        and only here, never on a tick (FM-145). The worker is the last tick's: a redraw reads
        no status of its own.
        """
        status = self._status
        live = None if status is None else status.live
        found = self.page.map_cells()
        if found is not None and (live is None or found.ended_utc > live.started_utc):
            if self._cells_from_file != found.ended_utc:
                self.plate_map.draw_cells(found.cells, replace=True)
                self._cells_from_file = found.ended_utc
            self._cells_generation = None
            return cells_title(found.total, found.every)
        if self._cells_from_file is not None or (
            live is None and self._cells_generation is not None
        ):
            self.plate_map.draw_cells((), replace=True)
            self._cells_from_file = None
            self._cells_generation = None
        if live is not None:
            self._stream_cells(status)
        return ""

    def _stream_cells(self, status: PageStatus | None) -> None:
        """The worker's new cells onto the map, on the tick: the new ones only, up to ``MAP_CELLS_UP_TO`` (m5 §27.2 D7).

        A new generation clears the layer first; a worker that is gone (a plain scan, *Refresh*)
        clears what it drew. A layer the cells file filled and that is newer than the worker is
        left alone. The cells are the worker's, not merged across fields (FM-145: O(new)).
        """
        live = None if status is None else status.live
        if live is None:
            if self._cells_generation is not None:
                self.plate_map.draw_cells((), replace=True)
                self._cells_generation = None
            return
        if (
            self._cells_from_file is not None
            and self._cells_from_file > live.started_utc
        ):
            return
        if live.generation != self._cells_generation:
            self.plate_map.draw_cells((), replace=True)
            self._cells_from_file = None
            self._cells_generation = live.generation
            self._cells_index = 0
            self._cells_drawn = 0
        if self._cells_drawn >= MAP_CELLS_UP_TO:
            return
        cells, self._cells_index = self.page.live_cells_since(
            live.generation, self._cells_index
        )
        room = MAP_CELLS_UP_TO - self._cells_drawn
        new = [MapCell(cell.x_um, cell.y_um) for cell in cells[:room]]
        if new:
            self.plate_map.draw_cells(new)
            self._cells_drawn += len(new)

    def _draw_count_cells(self) -> None:
        """The check *Count the cells as the scan goes* and its line, drawn with the screen (m5 §27.2 D1).

        In a dry run the check is disabled and unchecked and the line says that a dry run takes
        no frame; otherwise the line names the pairs the click would pass. Never on a tick but
        the first, which is the first to know the page's dry run.
        """
        status = self._status
        self._count_cells_dry = None if status is None else status.dry_run
        if status is not None and status.dry_run:
            self.count_cells_check.value = False
            self.count_cells_check.disabled = True
            self._say(self.count_cells_note, COUNT_CELLS_DRY)
            return
        self.count_cells_check.disabled = False
        self._say(self.count_cells_note, count_cells_note(self._cells_pairs()))

    def _draw_problems(self) -> None:
        self.problems_text.object = "\n".join(
            [*self._problems_view, *self._problems_status]
        )

    def _draw_buttons(self) -> None:
        """A tool that is blocked, or any tool or snap while an activity goes, cannot be started.

        A disabled *Run* says why beside the button (m5 §11.2): its own reason, which
        holds longer than any activity (the stand closed, a missing input, the plate
        not chosen), else what the running activity is and how to end it. A tool
        that would replace a usable plate adds that, on the next line (§11.4).

        The captures read the stage, so they are disabled while the stand is
        closed (the *Connect* row says why) and while an activity other than this
        page's live goes (the controller refuses a capture then, #295).
        """
        running = self._running
        live = self.page.is_live
        busy = None if running is None else busy_note(running, live=live)
        replaces = {} if self._view is None else self._view.replaces
        kept = {} if self._view is None else self._view.checkpoint_notes
        for name, button in self.tool_runs.items():
            reason = self._blocked.get(name)
            button.disabled = running is not None or reason is not None
            # Last: what a click on a tool that feeds a stopped scan would put out of date
            # (m5 §17.12.11 D30); the run is not refused for it, so the button is not disabled
            # for it. A tool that has a reason of its own cannot run (a dry-run page's `timing`,
            # the stand closed...): the click puts nothing out of date, and the note would claim
            # it beside a refusal (the Wells screen's wait drops it the same way, review of #499).
            lines = (
                reason or busy,
                replaces.get(name),
                None if reason else kept.get(name),
            )
            self.tool_notes[name].object = "\n".join(line for line in lines if line)
        # The next step's button: while an activity goes, or when the step says why not.
        blocked = None if self._next_drawn is None else self._next_drawn.blocked
        self.next_button.disabled = running is not None or blocked is not None
        self.next_note.object = blocked or busy or ""
        self._draw_captures()
        self._draw_stand_plate_buttons()
        self._draw_wells_scan_buttons()
        self._draw_results_buttons()
        self._draw_offsets_buttons()
        lacks = self.page.lacks(Camera)
        self.snap_button.disabled = running is not None or lacks is not None
        # While live goes its own button is the one that ends it; any other activity
        # leaves it nothing to do.
        self.live_button.label = _END_LIVE_LABEL if live else _LIVE_LABEL
        self.live_button.disabled = lacks is not None or (
            running is not None and not live
        )
        self._camera_lacks = lacks
        self.snap_note.object = lacks or self._frame_hint
        # A turn on a registered plate is a run (m5 §16 D4): offered when one can start,
        # so not while Live goes either, as every Run. On an estimate it runs nothing and
        # stays offered beside Live. The controller refuses a run all the same when the
        # select is not disabled (FM-169).
        kind = None if self._view is None else self._view.pose.kind
        self.orientation_select.disabled = running is not None and (
            not live or kind in ("registered", "seed")
        )

    def _draw_plate_ask(self) -> None:
        """The note and the button that ask which plate is on the stage, visible only while nothing named it (m5 §11.3).

        The *Plate* select shows the placeholder (its options and value are
        unchanged) and the page says what it is, with the one button that confirms
        it. ``refresh`` draws it: ``plate_chosen`` is in the shared state, so another
        tab's confirmation redraws this one.
        """
        asking = not self.page.plate_chosen
        plate = self.page.plate
        self.plate_note.visible = asking
        self.plate_confirm_button.visible = asking
        if asking:
            self.plate_note.object = (
                f"Which plate is on the stage? {plate} is only a placeholder: "
                f"choose the plate, or press the button if it is a {plate}."
            )
            self.plate_confirm_button.label = f"The plate is a {plate}"

    def _draw_stand(self, status: PageStatus) -> None:
        """The Stand screen's line, its *Connect*, its "known" block and the numbers of the calibration in place, from the status the tick just read (m5 §17.4.1, §23).

        The block says what the page knows and where from (D7): the objective in place and
        the light as the status read them, the camera's calibration as the last redraw read
        it from the run document, which a closed stand still has. ``*Calibrate the camera*``
        is offered only when the calibration is missing or made at another objective
        (``needs_calibration``), and only while the tool is loaded. The strip and the screen
        draw one stand, so the second *Connect* follows the strip's rule: it is there while
        the stand is closed and disabled while any activity goes. The pane under the block
        says the numbers of the calibration of the objective in place and the file they are
        in (``stand_calibration``), outside the box that hides when none is needed.
        """
        if status.running == "connect":
            line = f"{status.stand}: connecting…"
        elif status.running == "disconnect":
            line = f"{status.stand}: disconnecting…"
        else:
            line = f"{status.stand}: {'connected' if status.connected else 'not connected'}"
        self.stand_text.object = line
        self.stand_connect_button.visible = not status.connected
        self.stand_connect_button.disabled = status.running is not None
        view = self._view
        calibration = None if view is None else view.camera_calibration
        objective = status.objective or None
        # The label the Stand screen's button names, written here with the note and the state it
        # shares it with and sent by the click: the controller reads the turret again and runs
        # only for the label it showed (m5 §18.6 D19, FM-177). Blank is none.
        self._stand_calibrate_for = (
            objective if objective is not None and objective.strip() else None
        )
        self.known_block.object = known_text(
            objective=objective,
            calibration=calibration,
            light_on=status.light_on,
            stand=status.stand if status.connected else None,
        )
        self.calibrate_box.visible = "camera-calibration" in self.tool_runs and (
            needs_calibration(objective, calibration)
        )
        # The numbers of the calibration of the objective in place (m5 §23.2 D1, D2), from the
        # last view and the page's copy of the turret's labels: no device is read here
        # (FM-145) and every tab draws what the controller holds (FM-151). Nothing with no
        # view yet.
        shown = None
        if view is not None:
            offer = view.offsets
            shown = stand_calibration(
                objective=objective,
                plate_objective=None if offer is None else offer.plate_objective,
                run_calibration=calibration,
                labels=self._objective_labels,
                documents=view.calibrations,
            )
        self._say(
            self.calibration_numbers,
            "" if shown is None else calibration_numbers_text(shown),
        )

    def _calibration_failed_line(self) -> str:
        """The Stand screen's line of the last calibration that failed, or ``""`` (m5 §22.2 D2, D4, D6).

        From the document the click writes to, read once: the run document's record when the
        click is not routed (the view's ``calibration_failed``, which ``view()`` read from the
        document it holds), the problem of the document the page holds at the objective in
        place's position when it is (``_stand_destination``, ``_at_position``). That problem is
        the line only when it begins with the words of ``calibration_failed``, which is what a
        record that ended ``failed`` gives: any other problem of that document (no file, not
        JSON, another objective) is the Plate screen's block's, not this line's. A document that
        holds a usable calibration, or none, and a view that has not been read, give no line.
        From the last view and the status, never from the stand (FM-145). Plain text: the words
        are a tool's (FM-139).
        """
        view = self._view
        goes, _position = self._stand_destination()
        if not goes:
            words = None if view is None else view.calibration_failed
            return "" if words is None else stand_calibration_failed(words)
        status = self._status
        objective = None if status is None else status.objective or None
        held = self._at_position(objective, objective).held
        problem = None if held is None else held.read.problem
        prefix = calibration_failed("")
        if problem is None or not problem.startswith(prefix):
            return ""
        return stand_calibration_failed(problem.removeprefix(prefix))

    def _draw_plate_screen(self) -> None:
        """The Plate screen from this redraw's view: where the plate comes from, the centre rows, what *Register* runs, what it came to (m5 §17.4.2).

        The rows are rewritten here and never rebuilt (D5), from the controller's captures
        and the view's pose, over the wells the controller suggests (the plate's far
        corners, cut by the stand's soft limits, with ``reach_note`` saying so: m5 §19);
        the pairs *Register the plate* runs are the ones drawn now
        (``on_register``), so a capture, a plate or a preset changed in any tab redraws
        them at the next tick (``_shared_state``). A slot with no row is hidden; the rows
        past the slots are text. The result line is the registered plate's, with the
        ``assumed`` lines of the card of the tool that wrote it: a registration from a
        seed or from the sample says what it did not measure.
        """
        page = self.page
        view = self._view
        self.plate_from_text.object = plate_from_line(
            plate=page.plate,
            chosen=page.plate_chosen,
            loaded=page.preset,
            sample_plate=page.sample_plate,
        )
        rows = centre_rows(
            page.plate,
            page.refs,
            page.capture_objectives,
            pose="unplaced" if view is None else view.pose.kind,
            from_sample=page.registers_from_sample,
            suggested=page.suggested_centres(),
        )
        self._rows_drawn = rows
        for index, slot in enumerate(self.centre_slots):
            row = rows[index] if index < len(rows) else None
            slot.box.visible = row is not None
            if row is None:
                continue
            slot.text.object = row.text
            slot.goto_button.label = f"Go to {row.well}"
            slot.capture_button.label = (
                "Redo" if row.captured else f"Capture the centre of {row.well}"
            )
            self._say(slot.capture_note, self._capture_note_of(row, view))
        self._say(self.reach_note, page.centres_reach_note())
        others = rows[len(self.centre_slots) :]
        self.other_captures.object = (
            "\n".join(["Other captures:", *(row.text for row in others)])
            if others
            else ""
        )
        self.other_captures.visible = bool(others)
        self._register_drawn = page.registration_step()
        registered = None if view is None else view.registered
        lines: list[str] = []
        if registered is not None and view is not None:
            lines.append(registered_line(registered))
            card = view.cards.get(view.registered_by or "")
            if card is not None:
                lines += [f"assumed: {text}" for text in card.assumed]
        self.registered_block.object = "\n".join(lines)
        self.registered_block.visible = bool(lines)
        # Said before the click, as the tool's own section says it in the expert view (§11.4).
        self._say(
            self.register_replaces,
            "" if registered is None else register_replace_note(registered),
        )

    def _capture_note_of(self, row: CentreRow, view: PlateView | None) -> str:
        """The note under a captured row that is far from its well or on another's place, else ``""`` (m5 §17.12.3).

        The expected place is the centre the map draws for that well in the pose drawn
        (registered, seed or estimated), and none on an *unplaced* map, which puts no well
        anywhere, nor on a plate registered before the connection of a stand whose XY restarts,
        whose wells are drawn where they were: then only two captures at one place can be said.
        The pitch is the plate's, from ``useq``, as the map and the frame use it. A capture the
        controller no longer holds (another tab forgot it) has no note.
        """
        if not row.captured or view is None:
            return ""
        held = {ref.well: (ref.x_um, ref.y_um) for ref in self.page.refs}
        place = held.get(row.well)
        if place is None:
            return ""
        centres = {well.well: well.center_um for well in view.wells}
        nowhere = view.pose.kind == "unplaced" or view.pose.from_before
        expected = None if nowhere else centres.get(row.well)
        pitch_um = max(useq.WellPlate.from_str(view.plate).well_spacing) * 1000.0
        others = {well: xy for well, xy in held.items() if well != row.well}
        return capture_note(row.well, place, expected, pitch_um, others)

    def _draw_commands(self) -> None:
        """The *Command* disclosures of the Stand and Plate screens: the call each button makes (ADR-0006, principle 5, D8).

        *Register the plate* shows the pairs it runs, drawn with them; *Calibrate the camera*
        the pairs of the tool's own form, which it reads at the click and which
        ``_on_field_changed`` draws again.
        """
        pairs, _wait = self._register_drawn
        self.register_command.object = (
            self.page.command_for("plate-registration", pairs) if pairs else ""
        )
        self.register_card.visible = bool(pairs)
        # A page served on Windows says its commands are quoted for a POSIX shell (FM-175).
        note = posix_quoting_note(self._windows)
        self._say(self.register_command_note, note)
        self._say(self.layout_command_note, note)
        self._say(self.scan_command_note, note)
        self._draw_calibrate_command()
        self._draw_layout_command()
        self._draw_scan_command()
        self._draw_result_commands()

    def _draw_calibrate_command(self) -> None:
        """The command of the Stand screen's *Calibrate the camera*: the call the click makes, with the page's pairs and the form's typed fields (ADR-0006, principle 5, m5 §18.6 D19).

        Into the run document, as the expert view's *Run* does, unless the click would go to the
        objective's own document (``_stand_destination``): then the run into that position's
        file, with the step and the settle alone, and under it the note that the page makes the
        folder and a terminal does not. A position the page cannot name has no command: the click
        is refused. The Windows note (the line is quoted for a POSIX shell, FM-175) follows it.
        All from the status and the last view, never from the stand (FM-145).
        """
        notes: list[str] = []
        try:
            pairs = [
                *self.page.page_params("camera-calibration"),
                *self._typed("camera-calibration"),
            ]
        except ValueError:
            self.calibrate_command.object = ""
            self._say(self.calibrate_command_note, posix_quoting_note(self._windows))
            return
        goes, position = self._stand_destination()
        if not goes:
            command = self.page.command_for("camera-calibration", pairs)
        elif position is None:
            command = ""
        else:
            folder = self.page.calibrations_folder
            command = self.page.command_for(
                "camera-calibration",
                [p for p in pairs if p.partition("=")[0] in _CALIBRATE_FIELDS],
                run_doc=folder / calibration_file(position),
            )
            notes.append(calibrate_command_folder_note(str(folder.absolute())))
        self.calibrate_command.object = command
        # A page served on Windows says its commands are quoted for a POSIX shell (FM-175).
        notes.append(posix_quoting_note(self._windows))
        self._say(self.calibrate_command_note, "\n".join(n for n in notes if n))

    def _stand_destination(self) -> tuple[bool, int | None]:
        """Whether the Stand screen's click goes into the objective's own document, and the turret position of it, from the status and the last view (m5 §18.6 D19).

        ``calibration_goes_to_a_document`` is the one condition the note, the command, the
        disabled state and the controller's route read. The position is the page's own copy of
        the labels (the click reads the turret again): ``None`` when it does not name one.
        """
        status = self._status
        view = self._view
        offer = None if view is None else view.offsets
        objective = None if status is None else status.objective
        if not calibration_goes_to_a_document(
            None if offer is None else offer.plate_objective, objective
        ):
            return False, None
        return True, turret_position(self._objective_labels, objective)

    def _at_position(self, objective: str | None, named: str | None) -> _AtPosition:
        """The document the page holds at the turret position of ``objective`` and whether it is ``named``'s own: one decision of ``again`` for the block's button and the Stand screen's note (m5 §18.6 D12, D19, FM-247).

        ``held`` is the view's document at the position the page's copy of the labels gives
        (``None`` for no position, no document, or no view). It is ``usable`` without a problem,
        and ``same`` when it is a usable one of ``named``: the objective a new calibration
        replaces, so that the label says ``again`` for no other (FM-216: a per-objective value in a
        per-position file).
        """
        view = self._view
        position = turret_position(self._objective_labels, objective)
        held = (
            None
            if view is None or position is None
            else next((h for h in view.calibrations if h.position == position), None)
        )
        usable = held is not None and held.read.problem is None
        same = usable and held is not None and held.read.objective == named
        return _AtPosition(position, held, usable, same)

    def _draw_stand_plate_buttons(self) -> None:
        """Which buttons of the Stand and Plate screens are disabled, and the reason beside each (m5 §11.2, §17.2 D11, §17.4).

        Drawn at every tick and every redraw. *Go to* is disabled while any activity goes,
        Live included; the capture stays enabled while Live runs, since the operator centres
        in Live and captures there (D11). **What holds for every row is said once**, in the note
        above them (``plate_rows_note``: what runs, or that Live has to end first, and what
        *Register the plate* uses while nothing is captured, m5 §17.12 D19, D23); a row says only
        what the last drive to its well came to (``goto_row_text``, a refusal or a failure in the
        warning colour, going and arrived in the plain one). *Register the plate* is disabled
        while a wait is drawn, with the wait beside it: the tool's own reason (the next step's
        precedence: what the run document or the stand says first wins, and ``CAPTURE_WELLS`` is
        only this wait: before any capture nothing is in the warning colour), or the refusal that
        a turn of the turret since the captures would meet (``register_refusal``, D13). The
        controller refuses every one of these calls itself (FM-169).
        """
        page = self.page
        running = self._running
        live = page.is_live
        connected = page.connected
        busy = None if running is None else busy_note(running, live=live)
        blocked = self._blocked.get("camera-calibration")
        note, disabled = self._stand_calibration(blocked, busy)
        self.calibrate_button.disabled = disabled
        self._say(self.calibrate_note, note)
        # Right after the note, with the status and the view it reads: this runs at every tick
        # and at the end of every ``refresh()``, so the line is there with the run's own
        # outcome and not a tick after it (m5 §22.2 D1; FM-145: no device is read).
        self._say(self.calibrate_failed, self._calibration_failed_line())
        # The routed command follows the objective in place, which is the tick's (the note, the
        # state and the command read one decision: ``_stand_destination``, FM-169).
        self._draw_calibrate_command()
        stage_off = not connected or (running is not None and not live)
        self._say(
            self.rows_note,
            plate_rows_note(
                running=running, live=live, from_sample=page.registers_from_sample
            ),
        )
        # The controller's answer as it is now, not the tick's copy: a redraw that follows a
        # capture or a registration must not show the one it ended (FM-151, FM-145: a read of
        # one attribute, no stand).
        answer = page.goto_answer
        trouble = answer is not None and answer.phase in ("refused", "failed")
        for slot, row in zip(self.centre_slots, self._rows_drawn, strict=False):
            slot.goto_button.disabled = not connected or running is not None
            slot.capture_button.disabled = stage_off
            self._say(slot.note, goto_row_text(answer, row.well))
            slot.note.styles = {
                **_WRAP_STYLES,
                **({"color": _WARNING} if trouble and answer.well == row.well else {}),  # type: ignore[union-attr]
            }
        for slot in self.centre_slots[len(self._rows_drawn) :]:
            slot.goto_button.disabled = not connected or running is not None
            slot.capture_button.disabled = stage_off
            self._say(slot.note, "")
        _pairs, wait = self._register_drawn
        view = self._view
        reason = (
            self._blocked.get("plate-registration")
            or wait
            or (None if view is None else view.register_refusal)
        )
        if "plate-registration" not in self.tool_runs:
            reason = "plate-registration did not load: the problems line says why"
        self.register_button.disabled = running is not None or reason is not None
        self._say(self.register_wait, reason or "")

    def _stand_calibration(
        self, blocked: str | None, busy: str | None
    ) -> tuple[str, bool]:
        """The note under the Stand screen's *Calibrate the camera* and whether the button is disabled (m5 §18.6 D19, FM-216, FM-172).

        Drawn from the status the tick read and the view the last redraw read, never from the
        stand (FM-145). When the click goes into the objective's own document
        (``calibration_goes_to_a_document``, the one condition the controller's route and the
        command read too), the note is, in this order: the tool's own reason, then
        ``calibrate_wait``'s (it carries the busy note, the dry run and the light) or, when the
        page's copy of the labels does not give the position, ``calibrate_position_unknown``, then
        **after the reason and never instead of it** where the calibration goes
        (``calibrate_stand_routed``) and, for a usable document of that objective at the
        position, what a new calibration replaces (``calibrate_replaces``): both only when the
        position is known, since they name its file. The button is disabled by the same reasons.
        With another destination the run document's: the tool's own reason or the busy note,
        and the button waits for an activity or that reason, as it always did.
        """
        status = self._status
        goes, position = self._stand_destination()
        view = self._view
        offer = None if view is None else view.offsets
        if not goes or status is None or offer is None:
            note = "\n".join(line for line in (blocked or busy,) if line)
            return note, self._running is not None or blocked is not None
        objective = status.objective
        plate = offer.plate_objective
        wait = calibrate_wait(
            connected=status.connected,
            running=status.running,
            live=self.page.is_live,
            dry_run=status.dry_run,
            objective=objective,
            plate_objective=plate,
            light_on=calibration_light(status.light_on, status.auto_shutter),
        )
        lines = [
            blocked,
            wait
            or (
                calibrate_position_unknown(objective or "")
                if position is None
                else None
            ),
        ]
        if position is not None:
            lines.append(
                calibrate_stand_routed(
                    plate, objective or "", calibration_file(position)
                )
            )
            at = self._at_position(objective, objective)
            if at.same and at.held is not None:
                lines.append(calibrate_replaces(objective or "", at.held.read.measured))
        note = "\n".join(line for line in lines if line)
        return note, blocked is not None or wait is not None or position is None

    def _field_line(self, field: tuple[str, str]) -> str:
        """The line under one of the Wells screen's two tool fields: where its value comes from (m5 §17.2 D7, §17.10.3).

        From the field as it is now and from what a load or the profile would put there: the
        preset's own value, else the profile's suggestion (``_expected_from``'s rule), else
        the operator typed it, and an empty field is the tool's default, in the words of the
        placeholder. ``""`` for a tool that did not load: its field is not on the screen.
        """
        tool, key = field
        widget = self.tool_fields.get(tool, {}).get(key)
        view = next((t for t in self._tools if t.name == tool), None)
        if widget is None or view is None:
            return ""
        loaded = self.page.preset
        given = None if loaded is None else loaded.fields.get(tool, {}).get(key)
        return field_source_line(
            value=str(widget.value).strip(),
            default=self._field_defaults.get(field, ""),
            preset=None if loaded is None else loaded.file.name,
            preset_value=None if given is None else given.strip(),
            suggested=dict(view.suggested).get(key),
        )

    def _draw_field_lines(self) -> None:
        """The three "from" lines of the Wells screen: the selection, the coverage and the autofocus (m5 §17.10.3).

        Called by the screen's redraw and by a field's own change (``_on_field_changed``),
        never while a load assigns the fields: a load ends with ``refresh()``.
        """
        loaded = self.page.preset
        self.wells_from_text.object = wells_from_line(
            self.page.selection,
            None if loaded is None else loaded.file.name,
            None if loaded is None else loaded.selection,
        )
        self.coverage_from_text.object = self._field_line(_COVERAGE_FIELD)
        self.autofocus_from_text.object = self._field_line(_AUTOFOCUS_FIELD)
        self.cell_focus_from_text.object = self._field_line(_CELL_FOCUS_FIELD)

    def _draw_focus_map(self) -> None:
        """The Scan screen's focus map line and anchor line, from the field as typed and the map the last redraw kept (m5 §25 D3).

        Only while ``cell_focus`` reads ``map``: any other mode is no map, and the panes take no
        height. Text only, from what is on the page: the file is read by ``refresh()`` and never
        here, so the tick and a typed character read nothing (FM-145). The anchor line names the
        first well of the plan's visiting order, which is where the scan starts and so where the
        operator's focus is read (the title names the wells in plate order, which is not it).
        """
        fields = self.tool_fields.get(_CELL_FOCUS_FIELD[0], {})
        cell_focus = fields.get(_CELL_FOCUS_FIELD[1])
        typed_map = fields.get(_FOCUS_MAP_FIELD[1])
        view = self._view
        plan = None if view is None else view.plan
        lines = focus_map_lines(
            cell_focus="" if cell_focus is None else str(cell_focus.value),
            typed_map="" if typed_map is None else str(typed_map.value),
            kept=self._kept_map,
            first_well=plan.well_names[0]
            if plan is not None and plan.well_names
            else None,
        )
        self._say(self.focus_map_text, "\n".join(lines))

    def _draw_offsets(self, status: PageStatus | None) -> None:
        """The block's two lines that follow the stand: the objective in place and, while the tool runs, its last report (m5 §18.2 D5).

        Text only, from the status the tick already read (FM-145): the turret's label moves at
        each turn, ahead of the report that names the target (the report lags a walk). After a
        run the line says the turret is not turned back (FM-88). A confirmation armed before an
        activity went, or before the stand was released, is dropped: what it asked about may
        no longer be true.
        """
        if status is None or not self.offsets_box.visible:
            return
        running = status.running == "objective-offsets"
        line = objective_in_place_line(status.objective, running=running)
        if not running and self._offsets_card_status is not None:
            line = f"{line} {OFFSETS_NOT_TURNED_BACK}"
        self.objective_in_place_text.object = line
        self._say(
            self.offsets_run_text,
            offsets_run_line(status.progress) if running else "",
        )
        self._draw_calibrate(status)
        if status.running is not None or not status.connected:
            self._offsets_disarm()

    def _draw_calibrate(self, status: PageStatus) -> None:
        """The *Calibrate the camera* button: its label, whether it waits, and the line beside it (m5 §18.6 D12, D13).

        From the status the tick read and the view the last redraw read, and nothing else
        (FM-145): the turret's labels are the page's own copy and the held documents are the
        view's, so no file and no stand is read here. The label names the objective in place
        and **is the one the click sends** (``_calibrate_for`` is written in this draw, with the
        label): the controller reads the turret again at the click (FM-177). ``calibrate_wait`` is
        the same function the controller refuses with, so the reason beside the button is the
        refusal's (FM-169, FM-206). With nothing to wait for and a usable document held at the
        objective's position, the label says ``again`` and the line says what a new calibration
        replaces, before the click (FM-172).
        """
        view = self._view
        offer = None if view is None else view.offsets
        if view is None or offer is None:
            return
        objective = status.objective
        plate = offer.plate_objective
        named = (
            objective
            if objective is not None and objective.strip() and objective != plate
            else None
        )
        self._calibrate_for = named
        # A usable document at the position: the one a new calibration replaces. It is `again`
        # only when it is this objective's own: a position whose label was changed since holds
        # another objective's calibration, and the line names that one as the one that is lost
        # (FM-216: a per-objective value in a per-position file, found by the review of #501).
        # One decision for this button and the Stand screen's note (FM-247).
        at = self._at_position(objective, named)
        held, usable, same = at.held, at.usable, at.same
        wait = calibrate_wait(
            connected=status.connected,
            running=status.running,
            live=self.page.is_live,
            dry_run=status.dry_run,
            objective=objective,
            plate_objective=plate,
            light_on=calibration_light(status.light_on, status.auto_shutter),
        )
        self.offsets_calibrate_button.label = calibrate_label(
            objective, plate, again=same
        )
        self.offsets_calibrate_button.disabled = wait is not None
        replaces = (
            calibrate_replaces(held.read.objective or "", held.read.measured)
            if usable and named is not None and held is not None
            else ""
        )
        self._say(self.offsets_calibrate_wait, wait or replaces)

    def _draw_offsets_buttons(self) -> None:
        """Which buttons of the block are disabled, and the one wait beside the first (m5 §18.2 D1, D8).

        The wait is, in this order, the tool's reason from the last redraw (the stand closed, a dry
        run, a plate the tool cannot measure from, what it reads and requires), what the activity going is,
        and what the last read of the documents said (``_read_offsets_step``). A disabled button is
        a courtesy: the controller refuses each call (FM-169).
        """
        if not self.offsets_box.visible:
            self._say(self.offsets_wait_text, "")
            return
        running = self._running
        reason = self._blocked.get("objective-offsets")
        busy = None if running is None else busy_note(running, live=self.page.is_live)
        waiting = running is not None or reason is not None
        self.offsets_measure_button.disabled = waiting
        self.offsets_turn_button.disabled = waiting
        self.offsets_write_button.disabled = running is not None
        self._say(self.offsets_wait_text, reason or busy or self._offsets_wait)

    def _draw_offsets_view(self) -> None:
        """The block from this redraw's view: shown or hidden, its lead, the card and the preview (m5 §18.2 D2, D6, D7).

        Read at ``refresh()``, which is where the run document is read again; the typed
        documents are not (FM-145). A block that is hidden holds nothing armed.
        """
        view = self._view
        offer = None if view is None else view.offsets
        self.offsets_box.visible = offer is not None
        if view is None or offer is None:
            # Nothing the block says is left in a pane of a page that does not offer it.
            self._offsets_disarm()
            self._offsets_shown = ()
            self._offsets_card_status = None
            self._offsets_wait = ""
            self.offsets_lead_text.object = ""
            self.objective_in_place_text.object = ""
            self.calibrate_lead_text.object = ""
            self._calibrate_for = None
            self._held_drawn = ((), None)
            for pane in (
                self.calibrations_held_text,
                self.offsets_calibrate_wait,
                self.calibration_reads_text,
                self.offsets_wait_text,
                self.offsets_run_text,
                self.offsets_result_text,
                self.offsets_plan_text,
                self.offsets_write_note,
            ):
                self._say(pane, "")
            return
        # The turret's labels are the page's own copy, read at the connection: a redraw reads
        # no stand (#333). With none read, the lead says so and does not say there are none.
        others = offsets_others(self._objective_labels, offer.plate_objective)
        self.offsets_lead_text.object = (
            offsets_lead(offer.plate_objective, others)
            if self._objective_labels
            else offsets_lead_unread(offer.plate_objective)
        )
        self.calibrate_lead_text.object = CALIBRATE_LEAD
        held_now = (view.calibrations, view.calibrations_denied)
        if held_now != self._held_drawn:
            # A calibration was made (a document changed, a folder opened or closed to the
            # account): the wait that the last read of the documents drew, `Calibrate the camera
            # at each objective ...` or the folder's denial, is not true any more. Nothing is read
            # for it here; the next click on *Measure* reads again (the review of #501).
            self._held_drawn = held_now
            self._offsets_wait = ""
        self._say(
            self.calibrations_held_text,
            self._calibrations_held_lines(
                view.calibrations, offer.plate_objective, view.calibrations_denied
            ),
        )
        card = view.cards.get("objective-offsets")
        self._offsets_card_status = None if card is None else card.status
        self._say(self.offsets_result_text, self._offsets_result(card))
        self.offsets_session_input.visible = card is not None
        self._draw_offsets_plan()
        command = f"smc run camera-calibration -p {shlex.quote(self.page.profile_argument)} --run-doc cal-<objective>.json"
        note = CALIBRATION_HOW_WINDOWS_NOTE if posix_quoting_note(self._windows) else ""
        self.calibration_how_text.object = "\n".join(
            [calibration_how_text(command), *([note] if note else [])]
        )
        # The card's status decides the line after a run, and the tick that ended the run drew
        # the line before this redraw: say it now, from the status already read.
        self._draw_offsets(self._status)

    def _calibrations_held_lines(
        self,
        held: Sequence[HeldCalibration],
        plate_objective: str,
        denied: str | None = None,
    ) -> str:
        """The list of the calibrations the page holds, and of the objectives that have none, as plain text (m5 §18.6 D15).

        A line for each document in position order (its objective and date, or its position and why
        it cannot be used, and why a usable one is left out of the empty field's default), the
        calibration's own ``assumed`` lines under it, then ``<label>: no calibration yet`` for each
        other objective of the turret that no usable document names. The turret's labels are the
        page's own copy, read at the connection (FM-145): with none read, whether a document's
        objective is on the turret is not said and no objective is listed as missing. Nothing is
        drawn when there is nothing to list. A label, a path and a tool's words come from outside:
        every line is plain text (FM-139).

        A document that is not its position's has a line of its own and names no objective (D21).
        ``denied`` is the one line for a folder the page could not look into (D22): it is drawn
        under the heading, before the documents the look did reach, and **while it is set no
        objective is listed as having no calibration** (the page does not know).
        """
        labels = self._objective_labels
        lines: list[str] = []
        named: set[str] = set()
        for item in held:
            read = item.read
            index = item.position - 1
            at_position = calibration_at_its_position(
                labels, item.position, read.objective
            )
            lines.append(
                calibration_held_line(
                    item.position,
                    labels[index] if 0 <= index < len(labels) else None,
                    read.objective,
                    read.measured,
                    read.problem,
                    plate_objective=plate_objective,
                    at_position=at_position,
                    reused=read.reused,
                )
            )
            # A document that is not its position's names no objective (D21): the objective its
            # file should hold is listed `no calibration yet`, and its own notes are not shown
            # under a line that says the document is not offered.
            if (
                read.problem is None
                and read.objective is not None
                and at_position is not False
            ):
                named.add(read.objective)
                lines.extend(
                    calibration_note_line(read.objective, note) for note in read.notes
                )
        if denied is not None:
            lines.insert(0, denied)
        else:
            missing = dict.fromkeys(offsets_others(labels, plate_objective))
            lines.extend(
                calibration_missing_line(label)
                for label in missing
                if label not in named
            )
        if not lines:
            return ""
        folder = str(self.page.calibrations_folder)
        return "\n".join([calibrations_held_heading(folder), *lines])

    @staticmethod
    def _offsets_result(card: ResultCard | None) -> str:
        """The latest result of the tool as the block draws it: its status, the lines of the card, and a refusal in the tool's words (m5 §18.2 D6).

        Plain text (FM-139). The refusal is the card's ``error`` without the exception's type and
        the tool's name, which name what to do; a result whose inputs were produced again says
        so first.
        """
        if card is None:
            return ""
        lines = [f"{card.status} {card.when_local or card.when_utc + ' UTC'}"]
        if card.stale:
            lines.append(OFFSETS_STALE)
        lines += [f"  {line}" for line in card.lines]
        lines += [f"assumed: {text}" for text in card.assumed]
        if card.error is not None:
            lines.append(f"error: {error_words(card.error)}")
        return "\n".join(lines)

    def _draw_offsets_plan(self) -> None:
        """The preview of what writing would replace, from a fresh load of the profile's file, and the write button (m5 §18.2 D7).

        Drawn at ``refresh()`` and at each change of the session text. The lines are kept as
        drawn: *Write* sends exactly these back, and the controller writes only if they are the
        ones it computes then (FM-172). A plan the library refuses, or a profile with no file, is
        its text and no button; after a write the block says so while the result is the one written.
        """
        plan = self.page.offsets_plan(str(self.offsets_session_input.value))
        self._offsets_shown = plan.lines
        if plan.lines:
            text = "\n".join(
                [offsets_plan_heading(self.page.profile_argument), *plan.lines]
            )
        elif plan.problem is not None and not plan.written:
            text = plan.problem
        else:
            text = ""
        self._say(self.offsets_plan_text, text)
        self.offsets_write_button.label = f"Write these offsets into {plan.file}"
        self.offsets_write_button.visible = bool(plan.lines)
        self._say(
            self.offsets_write_note,
            offsets_written_line(self.page.profile_argument) if plan.written else "",
        )

    def _draw_wells_screen(self, status: PageStatus | None) -> None:
        """The Wells screen's lines from the last view and this status: the "from" lines, what is known and the selection's note (m5 §17.4.3, §17.10).

        The objective is the one in place as the status read it, the plan is the view's
        usable plan, and a plan that is not usable says why in the checklist's words (the
        card of the tool carried them before this screen replaced its section: FM-226). The
        plan card's ``assumed`` lines go under it, plain text (FM-139). The button and its
        wait are ``_draw_wells_scan_buttons``'s. A text pane that says nothing takes no height.

        The note under *Lay out the fields* says which camera calibration the plan will use or
        assume (m5 §18.6 D26): drawn at every tick, so that a turn at the handset is followed, from
        the status and the last view alone. When the document it names has changed the *Command*
        line is drawn again from the pairs of the last redraw.
        """
        view = self._view
        plan = None if view is None else view.plan
        self._draw_field_lines()
        self._draw_layout_calibration()
        self._draw_wells_known(status)
        self._say(
            self.wells_note,
            plan_selection_note(
                () if plan is None else plan.well_names, self.page.selection
            ),
        )

    def _draw_layout_calibration(self) -> None:
        """The note under *Lay out the fields* and, when the document it names changed, the command drawn again (m5 §18.6 D26).

        A note and never a wait: *Lay out the fields* stays enabled, since the operator may want
        rotation 0 and the tool's ``assumed`` lines say it after the plan. It takes no height while
        it says nothing (``_say``). The command is the tick's copy of the call (the click reads
        again), drawn from the pairs of the last redraw and never by ``page_params``.
        """
        chosen = self._plan_calibration_drawn()
        self._say(self.layout_calibration_text, chosen.note)
        if chosen.path != self._layout_path_drawn:
            self._show_layout_command(chosen)

    def _draw_wells_known(self, status: PageStatus | None) -> None:
        """The Wells screen's "known" block: objective, fields, time, the plan's assumptions (m5 §17.10.3).

        Its own method because the ``Time`` line follows the ``scan`` tool's ``autofocus``
        field (m3 §7.4, #549), and a typed field draws this block again without a refresh:
        the view and its checklist are the last ones read, the status the last one drawn.
        The mode is the field's text as typed, ``""`` when the page has no ``scan`` tool.
        """
        view = self._view
        plan = None if view is None else view.plan
        item = (
            None
            if view is None
            else next((i for i in view.checklist if i.slot == "scan-plan"), None)
        )
        card = None if view is None else view.cards.get("scan-plan")
        scan_fields = self.tool_fields.get("scan", {})
        autofocus = scan_fields.get("autofocus")
        cell_focus = scan_fields.get("cell_focus")
        self.wells_known_block.object = "\n".join(
            wells_known_lines(
                objective=None if status is None else (status.objective or None),
                plan=plan,
                out_of_date=(
                    item.reason
                    if item is not None and item.state == "unusable"
                    else None
                ),
                assumed=() if card is None else card.assumed,
                autofocus="" if autofocus is None else str(autofocus.value),
                cell_focus="" if cell_focus is None else str(cell_focus.value),
            )
        )

    def _draw_scan_screen(self, status: PageStatus | None) -> None:
        """The Scan screen from the last view and this status: its title and lead, the dry-run note, the progress and the result line (m5 §17.4.4, §17.10).

        The title and the lead name the **plan's** wells and fields, the selection while there
        is no plan. The bar and its lines are drawn only for a report of ``scan``: Live's
        report is ``live``, and another activity's start clears the report, so the block goes
        with the next activity and stays after the scan until then. ``max`` is at least 1 and
        ``value`` never above it (Panel refuses a ``value`` above the ``max`` it holds at that
        moment, so ``max`` is set first), and the stripes move only while the scan goes. The
        result line follows the run document, not
        the progress, so it survives a restart (``view.scanned``); the card's ``assumed``
        lines and its ``folder:`` line go under it. The dry-run note is plain and said once.
        """
        view = self._view
        plan = None if view is None else view.plan
        self.scan_title_text.object = scan_title(
            () if plan is None else plan.well_names, self.page.selection
        )
        self.scan_lead_text.object = scan_lead(
            plan,
            stop_refused=bool(status is not None and status.stop_refused),
            stop_segments_um=() if status is None else status.stop_segments_um,
        )
        # The plan's first well is where the anchor line sends the operator (m5 §25 D3).
        self._draw_focus_map()
        self._say(
            self.scan_dry_note,
            DRY_RUN_NO_FRAME if status is not None and status.dry_run else "",
        )
        end = self._scan_end_offered()
        self._say(
            self.scan_end_text, "" if end is None else "\n".join(scan_end_lines(end))
        )
        progress = None if status is None else status.progress
        scanning = status is not None and status.running == "scan"
        card = None if view is None else view.cards.get("scan")
        # Once the scan's record is done its result line says it: the bar at its end and
        # ``Field 72 of 72`` under ``Scanned: 72 frames`` said it twice (m5 §17.12 D17). The
        # view is read when a run ends, so a done card while a new scan goes is the old one.
        finished = card is not None and card.status == "done" and not scanning
        shown = False
        if (
            status is not None
            and progress is not None
            and progress.plugin == "scan"
            and not finished
        ):
            shown = True
            total = progress.done if progress.total is None else progress.total
            going = status.running == "scan"
            maximum = max(total, 1)
            # ``max`` first: Panel refuses a ``value`` above the ``max`` it holds at that
            # moment (``param.update`` sets ``value`` first and raised, measured), and does
            # not refuse a ``max`` below the ``value`` it holds, which is what a shorter
            # scan after a longer one asks for.
            self.scan_progress.max = maximum
            self.scan_progress.value = min(max(progress.done, 0), maximum)
            self.scan_progress.active = going
            self._say(
                self.scan_progress_text,
                "\n".join(
                    scan_progress_lines(
                        progress.done,
                        total,
                        status.clock,
                        running=going,
                        # The plan's own timing: with none, *Left* is not a number (#514).
                        timing_known=plan is not None and plan.estimate_s is not None,
                    )
                ),
            )
        else:
            self._say(self.scan_progress_text, "")
        self.scan_progress.visible = shown
        self._say(self.live_cells_text, _live_cells_text(status))
        # The result line of the scan before is not drawn while a new one goes (D17).
        summary = None if view is None or scanning else view.scanned
        lines: list[str] = []
        if summary is not None:
            lines.append(scanned_line(summary))
            if card is not None:
                lines += [f"assumed: {text}" for text in card.assumed]
                lines += list(card.files)
        self._say(self.scanned_block, "\n".join(lines))
        # What *Start the scan* would replace, under it before the click (D17, as B2's
        # ``register_replace_note`` does for a plate).
        self._say(
            self.scan_replaces_text,
            # A dry run took no frame: starting again loses nothing to say.
            ""
            if summary is None or summary.dry_run
            else SCAN_REPLACES.format(frames=summary.frames),
        )

    def _draw_imaged(self, status: PageStatus) -> None:
        """While a scan runs, the plan's first ``done`` fields are drawn as imaged: from the progress, only when it changed (m5 §17.10.2).

        The scan visits the plan's fields in the plan's order (measured: the reports' names
        are the plan's), so the first ``done`` are the ones with a frame, a failed field
        counted as visited (the end of the run redraws from the record, which holds the frames
        that were taken). A continued scan's ``done`` is the plan's too (the controller adds
        back the fields its checkpoint holds, which are the plan's first: whole wells, in the
        plan's order), so its first ``done`` are the checkpoint's fields and the ones taken
        since. A **dry run** takes none, whatever the progress says, and the page
        says so (the note, the result line): nothing is drawn while one runs, as the record
        draws none after it. Nothing is drawn before the first report either: the record of an
        earlier scan, drawn by the last redraw, is cleared here. A ``done`` below what was drawn
        is a new run and is drawn from its start. It reads the status and the last view only
        (FM-145); with no scan running ``refresh()`` draws the record, and the end of the run
        calls it. The rule is ``progress_imaged``, which the operator's tool shares (§30.8 D17).
        """
        view = self._view
        plan = None if view is None else view.plan
        fields = progress_imaged(plan, status)
        if fields is None or plan is None or len(fields) == self._imaged_drawn:
            return
        self._imaged_drawn = len(fields)
        self._imaged_fields = fields
        self.plate_map.draw_imaged(self._imaged_fields)

    def _draw_wells_scan_buttons(self) -> None:
        """Which of *Lay out the fields* and *Start the scan* is disabled, and the reason beside each (m5 §11.2, §17.4.3, §17.4.4).

        Each button is disabled while a wait is drawn or an activity goes, and says its wait
        (the first that holds, ``lay_out_wait`` and ``scan_wait``) or, with none, what runs
        and how to end it (``busy_note``). The tool's own reason is the controller's
        (``_blocked``): the stand closed, what the tool reads, a checkpoint the page never
        starts over (FM-172). The controller refuses each of these calls itself (FM-169).
        """
        page = self.page
        view = self._view
        running = self._running
        busy = None if running is None else busy_note(running, live=page.is_live)
        connected = page.connected
        plate_chosen = page.plate_chosen
        blocked = self._blocked.get("scan-plan")
        if connected and not plate_chosen:
            # ``scan-plan`` takes no plate parameter, so the controller's reasons for it never
            # name the placeholder: what it says for a plate nobody registered is the run
            # document's, written for a terminal. The screen's own words (m5 §17.4.3).
            blocked = PLATE_NOT_CHOSEN
        lay_out = lay_out_wait(
            connected=connected,
            plate_chosen=plate_chosen,
            registered=view is not None and view.registered is not None,
            blocked=blocked,
            selected=len(page.selection),
        )
        if "scan-plan" not in self.tool_runs:
            lay_out = "scan-plan did not load: the problems line says why"
        self.layout_button.disabled = running is not None or lay_out is not None
        # The last text: a wait or the busy note comes first. With nothing in the way, a stopped
        # scan's checkpoint that this click would put out of date says so (m5 §17.12.11 D30);
        # the button stays enabled, since a single run is the operator's deliberate choice.
        kept = None if view is None else view.checkpoint_notes.get("scan-plan")
        self._say(self.layout_wait, lay_out or busy or kept or "")
        start = scan_wait(
            connected=connected,
            blocked=self._blocked.get("scan"),
            plan_usable=view is not None and view.plan is not None,
        )
        if "scan" not in self.tool_runs:
            start = "scan did not load: the problems line says why"
        self.scan_button.disabled = running is not None or start is not None
        # Over a checkpoint the page continues, the two actions take *Start the scan*'s place
        # (m5 §17.12 D17); its wait would be the checkpoint, which they replace.
        end = self._scan_end_offered()
        offer = end is not None and end.resumable and "scan" in self.tool_runs
        self.scan_button.visible = not offer
        self._say(self.scan_wait_text, "" if offer else (start or busy or ""))
        self._say(self.scan_lock_text, self._scan_lock_note(connected, running))
        self._draw_measure_time(busy)
        self.scan_continue_button.visible = offer
        self.scan_again_button.visible = offer
        # A map scan's checkpoint: which of the two actions keeps the old focus (m5 §25 D4).
        self._say(
            self.scan_map_note,
            SCAN_MAP_RESUME_NOTE if end is not None and offer and end.map_focus else "",
        )
        if end is None or not offer:
            self._again_armed = None
            self._say(self.scan_actions_text, "")
            return
        status = self._status
        wait = scan_actions_wait(
            connected=connected,
            halted=status is not None and status.halted,
            running=running,
        )
        self.scan_continue_button.disabled = wait is not None
        self.scan_again_button.disabled = wait is not None
        armed = self._again_armed
        self._say(
            self.scan_actions_text,
            wait or (scan_again_confirm(end.done) if armed is not None else ""),
        )

    def _scan_lock_note(self, connected: bool, running: str | None) -> str:
        """What the Scan screen says before the click about a lock the scan wants and the stand has not (m5 §20 D3).

        The field's value as the click would send it: the widget's text stripped, or the tool's
        default when it is empty, each through ``plain_default``. Nothing is said with the stand
        closed, while an activity goes (the status is then the latest read's, about a second
        old, and the note must not flicker during a scan), when ``scan`` did not load, or
        before the first status. The note never disables a button: the scan's own check is the
        one guard (FM-169).
        """
        status = self._status
        widget = self.tool_fields.get("scan", {}).get("autofocus")
        if (
            not connected
            or running is not None
            or status is None
            or "scan" not in self.tool_runs
            or widget is None
        ):
            return ""
        mode = plain_default(
            str(widget.value).strip() or self._field_defaults.get(_AUTOFOCUS_FIELD, "")
        )
        return scan_lock_note(
            mode,
            autofocus_locked=status.autofocus_locked,
            dry_run=status.dry_run,
            halted=status.halted,
        )

    def _scan_end_offered(self) -> ScanEnd | None:
        """The scan end the Scan screen draws, or ``None``: none while a scan goes (m5 §17.12 D17).

        The view is read again when a run ends, not when one starts, so while the continued
        (or a new) scan goes the last view still holds the end before it: the screen then
        draws the scan that goes, never the end it replaces. An arm of *Start again* made
        for another end than this one is dropped here (D17).
        """
        view = self._view
        end = None if view is None or self._running == "scan" else view.scan_end
        if self._again_armed is not None and self._again_armed != end:
            self._again_armed = None
        return end

    def _draw_measure_time(self, busy: str | None) -> None:
        """*Measure the time* and its wait: offered while the usable plan has no time and both tools loaded (m5 §17.12 D18).

        Disabled while an activity goes or a tool of the chain cannot run (the controller's
        reason, ``timing``'s first). That includes a page served with ``--dry-run``, which
        ``timing`` refuses (its calls take no time to measure): the controller's
        ``_timing_refusal`` is the one source, in ``blocked`` for this wait and in ``_prepare``
        for a click that arrives anyway (m5 §17.12.11 D33, FM-169, FM-182).
        """
        view = self._view
        plan = None if view is None else view.plan
        shown = (
            plan is not None
            and plan.estimate_s is None
            and "timing" in self.tool_runs
            and "scan-plan" in self.tool_runs
        )
        self.measure_time_button.visible = shown
        if not shown:
            self._say(self.measure_time_wait, "")
            return
        reason = (
            self._blocked.get("timing")
            or self._blocked.get("scan-plan")
            or (
                MEASURE_AFTER_THE_SCAN
                if view is not None
                and view.scan_end is not None
                and view.scan_end.resumable
                else None
            )
        )
        self.measure_time_button.disabled = (
            self._running is not None or reason is not None
        )
        self._say(self.measure_time_wait, reason or busy or "")

    def _draw_layout_command(self) -> None:
        """The command of *Lay out the fields*: ``scan-plan`` with the page's wells and the form's typed fields, and the camera calibration the click will give it (m5 §17.2 D8, §18.6 D26).

        Read at a redraw and at a field's change, never by the tick (it reads the run
        document). A selection the controller refuses for (none, or on another plate) draws
        no command, as ``_draw_calibrate_command`` does, and the card is hidden with it. The
        pairs it was given are kept (``_layout_pairs``, ``None`` when refused) so that the tick
        can draw the line again when the calibration document changes, with no new read. The
        Wells screen's note follows the same decision, since a typed ``calibration``,
        ``pixel_size_um`` or ``objective`` changes what it says (``_on_field_changed``).
        """
        try:
            self._layout_pairs = [
                *self.page.page_params("scan-plan"),
                *self._typed("scan-plan"),
            ]
        except ValueError:
            self._layout_pairs = None
        chosen = self._plan_calibration_drawn()
        self._say(self.layout_calibration_text, chosen.note)
        self._show_layout_command(chosen)

    def _show_layout_command(self, chosen: PlanCalibration) -> None:
        """The *Command* line from the pairs of the last redraw and the document ``chosen`` names: the call the click makes (ADR-0006, principle 5, m5 §18.6 D26).

        ``calibration=<path>`` is appended exactly when the click would give it
        (``plan_calibration``), so a terminal's run of the line plans what the page plans. A typed
        ``calibration=null`` is replaced as the click does (the parser reads it as none, and a
        second ``calibration`` would be ``given twice``). The path is the tick's copy: one tick old
        after a turn or a new calibration, which the click's own read makes harmless. Reads
        nothing: no stand, no run document (FM-145).
        """
        self._layout_path_drawn = chosen.path
        pairs = self._layout_pairs
        if pairs is None:
            self.layout_command.object = ""
        else:
            if chosen.path is not None:
                pairs = [
                    *(pair for pair in pairs if pair != "calibration=null"),
                    f"calibration={chosen.path}",
                ]
            self.layout_command.object = self.page.command_for("scan-plan", pairs)
        self.layout_card.visible = bool(self.layout_command.object)

    def _plan_calibration_drawn(self) -> PlanCalibration:
        """What the Wells screen says about the camera calibration of the plan, from the last status and the last view (m5 §18.6 D24, D26, FM-169, FM-145).

        The decision is the controller's ``plan_calibration``, the one the click reads again with
        the turret, the documents and the camera's frame read **now**; this is the tick's copy of
        it: the status's objective (the typed ``objective`` of the ``scan-plan`` form wins, ``null``
        reading as unset as the parser does), the view's offer, documents and denied folder, the
        page's copy of the turret's labels, and ``given`` from the typed ``calibration`` and
        ``pixel_size_um``. ``frame_px`` is ``None``: only the click reads the camera. Nothing is
        said with the stand closed, no status or no view. No stand and no file is read.
        """
        status = self._status
        view = self._view
        offer = None if view is None else view.offsets
        if status is None or view is None or offer is None or not status.connected:
            return PlanCalibration()
        fields = self.tool_fields.get("scan-plan", {})

        def typed(key: str) -> str:
            widget = fields.get(key)
            text = "" if widget is None else str(widget.value).strip()
            return "" if text == "null" else text

        return plan_calibration(
            plate_objective=offer.plate_objective,
            objective=typed("objective") or status.objective or None,
            given=bool(typed("calibration") or typed("pixel_size_um")),
            labels=self._objective_labels,
            documents=view.calibrations,
            denied=view.calibrations_denied,
            frame_px=None,
        )

    def _draw_scan_command(self) -> None:
        """The command of *Start the scan*, or of *Continue the scan* (``--resume``) over a checkpoint it continues (m5 §17.2 D8, §17.12 D17).

        It is the command of the **last redraw**, and the tick does not redraw it (it reads the
        run document, which the tick never does): after the click on *Continue the scan* it
        still says ``--resume``, and a redraw while the continued scan runs says none, since no
        scan end stands while the record is ``running``. Measured in m5 §17.12.11 and pinned by
        a test; the code is as it was.
        """
        view = self._view
        end = None if view is None else view.scan_end
        try:
            pairs = self._scan_pairs()
        except ValueError:
            self.scan_command.object = ""
        else:
            self.scan_command.object = self.page.command_for(
                "scan", pairs, resume=end is not None and end.resumable
            )
        self.scan_card.visible = bool(self.scan_command.object)

    def _draw_results_screen(self, status: PageStatus | None) -> None:
        """The Results screen from the last view and this status: the rows, the chain's line and where the files are (m5 §17.4.5, §17.11).

        Text only, from the last view and the status: it reads nothing new (FM-145), which is
        also why a second tab draws the chain the first one started, from the shared status
        (FM-151). A row's state line is the checklist's, the card's time and what is running
        (``result_row``); the tool's own progress is the status's report, and only while that
        tool runs. ``dry_scan`` is a page served with ``--dry-run`` over a scan that was one,
        the rule the next step used for ``DRY_RUN_NO_FRAME``. The buttons and their waits are
        ``_draw_results_buttons``'s, called last so that a redraw never leaves them behind.
        """
        view = self._view
        checklist = () if view is None else view.checklist
        cards = {} if view is None else view.cards
        scan = cards.get("scan")
        dry_scan = bool(
            status is not None and status.dry_run and scan is not None and scan.dry_run
        )
        running = None if status is None else status.running
        report = None if status is None else status.progress
        rows: dict[str, ResultRow] = {}
        for tool, widgets in self.result_rows.items():
            progress = (
                (report.done, report.total)
                if report is not None and report.plugin == tool
                else None
            )
            row = result_row(
                tool,
                checklist=checklist,
                card=cards.get(tool),
                blocked=self._blocked.get(tool),
                dry_scan=dry_scan,
                running=running,
                progress=progress,
            )
            rows[tool] = row
            widgets.state.object = row.state
            widgets.button.label = row.button
            self._say(widgets.replaces, again_note(tool, checklist))
        self._results_drawn = rows
        self._results_left = tuple(
            tool for tool in results_left(checklist) if tool in self.tool_runs
        )
        # The chain's line is not drawn here: a tool of the chain that ended is also a new
        # row, and the line is drawn after the rows' redraw, in the same tick (``_draw_chain_line``).
        self.files_text.object = files_html(cards, self.page.run_doc.parent)
        self._draw_result_lines()
        self._draw_results_buttons()

    def _draw_chain_line(self, status: PageStatus | None) -> None:
        """The chain's line under *Run all that are left*, drawn **after** the rows it is about (m5 §17.12.3, #446's Report).

        A tool of a chain that ended changes the run document with no activity ending, and the tick
        reads the rows again for it (``refresh()``); the line is the status's, so drawn before
        that it said ``Running Route (3 of 5)`` over a density row that still said ``Ready``. It is
        called last by the tick and by ``refresh()``.
        """
        chain = None if status is None else status.chain
        label = None if chain is None or not chain.plugins else chain.label
        # Each screen draws the chains its own button starts (m5 §17.12.4): the chain's label
        # is that button's name, so *Measure the time*'s is on Wells, *Run all that are left*'s
        # on Results, and a chain of another name on neither (§17.12.11 D31: the first tool
        # was the key, and a chain whose first tool was not `timing` was drawn nowhere). Whoever
        # adds a chain button names its screen here.
        self._say(self.chain_text, chain_line(chain) if label == RUN_ALL_LABEL else "")
        self._say(
            self.wells_chain_text,
            chain_line(chain) if label == MEASURE_THE_TIME else "",
        )
        # How to lock again, from the status's read of the autofocus and never from the
        # tool's words (m5 §20 D2, FM-155). With no status nothing is known, so nothing is said.
        self._say(
            self.wells_relock_text,
            ""
            if status is None
            else relock_note(
                chain,
                autofocus_locked=status.autofocus_locked,
                dry_run=status.dry_run,
                halted=status.halted,
            ),
        )

    def _draw_results_buttons(self) -> None:
        """Which of *Run all that are left* and the five rows' buttons is disabled, and the reason beside each (m5 §11.2, §17.11.2).

        A button is disabled while an activity goes (a chain's own tools included: the strip
        names the tool that runs) or a wait is drawn, and says the wait or, with none, what
        runs and how to end it. A row whose input is missing is disabled and its state line
        says which step makes it. A tool that did not load says so, and the chain's wait is
        what its first tool left waits for. The controller refuses each of these calls itself
        (FM-169).
        """
        running = self._running
        busy = None if running is None else busy_note(running, live=self.page.is_live)
        for tool, widgets in self.result_rows.items():
            row = self._results_drawn.get(tool)
            reason = "" if row is None else row.wait
            if tool not in self.tool_runs:
                reason = f"{tool} did not load: the problems line says why"
            widgets.button.disabled = (
                running is not None or bool(reason) or row is None or row.missing
            )
            # A row's own reason only: what runs holds for every row, and is said once, under
            # *Run all that are left* (m5 §17.12 D19).
            self._say(widgets.wait, reason)
        wait = (
            "the results tools did not load: the problems line says why"
            if not any(tool in self.tool_runs for tool in RESULT_TOOLS)
            else run_all_wait(list(self._results_drawn.values()), self._results_left)
        )
        self.run_all_button.disabled = running is not None or wait is not None
        self._say(self.run_all_wait_text, wait or busy or "")

    def _draw_result_lines(self) -> None:
        """The *from …* line under each choice of the rows: where its value comes from (m5 §17.2 D7).

        Called by the screen's redraw and by a field's own change (``_on_field_changed``),
        never while a load assigns the fields: a load ends with ``refresh()``.
        """
        for tool, widgets in self.result_rows.items():
            for key, line in widgets.from_lines.items():
                line.object = self._field_line((tool, key))
        self._draw_objects_hint()

    def _draw_objects_hint(self) -> None:
        """The hint under the cells row, when the route's selector reads the objects of a detector that is not the one typed there (m5 §21, #931).

        Read from the two fields as typed (``str(value).strip()``, the empty text being
        the tool's default, which ``objects_hint`` never takes for the detector a selector
        wants), so that a preset, a profile's suggestion and a typed value are told the same.
        A tool that did not load has no field, and the row says nothing.
        """
        row = self.result_rows.get("cells")
        if row is None:
            return
        selector = self.tool_fields.get("route", {}).get("selector")
        detector = self.tool_fields.get("cells", {}).get("detector")
        text = (
            ""
            if selector is None or detector is None
            else objects_hint(str(selector.value).strip(), str(detector.value).strip())
        )
        self._say(row.hint, text)

    def _draw_result_commands(self) -> None:
        """The command of each row, with the page's pairs and the tool's typed fields, and the Windows note under it (m5 §17.2 D8, FM-175).

        Read at a redraw and at a field's change, never by the tick (it reads the run
        document). A tool that did not load, or whose pairs the controller refuses, draws no
        command, and its card is hidden with it unless it holds a choice.
        """
        note = posix_quoting_note(self._windows)
        for tool, widgets in self.result_rows.items():
            try:
                pairs = [*self.page.page_params(tool), *self._typed(tool)]
            except ValueError:
                widgets.command.object = ""
            else:
                widgets.command.object = (
                    self.page.command_for(tool, pairs) if tool in self.tool_runs else ""
                )
            self._say(widgets.command_note, note if widgets.command.object else "")
            widgets.card.visible = bool(widgets.command.object) or bool(
                widgets.from_lines
            )

    @staticmethod
    def _say(pane: Any, text: str) -> None:
        """``text`` in ``pane``, which takes no height while it is empty (m5 §17.3, D12).

        An empty text pane still draws a line of its own: under each of the three centre
        rows it spread them out by about 25 px, which D12's 620 px page cannot spare.
        """
        pane.object = text
        pane.visible = bool(text)

    def _draw_captures(self) -> None:
        """The three capture buttons name the well they record and the side of the *Wall* select (m5 §11.1).

        The well is the controller's ``current`` as it is now, kept as ``_capture_well``:
        a press records that well, or nothing when ``current`` has moved since
        (``_well_the_buttons_name``). With no well the buttons are the plain three,
        disabled, and the note says what to do. The captures read the stage, so they
        are also disabled with the stand closed (the *Connect* row says why) and
        while an activity other than this page's live goes, which the controller
        refuses a capture for; while live goes they stay enabled: only the
        controller knows whether a drive action waits or runs, and its refusal is
        the message. *Forget* reads no stage: only a missing well disables it. A
        disabled button is a courtesy, not a guard (FM-169).

        ``plate-walls``' centre buttons are set here too, from the same ``well``
        (m5 §12.5): ``_capture_well`` stays one value, so a press on either set
        records the well its label named, and FM-177's check is one check.

        Called by ``_draw_buttons`` and by the *Wall* select's own watcher.
        """
        well = self.page.current
        self._capture_well = well
        side = str(self.capture_side_select.value)
        centre_label = capture_centre_label(well)
        drop_label = forget_label(well)
        self.capture_centre_button.label = centre_label
        self.capture_wall_button.label = capture_wall_label(well, side)
        self.forget_button.label = drop_label
        self.walls_capture_button.label = centre_label
        self.walls_forget_button.label = drop_label
        stage_off = not self.page.connected or (
            self._running is not None and not self.page.is_live
        )
        self.capture_centre_button.disabled = stage_off or well is None
        self.capture_wall_button.disabled = stage_off or well is None
        self.forget_button.disabled = well is None
        self.walls_capture_button.disabled = stage_off or well is None
        self.walls_forget_button.disabled = well is None
        note = "" if well is not None else _NO_WELL_NOTE
        self.capture_note.object = note
        self.walls_capture_note.object = note

    def _draw_drive(self) -> None:
        """Every drive control disabled while an activity other than this page's live goes.

        Enabled while live goes: the live worker runs a drive action between two
        frames (m5 §6.3). A control whose stand lacks its capability is disabled
        too, and ``drive_note`` says why, one line each. A tick that finds the
        controls disabled disarms the objective's confirmation.

        *Autofocus on* has a reason of its own after the stand's: an autofocus that
        holds focus one shot at a time has nothing to switch on (m4 §11.9). *Autofocus
        off* is held back by the stand's lack only: it switches the periodic mode
        off, a safe call. The button is a courtesy; the session's guard is what holds
        (FM-169).
        """
        page = self.page
        busy = self._running is not None and not page.is_live
        objective = page.lacks(ObjectiveTurret)
        if objective is None and not self._objective_labels:
            objective = "its positions could not be read"
        autofocus = page.lacks(Autofocus)
        reasons = {
            "pad": page.lacks(XYStage),
            "focus": page.lacks(ZStage),
            "autofocus": autofocus or page.autofocus_engage_lacks(),
            "objective": objective,
            "light": page.light_lacks(),
        }
        controls: dict[str, list[Any]] = {
            "pad": [*self.jog_buttons.values()],
            "focus": [*self.z_buttons.values()],
            "autofocus": [self.autofocus_on_button],
            "objective": [self.objective_button, self.objective_confirm_button],
            "light": [self.light_on_button, self.light_off_button],
        }
        for name, widgets in controls.items():
            for widget in widgets:
                widget.disabled = busy or reasons[name] is not None
        self.autofocus_off_button.disabled = busy or autofocus is not None
        self.xy_step_select.disabled = reasons["pad"] is not None
        self.z_step_select.disabled = reasons["focus"] is not None
        # *Drive* arms the next click on a well, which runs `goto-well` on the stand: with the
        # stand closed there is nothing to arm (the owner's walk, finding 14).
        self.drive_toggle.disabled = not page.connected
        if not page.connected and self.drive_toggle.value:
            self.drive_toggle.value = False
        self.objective_select.disabled = reasons["objective"] is not None
        # The condenser's row is drawn only when the stand has one, so a stand without a
        # condenser has no reason to give: it is not in ``reasons`` and adds no line to
        # ``drive_note`` (m5 §31 D4). Disabled while an activity but Live goes or the stand
        # is closed (D5); the session's refusal is the guard (FM-169).
        condenser_off = busy or not page.connected
        self.condenser_select.disabled = condenser_off
        self.condenser_button.disabled = condenser_off
        if busy or reasons["objective"] is not None:
            self._disarm()
        if NOT_CONNECTED in reasons.values():
            # One reason for all five, said once (m5 §7.3).
            self.drive_note.object = NOT_CONNECTED
        else:
            self.drive_note.object = "\n".join(
                f"{name}: {reason}" for name, reason in reasons.items() if reason
            )


def build(page: PlatePage) -> Any:
    """One session's layout over the server's controller, with its own periodic callbacks.

    The callbacks (the tick and the frame tick) belong to the session (Panel stops
    them with it); the controller does not, so a closed or reloaded tab leaves a run,
    or a live view, going (FM-146).
    """
    view = PlatePageView(page)
    pn.state.add_periodic_callback(view.tick, period=TICK_MS)
    pn.state.add_periodic_callback(view.frame_tick, period=FRAME_TICK_MS)
    return view.layout


# tornado is skipped by mypy as Panel is (pyproject), so its base class is Any on every PC.
class RunFileHandler(RequestHandler):  # type: ignore[misc]
    """``GET /run-files/<path>``: a file the run document names, and nothing else (m5 §17.12 D21).

    *Where the files are* links the report and the export to this route so that they open from
    the page. The route is the page's own and serves what ``PlatePage.run_file`` finds: the
    files a usable result of the run document lists, inside its folder, read at each request;
    **404** for anything else (a sibling, a parent, an absolute path, a folder, a file that is
    gone). It never lists a directory. The bytes are read in binary (``Path.read_bytes``), so no
    encoding is guessed, and the type is ``mimetypes``' for the name (``text/html`` for the
    report, ``application/xml`` for the export, ``application/json``), ``application/octet-stream``
    for one it does not know; a ``text/`` type says UTF-8, which is what the layer writes
    (CLAUDE.md). A file name is data: the path is never echoed into a page.
    """

    page: PlatePage

    def initialize(self, page: PlatePage) -> None:
        """Tornado's constructor hook: the page whose run document is served."""
        self.page = page

    def get(self, relative: str) -> None:
        """Answer with the file ``relative`` names, or 404 (see the class)."""
        path = self.page.run_file(relative)
        if path is None:
            raise HTTPError(404)
        try:
            body = path.read_bytes()
        except OSError:
            # A file the document names that cannot be read now (gone since the check, locked).
            raise HTTPError(404) from None
        kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if kind.startswith("text/"):
            kind += "; charset=utf-8"
        self.set_header("Content-Type", kind)
        # The bytes are shown as the type says, never sniffed into another (an export is not HTML).
        self.set_header("X-Content-Type-Options", "nosniff")
        self.write(body)


class ToolIdentityHandler(RequestHandler):  # type: ignore[misc]
    """``GET /smc-ui.json``: the tool names itself, and says nothing else (m5 §32 D4).

    The page's own ``/`` is no identity (its title is ``Panel Application``) and a path no route
    names answers 404, so a launcher that must tell the operator's tool from another program on
    the same port reads this route and nothing else. The body is the three keys of D4 and holds no
    path, no account and no host: it is read by whoever reaches the port, as the page is. The stand
    is the profile's ``microscope.name`` through ``PlatePage.stand_name``, so it does not depend on
    how the profile was spelt when the tool was started.
    """

    page: PlatePage

    def initialize(self, page: PlatePage) -> None:
        """Tornado's constructor hook: the page whose stand is named."""
        self.page = page

    def get(self) -> None:
        """Answer with the body of D4; never cached, so that a stopped tool is not remembered."""
        self.set_header("Cache-Control", "no-store")
        # Serialised here, not by ``write(dict)``: the type is the plain ``application/json``, and
        # ``json.dumps`` escapes what is not ASCII, so no charset is needed to read a stand's name.
        self.set_header("Content-Type", "application/json")
        self.write(
            json.dumps(
                {
                    "app": IDENTITY_APP,
                    "stand": self.page.stand_name,
                    "version": __version__,
                }
            )
        )


def serve(page: PlatePage, *, port: int) -> None:
    """Serve the page on ``localhost`` until Ctrl-C; a server that ends alone is an error.

    ``panel.serve`` blocking would swallow the operator's Ctrl-C (Bokeh installs its
    own handler, so it returns normally and nothing says that the operator
    interrupted), and a port that is taken kills the server thread silently, after
    ``serve`` has returned. So the server runs in a thread and the main thread waits
    in slices of 0.1 s (also what lets Ctrl-C through on Windows), where a
    ``KeyboardInterrupt`` is ours and a thread that ended alone is not.

    Two routes over the one ``page`` (m5 §30 D2, D3): the operator's tool at ``/`` and the
    bench, this module's page, at ``/bench``. They are two views of one model, so a well
    clicked on one is chosen on the other and an expert rescues a failure of the tool on
    the bench with nothing clicked again.

    The page has no login and listens on ``localhost`` only: whoever reaches the
    port can move the stage.

    Raises:
        PageServerError: The server stopped without Ctrl-C (is the port taken?).
    """
    # The command's own printing: plain text, no markup (FM-36, FM-37).
    from smc.cli import _say

    # Imported here as the command imports this module: ``tool_page`` imports this one.
    from smc.ui import tool_page

    # Bokeh logs through its own console handler at the root's level, and
    # pymmcore-plus leaves the root at DEBUG once a core is open: a route table at
    # the start and chatter through the session. A console that blocks (a QuickEdit
    # selection on Windows) would block the server's loop, which is the one that
    # handles the click on STOP (FM-62). The level is the page's for as long as it
    # serves, and put back after.
    bokeh_log = logging.getLogger("bokeh")
    level = bokeh_log.level
    bokeh_log.setLevel(logging.WARNING)
    interrupted = False
    try:
        thread = pn.serve(
            {"": lambda: tool_page.build(page), "bench": lambda: build(page)},
            address="localhost",
            port=port,
            show=False,
            threaded=True,
            verbose=False,
            # The files of the run document open from the page (m5 §17.12 D21): one route, an
            # allowlist the controller computes at each request. ``static_dirs`` would refuse a
            # folder that does not exist yet and serve the whole run folder.
            extra_patterns=[
                (r"/run-files/(.*)", RunFileHandler, {"page": page}),
                # The tool names itself (m5 §32 D4): what ``smc tool``'s probe reads to tell it
                # from another program on the port. Beside the files' route, over the same page.
                (re.escape(IDENTITY_PATH), ToolIdentityHandler, {"page": page}),
            ],
        )
        # Panel's thread is not a daemon: whatever ends this block, it is stopped, or
        # the process waits for it at exit.
        try:
            try:
                _say(
                    f"serving the plate page on http://localhost:{port}/bench and the "
                    f"operator's tool on http://localhost:{port}/ — Ctrl-C stops it"
                )
                while thread.is_alive():
                    _wait_a_slice()
            except KeyboardInterrupt:
                interrupted = True
                # The run is told to stop before the server is touched: stopping the
                # server waits for the callback in flight (measured: 12 s for a tick
                # that takes 6 s), and the stop of a scan must not wait behind it.
                page.close()
        finally:
            if thread.is_alive():
                with _quiet_session_close() as closing:
                    stopped = _stop_server(thread)
                if closing.dropped:
                    log.info(
                        "the server's stop closed %d open sessions", closing.dropped
                    )
                if not stopped:
                    _say(
                        f"the plate page's server did not stop within {SERVER_STOP_WAIT_S:.0f} s"
                    )
    finally:
        bokeh_log.setLevel(level)
    if interrupted:
        return
    raise PageServerError(
        f"the plate page's server stopped on its own (is port {port} taken?)"
    )


class _ServerStopFilter(logging.Filter):
    """Drops the one record Bokeh's server logs when it closes an open session, and counts it (m5 §11.5).

    A stop of the server discards its sessions and detaches each connection from its
    session before the socket's own close reaches ``on_close``, which then reads
    ``connection.session``: an ``AssertionError`` that Tornado logs as ``Uncaught
    exception GET /ws`` (``GET /bench/ws`` for the bench, which the server serves
    under its own route) on every Ctrl-C with the page open in a browser, which is
    every Ctrl-C of a session. It is Bokeh's order of work, harmless at that point,
    and a traceback in front of the operator who just stopped the page on purpose.

    The message alone would hide a different failure with the same words, so the
    exception's class is checked too, and the filter is attached only while the
    server stops (``_quiet_session_close``). It does not patch Bokeh and closes no
    socket: both are a vendor's private API and a version's.
    """

    #: The request of a session's socket, under any route of the server (``/ws``, ``/bench/ws``).
    CLOSING_SOCKET = re.compile(r"^Uncaught exception GET (?:/[^\s/]+)*/ws(?: |$)")

    def __init__(self) -> None:
        super().__init__()
        #: How many records it dropped: the sessions the stop closed.
        self.dropped = 0

    def filter(self, record: logging.LogRecord) -> bool:
        # `False` as well as `None`: a caller's `exc_info=False` stays on the record as it is.
        error = record.exc_info[1] if record.exc_info else None
        if isinstance(error, AssertionError) and self.CLOSING_SOCKET.match(
            record.getMessage()
        ):
            self.dropped += 1
            return False
        return True


@contextlib.contextmanager
def _quiet_session_close() -> Iterator[_ServerStopFilter]:
    """``_ServerStopFilter`` on Tornado's application logger for the length of the block, removed after."""
    closing = _ServerStopFilter()
    logger = logging.getLogger("tornado.application")
    logger.addFilter(closing)
    try:
        yield closing
    finally:
        logger.removeFilter(closing)


def _stop_server(thread: Any) -> bool:
    """Stop Panel's server thread within ``SERVER_STOP_WAIT_S``; whether it ended.

    ``StoppableThread.stop`` ends with a join that has no limit, and the server's own
    shutdown waits for the callback in flight and then 5 s, so asking for the stop
    directly holds the console for as long as a slow device read does, and on Windows
    Ctrl-C does not interrupt that wait (FM-83). It is asked from a daemon thread and
    waited for in slices, and Panel 1.9's ``stop`` does not join, so the server
    thread is waited for too.
    """
    stopper = threading.Thread(
        target=thread.stop, name="smc-ui-stop-server", daemon=True
    )
    stopper.start()
    deadline = time.monotonic() + SERVER_STOP_WAIT_S
    # Polled, never joined: a second Ctrl-C in a join would mark the server's thread
    # stopped while it still serves (``_wait_a_slice``), and this would say it stopped.
    while time.monotonic() < deadline:
        if not stopper.is_alive() and not thread.is_alive():
            return True
        _wait_a_slice()
    return not stopper.is_alive() and not thread.is_alive()


def _wait_a_slice() -> None:
    """One slice of ``serve``'s waits: a sleep, never a join of the server's thread (#1083).

    On Python 3.10 to 3.12 a Ctrl-C that interrupts ``Thread.join`` marks a thread that
    is still running as stopped: ``_wait_for_tstate_lock`` handles the interrupt with
    ``if lock.locked(): lock.release(); self._stop()`` (bpo-45274), and the running
    thread's own lock is what makes ``locked()`` true. ``is_alive()`` then says
    ``False``, so ``serve`` never stopped the server, which went on serving and
    ticking its sessions (the page leak guard found it on the py3.10 and py3.11 jobs:
    one test's sessions ticked in the tests after it). A sleep that Ctrl-C interrupts
    leaves the thread alone. Python 3.13 joins through ``_ThreadHandle`` and has no
    such handler. ``is_alive()`` itself takes the lock without waiting, so the window
    left there is a few instructions, not the 100 ms of a join.
    """
    time.sleep(WAIT_SLICE_S)
