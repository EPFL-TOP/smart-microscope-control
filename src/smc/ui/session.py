"""The stand between Connect and Disconnect, with no Panel in sight (m5 §29, ADR-0012).

One ``StandSession`` holds the facade a profile opens, the run document, and the one activity
that goes on the stand: a plugin run, a chain, the recipe, a snap, Live, a drive action,
Connect or Disconnect. The bench (``smc.ui.controller.PlatePage``), the operator's tool and a
notebook that drives a stand are all built on it, so that no page holds stand state of its
own (m5 §29.2 D2). What only a page knows (its plate, its wells, its own refusals) it lends
an activity through ``PageHooks``, passed with the call; ``NO_PAGE`` is a page with no plate.

The session runs a plugin exactly as ``smc run`` does (``load``, ``parse_params``,
``check_ready``, ``run_plugin``), in one daemon worker thread, so every button has its
command-line equivalent. Three rules shape the code:

* **The stop path takes no lock** (FM-70). ``stop()`` reads one attribute, sets
  an event and calls ``Microscope.stop()``; the lock guards the few attributes a
  worker and a status poll both write and is never held across a device call, and
  no hook of a page is called under it (m5 §29.2 D4).
* **No exception is kept** (FM-98). A run's failure becomes one line of text in
  ``outcome`` before the worker ends, so no traceback keeps the facade, and so
  the core, alive after the session is closed.
* **A view's life is not the work's.** The session belongs to the server, never to a
  tab (FM-146): a closed or reloaded browser tab never stops a scan; only STOP, the end
  of the server (``close()``) and the plugin's own end do.

Of ``smc.ui`` it imports ``smc.ui.guide`` (its words) and ``smc.ui.frames`` (its frame)
alone: no Panel, no Bokeh, never ``smc.ui.controller`` nor ``smc.ui.plate_page`` (m5 §29.2
D1). It logs to ``smc.ui.session``, under the logger ``smc.ui`` that ``smc ui`` raises to
INFO.
"""

from __future__ import annotations

import contextlib
import io
import logging
import math
import queue
import re
import threading
import time
import weakref
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from importlib.metadata import EntryPoint
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import (
    TYPE_CHECKING,
    Any,
    Final,
    Literal,
    NamedTuple,
    Protocol,
    cast,
)

import numpy as np
import numpy.typing as npt
import tifffile
import useq
from pydantic import ValidationError

from smc import drive
from smc.drive import DriveResult
from smc.hardware.capabilities import (
    XY,
    Autofocus,
    Camera,
    Channels,
    Condenser,
    LightSource,
    ObjectiveTurret,
    Shutter,
    XYStage,
    ZStage,
)
from smc.hardware.errors import (
    HardwareError,
    MicroscopeBusyError,
    MicroscopeHaltedError,
    MotionStoppedError,
    SafetyRefusedError,
    StopRefusedError,
)
from smc.hardware.microscope import autofocus_known, describe_autofocus
from smc.hardware.profile import Profile, SafetySection
from smc.hardware.roles import Role
from smc.hardware.safety import Safety
from smc.plugins import (
    NoFieldError,
    ParamsError,
    PluginEntry,
    PluginError,
    PluginParams,
    PluginRunError,
    Progress,
    Registry,
    check_ready,
    check_run_doc,
    discover,
    load,
    parse_params,
    run_plugin,
)
from smc.plugins.api import Plugin, ShownFrame
from smc.plugins.camera_calibration.plugin import (
    calibration_dated,
)
from smc.plugins.cells.live import LiveCells, LiveSnapshot
from smc.plugins.cells.plugin import CellsParams
from smc.plugins.cells.propose import CHECKED_FOLDER, FrameProposer
from smc.plugins.cells.store import frame_digest
from smc.plugins.fields_edit.algorithm import added_name, edited_route
from smc.plugins.fields_edit.plugin import (
    EDITS_OF_ANOTHER_CHOICE,
    FieldsEditPlugin,
    edits_belong_to,
    wells_geometry,
)
from smc.plugins.kept import KeptError, read_kept, stand_data_root
from smc.plugins.kept_times import RecipeTimes, keep_times, read_times
from smc.plugins.nis_export.plugin import offset_for
from smc.plugins.objectives import turn_ceiling
from smc.plugins.presets import (
    PresetCheck,
    PresetFile,
)
from smc.plugins.runner import before_the_connection, reachable_checkpoint
from smc.plugins.scan.map_focus import wells_not_scanned
from smc.plugins.scan_plan.plugin import ScanPlanParams
from smc.plugins.slots import (
    CameraCalibration,
    Cell,
    CellsResult,
    FocusMapUse,
    ObjectiveShiftResult,
    PlateResult,
    RoutePosition,
    RouteResult,
    ScanFrame,
    ScanPlanResult,
    ScanResult,
    WellGeometry,
    WellObjectsResult,
    load_cells,
    load_frame,
)
from smc.plugins.slots.plate import (
    PlateOrientation,
)
from smc.plugins.well_objects.plugin import WellObjectsParams
from smc.recipes import (
    PLATE_TO_NIS,
    Ask,
    Connect,
    Engage,
    GoTo,
    ObjectiveCandidate,
    PlacePlate,
    Position,
    Recipe,
    RecipeEnd,
    RecipeFacts,
    Run,
    RunFailure,
    Step,
    Turn,
    action_name,
    ask_after,
    asked_for,
    choose_register_objective,
    lacks,
    lacks_line,
    merge_pairs,
    next_position,
    pending_ask,
    recipe_named,
    timeline_summary,
)
from smc.recipes.plate_to_nis import fields_pairs, wells_left_out
from smc.recipes.plate_to_timelapse import (
    PLACE_LOST,
    PLATE_TO_TIMELAPSE,
    place_is_lost,
    plate_centre_shown,
    question_well,
    timelapse_companion,
)
from smc.recipes.register_objective import NOTHING_KEPT as REGISTER_NOTHING_KEPT
from smc.recipes.shape import CHOICE_ASK
from smc.recipes.times import smc_seconds, wells_answered
from smc.run import (
    AskText,
    CellsCheck,
    CheckedCell,
    FieldEdit,
    FieldEdits,
    Mark,
    MosaicField,
    RecipeEvent,
    RecipeTimeline,
    RunDocument,
    RunDocumentError,
    StageRecord,
    StageStatus,
    WellMosaicRecord,
    append_recipe_event,
    write_cells_check,
    write_field_edits,
    write_marks,
    write_proposed_marks,
    write_stage,
)
from smc.run.document import ReadRecord, RecipeEventKind
from smc.run.files import (
    AtomicWriteError,
    new_token,
    retry_on_permission_error,
    write_atomically,
)
from smc.run.journal import only_a_journal
from smc.run.labels import LabelBook, LabelFrame, LabelLine, Shown
from smc.ui.field_cells import (
    CHOSEN_AGAIN,
    FRAME_OFF_FIELD,
    NO_LIVE_CELLS,
    NOT_YET,
    OFF_FRAME,
    FieldCells,
    cells_line,
    click_change,
)
from smc.ui.field_editor import (
    DRY_RUN_NO_WALK,
    EDITS_WOULD_BE_LOST,
    END_LIVE_FIRST,
    FIELD_ACTIVITY,
    FIELD_CHANGED,
    FRAME_CHANGED,
    NO_FIELD_LEFT,
    NOT_AT_THE_FIELDS,
    NOT_IN_THE_LIST,
    NOT_IN_THE_WELL,
    NOT_REACHED,
    NOT_THERE,
    NOTHING_TO_REDO,
    NOTHING_TO_UNDO,
    OFF_FIELD,
    REACHED_TOLERANCE_UM,
    WALK_LABEL,
    FieldVisit,
)
from smc.ui.frames import Frame
from smc.ui.guide import (
    ASSUMED_LINE_CHARS,
    CALIBRATE_NOT_KNOWN,
    CALIBRATIONS_FOLDER,
    CONDENSER_ACTIVITY,
    COUNT_CELLS_DRY,
    COUNT_CELLS_UNPARSED,
    FOCUS_MAP_NONE,
    MAP_NO_LOCKED_FRAME,
    MAP_NOT_COPIED,
    MARK_PLACED_BEFORE,
    MOSAIC_LISTENER_DROPPED,
    MOSAIC_NO_PLAN,
    NOT_CONNECTED,
    RECIPE_DRY_RUN_END,
    RECIPE_DRY_RUN_END_TIMELAPSE,
    RUN_ALL_LABEL,
    RUN_THE_RECIPE,
    SCAN_CHECKPOINT_KEPT,
    SCAN_HALTED,
    SELECT_WELLS,
    STAND_HALTED,
    TRY_AGAIN,
    CalibrationNumbers,
    GotoAnswer,
    KeptMap,
    calibrate_measured_other,
    calibrate_position_unknown,
    calibration_failed,
    calibration_file,
    calibration_light,
    error_words,
    focus_map_file,
    measured_before,
    offsets_no_objective,
    page_words,
    plan_calibration_other_objective,
    stop_refused_text,
    tool_title,
    turret_position,
    usual_orientation,
)
from smc.ui.journal import (
    BUSY_WORDS,
    SessionJournal,
    Told,
    journalled,
    silence,
    started,
)
from smc.ui.journal import refusal as journal_refusal
from smc.ui.labels import (
    FIELDS_CHECKED_FOLDER,
    LABELS_NOT_SAVED,
    cell_lines,
    field_lines,
    fields_proposal,
    mark_lines,
    objects_proposal,
    on_frame,
    scan_frame,
)
from smc.ui.marks import (
    MAX_MARKS,
    NO_FRAME_HERE,
    TOO_MANY_MARKS,
    adopt_proposals,
    new_mark,
)
from smc.ui.plate_folder import FrameBasis
from smc.ui.well_choice import (
    BAND_NOT_VALID,
    CHOOSE_AGAIN_TITLE,
    MAX_BAND_UM,
    NOT_AT_THE_CHOICE,
)
from smc.ui.well_mosaic import WellMosaics, field_of

if TYPE_CHECKING:
    from types import TracebackType

    from smc.hardware.microscope import Microscope


__all__ = [
    "JOG_WALL_MARGIN_UM",
    "LIVE_FINISH_TIMEOUT_S",
    "LIVE_PERIOD_S",
    "LIVE_RETRY_WAIT_S",
    "LIVE_SNAP_RETRIES",
    "NO_PAGE",
    "PAGE_PARAMS",
    "CalibrationRead",
    "ChainEnd",
    "ChainStatus",
    "CheckItem",
    "EngageAnswer",
    "LiveCount",
    "LoadedPreset",
    "PageHooks",
    "PlanCalibration",
    "RecipeLine",
    "RecipeView",
    "RunClock",
    "ScanEnd",
    "StandSession",
    "StandStatus",
    "assumed_lines",
    "jog_crossing",
]

log = logging.getLogger("smc.ui.session")

#: The strip's name for *Focus {first} again* (m5 §30.13.8 D90), before a document's words.
FOCUS_AGAIN_TITLE: Final = "Focus again"
#: Why *Focus {first} again* started nothing: the recipe is not at another well's question of
#: an ``AskFor`` with a restart (D90), as a second tab or a stale press finds it.
FOCUS_AGAIN_REFUSED: Final = (
    "Focus again: the recipe is not asking for another well's plane now"
)

#: The parameters the page fills itself (``PlatePage.page_params``), so a form
#: does not offer them. ``objective`` of ``plate-registration`` is left unset on
#: purpose: the page registers with the objective in place, which is that
#: parameter's default (m3 §18.3, #340), and the Drive region's select is where the
#: operator turns it. A free-text label here would offer a second way to say it.
PAGE_PARAMS: dict[str, tuple[str, ...]] = {
    "plate-registration": ("plate", "refs", "walls", "objective", "orientation"),
    # The same captured centres as the registration, never its wall touches: the tool
    # images the walls itself (m5 §12.2). Naming `plate` is what gates it on §11.3.
    "plate-walls": ("plate", "refs", "orientation"),
    # The orientation is the *Plate lies* choice's, for every plate tool (m5 §16 D5):
    # no form offers it a second time, and no other plate is filled for these two.
    "plate-finding": ("orientation",),
    "plate-orientation": ("orientation",),
    "scan-plan": ("wells",),
}

#: The checklist, in the order of the stages of m3 §2.2; the second item says
#: whether a workflow can do without the slot.
_CHECKLIST: tuple[tuple[str, bool], ...] = (
    ("camera-calibration", True),
    ("plate", False),
    ("timings", True),
    ("scan-plan", False),
    ("scan", False),
    ("cells", False),
    ("density", False),
    ("route", False),
    ("report", False),
    ("nis-export", False),
)

#: A result card shows this many values, each at most this many characters long.
_CARD_LINES = 8

_CARD_CHARS = 80

#: A card shows this many of a tool's ``assumed`` lines, then ``… <n> more`` as the last
#: entry. It is its own bound and not ``_CARD_LINES``: ``scan-plan``'s longest list is 11
#: (the frame's line, the camera basis's three, the timings' five and the estimate's two,
#: m3 §7.4 D5), and 8 cut the two ``estimate:`` lines, the caveat on the figure the Wells
#: screen shows, behind a count. The bound holds one above the longest list a built-in
#: writes, and still holds for 2000 (FM-140, FM-205; m5 §17.12.12 D41). A test builds the
#: longest list and asserts none of it is cut.
_CARD_ASSUMED_LINES = 12

#: An assumption and an error are diagnoses whose end often says what to do: they are
#: cut later than a value (more than twice the longest assumption a plugin writes).
_CARD_TEXT_CHARS = 600

#: The strip says a finished run's first assumption, cut here: a pointer to the card, which
#: holds every line at ``_CARD_TEXT_CHARS`` (m5 §8.8.2).
_STRIP_ASSUMED_CHARS = ASSUMED_LINE_CHARS

#: How long ``close`` waits for a stopped run to end, in seconds.
_CLOSE_WAIT_S = 10.0

#: How long ``close`` waits for the journal's queued lines, in seconds (m5 §44 D3).
_JOURNAL_CLOSE_WAIT_S = 1.0

#: How long a Disconnect or ``release()`` waits for the reads in flight before it
#: unloads, in seconds: as long as a slow device read, and a hung one is not waited
#: on for ever (FM-15, m5 §7.2). Polled every ``_READS_POLL_S``.
_READS_WAIT_S = 5.0

_READS_POLL_S = 0.01

#: How long a stand read that runs off the loop may go unanswered while an activity
#: goes before ``status()`` says so in ``problems``, in seconds (m3 §15.4 D5). Far
#: above a snap (166 to 198 ms measured at the Ti2-E) and the exposures M3 uses; a
#: strip that stays still without a word would hide a device that stopped answering.
_STAND_READ_LATE_S = 10.0

#: How long ``release()`` waits for a connect that ``close()`` gave up on, in
#: seconds. 10 (``close``) + 10 (the server's stop) + 8 is 28 s, inside the service's
#: ``AppStopMethodConsole 30000`` (``docs/ui/service.md``).
_RELEASE_WAIT_S = 8.0

#: A wait on the worker is made of slices this long (FM-83: Windows does not deliver
#: Ctrl-C during one long wait on a thread).
_WAIT_SLICE_S = 0.1

#: The register turn's why in a dry run (m5 §28.12 D34): it turns no turret and measures
#: nothing, so the plate is registered at the map objective.
REGISTER_DRY_RUN_WHY = "a dry run registers at the map's objective: it turns no turret"

#: The register turn's why when the rule's choice is a label the first ask did not name: the
#: operator's answer to that ask confirms every turn (m5 §28.12 D31, FM-14), and the choice
#: depends on the plate, which may be chosen or changed after the ask was posted (the
#: adversarial review of #846). The map objective is always named there.
REGISTER_NOT_ASKED_WHY = (
    "the map's objective: {label} ({why}) is not among the turns the first ask named; a "
    "new run document asks again"
)

#: How far after this PC's clock a kept calibration may be dated before the recipe's choice
#: refuses it: ``camera-calibration``'s own tolerance (``_FUTURE_TOLERANCE_S``, 60 s), so that
#: the choice and ``from_kept`` agree (m5 §28.12 D28).
_KEPT_FUTURE_TOLERANCE_DAYS = 60.0 / 86400.0

#: A live view takes a frame at most once in this many seconds: the cap is a period,
#: so a camera slower than 10 frames a second runs at its own rate (m5 §5.1).
LIVE_PERIOD_S = 0.1

#: A snap that fails with a device fault is tried again this many times in a row before live
#: ends with its error (m5 §5.1, #843): at the Ti2-E the lamp's error -9 ended live five times
#: in two minutes and the next snap worked. **Assumed**, not measured: the log lines of the
#: next live at the stand say whether three cover its faults. A scan's own figure is
#: ``max_failed_in_row``. A good frame starts the count again.
LIVE_SNAP_RETRIES = 3

#: How long live waits, on its event, before it tries a failed snap again (m5 §5.1, #843);
#: STOP and End live end the wait at once. **Assumed**: the faults came back to back for two
#: minutes and then not for twenty-five, and nothing says how long one lasts.
LIVE_RETRY_WAIT_S = 0.5

#: How long a counting scan waits, after the scan's stage, for the frames still waiting to
#: be detected (m5 §27.2 D3), **chosen**: the backlog holds at most 64 Prime 95B frames, 54 s
#: on the Ti2-E's CPU (§27.1), and the bound also covers a served call held longer than its
#: own timeout until #711 gives it a deadline. A frame it cuts off is detected by ``cells``,
#: so it costs no cell. A module attribute read at each call, so that a test sets its own.
LIVE_FINISH_TIMEOUT_S = 120.0

#: What ``stop`` says when the stand took the stop: the one wording that may be told
#: as "stopped" (FM-117).
_STOP_ACCEPTED = f"stopped: {STAND_HALTED}"

#: The name of the drive action that switches the autofocus on: an activity of its own, or
#: handed to the live worker, which drops it when live ends first (m5 §6.3).
ENGAGE_ACTIVITY: Final = "autofocus engage"

#: How long STOP waits, after it has sent its stops, for the closes of the shutters a snap
#: may open, in seconds (m4 §14.3 D6, #1013). **Chosen**: the Colibri switches its LEDs off
#: one by one at about 0.2 s each and the TL shutter takes 0.15 s, so 3 s holds every close
#: that is not stuck behind a snap's open (10 s for an LED until #969), and stays under the
#: 5 s a Disconnect waits for the reads in flight (``_READS_WAIT_S``). A close that has not
#: returned goes on and is named in the note. A module attribute read at each call, so that
#: a test sets its own.
_GATE_CLOSE_WAIT_S = 3.0

#: How far inside one well a jog must start and end for PFS to stay on, in µm.
#: Chosen (m5 §6.6 D1): the holder's estimate can be a few hundred µm off, and the
#: map draws a registered plate at its registration's positions, not shifted to the
#: objective in use; a jog that ends this close to a wall switches PFS off a step early.
JOG_WALL_MARGIN_UM = 500.0

#: How far XY may read, after a drive to a mark that did not end ``done``, from where it read
#: before it, for the stage to count as not moved, in µm (timelapse §4.7 D79). **Assumed**: a
#: real stage's jitter at rest is not measured.
XY_UNMOVED_UM: Final = 1.0


@dataclass(frozen=True, slots=True)
class CheckItem:
    """One slot of the run document: ``reason`` is ``RunDocument.unusable``'s words for it."""

    slot: str
    optional: bool
    state: Literal["ok", "not run", "unusable"]
    reason: str | None


@dataclass(frozen=True, slots=True)
class ScanEnd:
    """How the latest ``scan`` ended when it did not end ``done``, for the Scan screen (m5 §17.12 D17, §17.12.4).

    ``kind`` is ``stopped`` when the record is ``stopped``, or when STOP was pressed during
    that scan on this page: a STOP that lands in a move ends the record ``failed`` (FM-64), and
    the words follow what the operator did. ``done`` and ``total`` are the last progress this
    page kept of that scan, ``None`` when it kept none (the page was opened after it, or another
    run of ``scan`` started since); both count the plan's fields, a continued scan's too
    (``PlatePage._counted_over``). ``text`` is the record's ``error`` as written (``<Type>:
    <message>``; the guide says the message). ``resumable`` is whether ``reachable_checkpoint``
    finds the record's checkpoint: *Continue the scan* is offered only then. ``map_focus`` is
    whether that record's own ``params`` say ``cell_focus=map`` (a stopped scan's record holds
    its ``params`` from the start, ``runner.py``): a resume keeps such a scan's starting focus
    and a fresh run takes the operator's new one, which the two actions' note says (m5 §25 D4).
    """

    kind: Literal["stopped", "failed"]
    done: int | None
    total: int | None
    text: str
    resumable: bool
    map_focus: bool = False


@dataclass(frozen=True, slots=True)
class CalibrationRead:
    """One line of the block's field, read: the document the typed path names (m5 §18.3).

    ``path`` is as typed, never resolved (FM-24, FM-50). ``objective`` and ``measured`` are the
    document's camera calibration's (``calibration_dated``: the objective it was done with and
    the time of the measurement to the second, through any chain of reuses, or ``at an unknown
    time``); ``reused`` is the time of the copy when a reuse made the document, ``None`` for a
    measurement (#735); ``problem`` is why the
    document cannot be used, in the tool's words, and then ``objective`` is ``None`` and
    ``measured`` is empty. ``notes`` are the calibration's own ``assumed`` lines, each on one
    line and cut at the card's bound, at most the card's count (m5 §18.6 D15); a read that
    has a ``problem`` has none. ``image_shape_px`` is the frame the calibration was measured in,
    ``(height, width)`` as the tool keeps it (m5 §18.6 D24, #617): ``scan-plan`` refuses a
    document of another frame, and the click compares it with the camera's. ``None`` for a read
    that has a ``problem`` and for one built without it. ``numbers`` are the calibration's pixel
    size, rotation, mirror, residual and probe step, for the Stand screen's pane (m5 §23.2 D4):
    ``None`` under the same conditions as ``image_shape_px``.
    """

    path: str
    objective: str | None
    measured: str
    problem: str | None
    notes: tuple[str, ...] = ()
    image_shape_px: tuple[int, int] | None = None
    numbers: CalibrationNumbers | None = None
    reused: str | None = None


@dataclass(frozen=True, slots=True)
class LoadedPreset:
    """The preset the page was given, what of it applied and what did not (m5 §10.5).

    ``check`` is the preset checked against this stand and run document, whose
    ``params`` are the pairs that apply; ``fields`` are those pairs split at their
    first ``=``, per tool, for the view to put in its fields. ``selection`` is the
    selection the load set, ``None`` when it set none. ``mismatches`` are the
    check's lines and then the page's own: every one a note, never a refusal.
    """

    file: PresetFile
    check: PresetCheck
    fields: dict[str, dict[str, str]]
    selection: tuple[str, ...] | None
    mismatches: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Suggestion:
    """A profile's ``[suggest.<plugin>]`` that passed the registry's check: pairs and why."""

    pairs: tuple[tuple[str, str], ...]
    why: str


class EngageAnswer(NamedTuple):
    """How the latest autofocus engage asked of the page ended (#1134).

    The strip says it as words only, and the operator's tool draws no strip outcome on the
    focus screen, so a lock that did not come would be shown nowhere (FM-311). ``number``
    rises by one for each engage, so that a view tells the answer to its own press from an
    older one. ``reached`` is the layer's ``DriveResult.reached``: ``False`` for a lock that
    did not come, and also for one refused before it started, raising or dropped, since none
    of those locked. A decision reads it, never ``text`` (FM-155). ``text`` is the words for
    the operator, kept as text only (FM-98).
    """

    number: int
    reached: bool
    text: str


class _Handed(NamedTuple):
    """A drive action handed to the live worker, waiting for the next turn of its loop (m5 §6.3).

    ``run`` returns the outcome text and never raises an ``Exception``. ``switch_off``
    is ``True`` for the two switch-offs, ``light off`` and ``autofocus disengage``:
    the one kind of action that is still run when live ends, because the facade
    never refuses it, also halted, and it sends no move (#295). ``told`` is the
    journal's line of the press, ``None`` when nothing is recorded (m5 §44 D2).
    """

    name: str
    run: Callable[[], str]
    switch_off: bool
    told: Told | None = None


class _Prepared(NamedTuple):
    """A tool that passed ``run``'s checks: the plugin as loaded and its parsed parameters (m5 §17.11.2).

    ``planned`` is the field count of the plan a resumed ``scan`` reads, ``None`` for any other
    call: what its reports are counted up to (``PlatePage._counted_over``).
    """

    entry: PluginEntry
    parsed: PluginParams
    planned: int | None = None


class _Counting(NamedTuple):
    """What a counting scan was given at the click (m5 §27.2 D2): the cells parameters, their pairs and the plan."""

    params: CellsParams
    pairs: tuple[str, ...]
    plan: ScanPlanResult


class _Restored(NamedTuple):
    """The mosaics ``StandSession.mosaics`` read back from a run document's records, and what they were read from (m5 §30.11 D48).

    ``stamp`` is the file's ``(mtime_ns, size)``: a tick that finds it unchanged reads nothing.
    ``key`` is the records' ``(well, made_utc)``: a document that changed in other ways (a stamp
    of the timeline) keeps the pictures already read. ``builder`` is ``None`` when the document
    holds no mosaic, which is cached as well.
    """

    path: Path
    stamp: tuple[int, int]
    key: tuple[tuple[str, datetime], ...]
    builder: WellMosaics | None


class _Ended(NamedTuple):
    """How a plugin's run ended: its outcome text and its record's kind, for a chain to tell (m5 §17.11.2).

    ``status`` is ``done`` (the record ended ``done``), ``stopped`` (the run was
    stopped: its record is ``stopped``) or ``failed`` (the run raised, or its record
    could not be written). A single run only says ``outcome``. ``stopped_by_stop`` is
    true when STOP was pressed during the run and a move it stopped ended it ``failed``
    (FM-64: the record stays ``failed``, the words say stopped). ``detail`` is the
    one line of a ``stopped`` or ``failed`` end **without the tool's title**, for the
    Plate row that a *Go to* was sent from (m5 §17.12 D20). ``assumed`` are the card's
    ``assumed`` lines of a record that ended ``done``, ``()`` for any other end: a chain
    copies them into its ``ChainEnd`` (m5 §17.12.11 D32). ``failure`` is the kind of the
    exception that ended a ``failed`` run, for a recipe's words (m5 §30.14 D111): ``None``
    for any other end.
    """

    outcome: str
    status: Literal["done", "stopped", "failed"]
    stopped_by_stop: bool = False
    detail: str = ""
    assumed: tuple[str, ...] = ()
    failure: RunFailure | None = None


def _run_failure(error: BaseException) -> RunFailure | None:
    """What kind of failure ``error`` is, for the facts a recipe's words read (m5 §30.14 D111).

    ``NoFieldError`` first, since it is a ``PluginRunError`` too. Anything that is no refusal of
    the plugin's own (a halt, a camera or turret exception, an error in the code, a record
    that could not be written) says nothing: unknown beats guessed. Only the type is read, so
    nothing of the exception is kept (FM-98).
    """
    if isinstance(error, NoFieldError):
        return "no-field"
    if isinstance(error, PluginRunError):
        return "plugin-refusal"
    return None


def _judged(
    ended: _Ended | None, before: _Ended | None, outcome: str
) -> Literal["done", "stopped", "failed"] | None:
    """How the activity whose outcome is ``outcome`` ended, for the journal (m5 §44 D2).

    ``None`` for one that judges nothing (a drive, Live, Connect, a recipe's ask): no run
    ended during it (``ended`` is the run before, ``before``), or its words are not the run's.
    """
    if ended is None or ended is before or not outcome.startswith(ended.outcome):
        return None
    return "stopped" if ended.stopped_by_stop else ended.status


class _LatestShown:
    """The newest frame a plugin's run handed the page, in one slot (m3 §25.5).

    ``put`` is what ``run_plugin`` receives as ``on_frame``: a bound method of
    this holder and never of ``PlatePage``, so the plugin's context holds no
    reference to the page nor to the stand (FM-92). It runs on the worker, for
    every frame, so it copies nothing and logs nothing but the first frame it
    drops (FM-62, FM-178): the copy is made when a session's tick takes the
    frame, or once at the run's end, never on the scan's thread per field. The
    newest frame wins: one the page has not drawn when the next one comes is
    never drawn, and none is queued.

    The holder has its own lock, never held while ``PlatePage._lock`` is taken:
    ``frame()`` holds ``_lock`` and then this one, ``put`` takes only this one.
    """

    __slots__ = ("_dropped", "_guard", "_slot")

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._slot: ShownFrame | None = None
        self._dropped = False

    def put(self, shown: ShownFrame) -> None:
        """Keep ``shown`` in place of the slot's frame, or drop a frame the page cannot show.

        The page shows 2-D ``uint8`` or ``uint16`` frames, the test of
        ``_take_frame``; any other is dropped, and the first one dropped since the
        last ``clear()`` is logged once at WARNING. An empty frame is dropped too:
        its minimum, taken on the server's loop, would raise at every tick. It
        never raises: the runner drops a callback that does, and the rest of the
        run would show no frame.
        """
        image = shown.image
        if (
            isinstance(image, np.ndarray)
            and image.ndim == 2
            and image.dtype.kind == "u"
            and image.dtype.itemsize <= 2
            and image.size > 0
        ):
            with self._guard:
                self._slot = shown
            return
        if self.first_drop():
            log.warning(
                "%s handed a %s frame of shape %s; the page shows 2-D uint8 or "
                "uint16 frames",
                shown.plugin,
                str(getattr(image, "dtype", type(image).__name__)),
                str(getattr(image, "shape", "unknown")),
            )

    def first_drop(self) -> bool:
        """Whether a frame dropped now is the first since the last ``clear()``: the one to log."""
        with self._guard:
            first, self._dropped = not self._dropped, True
        return first

    def take(self) -> ShownFrame | None:
        """The slot's frame, ``None`` when it is empty; the slot is emptied."""
        with self._guard:
            shown, self._slot = self._slot, None
        return shown

    def clear(self) -> None:
        """Empty the slot and log the next frame dropped again: a new activity begins."""
        with self._guard:
            self._slot = None
            self._dropped = False


class _FrameListeners:
    """Two or more ``on_frame`` callables behind one, so that one that fails does not drop the others (m5 §27.2 D6).

    The runner drops an ``on_frame`` that raises for the rest of the run (m3 §25 D3): with
    the page's frame holder and a counting worker behind one callable, a bug of either would
    cost the other every frame. ``put`` calls each in its own ``try``; one that raises an
    ``Exception`` is dropped for the rest of this run and logged once at WARNING by its text,
    never the exception (FM-98), and the others go on. It holds bound methods of the holder
    and of the worker and never of the page, so the plugin's context reaches no stand
    (FM-92). It runs on the scan's thread and takes no lock: the list is replaced, not
    edited, when one is dropped. ``dropped`` keeps the ones it dropped, for a caller that must
    say so at the end of the run (the well mosaic's: a half-fed well, #960).
    """

    __slots__ = ("_dropped", "_listeners")

    def __init__(self, *listeners: Callable[[ShownFrame], None]) -> None:
        self._listeners: tuple[Callable[[ShownFrame], None], ...] = listeners
        self._dropped: tuple[Callable[[ShownFrame], None], ...] = ()

    @property
    def dropped(self) -> tuple[Callable[[ShownFrame], None], ...]:
        """The listeners dropped so far in this run; a bound method compares equal to a fresh one, so ask with ``in``."""
        return self._dropped

    def put(self, shown: ShownFrame) -> None:
        """Hand ``shown`` to every listener still kept; never raises."""
        for listener in self._listeners:
            try:
                listener(shown)
            except Exception as exc:
                self._listeners = tuple(
                    kept for kept in self._listeners if kept is not listener
                )
                self._dropped = (*self._dropped, listener)
                log.warning(
                    "a frame listener failed (%s: %s); it gets no more frames in this run",
                    type(exc).__name__,
                    _one_line(exc),
                )


def _frame_of(shown: ShownFrame, number: int) -> Frame:
    """The page's ``Frame`` of a plugin's frame: a read-only copy, and only what was read.

    The copy is the page's own, as ``_take_frame`` keeps a snap's: the plugin no
    longer writes to its array, but the page keeps the frame for as long as a
    session draws it. It is made in the native byte order of its width, which
    ``display_image`` reads. The page read neither the camera's bit depth nor its
    exposure nor the pixel size: ``0``, ``None`` and ``0.0``, never guessed (m3
    §25.5). The position and the time are the plugin's.
    """
    source = shown.image
    kept = np.array(source, dtype=np.uint8 if source.dtype.itemsize == 1 else np.uint16)
    kept.flags.writeable = False
    height, width = kept.shape
    name = f"{shown.plugin} {shown.label}" if shown.label else shown.plugin
    return Frame(
        number=number,
        image=cast("npt.NDArray[np.uint8] | npt.NDArray[np.uint16]", kept),
        bit_depth=0,
        exposure_ms=None,
        pixel_size_um=0.0,
        xy_um=shown.xy_um,
        taken_utc=shown.taken_utc,
        summary=(
            f"{name}: {height}x{width} {kept.dtype}, min {int(kept.min())}, "
            f"max {int(kept.max())}"
        ),
    )


@dataclass(frozen=True, slots=True)
class RunClock:
    """How long the latest activity has run, and its progress reports as they came (m5 §17.10.2).

    A ``Progress`` carries no time, and the Scan screen's *Left* needs one: the controller
    stamps each report when the worker makes it, never when a tick drains it (the tick is
    one second coarse). ``elapsed_s`` is since the activity started, fixed when it ended.
    ``first`` and ``last`` are ``(seconds since the start, done)`` of the first and the
    latest report, ``None`` before any.
    """

    elapsed_s: float
    first: tuple[float, int] | None
    last: tuple[float, int] | None


@dataclass(frozen=True, slots=True)
class ChainEnd:
    """How one tool of a chain ended (m5 §17.11.2).

    ``how`` is ``done`` (its record ended ``done``), ``failed`` (the run raised: its record
    is ``failed``), ``stopped`` (its record is ``stopped``) or ``refused`` (the checks of
    ``run`` said no, and nothing was written). ``outcome`` is the text a single run of that
    tool would have left. ``assumed`` are the card's ``assumed`` lines of a tool that ended
    ``done`` (flat, bounded, plain text) and ``()`` for any other end: the chain's strip and
    line say the first one, as a single run's strip does (m5 §17.12.11 D32, FM-165).
    """

    plugin: str
    how: Literal["done", "failed", "stopped", "refused"]
    outcome: str
    assumed: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ChainStatus:
    """The chain *Run all that are left* runs, as every session sees it (m5 §17.11.2).

    ``plugins`` are the tools it runs, in order; ``ended`` is how each of the first ones
    ended; ``current`` is the tool going, or the one about to start between two, and
    ``None`` once the chain ended. ``label`` is the name of the button that started it
    (``RUN_ALL_LABEL``, or *Measure the time*'s): it opens every outcome of the chain and
    names the screen that draws the chain's line, so that a second tab draws the same
    (m5 §17.12.11 D31, FM-151).
    """

    plugins: tuple[str, ...]
    ended: tuple[ChainEnd, ...]
    current: str | None
    label: str = RUN_ALL_LABEL


@dataclass(frozen=True, slots=True)
class LiveCount:
    """The latest counting worker of the page, as a tick reads it (m5 §27.2 D5)."""

    generation: int  # 1 for the page's first counting scan, then one more for each
    started_utc: datetime
    scanning: bool  # the scan's stage has not ended yet
    snapshot: LiveSnapshot


@dataclass(frozen=True, slots=True)
class _LiveWorker:
    """The page's latest counting worker, kept under ``_lock`` and replaced whole (m5 §27.2 D5).

    The page keeps it after its activity, so that its counts stay under the scan; a later run
    of ``scan`` replaces or drops it, and so does *Refresh*. ``snapshot()`` is never called
    with the page's lock held (FM-70): a reader takes this holder under the lock and asks the
    worker after it.
    """

    live: LiveCells
    generation: int
    started_utc: datetime
    scanning: bool
    attempt: str | None = (
        None  # the scan record's attempt it counted, once the scan ended
    )


@dataclass(frozen=True, slots=True)
class RecipeLine:
    """Where the recipe stands, as the line under *Run the recipe* says it (m5 §28.3).

    ``step`` is 1-based, out of ``steps``; ``title`` is the step's title and ``text`` the
    whole line the bench draws; ``asking`` is true while the recipe waits for the operator.
    Replaced whole at each event of the timeline and kept after the activity ends, so that
    every tab draws the same (FM-151).
    """

    recipe: str
    step: int  # 1-based
    steps: int
    title: str
    text: str  # what the line under the button says
    asking: bool


@dataclass(frozen=True, slots=True)
class StandStatus:
    """The run read now, and the stand read now, or during an activity the latest stand read (m3 §15.4).

    ``stand`` is the profile's ``microscope.name``. ``xy_um`` to ``halted`` are
    ``Microscope.state()``'s; during an activity they are the latest read's, about
    a second old, and unknown (``None``, ``?``) before the first; ``stop_refused`` are the roles the profile declares
    refuse their stop, so that the page can say that STOP does not stop a move in
    flight on this stand (FM-117). With ``connected`` false the page holds no
    stand, and every read of it is unknown (``None``, ``?``), never a fault.
    ``goto`` is what the last drive to a well came to, for every tab, whoever started
    it (m3 §5.5 D7): a refusal, what it is going to, then the ``goto-well`` run's
    outcome; ``""`` before any, and after *Refresh*. ``clock`` is the latest activity's
    ``RunClock`` (m5 §17.10.2), ``None`` before any and while only Live has run: Live keeps
    no clock. ``chain`` is the latest *Run all that are left* (m5 §17.11.2), kept after its
    end until another activity starts, and ``None`` before any chain and while a later
    activity goes. ``goto_answer`` is what the same drive came to as the Plate row it was
    sent from says it (m5 §17.12.3): the well, and going, at, refused or failed; ``goto``
    stays the drive bar's line. ``stop_segments_um`` are the ``(role, segment)`` pairs of the
    refused roles whose moves the profile cuts into segments (``max_segment_um``,
    ``max_z_segment_um``): such a move ends at the end of its current segment, so the strip
    does not say it runs to its target (m2 §11.12, #514). ``autofocus_locked`` is whether the
    autofocus reads locked, from the same read as ``autofocus``: ``None`` with the stand closed,
    without an autofocus, when a read it needs failed and while the autofocus is on and not
    locked (PFS searching: the scan refuses it, so no note advises a lock then), ``False`` for
    off only (m5 §20 D1, as amended by the owner's decision on #546). It is ``None`` too for an
    autofocus that cannot engage (DF2 holds focus one shot at a time: there is no lock to keep
    or to take again, so no note speaks of one, m4 §11.9). A decision (a note that
    says how to lock again) reads it and never the words of ``autofocus`` (FM-155).
    ``auto_shutter`` is whether the core opens the shutter around each exposure, read in the same
    pass as ``light_on`` **only when the light reads off** (``None`` otherwise, and with no shutter
    or a read that failed): a light that reads off at rest says nothing of the frame while the
    core's auto-shutter opens it for the snap, so a calibration does not wait for it
    (``calibration_light``, m5 §18.6 D20 as amended by the review of #557).
    ``live`` is the page's latest counting worker as read now (m5 §27.2 D5), ``None`` before
    any, after a plain run of ``scan`` and after *Refresh*; ``live_off`` is why the latest run of
    ``scan`` counted nothing (a dry run, cells settings that do not parse), ``""`` when it
    counted or before any. ``recipe`` is where the recipe stands (m5 §28.3), ``None`` until this
    process's first *Run the recipe*, and kept after its activity ends. ``condenser`` is the
    condenser's position label from the same read as the objective (m5 §31 D1): ``None`` with the
    stand closed, without a condenser, and when its read failed (the failure is a line of
    ``problems``); an empty label is a label, not ``None`` (FM-125). ``z_in_doubt`` is whether
    the focus drive says that the frame of its Z is in doubt (timelapse §4.9 D83): ``False``
    with the stand closed and on a stand that declares no frame. It is read when the stand is
    taken and again only while it is in doubt, so it is what the page **says**; what decides a
    move reads the frame itself (``RecipeFacts.z_in_doubt``, the layer's guard).
    """

    stand: str
    dry_run: bool
    running: str | None
    progress: Progress | None
    outcome: str | None
    stop_note: str | None
    xy_um: tuple[float, float] | None
    z_um: float | None
    objective: str | None
    autofocus: str
    light_on: bool | None
    moving: tuple[str, ...]
    halted: bool
    stop_refused: tuple[str, ...]
    problems: tuple[str, ...]
    connected: bool = True
    goto: str = ""
    clock: RunClock | None = None
    chain: ChainStatus | None = None
    goto_answer: GotoAnswer | None = None
    stop_segments_um: tuple[tuple[str, float], ...] = ()
    autofocus_locked: bool | None = None
    auto_shutter: bool | None = None
    live: LiveCount | None = None
    live_off: str = ""
    recipe: RecipeLine | None = None
    condenser: str | None = None
    z_in_doubt: bool = False


def _stop_segments_um(safety: SafetySection) -> tuple[tuple[str, float], ...]:
    """``(role, segment_um)`` for each role the profile says refuses its stop **and** cuts its moves; the profile's order.

    The profile's loader already refuses a segment key without the declaration (m2 §11.12
    D1), and the filter here is the same rule read again: a key on a role that does not
    refuse is no stop to speak of, so the strip never names it.
    """
    caps = {Role.xy_stage: safety.max_segment_um, Role.focus: safety.max_z_segment_um}
    cut: list[tuple[str, float]] = []
    for role in safety.stop_refused_by:
        segment_um = caps.get(role)
        if segment_um is not None:
            cut.append((role.value, segment_um))
    return tuple(cut)


@dataclass(frozen=True, slots=True)
class _StandRead:
    """One read of the stand: the fields of ``StandStatus`` that come from a device (m3 §15.4 D2).

    ``began_s`` is ``time.monotonic()`` before the read's first device call, so
    that of two reads the one that began later is the newer, whichever ended
    last (D3). ``connected`` false is the closed stand's read: every field
    unknown, a fact and not a fault.
    """

    began_s: float
    connected: bool
    xy_um: tuple[float, float] | None
    z_um: float | None
    objective: str | None
    autofocus: str
    light_on: bool | None
    moving: tuple[str, ...]
    halted: bool
    problems: tuple[str, ...]
    autofocus_locked: bool | None = None
    auto_shutter: bool | None = None
    condenser: str | None = None
    z_in_doubt: bool = False


def _z_in_doubt(microscope: Microscope) -> bool:
    """Whether the frame of the stand's Z is in doubt, read now; a frame that cannot be read is (FM-19)."""
    frame = microscope.z_frame()
    return frame is not None and not frame.absolute


def jog_crossing(
    geometries: Sequence[WellGeometry],
    placed: bool,
    start_um: tuple[float, float],
    target_um: tuple[float, float],
) -> str | None:
    """Why a jog from ``start_um`` to ``target_um`` may cross a well's wall; ``None``: it stays inside one (m5 §6.6 D1).

    PFS locked in one well follows its reference over the wall into the next,
    whose plane can lie 104 µm away at the 40x (F11), so the page switches it off
    before a jog that may leave the well. A jog stays inside one well when the map
    places the plate and both ends lie ``JOG_WALL_MARGIN_UM`` or more inside the
    same well. A well shrunk by the margin is convex and the pad jogs along one
    axis at a time, so such a jog never leaves the well on its way. Unknown counts
    as crossing (FM-19): a map that does not place the plate, or a start on the
    plastic or too near a wall.
    """
    if not placed:
        return "the map does not place the plate"
    well = next(
        (g for g in geometries if g.contains(*start_um, margin_um=JOG_WALL_MARGIN_UM)),
        None,
    )
    if well is None:
        return f"it does not start {JOG_WALL_MARGIN_UM:.0f} µm inside a well"
    if not well.contains(*target_um, margin_um=JOG_WALL_MARGIN_UM):
        return f"it leaves {well.well}"
    return None


def _one_line(error: BaseException) -> str:
    """The message of ``error`` on one line, in the page's words; an error whose message cannot be built says nothing.

    Every line the page builds from an error goes through here (Connect's through
    ``_keeping_lines``), so the layer's advice to a program (``call resume()``) is said
    once as *press Resume* (``page_words``, FM-254).
    """
    try:
        return page_words(" ".join(str(error).split()))
    except (
        Exception
    ):  # a message that cannot be printed is not worth losing the outcome
        return ""


def _keeping_lines(error: BaseException) -> str:
    """As ``_one_line``, with the message's line breaks kept: for the outcome of a Connect that failed (#1102).

    A stuck MTB's diagnosis ends on PowerShell commands that are pasted as they are into the
    stand's PC, and joined into one line they run nothing. The page's panes are
    ``pre-wrap``, so the breaks are drawn and copied as they are. A line keeps its own spaces
    (a command's, an indented one's); only its trailing blanks go, and any line ending is one
    newline, as the CLI prints the same error.
    """
    try:
        lines = str(error).strip().splitlines()
        return page_words("\n".join(line.rstrip() for line in lines))
    except Exception:  # as in ``_one_line``
        return ""


def _gate_shutter_sentences(microscope: Microscope) -> tuple[list[str], bool]:
    """What STOP says of its closes of the shutters a snap may open (m4 §14.3 D6), and whether every one closed; never raises an ``Exception`` (FM-117).

    The sentences are ``Closed: <names>.`` and, per shutter that did not close,
    ``<name> did not close (<cause>): the light may still be on.``; none when no
    shutter is there to close. The close is the facade's own
    (``close_gate_shutters``: a safe call per device, no microscope lock, FM-70)
    and an unexpected failure of it becomes a clause, kept as text and not as an
    exception in a local (FM-98): STOP has already sent its stops. The flag is
    false when a shutter did not close or the closes themselves failed, for the
    line that says so in the log when the note was out before them.
    """
    try:
        result = microscope.close_gate_shutters()
        sentences = [f"Closed: {', '.join(result.closed)}."] if result.closed else []
        sentences += [
            f"{name} did not close ({page_words(' '.join(cause.split()))}): "
            f"the light may still be on."
            for name, cause in result.failed
        ]
        all_closed = not result.failed
    except Exception as exc:
        sentences = [
            f"the shutters a snap may open could not be closed: {_one_line(exc)}."
        ]
        all_closed = False
    return sentences, all_closed


def _note_with(note: str, sentences: Sequence[str]) -> str:
    """``note``, then ``sentences``, joined by ``. `` or, when it already ends with a full stop, by a space; the note as it came with none."""
    if not sentences:
        return note
    return f"{note}{' ' if note.endswith('.') else '. '}{' '.join(sentences)}"


def _still_waiting_sentence(microscope: Microscope) -> str:
    """STOP's sentence for closes that have not returned when its bound ran out (m4 §14.3 D6); never raises an ``Exception``.

    The names are built now, after the bound and never before a close was sent
    (§14.2 D2), from the core's lists, which take no device lock. A list that
    cannot be read, or that is empty, leaves ``the shutters a snap may open``.
    """
    try:
        names = ", ".join(microscope.gate_shutter_names())
    except Exception:  # the sentence is worth more than the names in it
        names = ""
    return (
        f"closing {names or 'the shutters a snap may open'} is still waiting "
        f"(a shutter's open has not returned): the light may still be on."
    )


class _GateShuttersClosing:
    """STOP's closes of the shutters a snap may open, on a daemon thread beside its stops (m4 §14.3 D6, the fix round of #1013).

    A close waits for a Python shutter's own device lock, which a snap's open
    holds for as long as it lasts (5.5 s measured for a 3 s open on ``FakeMTB``;
    the Colibri's is 10 s until #969, and for good if an MTB call never returns,
    #967). Sent after ``Microscope.stop()`` on the page's loop, such a close held
    the loop and the note for that time, and a console blocked on the stop's own
    last line (``microscope: halted``) kept both shutters open. So the closes
    start **before** the stops, on a thread of their own that takes no microscope
    lock (FM-70) and keeps every ``Exception`` as a sentence (FM-98), and STOP
    waits for them, after its stops, for no longer than ``_GATE_CLOSE_WAIT_S``
    (``sentences``). The thread is a daemon and is never stopped: a close that has
    not returned goes on, and says how it ended in the log once it has, since the
    note is already out (it may then close a core that a Disconnect has since
    unloaded, which is a failure logged, never raised).
    """

    def __init__(self, microscope: Microscope) -> None:
        self._microscope = microscope
        self._lock = threading.Lock()
        #: Set once the closes have ended, whatever they found.
        self._ended = threading.Event()
        #: What the closes said, ``None`` until they ended; under ``_lock``.
        self._sentences: list[str] | None = None
        #: The note went out without them; under ``_lock``.
        self._abandoned = False
        #: The thread the closes run on; ``None`` until ``start``, and again when
        #: the interpreter refused one.
        self._thread: threading.Thread | None = None
        #: Why the interpreter refused a thread, as text; ``None`` when it did not.
        self._refused: str | None = None

    def start(self) -> None:
        """Send the closes, beside whatever the caller sends next.

        An interpreter that refuses a new thread is one WARNING, written by
        ``sentences`` and not here: the caller sends its stops next, and no line
        may stand before them (FM-62). The closes then run in ``sentences``,
        after the stops and with no bound, as the closes of the first version of
        this STOP did.
        """
        thread = threading.Thread(
            target=self._run, name="stop-gate-shutters", daemon=True
        )
        try:
            thread.start()
        except RuntimeError as exc:
            self._refused = _one_line(exc)
            return
        self._thread = thread

    def _run(self) -> None:
        try:
            sentences, all_closed = _gate_shutter_sentences(self._microscope)
        except BaseException as exc:  # not an Exception: kept as text all the same
            sentences = [
                "the shutters a snap may open could not be closed: "
                f"{type(exc).__name__}."
            ]
            all_closed = False
        with self._lock:
            self._sentences = sentences
            late = self._abandoned
        self._ended.set()
        if late:
            # The page's note said they were still waiting and is never updated: a
            # close that did not close is a WARNING, since the light may be on.
            log.log(
                logging.INFO if all_closed else logging.WARNING,
                "stop: the closes that the note said were still waiting have ended: %s",
                " ".join(sentences) or "no shutter was left to close",
            )

    def sentences(self) -> list[str]:
        """What the closes said, waiting for them no longer than ``_GATE_CLOSE_WAIT_S``; the sentence that they are still waiting when they have not ended.

        The wait is made of slices of ``_WAIT_SLICE_S``, so that a Ctrl-C is heard
        on Windows between two (FM-83). Never raises an ``Exception``.
        """
        if self._thread is None:
            if self._refused is not None:
                log.warning(
                    "stop: no thread for the closes of the shutters a snap may open "
                    "(%s); they are sent after the stops, with no bound",
                    self._refused,
                )
            return _gate_shutter_sentences(self._microscope)[0]
        deadline = time.monotonic() + _GATE_CLOSE_WAIT_S
        while not self._ended.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self._ended.wait(min(_WAIT_SLICE_S, remaining))
        with self._lock:
            if self._sentences is not None:
                return self._sentences
            self._abandoned = True
        return [_still_waiting_sentence(self._microscope)]


def _chain_outcome(
    tools: tuple[str, ...],
    ended: tuple[ChainEnd, ...],
    stopped_before: str | None,
    seconds: float,
    *,
    label: str = RUN_ALL_LABEL,
) -> str:
    """The strip's text for a chain that ran to its end without a bug of its own (m5 §17.11.2).

    ``<label>: done in <s> s (<titles>)`` when every tool ended ``done``, then ``; assumed:
    <the first line of the first tool that has some> (+n more, on the card)`` with ``n`` over
    all the chain's tools (m5 §17.12.11 D32: *Measure the time* dropped ``left the autofocus
    off``, FM-165); else ``<label>:
    <the outcome of the tool that stopped it>``, or ``<label>: stopped before <tool>`` after
    a STOP between two tools, then ``; done: <titles>`` and ``; not run: <titles>`` (the
    tools after the one it stopped at or before) when there are some. The label is the
    button's own (*Run all that are left*, *Measure the time*: m5 §17.12.11 D31): the strip
    said ``Run all that are left`` for a chain *Measure the time* had started. The tools
    are named by their plain title, never their plugin name (m5 §17.12 D20); the tool that
    stopped it names itself in its own outcome.
    """
    done = [end.plugin for end in ended if end.how == "done"]
    if stopped_before is None and len(done) == len(tools):
        assumed = [line for end in ended for line in end.assumed]
        return (
            f"{label}: done in {seconds:.1f} s "
            f"({', '.join(tool_title(tool) for tool in tools)}){_assumed_tail_of(assumed)}"
        )
    if stopped_before is not None:
        head = f"{label}: stopped before {tool_title(stopped_before)}"
        not_run = tools[len(ended) + 1 :]
    else:
        last = ended[-1]
        head = f"{label}: {last.outcome}"
        not_run = tools[len(ended) :]
    text = head
    if done:
        text += f"; done: {', '.join(tool_title(tool) for tool in done)}"
    if not_run:
        text += f"; not run: {', '.join(tool_title(tool) for tool in not_run)}"
    return text


@dataclass(slots=True)
class _RecipeAt:
    """Where the recipe's worker is, for its line and for closing what a fault left open (m5 §28.3).

    The worker's own, never shared: ``step`` is the step's index, ``key`` and ``title`` its
    key and title, ``open`` whether its ``started`` has no ``ended`` yet, and ``action`` the
    action started and not ended. ``given_back`` says that this press gave back a place judged
    wrong, for a measure that has not ended ``done`` (timelapse §4.5.5 D89).
    """

    step: int | None = None
    key: str = ""
    title: str = ""
    open: bool = False
    action: str | None = None
    given_back: bool = False


def _step_open(key: str, timeline: RecipeTimeline | None) -> bool:
    """Whether the step's own last event is a ``started`` with no ``ended`` after it (m5 §28.3).

    Then the recipe waited at its ask, or the process ended inside it, and it resumes inside
    the step without a second ``started``.
    """
    if timeline is None:
        return False
    own = [e for e in timeline.events if e.step == key and e.action is None]
    return bool(own) and own[-1].kind == "started"


def _an_action_began(key: str, timeline: RecipeTimeline | None) -> bool:
    """Whether an action of the step has an event since the step's latest ``started`` (m5 §35 D8).

    An open step that has begun none is the half of a skip, or a step stopped before its first
    action: ``skip_when`` is judged on it again, so that the first action of a step the facts
    skip never runs because a write failed between the two stamps of its skip (FM-14, FM-24).
    """
    if timeline is None:
        return False
    since = 0
    for index, event in enumerate(timeline.events):
        if event.step == key and event.action is None:
            since = index
    return any(
        event.step == key and event.action is not None
        for event in timeline.events[since:]
    )


def _restart_of(
    recipe: Recipe, timeline: RecipeTimeline | None, facts: RecipeFacts
) -> tuple[str, ...] | None:
    """The ``restart_pairs`` of the question that waits, when *Focus {first} again* applies to it; else ``None`` (m5 §30.13.8 D90).

    It applies when the recipe waits at a question of a ``Run``'s ``AskFor`` that has a
    ``restart``, and that question is not the restart subject's own: at the first well's
    question there is nothing earlier to go back to (D89 hides the button there).
    """
    asked = pending_ask(recipe, timeline)
    position = next_position(recipe, timeline)
    if asked is None or position is None:
        return None
    step = recipe.steps[position.step]
    if position.action >= len(step.actions):
        return None
    action = step.actions[position.action]
    if not isinstance(action, Run) or action.asks is None:
        return None
    asks = action.asks
    if asks.restart is None or not asked.key.startswith(f"{asks.key} "):
        return None
    subject = asks.restart(facts)
    if subject is None or asked.key == f"{asks.key} {subject}":
        return None
    return asks.restart_pairs


def _last_end(timeline: RecipeTimeline, step: str, action: str) -> RecipeEvent | None:
    """The latest ``ended`` of ``action`` in ``step``'s history, ``None`` before any."""
    return next(
        (
            event
            for event in reversed(timeline.events)
            if event.step == step and event.action == action and event.kind == "ended"
        ),
        None,
    )


def _well_diameter_um(plate: str | None) -> float | None:
    """The chosen plate's well diameter in µm, as ``plate-walls`` reads it; ``None`` with no plate or a name useq does not know.

    ``None`` is "not tested" for the registration objective's rule (m5 §28.12 D27): the
    plate is chosen at the first ask, after the facts of the first steps were read.
    """
    if plate is None:
        return None
    try:
        return float(useq.WellPlate.from_str(plate).well_size[0]) * 1000.0
    except (ValueError, TypeError, KeyError):
        return None


def _first_ask(timeline: RecipeTimeline | None) -> str | None:
    """The text of the timeline's first ``asked``, the one whose answer confirms every turn (m5 §28.12 D31, FM-14); ``None`` before it."""
    if timeline is None:
        return None
    return next(
        (event.text for event in timeline.events if event.kind == "asked"), None
    )


def _ask_words(ask: Ask, facts: RecipeFacts) -> tuple[AskText | None, str]:
    """The parts of ``ask`` for ``facts`` and its one-line text: what an ``asked`` event holds (m5 §30.15 D100).

    The text of a question written in parts is their sentence, taken from the parts read
    here and not from a second call of ``ask.text``, so that the two cannot differ if the
    facts moved between them. A question with no ``request`` (an older recipe, a third
    party's) has no parts and its ``text`` alone, as before.
    """
    if ask.request is None:
        return None, ask.text(facts)
    parts = ask.request(facts)
    return parts, parts.sentence()


def _names(text: str, label: str) -> bool:
    """Whether ``text`` names ``label`` whole: ``Objective-2`` is not named by ``Objective-20``."""
    return re.search(rf"(?<![\w-]){re.escape(label)}(?![\w-])", text) is not None


def _ended_how(ended: _Ended) -> RecipeEnd:
    """How a run ended, as the timeline says it: a STOP that landed in a move is ``stopped`` (FM-64)."""
    return "stopped" if ended.stopped_by_stop else ended.status


def _checkpoint_reason(name: str, status: StageStatus) -> str:
    """Why the page will not start ``name`` afresh, and the command that continues it (m3 §15.3).

    A stage the operator stopped, or that failed, with a checkpoint would be lost by one
    click on Run. The page resumes only ``scan`` (*Continue the scan* on the Scan screen, m5
    §17.12 D17), and says so for it; every other stage names ``smc run --resume``. No path is
    named: the run document is the one this page was started with, and the command needs
    ``--run-doc`` whatever the text says. ``smc run`` without ``--resume`` is the deliberate
    way to give the checkpoint up.
    """
    if name == "scan":
        # The Scan screen continues it, or starts again on a second click (m5 §17.12 D17):
        # ``close this page first`` is no longer the way for the scan.
        return SCAN_CHECKPOINT_KEPT.format(status=status.value)
    return (
        f"{status.value} with a checkpoint: continue it with `smc run {name} "
        f"--resume` (close this page first); `smc run {name}` without --resume "
        f"starts afresh and drops it"
    )


def _light_lacks_text(light: LightSource, on: bool | None) -> str | None:
    """Why a light source whose ``is_on()`` read ``on`` cannot be switched on from the page, or ``None``.

    ``None`` is a ``State`` device (the demo's ``LED``): smc knows no on/off for it.
    """
    if on is None:
        return f"the light source {light.device()} has no on/off that smc knows"
    return None


class _DeviceFault(str):
    """The text of a frame that failed on a device fault, which live tries again (m5 §5.1, #843).

    A ``str`` so that ``_take_frame`` keeps its ``Frame | str`` answer and whoever wraps it
    (a test) keeps working; the class is the only thing it adds, and it holds no exception
    (FM-98). It is given for a **bare** ``HardwareError`` alone, what the fault translator
    raises for a core's ``RuntimeError`` (the lamp's error -9 at the Ti2-E): a halt, a lock
    held by a hung driver (FM-15), a stage still moving and a missing camera are the layer's
    answers, and a second snap would say the same.
    """

    __slots__ = ()


def _then(text: str, last: str | None) -> str:
    """``text``, then ``; <last>`` when there is a last drive action's outcome to keep."""
    return text if last is None else f"{text}; {last}"


def _flat(text: str) -> str:
    """``text`` on one line: its line breaks are spaces."""
    return " ".join(text.splitlines())


def _cut(text: str, limit: int = _CARD_CHARS) -> str:
    """``text`` of at most ``limit`` characters, and a ``…`` when it was longer."""
    return text if len(text) <= limit else text[:limit] + "…"


@dataclass(frozen=True, slots=True)
class _FieldWalk:
    """What a field's activity reads on the server before it starts (m5 §36.2 D5, FM-169).

    ``route`` is the list as the editor shows it: ``edited_route`` of the proposal and the
    edits made on it, the function ``fields-edit`` writes. ``edits`` is the document's,
    ``None`` when it holds none; ``ours`` whether they were made on this proposal.
    """

    proposal: RouteResult
    proposal_read: ReadRecord
    #: The ``route`` record of ``proposal``, which its labels copy (m5 §42.1 D3).
    record: StageRecord
    edits: FieldEdits | None
    ours: bool
    route: RouteResult
    shift_um: tuple[float, float] | None
    geometry: Mapping[str, WellGeometry]


@dataclass(frozen=True, slots=True)
class _FieldGo:
    """One field's activity, as the server decided it before the worker starts (m5 §36.2 D5, D6).

    ``at_um`` is the point to go to in the stops' frame (the shift is added on the worker),
    ``None`` for none; ``by_um`` makes the move a relative one (recentre, nudge).
    ``write_first`` is written before anything moves (delete, undo, redo);
    ``write_if_reached`` only after the move reached its target (recentre). ``add`` reads
    the stage's position and adds a field there; ``retake`` takes a frame where the stage
    is, for the visit made on ``listed`` (the ``route`` record; ``None`` for the walk's own),
    so that T does not make a frame of a list chosen again judgeable (m5 §43 D2). ``line``
    is the outcome when nothing went wrong.
    """

    name: str | None
    well: str
    at_um: tuple[float, float] | None
    asked_s: float
    line: str
    by_um: tuple[float, float] | None = None
    write_first: FieldEdits | None = None
    write_if_reached: FieldEdits | None = None
    add: bool = False
    retake: bool = False
    target_um: tuple[float, float] | None = None
    listed: ReadRecord | None = None


@dataclass(frozen=True, slots=True)
class _CellsPicture:
    """The frame of the editor's latest visit, for the cells judged on it (m5 §41 D6).

    ``check`` is the document's ``CellsCheck`` of this frame, ``None`` until something was
    judged on it; ``before`` says that another frame of the field was; ``listed`` is the
    ``route`` record the visit was made on, so that a frame of a list chosen again since is
    not judged for the first time (m5 §43 D2). Under ``_lock``.
    """

    frame: Frame
    check: CellsCheck | None
    before: bool
    listed: ReadRecord


@dataclass(frozen=True, slots=True)
class _FieldFrame:
    """The frame of the field the user is on, for the labels of its edits (m5 §42.1 D4); under ``_lock``.

    ``frame`` is the latest taken at that field, ``matrix_um_per_px`` the route's (``None``
    when the frame is not its shape) and ``shift_um`` the walk's (``None``: not measured).
    ``listed`` is the ``route`` record the field is of: a name of a list chosen again is
    another field. ``kept`` is the frame kept first in this stay on the field, which serves
    later edits while the field's centre is on it; ``None`` until one was needed.
    """

    name: str
    well: str
    frame: Frame
    target_um: tuple[float, float]
    matrix_um_per_px: tuple[tuple[float, float], tuple[float, float]] | None
    shift_um: tuple[float, float] | None
    channel: str | None
    listed: ReadRecord
    kept: LabelFrame | None = None


def _label_frame(field: _FieldFrame, file: str, digest: str) -> LabelFrame:
    """The label frame of ``field``'s frame, kept as ``file``; the objective is not read (m5 §42.1)."""
    frame = field.frame
    height, width = frame.image.shape
    return LabelFrame(
        file=file,
        digest=digest,
        well=field.well,
        taken_utc=frame.taken_utc,
        channel=field.channel,
        pixel_size_um=_known_um(frame.pixel_size_um),
        image_shape_px=(height, width),
        matrix_um_per_px=field.matrix_um_per_px,
        stage_um=frame.xy_um if frame.xy_um is not None else field.target_um,
        shift_um=field.shift_um,
    )


def _field_frame_of(
    walk: _FieldWalk, visit: FieldVisit, taken: Frame | str | None, listed: ReadRecord
) -> _FieldFrame | None:
    """The frame of the field ``visit`` is of, for its labels; ``None`` when it is no field's (m5 §42.1 D4, §43 D1).

    No frame, a point off every field, a list chosen again since, or a frame taken off the
    field (``T`` after the stage moved without the editor) is none. ``not <=`` so that a
    ``nan`` target gives none.
    """
    if (
        not isinstance(taken, Frame)
        or visit.name is None
        or listed != walk.proposal_read
    ):
        return None
    if visit.reached_um is None or not (
        math.dist(visit.reached_um, visit.target_um) <= REACHED_TOLERANCE_UM
    ):
        return None
    route = walk.route
    return _FieldFrame(
        name=visit.name,
        well=visit.well,
        frame=taken,
        target_um=visit.target_um,
        matrix_um_per_px=route.matrix_um_per_px
        if taken.image.shape == route.image_shape_px
        else None,
        shift_um=walk.shift_um,
        channel=visit.channel,
        listed=listed,
    )


def _write_frame(
    run_dir: Path, folder: str, image: npt.NDArray[Any]
) -> tuple[str, str]:
    """``image`` as a TIFF under ``folder`` of the run folder: ``(its relative name, "")``, or ``("", why)``.

    A frame a label names (the cells', m5 §41 D6; a field's, §42.1 D4). Written by
    ``write_atomically`` (FM-38) under a name new for every write. When only the rename
    failed, the temporary copy it keeps is removed: nothing refers to it, and each retry
    would leave another.
    """
    relative = f"{folder}/{new_token()}.tif"
    buffer = io.BytesIO()
    try:
        tifffile.imwrite(buffer, image)
        write_atomically(run_dir / relative, buffer.getvalue())
    except AtomicWriteError as exc:
        if exc.kept is not None:
            with contextlib.suppress(OSError):
                exc.kept.unlink()
        why = exc.cause.strerror or type(exc.cause).__name__
        return "", f"{why} ({relative})"
    except OSError as exc:
        return "", _one_line(exc)
    return relative, ""


def _stop_named(route: RouteResult, name: str | None) -> RoutePosition | None:
    """The stop of ``route`` called ``name``, or ``None``."""
    return next((p for p in route.positions if p.name == name), None)


def _shifted(
    point: tuple[float, float], shift_um: tuple[float, float] | None, sign: float = 1.0
) -> tuple[float, float]:
    """``point`` plus (``sign`` 1) or less (``sign`` -1) the shift; itself with none."""
    if shift_um is None:
        return point
    return (point[0] + sign * shift_um[0], point[1] + sign * shift_um[1])


def _with_edit(
    walk: _FieldWalk, edit: FieldEdit, given: Mapping[str, int] | None = None
) -> FieldEdits:
    """The document's edits with ``edit`` made last: ``undone`` emptied (D6), the numbers given kept.

    Edits of another proposal (all of them undone: the walk refused any other) are not
    carried over; the numbers they gave stay given, as a mark's (§36.2 D2).
    """
    edits = walk.edits
    done = edits.done if edits is not None and walk.ours else ()
    kept = dict(edits.added_given) if edits is not None else {}
    return FieldEdits(
        proposal=walk.proposal_read,
        done=(*done, edit),
        undone=(),
        added_given=dict(given) if given is not None else kept,
    )


def _known_um(pixel_size_um: float) -> float:
    """A frame's pixel size, ``0.0`` (unknown) for anything that is not a positive number (FM-125)."""
    return (
        pixel_size_um if math.isfinite(pixel_size_um) and pixel_size_um > 0.0 else 0.0
    )


def _file_path(value: str, run_dir: PurePath | None) -> str:
    """Where a result's ``file`` is: an absolute path as written, a relative one under the run folder.

    The plugins write a relative one (``report/<token>.html``) beside the run
    document, which is the folder ``ctx.run_dir`` names; ``nis-export --param out=``
    writes an absolute one, as POSIX text (``/data/p.xml``) whatever the OS it ran
    on. A run document moves between PCs, so a value that is absolute in *either*
    flavour is shown as written: joined on Windows, ``/data/p.xml`` is rooted
    but not absolute there, and the run folder's drive would be put in front of
    it, naming a path that does not exist. The path is shown, never opened or
    checked: a card reads the document only. With no run folder (a card built
    alone) it is as written.
    """
    if (
        run_dir is None
        or PurePosixPath(value).is_absolute()
        or PureWindowsPath(value).is_absolute()
    ):
        return value
    return str(run_dir / value)


def _scan_plan_of(record: StageRecord) -> ScanPlanResult | None:
    """``record``'s result as a ``ScanPlanResult``, or ``None``: anything else is the generic card.

    Tried only for the record that provides ``scan-plan`` (every other record's
    result would be validated for nothing), and never an exception for a document that
    is data (FM-125): a result that does not validate keeps the generic card, and
    ``view()`` says why in ``problems`` when the slot is usable.
    """
    if record.provides != "scan-plan" or record.result is None:
        return None
    try:
        return ScanPlanResult.model_validate(record.result)
    except ValidationError:
        return None


def _checkpoint_of(doc: RunDocument) -> tuple[str, tuple[str, ...]] | None:
    """The ``scan`` record's checkpoint as ``(token, wells_done)``, read the way the scan writes it; ``None`` for no checkpoint or one this module does not read that way.

    The scan's own model is not imported here (a checkpoint is data, FM-125): a token that is
    not text or wells that are not a list are no checkpoint. A ``done`` record has none (the
    runner keeps it for a stopped or failed stage only).
    """
    record = doc.stages.get("scan")
    checkpoint = None if record is None else record.checkpoint
    if checkpoint is None:
        return None
    token = checkpoint.get("token")
    done = checkpoint.get("wells_done")
    if not isinstance(token, str) or not isinstance(done, list | tuple):
        return None
    return token, tuple(str(well) for well in done)


def _recorded_by_the_checkpoint(doc: RunDocument) -> tuple[WellMosaicRecord, ...]:
    """The mosaics the stopped ``scan`` finished: the records of the wells its checkpoint says are done, made under its token (m5 §30.11 D48).

    A document holds one record a well, and an older scan's record of a well is still there
    until a newer one replaces it: the resume scans every well the checkpoint does not list
    again, so only the listed ones are pictures to start from. The record's ``file`` is under
    the scan's folder, ``scan/<token>/``: a record made by another scan (another token) is
    not this one's. A checkpoint this module does not read the way it is written gives
    nothing, and the resumed scan then draws only what it images.
    """
    read = _checkpoint_of(doc)
    if read is None:
        return ()
    token, done = read
    finished = set(done)
    return tuple(
        m
        for m in doc.mosaics
        if m.well in finished and m.file.startswith(f"scan/{token}/")
    )


def _scan_token_of(doc: RunDocument) -> str | None:
    """The token of the document's current ``scan``: its checkpoint's (stopped or failed), else its result's folder ``scan/<token>`` (done); ``None`` when neither says (#960)."""
    read = _checkpoint_of(doc)
    if read is not None:
        return read[0]
    record = doc.stages.get("scan")
    result = None if record is None else record.result
    folder = None if result is None else result.get("folder")
    if not isinstance(folder, str):
        return None
    parts = PurePosixPath(folder).parts
    return parts[1] if len(parts) == 2 and parts[0] == "scan" else None


def _records_of_the_current_scan(doc: RunDocument) -> tuple[WellMosaicRecord, ...]:
    """The document's mosaic records that belong to its current scan and plan: what a restarted service offers (m5 §30.11 D48, #960).

    A document holds one record a well and keeps a well's record until a newer scan replaces
    it, so a map planned again leaves the old wells' records beside the new ones, and a scan
    started again that stopped before it finished a well leaves that well's older picture.
    A record is kept when its well is one of the ``scan-plan`` provider's wells **and** its
    file lies under the current scan's folder, ``scan/<token>/``; a rule whose input cannot
    be read (no readable plan, no token: a scan stopped in its first well saves no
    checkpoint) is not applied, so a document that cannot say keeps what it always offered.
    """
    if not doc.mosaics:
        return ()
    plan_record = doc.provider("scan-plan")
    plan = None if plan_record is None else _scan_plan_of(plan_record)
    token = _scan_token_of(doc)
    return tuple(
        m
        for m in doc.mosaics
        if (plan is None or m.well in plan.wells)
        and (token is None or m.file.startswith(f"scan/{token}/"))
    )


def _map_frames(doc: RunDocument) -> tuple[ScanFrame, ...]:
    """The frames of the document's ``scan`` record, the map's, whose Z a mark takes (timelapse D24).

    A record that is missing, has no result or does not validate gives none, never an
    exception (FM-125): a mark is then placed nowhere, and the line says why.
    """
    record = doc.stages.get("scan")
    if record is None or record.result is None:
        return ()
    try:
        return ScanResult.model_validate(record.result).frames
    except ValidationError:
        return ()


def _holds_a_locked_frame(record: StageRecord) -> bool:
    """Whether the ``scan`` record's result holds a frame whose ``focus`` is the word ``locked`` and that took no focus step of its own: the only frame that names the plate's bottom (m5 §25 D1, FM-154).

    A scan locked with ``cell_focus`` ``per-field`` or ``per-well`` also writes ``locked`` frames
    (the state is read before the sweep), but their Z is the plane the sweep chose, so the frame
    carries a ``cell_focus`` record and is **not** a point of the map: keeping that run document
    would replace the 10x map the page holds with swept planes, and the Scan screen would name
    it as the map (the adversarial review of #634). The tool's own reader keeps such frames; the
    page does not offer them as the bottom.

    Read from the record's JSON as it is and not through ``ScanResult``: the page asks it once at
    the end of a scan of thousands of frames, and a record this smc cannot validate holds no
    map the tool would read either, which its own refusal says at the 40x. A result that is not
    the shape of a scan's is no frame, never an exception (FM-125).
    """
    frames = None if record.result is None else record.result.get("frames")
    return isinstance(frames, list) and any(
        isinstance(frame, dict)
        and frame.get("focus") == "locked"
        and frame.get("cell_focus") is None
        for frame in frames
    )


def _left_out_of_the_list(doc: RunDocument) -> str:
    """What the recipe's last line adds for the wells the last scan did not scan, or ``""`` (#777's review).

    A map scan that anchors a well ``none`` (D23: the operator did not focus there and no
    sweep found a plane) leaves it out and still ends ``done``, and so does the recipe: the NIS
    list then holds fewer wells than were clicked. The scan's own line for each such well goes
    on the recipe's last line, so that the operator does not have to find it in the scan's
    timeline event. Only the record's ``focus_map`` is read, not the whole ``ScanResult`` (a
    scan of thousands of frames, as ``_holds_a_locked_frame``); a ``focus_map`` that does not
    validate says nothing here, as a scan that did not use the map does.
    """
    record = doc.stages.get("scan")
    used = (
        None
        if record is None or record.result is None
        else record.result.get("focus_map")
    )
    if used is None:
        return ""
    try:
        lines = wells_not_scanned(FocusMapUse.model_validate(used))
    except ValidationError:
        return ""
    if not lines:
        return ""
    return f"; left out of the list: {'; '.join(lines)}"


def _read_calibration(path: str, *, profile: str, dry_run: bool) -> CalibrationRead:
    """The calibration document ``path`` names, read as the tool reads it, or why it cannot be (m5 §18.3).

    A typed path is data, and so is the file it names (FM-125, FM-98): ``calibration_dated``
    raises ``PluginRunError`` with the tool's words for a missing file, one that is not JSON, a
    document with no usable calibration; any other error of reading it (a folder is refused by
    the document, but a name the OS refuses, a permission, a file too large) is a text for the
    line, never an exception in a Panel callback, and the error itself is not kept.
    """
    problem = ""
    try:
        dated = calibration_dated(
            "objective-offsets", Path(path), profile=profile, dry_run=dry_run
        )
    except PluginRunError as exc:
        problem = exc.reason
    except Exception as exc:
        problem = f"{path}: {type(exc).__name__}: {_one_line(exc)}"
    if problem:
        return CalibrationRead(path, None, "", _flat(problem))
    found = dated.calibration
    if found.objective is None or not found.objective.strip():
        # A calibration made at an empty turret position holds a blank label: no objective to turn to.
        return CalibrationRead(path, None, "", offsets_no_objective(path))
    return CalibrationRead(
        path,
        found.objective,
        dated.measured,
        None,
        _calibration_notes(found),
        found.image_shape_px,
        _numbers_of(found),
        dated.reused,
    )


def _calibration_notes(found: CameraCalibration) -> tuple[str, ...]:
    """The calibration's own assumptions, each on one line and bounded like a card's, at most the card's count (m5 §18.6 D15, §23.2 D4).

    A line is a tool's words and a reused calibration carries the path it was reused from
    (FM-205). The one place that makes them, so that the held documents' reads and the run
    document's note, which the Stand screen's pane shows side by side, cannot say two things.
    """
    return tuple(
        _cut(_flat(line), _CARD_TEXT_CHARS) for line in found.assumed[:_CARD_LINES]
    )


def _numbers_of(found: CameraCalibration) -> CalibrationNumbers:
    """The numbers of a calibration that the Stand screen says, as the document holds them (m5 §23.2 D3, D4).

    Nothing is rounded or converted here: the pane's text does that, and the page keeps what
    the tool measured (CLAUDE.md: device-native values are never silently converted).
    """
    return CalibrationNumbers(
        pixel_size_um=found.pixel_size_um,
        rotation_deg=found.rotation_deg,
        mirrored=found.mirrored,
        residual_um=found.residual_um,
        step_um=found.step_um,
    )


def _failed_words(record: StageRecord | None) -> str | None:
    """The tool's own words of a ``camera-calibration`` record that ended ``failed`` with an error, or ``None`` (m5 §22.2 D3).

    One line, without the exception's type and the tool's name, cut at the card's bound
    (FM-205), plain text (FM-139: the words are a tool's and a path in them is the stand's).
    A record that did not fail, one with no error and no record at all are ``None``: a line
    that says nothing is better than one that guesses. The one place that makes the words,
    so that the Plate screen's block (from a file, D15) and the Stand screen's line (from
    the record the click wrote) cannot say two things.
    """
    if record is None or record.status is not StageStatus.failed or not record.error:
        return None
    return _cut(page_words(error_words(_flat(record.error))), _CARD_TEXT_CHARS)


def _failed_calibration_words(path: Path) -> str | None:
    """The tool's own words of a document whose latest ``camera-calibration`` record ended ``failed``, or ``None`` (m5 §18.6 D15).

    ``calibration_from`` says ``the last run of camera-calibration ended failed; run it
    again``, and the reason the tool gave (the light path, a field with no texture, a step that
    wrapped) is what the operator acts on: the strip's outcome is gone at the next activity. Read
    only for a document that already has a problem, and never an exception for a file that is
    data (FM-98, FM-125): anything that cannot be read, a record that did not fail, one with no
    error, is ``None`` and the generic problem stands. The words are ``_failed_words``'s.
    """
    try:
        record = RunDocument.load(path).provider("camera-calibration")
    except Exception:
        return None
    return _failed_words(record)


@dataclass(frozen=True, slots=True)
class PlanCalibration:
    """What *Lay out the fields* gives ``scan-plan`` as its camera calibration, and what the Wells screen says about it (m5 §18.6 D24).

    ``path`` is the document to give as ``calibration=<path>`` (absolute, never resolved:
    FM-24, FM-50), ``None`` for nothing. ``note`` is the line the Wells screen shows before the
    click, ``""`` when there is nothing to say. ``refusal`` is the one text that stops the
    click (a document of another frame, D25) and then ``path`` is ``None``: the page refuses
    before anything is written, since the tool would refuse it with a ``failed`` record that
    replaces the usable plan (FM-206).
    """

    path: Path | None = None
    note: str = ""
    refusal: str | None = None


def _assumed_tail_of(lines: Sequence[str]) -> str:
    """``; assumed: <the first line, cut>`` and ``(+n more, on the card)`` for the rest; ``""`` for no line.

    One place for a single run's strip and a chain's (m5 §17.12.11 D32): the chain's lines
    are those of all its tools, in its order, so ``n`` counts every line but the first.
    """
    if not lines:
        return ""
    tail = f"; assumed: {_cut(lines[0], _STRIP_ASSUMED_CHARS)}"
    if len(lines) > 1:
        tail += f" (+{len(lines) - 1} more, on the card)"
    return tail


def _open_stand(profile: Profile, dry_run: bool) -> Microscope:
    """What Connect calls when the page was given no opener: ``Microscope.open``.

    ``Microscope`` is imported, and ``open`` looked up, at the call: a test's
    ``monkeypatch.setattr(Microscope, "open", ...)`` made after the page was built is
    the one used, and the module's import opens nothing.
    """
    from smc.hardware.microscope import Microscope

    return Microscope.open(profile, dry_run=dry_run)


def _first_problem(error: ValidationError) -> str:
    """``<where>: <what>`` of the first validation error."""
    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"]) or "result"
    return f"{where}: {first['msg']}"


def assumed_lines(record: StageRecord) -> tuple[str, ...]:
    """The ``assumed`` lines a result card shows for ``record``: flat, bounded, plain text, ``()`` unless it ended ``done`` (FM-154).

    The one place that makes them, for the card (``smc.ui.controller``'s ``_card``), a single
    run's strip and a chain's (m5 §8.8.2, §17.12.11 D32), so that the three cannot say two
    things: at most ``_CARD_ASSUMED_LINES`` lines, each on one line and cut at
    ``_CARD_TEXT_CHARS``, then ``… <n> more``; a value that is not a list is one line (FM-125,
    FM-139).
    """
    if record.status is not StageStatus.done or record.result is None:
        return ()
    found = record.result.get("assumed")
    if isinstance(found, list):
        items = [
            _cut(_flat(str(item)), _CARD_TEXT_CHARS)
            for item in found[:_CARD_ASSUMED_LINES]
        ]
        if len(found) > _CARD_ASSUMED_LINES:
            items.append(f"… {len(found) - _CARD_ASSUMED_LINES} more")
        return tuple(items)
    if found is not None:
        return (_cut(_flat(str(found)), _CARD_TEXT_CHARS),)
    return ()


def _objective_in_place(
    microscope: Microscope, *, log_failure: bool = True
) -> str | None:
    """The turret's label now, or ``None`` when the stand has no turret or its read fails.

    A capture is the operator's work and the label only annotates it: a turret
    between two positions (m2 §8.11) or a device that does not answer leaves the
    capture standing, with the objective unknown, never an exception that loses
    the centre (m5 §17.4.2). An empty label is unknown too: *with* nothing would
    read as a fact. The failure is logged, once per capture; the view's read before
    the click (``view().register_refusal``) passes ``log_failure=False``, since it
    runs at every redraw and a turret that does not answer would fill the log.
    A pure read of a facade the caller holds inside its own ``reading()``: the page's
    capture and the session's turret reads both use it (m5 §29.2 D2).
    """
    turret = microscope.get(ObjectiveTurret)
    if turret is None:
        return None
    try:
        label = turret.current()
    except Exception as exc:
        if log_failure:
            log.warning(
                "capture: the objective in place could not be read: %s: %s",
                type(exc).__name__,
                _one_line(exc),
            )
        return None
    return label or None


class _Reading:
    """A read of the stand that takes no lock, registered so that a Disconnect can wait for it (m5 §7.2).

    The facade's reads (``state()``, the light's and the turret's, a capture's
    position, STOP) take no lock by design (FM-70), so ``unloadAllDevices`` could
    run while one was inside the core. ``__enter__`` adds a token to the session's
    ``_readers`` **first**, then returns the facade the session holds, or ``None``:
    a Disconnect drops the facade and only then looks at ``_readers``, so a reader
    that took the facade before the drop is in the set when it looks, and one that
    comes after gets ``None``. Reversing either order reopens the race, and no
    test on a fast fake shows it.

    A class, not a ``@contextmanager`` (FM-98, FM-92: a generator frame would hold
    the facade), and no lock: ``set.add`` and ``set.discard`` are atomic, so STOP
    can use it (FM-70). A second Ctrl-C landing in ``stop()`` between ``add`` and
    the ``with`` body leaks a token (FM-65); it costs one ``_READS_WAIT_S`` of a
    Disconnect, never a hang, and is accepted.
    """

    def __init__(self, session: StandSession) -> None:
        self._session = session
        self._token = object()

    def __enter__(self) -> Microscope | None:
        self._session._readers.add(self._token)
        return self._session._microscope

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._session._readers.discard(self._token)


@dataclass(frozen=True, slots=True)
class RecipeView:
    """What the recipe's facts take from the page that runs it (m5 §28.3, §29.3).

    ``plate`` is the page's plate once chosen, ``None`` before; ``wells`` the page's selection,
    in click order; ``reachable_corners`` the far corners its Plate screen suggests, cut by
    what the stand reaches, ``()`` when it suggests none.
    """

    plate: str | None
    orientation: PlateOrientation
    wells: tuple[str, ...]
    reachable_corners: tuple[str, ...]


class PageHooks(Protocol):
    """What a page lends an activity of the session: what only the page knows (m5 §29.2 D3).

    Passed with each call (``page=``) and never kept after the activity ends: two pages (the
    bench and the operator's tool, ADR-0012) start activities on one session, each with its
    own plate and wells. The session calls no hook while it holds its lock (D4, FM-70), and
    a hook holds no facade (FM-92).
    """

    def refusal(self, plugin: str, params: Sequence[str]) -> str | None:
        """The page's own refusal of ``plugin`` with ``params``, as the whole outcome line, or ``None``.

        Asked by ``_prepare`` after the stand's and the halt's checks, before the kept focus
        map and the parameters: what is refused here writes nothing (FM-169, FM-206).
        """
        ...

    def plan_calibration(
        self, doc: RunDocument, parsed: ScanPlanParams
    ) -> PlanCalibration:
        """The camera calibration the page gives a ``scan-plan`` into the session's own document (m5 §18.6 D24)."""
        ...

    def follow(self, plugin: str) -> Callable[[StageRecord], str]:
        """Asked on the worker before a run into the session's own document; what it returns is called after a ``done`` record.

        The text the follow-up returns is the outcome's last part, after the assumed tail
        (m5 §16 D6: a turn renames the page's captures, and says so).
        """
        ...

    def registered_plate(self, doc: RunDocument) -> PlateResult | None:
        """The registered plate a turn's ceiling is built from (``turn_ceiling``, m2 §15.7)."""
        ...

    def recipe_view(self, doc: RunDocument) -> RecipeView | None:
        """The plate, the orientation, the wells and the corners the recipe's facts read; ``None`` for a page with no plate."""
        ...

    def goto_params(self, well: str, side: str) -> tuple[str, list[str], str, bool]:
        """The recipe's ``GoTo``: the well, the ``goto-well`` pairs, what the drive says it does, and whether it goes to an estimate.

        Raises:
            ValueError: The page refuses the drive; the message is the refusal.
        """
        ...


def _nothing_to_follow(record: StageRecord) -> str:
    """``NO_PAGE``'s follow-up of a ``done`` run: nothing is done and nothing is said."""
    return ""


class _NoPage:
    """A page with no plate (m5 §29.2 D3): it refuses nothing and follows nothing.

    What a notebook passes, and every call's default. Its registered plate is the run
    document's: the session reads the usable ``plate`` slot itself for it, whatever plate it
    names (``StandSession._registered_for``), since the usable slot is judged by the stand's
    profile and dry run, which a page with no session does not hold.
    """

    __slots__ = ()

    def refusal(self, plugin: str, params: Sequence[str]) -> str | None:
        """None: the stand's checks and the plugin's own are the only ones."""
        return None

    def plan_calibration(
        self, doc: RunDocument, parsed: ScanPlanParams
    ) -> PlanCalibration:
        """Nothing: the plan runs with the parameters it was given."""
        return PlanCalibration()

    def follow(self, plugin: str) -> Callable[[StageRecord], str]:
        """A follow-up that does nothing and adds nothing."""
        return _nothing_to_follow

    def registered_plate(self, doc: RunDocument) -> PlateResult | None:
        """None here: the session reads the usable ``plate`` slot itself for ``NO_PAGE``."""
        return None

    def recipe_view(self, doc: RunDocument) -> RecipeView | None:
        """None: no plate, no wells, no corners, and the profile's usual orientation."""
        return None

    def goto_params(self, well: str, side: str) -> tuple[str, list[str], str, bool]:
        """Refused: no page places the plate.

        Raises:
            ValueError: Always: ``no page places the plate``.
        """
        raise ValueError("no page places the plate")


#: A page with no plate (m5 §29.2 D3): a notebook's, and the default of every call that takes one.
NO_PAGE: Final[PageHooks] = _NoPage()


def _mark_key(mark: Mark) -> tuple[str, float, float]:
    """What makes a mark the same one: its name, never given twice in one document, and its place."""
    return (mark.name, mark.x_um, mark.y_um)


class StandSession:
    """The stand between Connect and Disconnect, one run document, and one activity at a time (m5 §29, ADR-0012).

    The stand's lifetime is the operator's (m5 §7): ``connect()`` opens the
    profile's stand and ``disconnect()`` releases it, each an activity, so a stand
    held by smc can be handed to NIS-Elements or ZEN without stopping the server.
    ``StandSession(microscope, ...)`` starts connected to that facade;
    ``StandSession.closed(profile, ...)``, what ``smc ui`` builds under its page, starts
    with none. The profile is the session's from the start. Everything an activity does is
    a plugin run with the strings ``smc run`` takes, or a read of a capability.

    The facade may be dropped by a ``disconnect`` between two reads on the
    server's loop: a method that reads it there takes it into a local once, never
    ``self._microscope`` twice, and an activity reaches it through ``_stand()``.

    Attributes:
        close_lines: What ``close()`` has to tell the operator about the run it
            stopped, as lines: ``<plugin> was stopped`` when the stand took the
            stop and the run ended stopped, else what the stop did and how the run
            ended. ``()`` when no run was going: what ``smc ui`` says last.
        close_ended: ``False`` when the run it stopped was still alive after the
            wait.
    """

    close_lines: tuple[str, ...]
    close_ended: bool

    def __init__(
        self,
        microscope: Microscope,
        run_doc: Path,
        *,
        opener: Callable[[], Microscope] | None = None,
        entry_points: Iterable[EntryPoint] | None = None,
    ) -> None:
        """Start connected to ``microscope``, over the run document ``run_doc``.

        ``opener`` is what a ``connect()`` after a ``disconnect()`` calls; it
        defaults to ``Microscope.open`` of the facade's profile and dry run.
        ``entry_points`` are the plugins to find (``discover``), the installed ones
        when ``None``.
        """
        self._setup(
            microscope,
            microscope.profile,
            microscope.dry_run,
            run_doc,
            opener=opener,
            entry_points=entry_points,
        )

    @classmethod
    def closed(
        cls,
        profile: Profile,
        run_doc: Path,
        *,
        dry_run: bool = False,
        opener: Callable[[], Microscope] | None = None,
        entry_points: Iterable[EntryPoint] | None = None,
    ) -> StandSession:
        """A session with the stand closed: ``connect()`` opens it with ``opener``.

        What ``smc ui`` builds (under its page), so that a service that starts at boot, or
        restarts after a crash, never takes the stand from the vendor's software (m5 §7).
        ``opener`` defaults to ``Microscope.open(profile, dry_run=dry_run)``,
        looked up when Connect calls it.
        """
        session = cls.__new__(cls)
        session._setup(
            None,
            profile,
            dry_run,
            run_doc,
            opener=opener,
            entry_points=entry_points,
        )
        return session

    def _setup(
        self,
        microscope: Microscope | None,
        profile: Profile,
        dry_run: bool,
        run_doc: Path,
        *,
        opener: Callable[[], Microscope] | None,
        entry_points: Iterable[EntryPoint] | None,
    ) -> None:
        """What both constructors do; the profile and the dry run are the session's, held or not."""
        self._microscope: Microscope | None = microscope
        # The marks the run document held when the session took the stand, by name and place:
        # they are of the frame before, whatever is measured since (timelapse §4.5.5 D75, D90).
        # ``None``: the document could not be read then. A stand given open is read below.
        self._marks_before: frozenset[tuple[str, float, float]] | None = frozenset()
        # The registration judged wrong whose ``failed`` record is not in the run document yet,
        # under ``_lock``: every read of the document is answered with it, and it is written
        # before the next tool runs (timelapse §4.5.5 D92).
        self._unwritten: StageRecord | None = None
        # The reads in flight, one token each (``_Reading``): no lock, so that STOP
        # can register (FM-70). A Disconnect waits for it to empty (``_wait_for_reads``).
        self._readers: set[object] = set()
        self._profile = profile
        self._dry_run = dry_run
        self._opener: Callable[[], Microscope] = (
            (lambda: _open_stand(profile, dry_run)) if opener is None else opener
        )
        self._run_doc = run_doc
        # The folder the operator's plates go in, once they chose one for a plate in the tool
        # (m5 §33 D4, #950): the process's and not a document's, so that ``new_run`` does not
        # clear it, and under ``_lock``.
        self._plates_folder: Path | None = None
        # A list, so that a generator handed in is not spent by the first use.
        self._entry_points = None if entry_points is None else list(entry_points)
        self._registry_found: Registry | None = None
        self._offline_found: frozenset[str] | None = None
        # Checked once, against the registry, before any tool is described: a tool's
        # form starts with a suggested value (m5 §8.3).
        self._suggested, self._suggest_problems = self._check_suggestions(profile)
        # What a worker and a status poll both write, under ``_lock``; never held
        # across a device call, and ``stop()`` never takes it (FM-70).
        self._lock = threading.Lock()
        self._current_run: tuple[str, threading.Event] | None = None
        # The editor's latest visit of a field at the 40x, under ``_lock`` (m5 §36.2 D5),
        # and the cells the edited list is held with, by the cells record they were read
        # for: one read a choice, not one a key (FM-145).
        self._field_visit: FieldVisit | None = None
        # The ``route`` record that visit was made on, which T keeps (m5 §43 D2).
        self._field_listed: ReadRecord | None = None
        self._field_cells_read: tuple[tuple[str, str, str], tuple[Cell, ...]] | None = (
            None
        )
        # The model beside the editor and the frame it was given, under ``_lock`` (m5 §41):
        # ``None`` until *Look at the fields at the 40x* starts it. It is ``cells``' own
        # defaults (D2): no choice of a model on the page.
        self._cells_params = CellsParams.model_validate({})
        self._cells_proposer: FrameProposer | None = None
        self._cells_picture: _CellsPicture | None = None
        # The walk asked for the model (``start_cells``): a field visited after a
        # Disconnect closed it, with the editor still open, starts it again.
        self._cells_wanted = False
        # The labels of the user's corrections (m5 §42), one book a run document: the text
        # of the first line that could not be written (and the same, until it is logged),
        # the frame of the field the user is on, the frames kept, by frame number, and the
        # digests of the scan's frames, by the scan's attempt and the field. The last three
        # under ``_lock``; ``new_run`` forgets them all.
        self._labels = LabelBook(run_doc)
        self._labels_problem = ""
        self._labels_unlogged = ""
        self._field_frame: _FieldFrame | None = None
        self._kept_frames: dict[int, tuple[str, str]] = {}
        self._frame_not_kept = False
        self._scan_digests: dict[tuple[str, str], str] = {}
        # The stand as the latest read saw it, what ``status()`` serves while an
        # activity goes (m3 §15.4): the newest read by ``began_s``, the start
        # (``time.monotonic()``) of the one read in flight off the loop, or ``None``,
        # and the text of the last background read that raised, a string and never
        # the exception (FM-98). All three under ``_lock``, never held across a read.
        self._stand_read: _StandRead | None = None
        self._stand_read_in_flight: float | None = None
        self._stand_read_error: str | None = None
        # Whether the held stand's Z was in doubt at the last read of its frame, under
        # ``_lock``; ``None`` until it is read for that stand. Once it is not, the frame is not
        # read again: it stays absolute for the life of the process (timelapse §4.9 D83).
        self._z_doubt: bool | None = None
        self._progress: Progress | None = None
        # The latest activity's clock (m5 §17.10.2), under ``_lock`` with the progress it
        # times: the name, ``time.monotonic()`` at its start and at its end (``None``
        # while it goes), and the first and the latest report as ``(seconds since the
        # start, done)``, stamped when the worker made them. Live keeps none.
        self._clock_of: str | None = None
        self._clock_start: float | None = None
        self._clock_end: float | None = None
        self._first_report: tuple[float, int] | None = None
        self._last_report: tuple[float, int] | None = None
        # The latest report of each plugin's latest activity, under ``_lock``, written where
        # the worker reports: unlike ``_progress`` it outlives the next activity of another
        # tool, so that the Scan screen still says how far a stopped scan got after a snap
        # (m5 §17.12 D17). An activity of the same name drops its plugin's entry at its start.
        self._reported: dict[str, Progress] = {}
        # The plugins whose latest activity STOP was pressed in, under ``_lock`` (m5 §17.12
        # D17): a STOP that lands in a move ends the record ``failed`` (FM-64), and the Scan
        # screen says a stop all the same. Added by ``_work`` when the activity ends with its
        # event set (``stop()`` sets it and takes no lock, FM-70); the next activity of that
        # name removes it, so a later run says its own end.
        self._stopped_activity: set[str] = set()
        # The ``attempt`` of each plugin's record as that plugin's latest activity of this page
        # left it, under ``_lock`` (m5 §17.12.11 D34): ``_reported`` and ``_stopped_activity``
        # describe *that* record and no other. A later record of the same tool that this page
        # did not run (``smc run scan --resume`` in a terminal, another attempt that failed
        # for another reason) has another attempt, and the Scan screen then says its own end.
        # Dropped with them at an activity's start, set by ``_note_attempt``.
        self._attempts: dict[str, str] = {}
        # The plugin a resumed run is counted for and its plan's field count, under ``_lock``
        # (review of #496): a resumed ``scan`` counts ``done`` and ``total`` over the wells its
        # checkpoint does not hold (``wells_to_scan``), and ``_on_progress`` adds back the plan
        # fields it leaves out, so that every line, the confirm of *Start again* and the map
        # count the plan's fields. Set by ``_run_plugin_once`` for each run, ``None`` but for a
        # resume of the scan.
        self._counted_over: tuple[str, int] | None = None
        # The latest chain (m5 §17.11.2), under ``_lock``: replaced whole at each tool's
        # start and end, never edited, and cleared when another activity starts.
        self._chain: ChainStatus | None = None
        self._outcome: str | None = None
        # What the last drive to a well came to (m3 §5.5 D7), under ``_lock``: the drive
        # bar's line, and the same drive as the Plate row it was sent from says it (m5
        # §17.12.3), replaced whole. ``_last_ended`` is how the latest ``_run_plugin`` ended,
        # written and read by the worker alone.
        self._goto = ""
        self._goto_answer: GotoAnswer | None = None
        self._last_ended: _Ended | None = None
        # How the activity that goes ended, set by the one that knows it and whose words are
        # not a run's (a chain, the recipe): the worker's alone (m5 §44 D2).
        self._judged_as: Literal["done", "stopped", "failed"] | None = None
        # How the latest autofocus engage ended, under ``_lock`` (#1134), replaced whole, and
        # how many were asked: more asked than answered means one has not ended yet.
        self._engage_answer: EngageAnswer | None = None
        self._engages_asked = 0
        self._frame: Frame | None = None
        # The last series number a live frame carried, under ``_lock`` (m5 §24.4): a
        # view averages only the frames of one series, and a series begins with each
        # live and after every drive action its worker ran. Never repeats.
        self._series = 0
        # The newest frame a run handed (m3 §25.5): its own lock, taken inside
        # ``_lock`` and never around it.
        self._shown = _LatestShown()
        # The cells counted as the scan goes (m5 §27.2 D5), under ``_lock``: the latest worker,
        # the last generation given (a new counting scan takes the next), why the latest run of
        # ``scan`` counted nothing.
        self._live_worker: _LiveWorker | None = None
        self._live_generation = 0
        self._live_off = ""
        # The well mosaics of the recipe's map scan (m5 §30.11 D37, D48), under ``_lock``: the
        # builder of the latest map scan, kept after it ends for the tool to draw; else, for a
        # document whose map scan an earlier process made, the mosaics read back from its records,
        # kept with what they were read from so that a tick finds them again for a ``stat``.
        self._mosaics: WellMosaics | None = None
        self._restored: _Restored | None = None
        # The run document's marks as last read (timelapse D26), under ``_lock``: its path, the
        # file's ``(mtime_ns, size)`` then, and the marks, so that a tick pays one ``stat``.
        self._marks_read: tuple[Path, tuple[int, int], tuple[Mark, ...]] | None = None
        # Where the recipe stands (m5 §28.3), under ``_lock``: replaced whole by the recipe's
        # worker at each event and kept after its activity, ``None`` before the first click.
        self._recipe_line: RecipeLine | None = None
        self._queue: queue.SimpleQueue[Progress] = queue.SimpleQueue()
        self._worker: threading.Thread | None = None
        # The event of the live this page started, to tell it from any other activity
        # by identity. Written on the server's loop only; read without a lock (FM-70).
        self._live_event: threading.Event | None = None
        # The one drive action handed to the live worker and not yet taken, under
        # ``_lock`` (m5 §6.3), and the name of the one the live worker is running
        # now, which a capture reads (#295): the stage is about to move or moves.
        self._drive_waiting: _Handed | None = None
        self._drive_running: str | None = None
        # ``light_lacks()``'s answer, kept after the first read that did not raise.
        self._light_lacks_found: tuple[str | None] | None = None
        # The facade whose light ``status()`` read and which raised: ``light_lacks()``
        # does not read it again for that facade (one read a tick, m5 §6.3).
        # A weak reference: the page keeps text and flags about a released facade,
        # never the facade, which would keep its core alive after ``release()``
        # (FM-92).
        self._light_read_raised: weakref.ref[Microscope] | None = None
        # Whether ``objective_labels()`` has logged the failure of its streak.
        self._labels_failure_logged = False
        # The same for ``condenser_labels()``, a streak of its own (m5 §31 D4).
        self._condenser_labels_failure_logged = False
        # Whether the recipe's read of the autofocus's lock has logged the failure of its
        # streak (m5 §28.8.3).
        self._lock_read_failure_logged = False
        # What ``recipe_times()`` has logged of a kept file it cannot use, one line per text:
        # the tool reads the store at each refresh (m5 §40 D3).
        self._times_problems: set[str] = set()
        # The page of the activity that goes (m5 §29.2 D3): set with the activity, under
        # ``_lock``, and given back to ``NO_PAGE`` when it ends, so that the session never keeps
        # a page after the activity it was lent to. Read by the worker, which alone runs it.
        self._activity_page: PageHooks = NO_PAGE
        self._closed = False
        # The name of the activity ``close()`` gave up waiting for, so that
        # ``release()`` waits for a ``connect`` whether it ended before it began or not.
        self._gave_up: str | None = None
        self._ended = 0
        # A plain attribute, written by ``stop()`` and ``resume()``, which take no lock.
        self._stop_note: str | None = None
        self.close_lines = ()
        self.close_ended = True
        # The actions of the pages, beside the run document (m5 §44): off until
        # ``record_actions``, so that a test or a notebook writes none (D9).
        self.journal = SessionJournal()
        if microscope is not None:
            # A stand given open was taken now, as at a Connect: nothing dates the marks the
            # document holds, so they are refused (timelapse §4.5.5 D90). Last: the read needs
            # what is set above.
            self._marks_before = self._marks_held()

    def record_actions(self) -> None:
        """Keep the actions of the pages in the run's journal from now on; ``smc ui`` calls it, once (m5 §44 D9)."""
        self.journal.begin(
            self.run_doc, stand=self._profile.microscope.name, dry_run=self._dry_run
        )

    @property
    def profile(self) -> Profile:
        """The profile the session was made with, held or not: the stand's words, its holder and its safety."""
        return self._profile

    @property
    def plate_centre_um(self) -> tuple[float, float] | None:
        """Where the plate's grid of wells is centred: the place found on the held stand, else the profile's fixed centre (timelapse §4.5 D57).

        No device is read, so the page may ask at every tick (FM-145).
        """
        stand = self._microscope
        if stand is None:
            return self._profile.holder.fixed_centre_um
        return stand.plate_centre_um

    @property
    def plate_was_shown(self) -> bool:
        """Whether ``plate_centre_um`` is a well the operator showed on the held stand, and not the holder's place (timelapse §4.5.5 D78); no device is read."""
        stand = self._microscope
        return stand is not None and stand.plate_was_shown

    @property
    def places_count_from(self) -> datetime | None:
        """Since when a place read in XY is one of the stage's frame as it is now, or ``None`` when that is not asked (timelapse §4.5 D60).

        The time the held stand was opened, on a stand whose XY restarts at each power-on and in
        a real run: an earlier place may be of another frame. ``None`` on a closed stand, whose
        next connection decides, on a stand that keeps its origin and in a dry run.
        """
        stand = self._microscope
        if (
            stand is None
            or not self._profile.holder.xy_restarts_at_power_on
            or stand.dry_run
            or stand.is_offline
        ):
            return None
        return stand.opened_utc

    def place_lost(self, recipe: Recipe, timeline: RecipeTimeline | None) -> bool:
        """Whether the plate this timeline found may have moved in XY: found before this connection, on a stand whose XY restarts (timelapse §4.5 D60).

        ``False`` on a closed stand, whose next connection decides, and in a dry run.
        """
        stand = self._microscope
        return (
            stand is not None
            and not self._dry_run
            and self._profile.holder.xy_restarts_at_power_on
            and place_is_lost(recipe, timeline, stand.opened_utc)
        )

    def checkpoint_left(self) -> tuple[str, StageStatus] | None:
        """The first stopped or failed tool of the run document that could still be continued, and how it ended (timelapse §4.5.5 D76); ``None`` when there is none.

        What a new plate would leave behind. ``None`` too when the plate's place is lost: the
        checkpoint's places are of the frame before, and a new plate is the only way on. The
        document is read now, so it is asked at a click and never at a tick (FM-145).
        """
        doc, _unreadable = self.document()
        recipe = None if doc.recipe is None else recipe_named(doc.recipe.recipe)
        if recipe is not None and self.place_lost(recipe, doc.recipe):
            return None
        for name in doc.stages:
            status = reachable_checkpoint(
                name,
                doc,
                profile=self._profile.microscope.name,
                dry_run=self._dry_run,
            )
            if status is not None:
                return name, status
        return None

    @property
    def dry_run(self) -> bool:
        """Whether the session runs dry: the facade's, and every record's (``smc run --dry-run``)."""
        return self._dry_run

    @property
    def run_doc_as_given(self) -> Path:
        """The run document's path as the session was given it, never made absolute nor resolved (FM-24, FM-50).

        What ``calibrations_folder`` lies beside and what a note names as the page was given
        it; ``run_doc`` is the same path made absolute, for the operator and a command.
        """
        return self._run_doc

    @property
    def plates_folder(self) -> Path | None:
        """The folder the next plates are made in, as the operator last chose it, or ``None`` for today's rule (m5 §33 D4).

        ``None`` until *Use this folder* is pressed once: the operator who changes nothing gets
        the folders of ``next_run_doc``'s own rule, and the installation (``--run-doc``, the
        stand file's ``runs``) stays the one place a PC says where plates go.
        """
        with self._lock:
            return self._plates_folder

    def set_plates_folder(self, folder: Path | None) -> None:
        """Make ``folder`` the one the next plates go in: the parent of the folder the operator chose (m5 §33 D4, D5)."""
        with self._lock:
            self._plates_folder = folder

    def map_frame_basis(self) -> FrameBasis | None:
        """The map objective's kept camera calibration as the estimate's basis, or ``None`` (m5 §33 D7).

        The pixel size and the frame's shape of the calibration the stand keeps for the recipe's
        map objective, read from the store without the stand: ``None`` when the profile names no
        recipe objectives, when nothing is kept, when the record cannot be read
        (``KeptError``, a store that cannot be found) and when its result is not a
        ``CameraCalibration`` of that objective. The store's reason is not an error here: the
        estimate is a help, the scan's own disk check at its start is the authority, and a
        missing basis only makes the check say so (``FOLDER_SPACE_UNKNOWN``). There is no age
        rule: an old calibration's pixel size is still its size, and the number is an upper
        bound labelled as assumed.
        """
        label = self._profile.recipe.map_label
        if label is None:
            return None
        profile = self._profile.microscope.name
        try:
            record = read_kept(
                "camera-calibration",
                profile=profile,
                objective=label,
                root=stand_data_root(),
            )
        except (KeptError, RuntimeError) as exc:  # StandDataError is a RuntimeError
            log.info("no basis for the plate folder's estimate: %s", _one_line(exc))
            return None
        if record is None:
            return None
        try:
            kept = CameraCalibration.model_validate(record.result)
        except ValidationError:
            return None
        if kept.objective != label:
            return None
        return FrameBasis(label, kept.pixel_size_um, kept.image_shape_px)

    @property
    def is_closed(self) -> bool:
        """Whether ``close()`` ran: from then on every activity is refused (``the page is closed``)."""
        return self._closed

    @property
    def running(self) -> str | None:
        """The name of the activity that goes, or ``None``; read without the lock, as ``refuse_if_busy`` reads it (FM-70)."""
        current = self._current_run
        return None if current is None else current[0]

    @property
    def suggested(self) -> Mapping[str, _Suggestion]:
        """The profile's ``[suggest]`` entries that passed the registry's check, by plugin (m5 §8.3)."""
        return self._suggested

    @property
    def suggest_problems(self) -> tuple[str, ...]:
        """A line for each ``[suggest]`` entry the check refused, for ``view().problems``."""
        return self._suggest_problems

    @property
    def goto_answer(self) -> GotoAnswer | None:
        """What the last *Go to* said for the row of its well, as it is now (m5 §17.12.3).

        The same value ``status().goto_answer`` carries, without reading the stand: a redraw
        that follows a capture or a registration shows the row's new answer at once and not at
        the next tick.
        """
        with self._lock:
            return self._goto_answer

    def say_goto(self, text: str, answer: GotoAnswer | None) -> int:
        """Replace the drive's line and the row's answer together, under the lock (m5 §29.3).

        Returns ``activities_ended`` read in the same section: what ``goto()`` compares after
        its ``run`` (``settle_goto``).
        """
        with self._lock:
            self._goto = text
            self._goto_answer = answer
            return self._ended

    def settle_goto(self, ended: int, well: str, estimated: bool, going: str) -> None:
        """``goto()``'s section after its ``run`` (m5 §29.3).

        When no activity runs and none has ended since ``ended``, the run was refused before a
        thread started (no stand, a parameter, a checkpoint): its outcome is the answer. An
        activity that started, or has already ended and said its own outcome, is left alone.
        """
        with self._lock:
            if self._current_run is None and self._ended == ended:
                self._goto = self._outcome or going
                if self._outcome:
                    self._goto_answer = GotoAnswer(
                        well,
                        "refused",
                        estimated,
                        self._outcome.removeprefix("goto-well: "),
                    )

    def drop_goto_answer(self) -> None:
        """The row's answer to the last *Go to* is about the centres as they were: a capture or a forgotten centre ends it (m5 §17.12.3).

        For every tab at once, and not a marker each tab keeps (FM-225): ``At A1.`` is true
        until the operator captures A1 or forgets it, and a refusal for an unplaced map is not
        the word of a map whose centres changed. The drive bar's own line, ``goto``, stays
        until the next drive, a plate change, a registration or *Refresh*.
        """
        with self._lock:
            self._goto_answer = None

    @property
    def engage_answer(self) -> EngageAnswer | None:
        """How the latest autofocus engage ended (#1134); no device is read.

        ``None`` before any, and while one that was asked has not ended. Live's worker keeps a
        second engage waiting while it runs the first, so the first's end is not what the stand
        comes to: a view that said it would leave ``did not lock`` over a locked autofocus.
        """
        with self._lock:
            answer = self._engage_answer
            answered = 0 if answer is None else answer.number
            return answer if self._engages_asked <= answered else None

    def _keep_engage(self, reached: bool, text: str) -> None:
        """Replace the engage's answer by the next one; never called with ``_lock`` held."""
        with self._lock:
            number = (
                1 if self._engage_answer is None else self._engage_answer.number + 1
            )
            self._engage_answer = EngageAnswer(number, reached, text)

    def _engage_and_keep(self) -> DriveResult:
        """``drive.engage_autofocus``, and how it ended kept for the view that asked (#1134).

        A raise is kept as the line the strip says of it, as text (FM-98), and raised again for
        ``_drive_outcome`` to say. Every way out keeps an answer, also one that is no
        ``Exception``: an engage asked and never answered would leave every later one unsaid,
        since ``engage_answer`` waits for as many answers as were asked (#1169).
        """
        reached = False
        text = f"{ENGAGE_ACTIVITY} did not end"
        try:
            result = drive.engage_autofocus(self._stand())
            reached, text = result.reached, result.text
        except Exception as exc:
            text = f"{ENGAGE_ACTIVITY}: {type(exc).__name__}: {_one_line(exc)}"
            raise
        finally:
            self._keep_engage(reached, text)
        return result

    def _registered_for(self, page: PageHooks, doc: RunDocument) -> PlateResult | None:
        """The registered plate a turn is capped by: ``page``'s, or for ``NO_PAGE`` the usable ``plate`` slot, whatever plate it names (m5 §29.3)."""
        if page is NO_PAGE:
            found: PlateResult | None = self.slot(doc, "plate", PlateResult, [])
            return found
        return page.registered_plate(doc)

    def _turn(self, label: str, confirm: bool, page: PageHooks) -> DriveResult:
        """``_turn_body`` with ``page``'s registered plate for its ceiling: a drive bar's turn, as its own activity or handed to Live.

        The page is the activity's for the time of the turn only and is given back after it,
        on the worker that runs it (m5 §29.2 D3): a turn handed to Live runs inside Live's
        activity, whose page is not the one that asked for the turn.
        """
        before, self._activity_page = self._activity_page, page
        try:
            return self._turn_body(label, confirm=confirm)
        finally:
            self._activity_page = before

    @property
    def activities_ended(self) -> int:
        """How many activities (runs, snaps, live sessions, drive actions) have ended since the page began.

        A drive action handed to the live worker is not an activity (m5 §6.3), and
        is not counted.

        What every session compares to see that something ended while it was not
        looking: a tool that takes less than a tick is never seen running by a
        second tab, and its record, its result card and the checklist are new all
        the same (FM-151).
        """
        return self._ended

    @property
    def run_doc(self) -> Path:
        """The run document's path, made absolute where the server runs (m5 §8.4).

        What the operator reads on the page and what a copied command names:
        a relative ``--run-doc`` would mean another file from another folder.
        Symbolic links are not resolved: it is the path as the command was given.
        """
        return self._run_doc.absolute()

    @journalled("run", "plugin", "params", "resume", "afresh")
    def run(
        self,
        plugin: str,
        params: Sequence[str],
        *,
        resume: bool = False,
        afresh: bool = False,
        count_cells: Sequence[str] | None = None,
        preset: LoadedPreset | None = None,
        page: PageHooks = NO_PAGE,
    ) -> None:
        """Run ``plugin`` with ``key=value`` strings, as ``smc run`` would, in one worker thread.

        What ``smc run`` checks before it opens the stand is checked here before a
        thread starts: the plugin, its parameters, the run document and what the
        plugin reads. A refusal there is the ``outcome`` (``<plugin>: <Type>:
        <message>``); nothing is written and no thread starts. What the run does is
        shown by ``status()``. ``smc run`` opens the stand for every plugin, so a
        run with the stand closed is the outcome ``<plugin>: the stand is not
        connected``.

        The page never starts a stage afresh over a checkpoint that ``smc run
        --resume`` could still continue (#252): a stage whose record is ``stopped``
        or ``failed`` with such a checkpoint is the outcome ``<plugin>: <status>
        with a checkpoint: continue it with ...``, and nothing is written. It is
        not an exception, and ``view().blocked`` says the same beforehand.

        ``resume`` continues the stage's checkpoint, as ``smc run --resume`` does: the
        runner's own checks (``check_ready(..., resume=True)``: the parameters, the profile,
        a dry run's checkpoint, a stale record) refuse it, said as the outcome, and the page
        adds none of its own (m5 §17.12 D17). ``afresh`` is the one deliberate way a click
        gives a checkpoint up: it skips the checkpoint refusal for this call, and only this
        one. The Scan screen's *Start again* passes it on its second click, and nothing else
        in the page does (FM-172).

        ``count_cells`` (the cells pairs *Run all that are left* would give ``cells`` now) makes
        a run of ``scan`` count the cells as it goes (m5 §27.2 D3): a worker beside the scan,
        its finish, then ``cells`` with the same pairs, as one activity. The pairs are parsed
        here, at the click; in a dry run, or when they do not parse, the scan runs without
        counting and ``status().live_off`` says why (D1, D2). ``None`` is a plain run, and a
        plain run of ``scan`` drops the page's latest worker (D5).

        ``preset`` is the preset the page read at the click (``PlatePage.preset``), whose
        name the record keeps (m5 §10.5); ``page`` is the page whose refusals and follow-up
        the run takes (m5 §29.3), ``NO_PAGE`` for none.

        Raises:
            ValueError: ``resume`` and ``afresh`` together, or ``count_cells`` for a plugin
                that is not ``scan``, before anything is read or started.
            RuntimeError: A run is going (``<plugin> is running``), or the page is
                closed.
        """
        if resume and afresh:
            raise ValueError(
                f"{plugin}: continue the checkpoint or start afresh, not both"
            )
        if count_cells is not None and plugin != "scan":
            raise ValueError(
                f"{plugin}: the cells are counted as a scan goes, not during {plugin}"
            )
        self.refuse_if_busy()
        # Read at the click, not when the worker starts: the preset the operator
        # saw loaded is the one the record names (m5 §10.5).
        named = None if preset is None else preset.file.name
        prepared = self._prepare(
            plugin, params, resume=resume, afresh=afresh, page=page
        )
        if isinstance(prepared, str):
            self.say(prepared)
            return
        entry, parsed, planned = prepared
        counting: _Counting | str | None = None
        if count_cells is not None:
            counting = self._counting(count_cells)
        if isinstance(counting, _Counting):
            self._start_activity(
                plugin,
                lambda event: self._count_as_it_scans(
                    counting, entry, parsed, event, named, resume, planned
                ),
                page,
            )
            return
        # A plain run of the scan, or one that cannot count: the worker of the last
        # counting scan goes with the record it counted (FM-244), and ``live_off`` says
        # why this one counts nothing.
        off = "" if counting is None else counting

        def body(event: threading.Event) -> str:
            if plugin == "scan":
                with self._lock:
                    self._live_worker = None
                    self._live_off = off
            return self._run_plugin(
                plugin, entry, parsed, event, named, resume=resume, planned=planned
            ).outcome

        self._start_activity(plugin, body, page)

    def _counting(self, pairs: Sequence[str]) -> _Counting | str:
        """What a counting scan needs, read at the click, or why this scan counts nothing (m5 §27.2 D2).

        The pairs are parsed once with ``CellsParams``; the same pairs go to the ``cells``
        stage after the scan, so that the worker's lines carry the identity and the threshold
        that stage compares. The plan is the one the scan reads, read now. A dry run takes no
        frame (``COUNT_CELLS_DRY``); pairs that do not parse are never a refusal of the scan
        (``COUNT_CELLS_UNPARSED``). Never raises for the pairs (FM-113): a validator is code
        nobody here reviewed, and what it raises is the line, the text only (FM-98).
        """
        if self._dry_run:
            return COUNT_CELLS_DRY
        given = tuple(pairs)
        try:
            params = parse_params(CellsParams, given)
        except Exception as exc:
            error = (
                "; ".join(" ".join(p.split()) for p in exc.problems)
                if isinstance(exc, ParamsError) and exc.problems
                else f"{type(exc).__name__}: {_one_line(exc)}"
            )
            return COUNT_CELLS_UNPARSED.format(error=error)
        doc, unreadable = self.document()
        record = None if unreadable is not None else doc.provider("scan-plan")
        plan = None if record is None else _scan_plan_of(record)
        if plan is None:
            # ``check_ready`` passed the scan's plan a moment ago; a document changed in
            # between (another tab, a terminal) is said, never raised (Beyond the plan).
            return (
                "Cells are not counted as the scan goes: the scan plan could not be "
                "read."
            )
        return _Counting(params=params, pairs=given, plan=plan)

    def _counting_listeners(self, live: LiveCells) -> _FrameListeners:
        """The ``on_frame`` of a counting scan: the page's frame holder, then the worker (m5 §27.2 D6).

        Two bound methods, of the holder and of the worker, never of the page (FM-92).
        """
        return _FrameListeners(self._shown.put, live.put)

    def _count_as_it_scans(
        self,
        counting: _Counting,
        entry: PluginEntry,
        parsed: PluginParams,
        event: threading.Event,
        preset: str | None,
        resume: bool,
        planned: int | None,
    ) -> str:
        """The counting scan's body, on the worker: the scan, the finish, then ``cells`` (m5 §27.2 D3, D4).

        1. A worker beside the scan, kept as the page's latest, with the next generation.
        2. The scan as today, its frames handed to the page's holder and to the worker.
        3. Whatever the scan did, in a ``finally``: the activity becomes ``cells`` (the strip
           and a STOP name the counting from here, and a STOP during the finish is not a scan
           stopped), then ``finish()``, always with its bound, which closes the worker's store.
        4. Only when the scan ended ``done`` and STOP was not pressed: ``cells`` with the same
           pairs and the scan's preset, a refusal said and never raised.

        A STOP that ended the scan is noted for the scan **before** the activity is named
        ``cells``: ``_work`` notes it for the activity going when it ends, which is ``cells``
        by then, and the Scan screen must still say the scan was stopped (FM-64, #716's second
        criterion). The page's lock is held for its own fields only, never across the worker's
        calls (FM-70).
        """
        with self._lock:
            self._live_generation += 1
            generation = self._live_generation
            self._live_worker = None
            self._live_off = ""
        live = LiveCells(self.run_doc.parent, counting.plan, counting.params)
        try:
            live.start()
        except Exception as exc:
            # A worker that cannot start (no thread left) costs the scan nothing: it runs
            # without counting, and the screen says why (Beyond the plan). The text only (FM-98).
            why = f"{type(exc).__name__}: {_one_line(exc)}"
            log.warning("cells during the scan: the worker did not start (%s)", why)
            with self._lock:
                self._live_off = (
                    f"Cells are not counted as the scan goes: the worker did not start "
                    f"({why})."
                )
            return self._run_plugin(
                "scan", entry, parsed, event, preset, resume=resume, planned=planned
            ).outcome
        holder = _LiveWorker(
            live=live,
            generation=generation,
            started_utc=datetime.now(timezone.utc),
            scanning=True,
        )
        with self._lock:
            self._live_worker = holder
        scan = _Ended("Scan failed: it did not start", "failed")
        try:
            scan = self._run_plugin(
                "scan",
                entry,
                parsed,
                event,
                preset,
                resume=resume,
                planned=planned,
                on_frame=self._counting_listeners(live).put,
            )
        finally:
            with self._lock:
                if self._live_worker is holder:
                    # The attempt the scan's record holds now (``_note_attempt``): the counts
                    # are of that record and go with it (FM-244, ``_drop_another_scans_worker``).
                    self._live_worker = replace(
                        holder, scanning=False, attempt=self._attempts.get("scan")
                    )
                if event.is_set():
                    self._stopped_activity.add("scan")
            self._begin_tool("cells", event)
            if event.is_set():
                with self._lock:
                    # ``_begin_tool`` drops the progress, which is the tool before's in a chain.
                    # After a STOP no ``cells`` runs and the activity ends at once: the Scan
                    # screen keeps the scan's last report, as a scan that does not count keeps
                    # it (Beyond the plan). Otherwise the strip says ``cells is running``.
                    if self._progress is None:
                        self._progress = self._reported.get("scan")
            try:
                live.finish(timeout_s=LIVE_FINISH_TIMEOUT_S, stop=event)
            except Exception as exc:
                # The worker's own bug: the frames are `cells`' to detect after the scan, and
                # the scan's outcome is kept. The text only (FM-98).
                log.warning(
                    "cells during the scan: the finish failed (%s: %s)",
                    type(exc).__name__,
                    _one_line(exc),
                )
        outcome = scan.outcome
        if scan.status != "done":
            return outcome
        if event.is_set():
            return (
                f"{outcome}; the cells were not counted to the end (STOP): run Count "
                f"the cells on the Results screen"
            )
        prepared = self._prepare("cells", counting.pairs)
        if isinstance(prepared, str):
            return f"{outcome}; {prepared}"
        cells = self._run_plugin(
            "cells", prepared.entry, prepared.parsed, event, preset
        )
        return f"{outcome}; {cells.outcome}"

    def _prepare(
        self,
        plugin: str,
        params: Sequence[str],
        *,
        resume: bool = False,
        afresh: bool = False,
        doc_path: Path | None = None,
        page: PageHooks | None = None,
    ) -> _Prepared | str:
        """What ``smc run`` checks before it opens the stand, for one tool: the plugin and its parameters, or the outcome that refuses it.

        A ``str`` is the outcome ``run`` sets for that refusal (``<plugin>: <why>``),
        and nothing was written. The checks are in one place so that a single run and
        a chain refuse with the same code and the same words (m5 §17.11.2): the order is
        the stand, the plate's gate, ``plate-walls``' refusal, the plugin and its
        parameters, ``check_ready`` and last a checkpoint. Never raises for a plugin's
        or a document's fault (FM-98, FM-113): text, so that no traceback is kept.

        ``resume`` asks ``check_ready`` the resume's own questions (its ``ResumeError`` is the
        outcome) and, since the checkpoint is what it continues, no checkpoint refusal;
        ``afresh`` skips the checkpoint refusal alone (``run``). A chain passes neither.

        ``doc_path`` is the run document the tool is run into when it is not the page's own
        (the block's calibration of an objective, m5 §18.6 D14): ``check_ready`` and the
        checkpoint are asked of **that** document, and the page's own is not read here for it.
        The refusals above it are the page's own tools' and are asked as for any run.

        ``page`` is the page whose own refusals and calibration the tool is asked (m5 §29.3):
        ``None`` is the page of the activity that goes, as a chain's next tool and the recipe's
        actions are prepared on the worker; a click passes its own before the activity starts.
        """
        if self._microscope is None:
            return f"{plugin}: {NOT_CONNECTED}"
        if (resume or afresh) and self.halted():
            # The run would fail at its first move: a resume's record keeps its checkpoint,
            # but a run afresh has already written over it by then (m5 §17.12 D17). The
            # buttons wait for *Resume*; a click that arrives anyway is refused here (FM-169).
            return f"{tool_title(plugin)}: {SCAN_HALTED}"
        # The page's own refusals, in its order (m5 §29.3): after the stand's and the halt's,
        # before the kept focus map and the parameters, each the whole outcome line, nothing
        # written (FM-169). A click on a disabled button still arrives here.
        hooks = self._activity_page if page is None else page
        refusal = hooks.refusal(plugin, params)
        if refusal is not None:
            return refusal
        profile = self._profile.microscope.name
        dry_run = self._dry_run
        if doc_path is None:
            # The tool reads the file, not ``document()``: a registration judged wrong is taken
            # out of it first, or nothing runs (timelapse §4.5.5 D92).
            unwritten = self._write_what_was_judged()
            if unwritten is not None:
                return f"{tool_title(plugin)}: {unwritten}"
            # A map scan of the page's own document is given the focus map the page kept, before
            # the pairs are parsed (m5 §25 D3): the tool refuses ``cell_focus=map`` without one.
            params = self.with_kept_focus_map(plugin, params)
        try:
            entry = load(plugin, self._entry_points)
            try:
                parsed = parse_params(entry.plugin.Params, params)
            except ParamsError as exc:
                # parse_params knows the model, not the plugin: name the plugin, as
                # `smc run` does, so the advice (--show-params) is for the right one.
                raise ParamsError(plugin, exc.problems) from None
            except Exception as exc:
                # A third party's validator is code nobody here reviewed, and pydantic
                # turns only ValueError and AssertionError into a validation error:
                # any other exception is the plugin's, and an outcome, never a click
                # that ends with no word (FM-113).
                return f"{plugin}: {type(exc).__name__}: {_one_line(exc)}"
            doc = RunDocument.load_or_new(doc_path or self._run_doc)
            if (
                plugin == "scan-plan"
                and doc_path is None
                and isinstance(parsed, ScanPlanParams)
            ):
                # The one place the page's own ``scan-plan`` gets the document of the plan's
                # objective (m5 §18.6 D24): every way to run the tool comes here, and the
                # decision is read at the click, never a copy a view made (FM-177, FM-151).
                chosen = hooks.plan_calibration(doc, parsed)
                if chosen.refusal is not None:
                    return f"{tool_title(plugin)}: {chosen.refusal}"
                if chosen.path is not None:
                    # A typed ``calibration=null`` is the same as none: the pair is replaced
                    # and never met by a second one (``'calibration' given twice``).
                    parsed = parse_params(
                        entry.plugin.Params,
                        [
                            *(pair for pair in params if pair != "calibration=null"),
                            f"calibration={chosen.path}",
                        ],
                    )
            check_ready(
                entry.plugin,
                doc,
                parsed,
                profile=profile,
                dry_run=dry_run,
                resume=resume,
            )
            # A reuse of the document this run writes would replace its own source (F15,
            # #626): the runner refuses it too, and this one writes nothing, at the click.
            check_run_doc(entry.plugin, parsed, doc_path or self._run_doc)
            moved = self._measured_before_the_connection(
                entry.plugin, doc, resume=resume, params=parsed
            )
            if moved is not None:
                return f"{tool_title(plugin)}: {moved}"
            # After `check_ready`, so that a stage that reads what is not usable says
            # that first, as `view().blocked` does. The stand's capabilities are the
            # runner's, in the worker, and come after.
            kept = reachable_checkpoint(
                entry.plugin.name, doc, profile=profile, dry_run=dry_run
            )
        except (PluginError, RunDocumentError) as exc:
            # Text, never the error (FM-98).
            return f"{plugin}: {type(exc).__name__}: {_one_line(exc)}"
        if kept is not None and not (resume or afresh):
            return f"{plugin}: {_checkpoint_reason(plugin, kept)}"
        planned = None
        if resume and entry.plugin.name == "scan":
            # The plan the scan reads (its upstream ``scan-plan``), read in the same document
            # ``check_ready`` passed: a resume refuses a plan changed since the stop.
            record = doc.provider("scan-plan")
            plan = None if record is None else _scan_plan_of(record)
            # The fields of the plan's wells only: the scan's `wells_to_scan` drops a field of
            # a well the plan does not list, and `_on_progress` adds `planned - total` back to
            # a resumed run's counts, so a field of such a well (an edited run document) would
            # offset every count by one (m5 §17.12.11).
            if plan is not None:
                scanned_wells = frozenset(plan.wells)
                planned = sum(1 for field in plan.fields if field.well in scanned_wells)
        return _Prepared(entry, parsed, planned)

    def _measured_before_the_connection(
        self,
        plugin: Plugin[Any, Any],
        doc: RunDocument,
        *,
        resume: bool,
        params: PluginParams | None = None,
    ) -> str | None:
        """Why ``plugin`` may not use a place in ``doc``: it was measured before this connection, on a stand whose XY restarts (timelapse §4.5 D60).

        ``goto-point`` reads no slot, and its target is a mark placed on the scan's mosaic,
        in the registered plate's frame: it is judged on both records, since a plate registered
        again does not make the mark current (§4.5.5 D75), and a mark the document held at
        the connection is refused whatever was measured since. ``params`` are the run's: a tool
        started afresh at the places of its own old record is refused too, and so is one given
        the place of such a mark in a parameter its ``places_in`` names (D91). ``None`` on
        every other stand and in a dry run.
        """
        stand = self._microscope
        if stand is None:
            return None
        old = list(
            before_the_connection(plugin, doc, stand, resume=resume, params=params)
        )
        since = self.places_count_from
        if since is not None and any(
            self._is_a_mark_from_before(doc, place)
            for name in getattr(plugin, "places_in", ())
            for place in getattr(params, name, None) or ()
        ):
            return MARK_PLACED_BEFORE
        if plugin.name == "goto-point" and since is not None:
            if self._is_a_mark_from_before(doc, params):
                return MARK_PLACED_BEFORE
            for slot in ("plate", "scan"):
                record = doc.provider(slot)
                # A record a killed process left has no end: its start is as old.
                if (
                    record is not None
                    and (record.finished_utc or record.started_utc) < since
                ):
                    old.append(record)
        if not old:
            return None
        # The one whose words unblock all of them (D74): the tool's own, else the last made
        # after the plate, since each tool up to it is run again; the plate when it is alone.
        worst = max(
            old,
            key=lambda record: (
                record.plugin == plugin.name,
                record.provides != "plate",
                record.finished_utc or record.started_utc,
            ),
        )
        return measured_before(
            worst.provides, tool_title(worst.plugin), own=worst.plugin == plugin.name
        )

    def _marks_held(self) -> frozenset[tuple[str, float, float]] | None:
        """The run document's marks now, as ``_marks_before`` keeps them; ``None`` when it cannot be read (timelapse §4.5.5 D90)."""
        doc, unreadable = self.document()
        if unreadable is not None:
            return None
        return frozenset(_mark_key(mark) for mark in doc.marks)

    def _is_a_mark_from_before(self, doc: RunDocument, point: object) -> bool:
        """Whether ``point`` (its ``x_um`` and ``y_um``) is a mark the document held when the session took the stand, and none placed since (D75).

        ``write_stage`` keeps the marks, so a plate and a scan made again leave the old ones
        in the list, and their records' times say nothing of them. A document that could not
        be read at the connection makes every mark one from before.
        """
        at = (getattr(point, "x_um", None), getattr(point, "y_um", None))
        here = [mark for mark in doc.marks if (mark.x_um, mark.y_um) == at]
        before = self._marks_before
        return bool(here) and (
            before is None or all(_mark_key(mark) in before for mark in here)
        )

    def halted(self) -> bool:
        """Whether the stand is halted now (a STOP not yet cleared by ``resume()``), read inside a read a Disconnect waits for.

        It reads ``Microscope.state()``, which reads every device, for one executor flag, and
        there is no ``halted`` on the facade to read instead (m5 §17.12.11, measured on
        ``main`` at ``909db32``): ``Executor.halted`` is private to ``Microscope``, and a
        property on the facade would be a public accessor in ``smc.hardware`` for 0.4 ms at an
        idle click (FM-239). ``run()`` has refused a busy page before it gets here
        (``_refuse_if_busy``), so no activity holds the camera and the read waits for nothing.
        It runs only for a resume or a run afresh, once per click.
        """
        with self.reading() as microscope:
            return microscope is not None and microscope.state().halted

    def turret_label(self, *, log_failure: bool = True) -> str | None:
        """The objective in place, read from the turret now; ``None`` when the stand is closed or the read fails."""
        with self.reading() as microscope:
            if microscope is None:
                return None
            return _objective_in_place(microscope, log_failure=log_failure)

    @journalled("run-chain", "plugins", "label")
    def run_chain(
        self,
        plugins: Sequence[str],
        params: Mapping[str, Sequence[str]],
        *,
        label: str = RUN_ALL_LABEL,
        preset: LoadedPreset | None = None,
        page: PageHooks = NO_PAGE,
    ) -> None:
        """Run the tools of ``plugins`` that are not done, in order, as one activity (m5 §17.11.2).

        Each tool is ``run`` as a single click would run it: the same checks and the same
        refusals (``_prepare``), the same record. The chain goes on while a tool ends
        ``done`` and stops at the first that does not (failed, stopped, refused), and
        at a STOP, which it looks at after each tool and before the next. A tool whose
        slot is ``ok`` in the run document read now is never run, **unless a tool left
        before it feeds it** (``_chain_left``): running that one makes it out of date, and
        the chain would end with a tool it made out of date and did not run (m5 §17.12 D14,
        #446). ``params`` are the pairs of each tool, read by the view at the click; a tool
        with no entry runs with none.

        It is one activity, named after the tool that goes, so that a second run, a snap
        or a close is refused or stops it the whole time, between two tools too. What it
        came to is the outcome: ``<label>: done in <s> s (<titles>)``, or where it stopped.
        With the stand closed, no step asked for, a run document that cannot be read, a
        checkpoint it would drop, or nothing left, the outcome says so and nothing starts.

        ``label`` is the name of the button that started the chain (``RUN_ALL_LABEL`` for
        *Run all that are left*, *Measure the time*'s for its chain): every outcome begins with
        it and ``ChainStatus.label`` keeps it, so that the strip names the right button and the
        screen of that button draws the chain's line (m5 §17.12.11 D31, FM-151).
        ``preset`` and ``page`` are as ``run``'s: every record of the chain names the preset,
        and every tool is asked the page's refusals.

        Raises:
            RuntimeError: An activity is going (``<name> is running``), or the page is
                closed.
        """
        self.refuse_if_busy()
        if self._microscope is None:
            self.say(f"{label}: {NOT_CONNECTED}")
            return
        if not plugins:
            # The view passes none when no Results tool loaded, and a click on its disabled
            # button still arrives here (FM-169): "every step is done" would be false.
            self.say(f"{label}: no step was asked for")
            return
        # Read now and not from a view's list, which a second tab may have made stale: a tool
        # that is `ok` here is never run again by the chain.
        doc, unreadable = self.document()
        if unreadable is not None:
            # `_document()` answers an unreadable file with an empty one, which would read every
            # tool as `not run` and run the ones that are `ok` again over a lock that is gone by
            # the time `_prepare` reads it (FM-24). `_prepare` refuses such a document at the
            # first tool; the chain refuses it before it decides what is left.
            self.say(f"{label}: {_flat(unreadable)}")
            return
        left = self._chain_left(plugins, doc)
        if not left:
            self.say(f"{label}: nothing is left: every step is done")
            return
        if (dropped := self._chain_drops_a_checkpoint(left, doc)) is not None:
            # A chain is one click: it never makes out of date a checkpoint that `--resume`
            # (or *Continue the scan*) could still continue (FM-172, adversarial review of
            # #470: *Measure the time* lays the fields out again, and the stopped scan read them).
            self.say(f"{label}: {dropped}")
            return
        # Read at the click, as `run` reads it: every record of the chain names the preset
        # the operator saw loaded (m5 §10.5).
        named = None if preset is None else preset.file.name
        pairs = {tool: tuple(given) for tool, given in params.items()}
        self._start_activity(
            left[0],
            lambda event: self._run_chain(left, pairs, named, event, label),
            page,
        )

    def _chain_left(self, plugins: Sequence[str], doc: RunDocument) -> tuple[str, ...]:
        """The tools of ``plugins`` a chain runs: those not ``ok``, and each ``ok`` one that a tool left before it feeds (m5 §17.12 D14).

        *Feeds* is the plugins' own ``reads`` and ``reads_optional``, the rule the runner
        uses to call a result out of date (``RunDocument.is_stale``): an ``ok`` ``report``
        that read the route as absent is made out of date by a ``route`` the chain now runs,
        and a chain that left it would end with a tool that is no longer ``ok`` and that it
        did not run (#446's ``## Plan deviation``). Taken in the chain's order and
        transitively: a tool joins ``left`` before the next is looked at, so what it provides
        feeds the later ones. A name no plugin has provides itself and reads nothing.
        """
        checklist = {item.slot: item.state for item in self.checklist(doc)}
        registry = self.registry().plugins
        left: list[str] = []
        made_again: set[str] = set()
        for tool in dict.fromkeys(plugins):
            entry = registry.get(tool)
            slot = tool if entry is None else entry.plugin.provides
            reads = (
                set()
                if entry is None
                else {*entry.plugin.reads, *entry.plugin.reads_optional}
            )
            if checklist.get(slot) != "ok" or reads & made_again:
                left.append(tool)
                made_again.add(slot)
        return tuple(left)

    def _chain_drops_a_checkpoint(
        self,
        left: Sequence[str],
        doc: RunDocument,
        *,
        running: Collection[str] | None = None,
    ) -> str | None:
        """Why running ``left`` would put a stopped or failed stage's reachable checkpoint out of date, or ``None``.

        A stage that holds a checkpoint ``reachable_checkpoint`` finds reads, through the
        closure of ``_slot_closure``, what a tool of ``left`` provides, and the chain does not
        run that stage itself: the chain's end would leave it stale, and its checkpoint lost to
        ``--resume`` (FM-172). The first such tool, in the chain's order. The closure is the
        same rule the notes use (``_checkpoint_feeders``): a chain of ``timing`` alone is
        refused over a stopped scan, which reads the plan that reads the timings (m5 §17.12.11
        D30). ``running`` are the stages the caller continues itself, ``left`` when ``None``
        (a chain runs each of its tools); the recipe continues only the one it goes on with.
        """
        feeders = self.checkpoint_feeders(
            doc, running=left if running is None else running
        )
        for tool in left:
            found = feeders.get(tool)
            if found is None:
                continue
            stage, status = found
            way = (
                "Continue the scan or Start again, on the Scan screen, first"
                if stage == "scan"
                else f"continue it first (smc run {stage} --resume)"
            )
            return (
                f"{tool_title(tool)} would put the checkpoint of the "
                f"{self.end_word(stage, status, doc)} {tool_title(stage)} out of date: {way}"
            )
        return None

    def end_word(self, stage: str, status: StageStatus, doc: RunDocument) -> str:
        """The word for how ``stage`` ended: the Scan screen's for the scan, else the record's status (found on the one-off session of #499).

        A STOP that lands in a move ends the scan's record ``failed`` (FM-64) and the Scan screen
        says ``Stopped by STOP``: a note that said ``the failed scan`` beside it would name one
        state two ways. The scan's ``ScanEnd.kind`` is the word the screen uses; any other stage
        has only its record.
        """
        if stage == "scan":
            end = self.scan_end(doc)
            if end is not None:
                return end.kind
        return status.value

    def _slot_closure(self, stage: str) -> frozenset[str]:
        """The slots ``stage`` reads, directly or through the tools that provide them (m5 §17.12.11 D30).

        The stage's plugin's ``reads`` and ``reads_optional``, then those of every registered
        plugin that provides one of the slots found, and so on, with a visited set (the
        declared reads can loop). ``RunDocument.is_stale`` is transitive by the records' own
        reads; the plugins' declared ones are what the page can know before a run, so a run of
        any tool that provides a slot of the closure makes the stage's record stale. A slot no
        registered plugin provides stays in the set. A stage that is not registered reads nothing.
        """
        plugins = self.registry().plugins
        entry = plugins.get(stage)
        if entry is None:
            return frozenset()
        providers: dict[str, list[str]] = {}
        for name, other in plugins.items():
            providers.setdefault(other.plugin.provides, []).append(name)
        found: set[str] = set()
        todo = [*entry.plugin.reads, *entry.plugin.reads_optional]
        while todo:
            slot = todo.pop()
            if slot in found:
                continue
            found.add(slot)
            for name in providers.get(slot, ()):
                provider = plugins[name].plugin
                todo.extend((*provider.reads, *provider.reads_optional))
        return frozenset(found)

    def checkpoint_feeders(
        self, doc: RunDocument, *, running: Collection[str] = ()
    ) -> dict[str, tuple[str, StageStatus]]:
        """For each registered tool whose run puts a reachable checkpoint out of date: the first such stage and its status (m5 §17.12.11 D30).

        A stage counts when ``reachable_checkpoint`` finds a checkpoint ``--resume`` can still
        continue (the profile, a dry run's, a stale record) and the tool's ``provides`` is in
        the stage's ``_slot_closure``. The stage that is first in the registry's order names the
        tool; the tool itself and the stages in ``running`` (a chain runs those itself, and they
        are made again) are never the stage. The one rule of the chain's refusal
        (``_chain_drops_a_checkpoint``) and of the notes under the buttons (``view()``). A
        closure is built only for a stage that holds a checkpoint, so that a page with none
        pays what ``_blocked``'s own loop pays.
        """
        registry = self.registry().plugins
        profile = self._profile.microscope.name
        kept: dict[str, tuple[StageStatus, frozenset[str]]] = {}
        for stage in registry:
            if stage in running:
                continue
            status = reachable_checkpoint(
                stage, doc, profile=profile, dry_run=self._dry_run
            )
            if status is not None:
                kept[stage] = (status, self._slot_closure(stage))
        feeders: dict[str, tuple[str, StageStatus]] = {}
        if not kept:
            return feeders
        for tool, entry in registry.items():
            slot = entry.plugin.provides
            for stage, (status, closure) in kept.items():
                if stage != tool and slot in closure:
                    feeders[tool] = (stage, status)
                    break
        return feeders

    def _run_chain(
        self,
        tools: tuple[str, ...],
        params: Mapping[str, Sequence[str]],
        preset: str | None,
        event: threading.Event,
        label: str = RUN_ALL_LABEL,
    ) -> str:
        """The chain's worker body: each tool through ``_prepare`` and ``_run_plugin``; the outcome as text.

        The activity's event is each tool's ``stop``. It is looked at **before** every tool
        and after the last, and not only inside the plugin: a STOP that lands between two
        tools, or on a tool that ignores it and ends ``done``, would otherwise be lost
        and the next tool would start (FM-226's entry). ``_lock`` is never held across
        ``_prepare``, a run or a device call (FM-70). Whatever this code itself raises is
        the outcome ``<label>: <message>``, the text and never the exception
        (FM-98), and the tool whose turn it was ends ``failed``, so that the Results screen
        says which tool the chain stopped at and not that a STOP nobody pressed ended it; the
        chain's status is closed in ``finally``, so no tool is left ``current``. Every status
        it builds carries ``label``, the button's name (m5 §17.12.11 D31).
        """
        started = time.monotonic()
        ended: list[ChainEnd] = []
        stopped_before: str | None = None
        turn: str | None = None
        try:
            with self._lock:
                self._chain = ChainStatus(tools, (), tools[0], label)
            for tool in tools:
                if event.is_set():
                    stopped_before = tool
                    break
                turn = tool
                self._begin_tool(tool, event)
                prepared = self._prepare(tool, params.get(tool, ()))
                if isinstance(prepared, str):
                    end = ChainEnd(tool, "refused", prepared)
                else:
                    result = self._run_plugin(
                        tool, prepared.entry, prepared.parsed, event, preset
                    )
                    # A STOP that landed in a move ends the record `failed` (FM-64), and
                    # the chain says what happened: stopped, not failed.
                    end = ChainEnd(
                        tool,
                        "stopped" if result.stopped_by_stop else result.status,
                        result.outcome,
                        # Only a tool that ended `done` has an assumption to say (FM-154).
                        result.assumed if result.status == "done" else (),
                    )
                ended.append(end)
                following = tools[len(ended)] if len(ended) < len(tools) else None
                with self._lock:
                    # The tool about to start stays `current` through the gap, so that
                    # a tick there does not read the chain as stopped.
                    self._chain = ChainStatus(
                        tools,
                        tuple(ended),
                        following if end.how == "done" else None,
                        label,
                    )
                if end.how != "done":
                    break
        except Exception as exc:
            # The chain's own code raised: a bug of the page's, whose type a developer
            # reads, unlike a tool's exception, which says its line only (D20).
            text = f"{type(exc).__name__}: {_one_line(exc)}"
            self._judged_as = "failed"
            if turn is not None and (not ended or ended[-1].plugin != turn):
                ended.append(
                    ChainEnd(turn, "failed", f"{tool_title(turn)} failed: {text}")
                )
            return f"{label}: {text}"
        finally:
            with self._lock:
                self._chain = ChainStatus(tools, tuple(ended), None, label)
        how = ended[-1].how if ended else "done"
        self._judged_as = (
            "stopped"
            if stopped_before is not None
            else "failed"
            if how == "refused"
            else how
        )
        return _chain_outcome(
            tools,
            tuple(ended),
            stopped_before,
            time.monotonic() - started,
            label=label,
        )

    def _begin_tool(self, tool: str, event: threading.Event) -> None:
        """Make ``tool`` the activity that goes: its name for the strip, a stop, a close and a refusal, and no report of the tool before.

        The activity is never let go of between two tools, so a second run stays refused
        in the gap. The progress, the queue and the clock's two reports are the tool
        before's and are dropped, so that its last report does not show as this tool's
        first (``RunClock.elapsed_s`` stays the chain's). ``stop()`` reads
        ``_current_run`` without the lock and gets a tuple that holds the chain's one
        event, whichever of the two it reads (FM-70).
        """
        with self._lock:
            self._current_run = (tool, event)
            self._progress = None
            self._reported.pop(tool, None)
            self._stopped_activity.discard(tool)
            self._attempts.pop(tool, None)
            self._first_report = self._last_report = None
            while True:
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    break
            if self._chain is not None:
                self._chain = replace(self._chain, current=tool)

    def _start_activity(
        self,
        name: str,
        body: Callable[[threading.Event], str],
        page: PageHooks = NO_PAGE,
    ) -> threading.Event:
        """Start the activity ``name`` on the daemon worker; ``body`` returns its outcome text.

        Returns the activity's event, which ends it when set: a caller that must
        tell its own activity from another one (``live``) keeps it.

        Every action that reaches the stand through a call that may last is such
        an activity (m5 §2.1): it holds ``_current_run`` under its name, so that a
        second one is refused and ``stop()``, ``resume()``, ``close()`` and
        ``join()`` treat it as they treat a run. The lock discipline is that of the
        class: ``_lock`` guards the activity's name, the progress, the outcome and
        what the activity keeps, and is never held across a device call. ``page`` is
        the page the activity is lent by (m5 §29.2 D3), kept until it ends.

        Raises:
            RuntimeError: An activity is going (``<name> is running``), or the page
                is closed.
        """
        event = threading.Event()
        with self._lock:
            if self._closed:
                raise RuntimeError("the page is closed")
            if self._current_run is not None:
                raise RuntimeError(f"{self._current_run[0]} is running")
            self._current_run = (name, event)
            self._activity_page = page
            self._progress = None
            self._reported.pop(name, None)
            self._stopped_activity.discard(name)
            self._attempts.pop(name, None)
            self._counted_over = None
            self._clock_of = name
            self._clock_start = time.monotonic()
            self._clock_end = None
            self._first_report = self._last_report = None
            self._chain = None
            self._outcome = None
            self._judged_as = None
            while True:
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    break
            # A frame of an earlier run must never replace this activity's (a snap's).
            self._shown.clear()
            # Daemon: a plugin stuck in a vendor call must not keep the process
            # alive after the page is closed.
            worker = threading.Thread(
                target=self._work,
                # The press's line is put here, before the worker can end it (m5 §44 D2).
                args=(name, body, event, started()),
                name=f"smc-ui-{name}",
                daemon=True,
            )
            self._worker = worker
            worker.start()
        return event

    def _work(
        self,
        name: str,
        body: Callable[[threading.Event], str],
        event: threading.Event,
        told: Told | None = None,
    ) -> None:
        """The worker's body: the activity, and its outcome as text before anything else ends.

        The worker writes no action of its own to the journal (``silence``): it writes the
        end of the press that started it, ``told``, once ``_lock`` is released.
        """
        silence()
        judged_before = self._last_ended
        outcome = f"{name}: ended without an outcome"
        raised = True
        try:
            outcome = body(event)
            raised = False
        finally:
            with self._lock:
                if event.is_set() and self._current_run is not None:
                    # The tool going when it ended (a chain's, not its first's): STOP landed
                    # in it, whatever its record says (FM-64, m5 §17.12 D17).
                    self._stopped_activity.add(self._current_run[0])
                self._outcome = outcome
                self._clock_end = time.monotonic()
                if name == "goto-well":
                    # Whoever started it: a drive click, a tool's Run, another tab.
                    self._goto = outcome
                    self._goto_answer = self._goto_end(outcome)
                self._current_run = None
                # The page is the activity's and goes with it (m5 §29.2 D3).
                self._activity_page = NO_PAGE
                # The run's last frame is kept although no session took it, and
                # nothing of the run is left to replace a later snap's (m3 §25.5).
                failed = self._keep_shown()
                # After the activity's own writes (a run's record is on disk by now),
                # so a session that sees the count change reads them.
                self._ended += 1
                # Read before the lock is given up: an activity started next resets the
                # judgement, and this one's line would say how that one ended.
                ended, judged = self._last_ended, self._judged_as
            self.journal.ended(
                told,
                "failed"
                if raised
                else judged or _judged(ended, judged_before, outcome),
                outcome,
            )
            if failed is not None:
                log.warning("%s", failed)
            # A field of the editor is one key: a walk of a hundred keys would be a hundred
            # lines on a console that may block the worker (FM-62, m5 §36.2 D5).
            if name != FIELD_ACTIVITY:
                log.info("%s", outcome)

    def _goto_end(self, outcome: str) -> GotoAnswer | None:
        """What the drive that just ended says on its row; the caller holds ``_lock``.

        Only a drive that ``goto()`` started has a row: it left ``going`` as the answer. A
        ``goto-well`` run from the tool's own *Run* (the expert view, a terminal's words)
        has no well the page named, and the answer of an earlier drive would be wrong
        about it: none. ``_last_ended`` is the worker's own, so it is this run's when its
        outcome is the one being said; any other way out (the body raised) is a failure
        that says the outcome as it is.
        """
        asked = self._goto_answer
        if asked is None or asked.phase != "going":
            return None
        ended = self._last_ended
        if ended is None or ended.outcome != outcome:
            return GotoAnswer(asked.well, "failed", asked.estimated, outcome)
        if ended.status == "done":
            return GotoAnswer(asked.well, "at", asked.estimated, "", asked.shown)
        return GotoAnswer(
            asked.well, "failed", asked.estimated, ended.detail or outcome
        )

    def _on_progress(self, progress: Progress) -> None:
        """A plugin's report, on the worker: stamped with the clock, then queued for the tick (m5 §17.10.2).

        The stamp is taken here and not when ``status()`` drains the queue: the tick is one
        second coarse, and a scan of 0.19 s a field would show every report at the second
        it was read. ``_lock`` is held for the stamp alone, never across the queue's put
        or a device call (FM-70), and this never raises: the runner drops a callback that
        does, and the rest of the run would show no progress. A resumed scan's report is
        counted over the plan here, once, so that the status, ``_reported`` and the clock
        all hold the plan's counts (``_counted_over``).
        """
        now = time.monotonic()
        with self._lock:
            counted = self._counted_over
            if (
                counted is not None
                and counted[0] == progress.plugin
                and progress.total is not None
                and 0 < progress.total <= counted[1]
            ):
                # A resumed scan counts the fields its checkpoint does not hold; the plan's
                # are those plus the ones it holds, which are the plan's first (the plan
                # lists each well's fields together, in its wells' order, and the
                # checkpoint keeps whole wells in that order): review of #496.
                held = counted[1] - progress.total
                progress = Progress(
                    progress.plugin,
                    progress.done + held,
                    progress.total + held,
                    progress.message,
                )
            if self._clock_start is not None:
                stamped = (max(0.0, now - self._clock_start), progress.done)
                if self._first_report is None:
                    self._first_report = stamped
                self._last_report = stamped
            self._reported[progress.plugin] = progress
        self._queue.put(progress)

    def _run_plugin(
        self,
        plugin: str,
        entry: PluginEntry,
        parsed: PluginParams,
        event: threading.Event,
        preset: str | None = None,
        *,
        resume: bool = False,
        planned: int | None = None,
        doc_path: Path | None = None,
        on_frame: Callable[[ShownFrame], None] | None = None,
        page: PageHooks | None = None,
    ) -> _Ended:
        """A plugin's run on the worker: its outcome as text, and whether it ended done, stopped or failed.

        The outcome names the tool by its plain title (``tool_title``), and a failure is the
        exception's one line without its type, which goes to the log (m5 §17.12 D20). A run
        during which STOP was pressed and that ended on a move the stop stopped
        (``MotionStoppedError``, ``MicroscopeHaltedError``) says ``<title> stopped by STOP``,
        and its record stays ``failed`` (FM-64). How it ended is kept for ``_work``, which
        says what a *Go to* came to on the row it was sent from.

        The end of a run of a tool that provides ``plate`` clears the drive's text (``_goto``
        and ``_goto_answer``): ``... not registered`` was true of the plate before it, and a
        drive's text never outlives the plate it was measured on.

        ``doc_path`` is the document of a run that is not the page's own (m5 §18.6 D14): what
        the page keeps about **its** document's records, the attempt the Scan screen counts
        over (FM-244) and the plate's follow-up, is not touched for it. Its outcome is the
        tool's own, and the block's account of it is the list of the documents it holds.

        ``on_frame`` is what the runner hands the plugin's frames to: ``self._shown.put`` when
        ``None``, as for every run but a counting scan's, whose ``_FrameListeners`` also feeds
        its worker (m5 §27.2 D6). ``page`` is the page whose follow-up the run takes (m5
        §29.3), ``None`` for the page of the activity that goes.
        """
        ended = self._run_plugin_once(
            plugin,
            entry,
            parsed,
            event,
            preset,
            resume,
            planned,
            doc_path,
            on_frame=on_frame,
            page=self._activity_page if page is None else page,
        )
        if doc_path is None:
            self._note_attempt(plugin)
            if plugin == "scan" and ended.status == "done":
                ended = self._keep_focus_map(ended)
        self._last_ended = ended
        if doc_path is None and entry.plugin.provides == "plate":
            with self._lock:
                self._goto = ""
                self._goto_answer = None
        return ended

    @property
    def focus_map_path(self) -> Path:
        """Where the page keeps the 10x scan as the focus map: ``focus_map_file`` of its run document, absolute (m5 §25 D1)."""
        return focus_map_file(self.run_doc)

    def kept_focus_map(self) -> KeptMap | None:
        """What the page kept as the focus map, read once; ``None`` when there is no such file (m5 §25 D3).

        The wells and the objective are the copy's plan's and the time is when its ``scan`` ended:
        the copy is a run document, read as one (``RunDocument.load``). A file that cannot be read,
        or that holds no ``scan``, is a ``KeptMap`` with a ``problem`` and nothing else, never an
        exception: a Scan screen is drawn from it, and a run document is data (FM-125, FM-98). It
        reads a file, so it is for a redraw and never for a tick (FM-145).
        """
        path = self.focus_map_path
        try:
            if not path.is_file():
                return None
            doc = RunDocument.load(path)
        except RunDocumentError as exc:
            return KeptMap(
                file=path.name,
                wells=(),
                objective=None,
                scanned_utc=None,
                problem=page_words(" ".join(exc.reason.split())),
            )
        except Exception as exc:
            # A stat that fails, or a hand-copied file whose JSON the parser cannot hold (nested
            # past the recursion limit, an integer past the digit limit): a line, never an
            # exception into ``refresh()``, which ends every run (FM-98, FM-125).
            return KeptMap(
                file=path.name,
                wells=(),
                objective=None,
                scanned_utc=None,
                problem=_one_line(exc) or type(exc).__name__,
            )
        record = doc.provider("scan")
        if record is None:
            return KeptMap(
                file=path.name,
                wells=(),
                objective=None,
                scanned_utc=None,
                problem="it holds no scan",
            )
        planned = doc.provider("scan-plan")
        plan = None if planned is None else _scan_plan_of(planned)
        return KeptMap(
            file=path.name,
            wells=() if plan is None else tuple(plan.wells),
            objective=None if plan is None else plan.objective,
            scanned_utc=record.finished_utc,
            problem=None,
        )

    def _keep_focus_map(self, ended: _Ended) -> _Ended:
        """After a ``done`` scan of the page's own document: keep a copy of the run document as the focus map, when the scan was taken with the autofocus locked (m5 §25 D1).

        A 40x scan with ``cell_focus=map`` takes its Z from the 10x scan the fields were planned
        from, and the run document that holds it is replaced by the 40x's ``scan-plan`` (a copy
        taken after that is refused by the tool, #682's review): so the copy is taken **here**,
        on the worker, before the activity ends and nothing else can run on the page. It is the
        run document's bytes at this moment, written through ``write_atomically`` (FM-38; the
        rename is retried on ``PermissionError``, FM-24), and the one file is replaced by the next
        such scan. A scan with no frame ``locked`` (the 40x with the map, a stand with no
        autofocus), and a dry run, leave what is kept as it is. A copy that cannot be made never
        costs the scan its ``done`` (FM-98): the outcome says so, and the log has the error's
        type. Only the tool's own word ``locked`` counts, not a guess from the Z.
        """
        if self._dry_run:
            return ended
        try:
            record = RunDocument.load(self._run_doc).stages.get("scan")
            if record is None or not _holds_a_locked_frame(record):
                return ended
            data = retry_on_permission_error(self._run_doc.read_bytes)
            write_atomically(self.focus_map_path, data)
        except Exception as exc:
            # Any error of the copy: a note about the end must never cost the run its outcome.
            log.info("scan: the focus map was not kept: %s", type(exc).__name__)
            line = self._not_kept_line(exc)
            return ended._replace(
                outcome=f"{ended.outcome}; the focus map was not kept: {line}"
            )
        log.info("scan: the run document was kept as the focus map")
        return ended

    def _not_kept_line(self, error: Exception) -> str:
        """The one line after ``the focus map was not kept:``: why, naming the file that is locked and where the copy is.

        When only the final rename failed (Windows refuses it onto a file another program holds
        open, FM-24) ``write_atomically`` keeps the whole copy in a temporary beside the file, and
        its error names that **temporary**, the rename's source, which is not what is locked. The
        line names the kept file instead, and the temporary as the copy, so that the operator can
        rename it by hand once nothing holds the file and does not scan the wells again for it.
        """
        if isinstance(error, AtomicWriteError):
            why = (error.cause.strerror or type(error.cause).__name__).strip()
            line = f"{why} ({self.focus_map_path.name})"
            if error.kept is not None:
                line += (
                    f"; the whole copy is in {error.kept.name}: rename it to "
                    f"{self.focus_map_path.name} once nothing holds that file open"
                )
            return line
        return _one_line(error) or type(error).__name__

    def with_kept_focus_map(self, plugin: str, params: Sequence[str]) -> list[str]:
        """``params`` with ``focus_map=<the kept file>`` added when a map scan of the page's own document asks for it and has none (m5 §25 D3).

        The tool's validator refuses ``cell_focus=map`` without ``focus_map``, so the pair is
        added to the **raw** pairs, before they are parsed, unlike ``scan-plan``'s ``calibration=``
        which is added after. One decision for the click (``_prepare``) and for the command the
        page shows (``_command``), so that the line a terminal runs is the call the click makes
        (FM-169, FM-247). A typed ``focus_map`` always wins, a typed ``focus_map=null`` is none as
        the parser reads it (and is replaced, never met by a second pair), and with no kept file
        nothing is added: the tool's own refusal says what is missing. The path is absolute and
        never resolved (FM-24, FM-50).
        """
        pairs = list(params)
        if plugin != "scan":
            return pairs
        split = [pair.partition("=") for pair in pairs]
        if not any(key == "cell_focus" and value == "map" for key, _, value in split):
            return pairs
        if any(key == "focus_map" and value != "null" for key, _, value in split):
            return pairs
        path = self.focus_map_path
        try:
            kept = path.is_file()
        except OSError:
            # A stat that is refused (an unreadable folder, a share that dropped) is no kept file:
            # the call goes on as typed and the tool's own refusal says what is missing. Neither
            # ``run`` nor a redraw raises for it (FM-98).
            kept = False
        if not kept:
            return pairs
        return [
            *(pair for pair in pairs if pair != "focus_map=null"),
            f"focus_map={path}",
        ]

    def _note_attempt(self, plugin: str) -> None:
        """Keep the ``attempt`` of ``plugin``'s record, the one the run that just ended wrote (m5 §17.12.11 D34).

        ``_scan_end`` uses the count and the STOP flag this page kept only for the record they
        describe. The document is read **outside** ``_lock`` (the tick takes it, and I/O under
        it would stall every tab) and the attempt is stored under it. An unreadable document or a
        missing record stores nothing: then the page says the record's own words, without a count
        (FM-98: nothing is raised, and no exception is kept).
        """
        # Any error of the read: a note of the end must never cost the run its outcome.
        try:
            doc, unreadable = self.document()
            record = None if unreadable is not None else doc.stages.get(plugin)
        except Exception as exc:
            log.info(
                "%s: its record's attempt was not read: %s", plugin, type(exc).__name__
            )
            return
        if record is None:
            return
        with self._lock:
            self._attempts[plugin] = record.attempt

    def _run_plugin_once(
        self,
        plugin: str,
        entry: PluginEntry,
        parsed: PluginParams,
        event: threading.Event,
        preset: str | None,
        resume: bool = False,
        planned: int | None = None,
        doc_path: Path | None = None,
        *,
        on_frame: Callable[[ShownFrame], None] | None = None,
        page: PageHooks = NO_PAGE,
    ) -> _Ended:
        """``_run_plugin`` without what it does after the run: the run and its outcome.

        The run document is ``doc_path`` when one is given and the page's own otherwise (m5
        §18.6 D14); a plate tool's follow-up reads the page's own document after it, so it is
        for a run into that document alone: ``page.follow`` is asked before such a run only
        (m5 §29.3).
        """
        with self._lock:
            # Before the runner starts, so before its first report: every run says what its
            # own reports are counted over, and only a resumed scan has a plan to add back.
            self._counted_over = None if planned is None else (plugin, planned)
        log.info(
            "%s: %s from the plate page", plugin, "resumed" if resume else "started"
        )
        title = tool_title(plugin)
        started = time.monotonic()
        # What the page does after a `done` run of the session's own document, asked before
        # the run: a turn's rename compares the orientation the captures are named for with
        # the one the run leaves (m5 §16 D6, §29.3).
        follow = None if doc_path is not None else page.follow(plugin)
        try:
            record = run_plugin(
                entry.plugin,
                self._stand(),
                parsed,
                doc_path or self._run_doc,
                resume=resume,
                on_progress=self._on_progress,
                stop=event,
                plugin_version=entry.version,
                preset=preset,
                # The holder's method (or listeners of the holder and a worker), never
                # the page's: the context must not reach the stand (FM-92).
                on_frame=self._shown.put if on_frame is None else on_frame,
            )
        except RunDocumentError as exc:
            line = _one_line(exc)
            log.info("%s failed: %s: %s", plugin, type(exc).__name__, line)
            if exc.record is not None and exc.record.result is not None:
                return _Ended(
                    f"{title} ran, but its record could not be written: {line}",
                    "failed",
                    detail=line,
                )
            return self._failed(plugin, exc, event)
        except Exception as exc:
            return self._failed(plugin, exc, event)
        if record.status is StageStatus.done:
            seconds = time.monotonic() - started
            note = "" if follow is None else follow(record)
            # The card's lines, read once: the strip's tail and a chain's both say them.
            assumed = assumed_lines(record)
            return _Ended(
                f"{title} done in {seconds:.1f} s{_assumed_tail_of(assumed)}{note}",
                "done",
                assumed=assumed,
            )
        return _Ended(f"{title} stopped", "stopped", detail="Stopped.")

    @staticmethod
    def _failed(plugin: str, error: BaseException, event: threading.Event) -> _Ended:
        """How a run that raised ended: ``<title> failed: <one line>``, or ``<title> stopped by STOP``.

        A STOP that lands in a move ends the run on ``MotionStoppedError`` (or
        ``MicroscopeHaltedError`` when the stand was already halted): the operator pressed
        STOP and the stage stopped, which is not a failure to say (the walk of 2026-11-13).
        ``event`` is the activity's, set by ``stop()`` and by nothing else, so it says that
        STOP was pressed during **this** run. The record stays ``failed`` (FM-64). The
        exception's type goes to the log, never the screen (m5 §17.12 D20).
        """
        line = _one_line(error)
        log.info("%s failed: %s: %s", plugin, type(error).__name__, line)
        title = tool_title(plugin)
        if event.is_set() and isinstance(
            error, MotionStoppedError | MicroscopeHaltedError
        ):
            return _Ended(
                f"{title} stopped by STOP",
                "failed",
                stopped_by_stop=True,
                detail="Stopped by STOP.",
            )
        return _Ended(
            f"{title} failed: {line}",
            "failed",
            detail=line,
            failure=_run_failure(error),
        )

    def lacks(self, capability: type) -> str | None:
        """Why the stand cannot offer ``capability``, or ``None``: the one text of a disabled control.

        A control the stand cannot honour says so instead of failing when it is
        pressed (ADR-0006, principle 1). With the stand closed it is
        ``NOT_CONNECTED``, whatever the capability.
        """
        return self._lacks(self._microscope, capability)

    @staticmethod
    def _lacks(microscope: Microscope | None, capability: type) -> str | None:
        """``lacks`` of the facade a caller already took into a local."""
        if microscope is None:
            return NOT_CONNECTED
        if microscope.has(capability):
            return None
        return f"this stand has no {capability.__name__}"

    @property
    def connected(self) -> bool:
        """Whether the page holds a stand: what *Connect* and *Disconnect* read."""
        return self._microscope is not None

    def reading(self) -> _Reading:
        """The registration of a lock-free read: ``with self.reading() as microscope:``.

        The facade comes from the ``with`` and nowhere else, so that a Disconnect
        that dropped it can see the read and wait for it (``_Reading``).
        """
        return _Reading(self)

    def _wait_for_reads(self) -> int:
        """Wait, bounded, for the reads in flight to end; how many were left.

        Called after the facade is dropped and before it is closed, so that
        ``unloadAllDevices`` never runs under a read that took the facade before the
        drop. A read that does not end within ``_READS_WAIT_S`` is not waited on for
        ever (FM-15): the unload goes ahead, the read fails with a line on the page
        (``_handler``), and the Disconnect's outcome says so.
        """
        deadline = time.monotonic() + _READS_WAIT_S
        while self._readers and time.monotonic() < deadline:
            time.sleep(_READS_POLL_S)
        return len(self._readers)

    def _stand(self) -> Microscope:
        """The facade the page holds, for an activity or a capture.

        Raises:
            RuntimeError: ``NOT_CONNECTED``.
        """
        microscope = self._microscope
        if microscope is None:
            raise RuntimeError(NOT_CONNECTED)
        return microscope

    @journalled("connect")
    def connect(self) -> None:
        """Open the profile's stand on the worker, as the activity ``connect``.

        Its outcome is ``connect: <stand> connected, <n> devices``, or what the
        opener raised, line for line (a stand that NIS-Elements holds, or a stuck
        MTB's recovery commands). STOP pressed
        while it opens halts the new facade once it is kept. A connect that ends
        after ``close()`` gave up waiting releases what it opened: a stand is never
        left open with no owner. ``release()`` waits for it once more, bounded, and
        says what became of it, because that late release only runs while the
        process lives.

        Raises:
            RuntimeError: The page is closed, or an activity is going (``<name> is
                running``).
        """
        self.refuse_if_busy()
        if self._microscope is not None:
            self.say(f"connect: {self._profile.microscope.name} is already connected")
            return
        self._start_activity("connect", self._connect)

    def _connect(self, event: threading.Event) -> str:
        """``connect``'s body on the worker; ``_lock`` is never held across the opener or a release."""
        stand = self._profile.microscope.name
        log.info("connect: opening %s from the plate page", stand)
        try:
            microscope = self._opener()
        except Exception as exc:
            # Text, never the error (FM-98): a CoreError from a stand another
            # program holds, a ProfileError from a `[sample]` stand.
            return f"connect: {type(exc).__name__}: {_keeping_lines(exc)}"
        # Before the stand is held, so that the first status after it says it (D83).
        z_doubt = _z_in_doubt(microscope)
        marks_before = self._marks_held()
        with self._lock:
            closed = self._closed
            if not closed:
                # Before the stand is held: no mark is placed on it yet.
                self._marks_before = marks_before
                self._microscope = microscope
                self._z_doubt = z_doubt
                # A new facade is not halted, and its light is read again.
                self._stop_note = None
                self._light_lacks_found = None
                self._light_read_raised = None
                self._labels_failure_logged = False
                self._condenser_labels_failure_logged = False
                self._lock_read_failure_logged = False
        if closed:
            try:
                microscope.close()
            except Exception as exc:
                return (
                    f"connect: {stand} was opened after the page closed, and its "
                    f"release failed: {type(exc).__name__}: {_one_line(exc)}"
                )
            return f"connect: {stand} was opened after the page closed, and released"
        outcome = f"connect: {stand} connected, {len(microscope.devices)} devices"
        if microscope.dry_run:
            outcome += " (dry run)"
        if event.is_set():
            # STOP was pressed while the stand opened: it found nothing to stop, and
            # the operator asked for a halted stand. Outside the lock (FM-70).
            self.stop()
            outcome += ", and halted: STOP was pressed while it connected"
        return outcome

    @journalled("disconnect")
    def disconnect(self) -> None:
        """Release the stand on the worker, as the activity ``disconnect``, for another program.

        The facade is dropped under the lock **before** the reads in flight are
        waited for and before it is closed (m5 §7.2): a read that took it before
        the drop is in ``_readers`` when the wait looks, and one that starts after
        gets none, so ``unloadAllDevices`` never runs under a read and none reaches
        a closed facade. Nothing is switched off: a light or an autofocus stays as
        the stand keeps it. Refused while a run, a snap, live or a drive action
        goes, so none finds the facade gone under it.

        The outcome never says ``released`` for a stand that is still held: a
        ``close()`` that raised ``MicroscopeBusyError`` unloaded nothing, so the page
        keeps the facade and Disconnect can retry; a failed unload is ``may still be
        held`` (``Microscope.unload_error``); any other error lets the facade go,
        for it may be half unloaded.

        Raises:
            RuntimeError: The page is closed, or an activity is going (``<name> is
                running``).
        """
        self.refuse_if_busy()
        if self._microscope is None:
            self.say(f"disconnect: {NOT_CONNECTED}")
            return
        self._start_activity("disconnect", self._disconnect)

    def _disconnect(self, event: threading.Event) -> str:
        """``disconnect``'s body on the worker: the drop under the lock, the wait and the close outside it."""
        with self._lock:
            microscope, self._microscope = self._microscope, None
            self._light_lacks_found = None
            self._light_read_raised = None
            self._labels_failure_logged = False
            self._condenser_labels_failure_logged = False
            self._lock_read_failure_logged = False
        if microscope is None:  # unreachable: only an activity drops it
            return f"disconnect: {NOT_CONNECTED}"
        self._close_cells()
        stand = self._profile.microscope.name
        in_flight = self._wait_for_reads()
        # The reads that did not end in time: the readers of a facade that is about
        # to be gone (a reader that starts after the drop holds ``None``).
        stuck = frozenset(self._readers) if in_flight else frozenset()
        try:
            microscope.close()
        except MicroscopeBusyError as exc:
            # Nothing was unloaded and close() may be called again (m1 §7): the
            # page still holds the stand, and says so. Not on a closed page: the
            # command's release() has already looked, and a facade put back then
            # would have no owner.
            with self._lock:
                if not self._closed:
                    self._microscope = microscope
            return (
                f"disconnect: MicroscopeBusyError: {_one_line(exc)}; "
                f"the stand is still connected"
            )
        except Exception as exc:
            # close() has logged what to do when unloading fails. The facade may
            # be half unloaded: the page has let go of it for good.
            self._readers.difference_update(stuck)
            return f"disconnect: {type(exc).__name__}: {_one_line(exc)}"
        # The facade is gone: a read that never ends belongs to it, and its token
        # must not make every later Disconnect wait the bound again and report a read
        # that no stand has. Not on a busy close above, which gives the facade (and
        # the read still inside it) back to the page.
        self._readers.difference_update(stuck)
        unload_error = microscope.unload_error
        if unload_error is not None:
            return (
                f"disconnect: {stand} may still be held: its devices did not "
                f"unload ({' '.join(unload_error.split())}); restart smc ui "
                f"before another program takes it"
            )
        outcome = f"disconnect: {stand} released"
        if in_flight:
            outcome += (
                f", with {in_flight} read(s) still in flight after {_READS_WAIT_S:g} s"
            )
        return outcome

    def release(self, unwinding: BaseException | None = None) -> None:
        """Release the stand the page holds, if any: the command's, after ``close()``.

        Idempotent, and it does nothing on a page that holds no stand. It releases
        a facade handed to the constructor too.

        A ``connect`` that ``close()`` gave up on is waited for, at most
        ``_RELEASE_WAIT_S``, because its late release of what it opens can only run
        while the process lives (m5 §7.2): what became of it is added to
        ``close_lines``, and ``close_ended`` is whether it ended. Then the facade is
        dropped, the reads in flight are waited for, and the facade is ended as the
        ``with Microscope.open(...)`` block did: ``unwinding`` is the exception the
        command is leaving with (``None`` on the normal path), so that a Ctrl-C is
        noted with the motions still tracked (m2 §11.11 E6), which a second Ctrl-C
        during ``close()`` lost when ``release()`` called ``close()`` directly. The
        waits and the drop are one ``try`` whose ``finally`` ends the facade, so a
        second Ctrl-C in a wait still unloads the stand and is not swallowed (FM-187).

        Raises:
            RuntimeError: ``release() comes after close()``: before it, the facade
                could be pulled from under an activity.
            MicroscopeBusyError: What ``Microscope.close()`` raises; the page has
                let go of the facade all the same.
            HardwareError: As ``MicroscopeBusyError``.
        """
        if not self._closed:
            raise RuntimeError("release() comes after close()")
        microscope: Microscope | None = None
        try:
            if self._gave_up == "connect":
                self._wait_for_the_connect()
            with self._lock:
                microscope, self._microscope = self._microscope, None
            self._wait_for_reads()
        finally:
            # In a `finally`: a second Ctrl-C lands in one of the two waits above, and
            # the facade, dropped from the page and held by this local only, would
            # never be unloaded (FM-71, FM-49). A Ctrl-C before the drop finds the
            # page still holding it.
            if microscope is None:
                with self._lock:
                    microscope, self._microscope = self._microscope, None
            if microscope is not None:
                microscope.__exit__(
                    None if unwinding is None else type(unwinding),
                    unwinding,
                    None if unwinding is None else unwinding.__traceback__,
                )

    def _wait_for_the_connect(self) -> None:
        """The wait of ``release()`` for the ``connect`` that ``close()`` gave up on, and a closing line for it.

        ``join()`` returns at once when the connect ended meanwhile. The line is the
        connect's own outcome when it ended (it released what it opened, or the
        opener raised), else that its end is not known: the process ends now.
        """
        stand = self._profile.microscope.name
        ended = self.join(_RELEASE_WAIT_S)
        if ended:
            with self._lock:
                line = self._outcome or f"connect: {stand} ended without an outcome"
        else:
            line = (
                f"connect: {stand} is still opening after "
                f"{_CLOSE_WAIT_S + _RELEASE_WAIT_S:g} s: the process ends now, "
                f"and whether the stand is left connected is not known"
            )
        self.close_lines = (*self.close_lines, line)
        self.close_ended = ended

    @journalled("snap")
    def snap(self) -> None:
        """Snap one frame on the worker and keep it as ``frame()``; what it did is the ``outcome``.

        An activity like a run (m5 §2.1): refused while another goes. A stand
        without a camera is an outcome and no thread starts. A snap writes nothing
        to disk and nothing to the run document: ``smc snap --out`` writes a
        frame.

        Raises:
            RuntimeError: An activity is going (``<name> is running``), or the page
                is closed.
        """
        self.refuse_if_busy()
        reason = self.lacks(Camera)
        if reason is not None:
            self.say(f"snap: {reason}")
            return
        self._start_activity("snap", self._snap)

    @journalled("live", "on")
    def live(self, on: bool) -> None:
        """Start a live view, or end the one this page started; at most ten frames a second.

        ``on`` is an activity like a snap (m5 §2.1) that takes frames until its event
        is set, and keeps each one as ``frame()``. It refuses as a snap does, and a
        stand without a camera is an outcome and no thread starts. Run and Snap are
        refused while it goes, and it is never ended for them (m5 §5.2). A drive
        action is not refused: the live worker runs it between two frames (m5 §6.3).

        ``not on`` sets the event of the live this page started, and only that one
        (compared by identity, never by the name, so a plugin called ``live`` is
        not stopped), and returns at once. Ending a live view is not an emergency:
        it never calls ``Microscope.stop()`` (STOP is that), never joins, takes no
        lock (FM-70) and never raises, a closed page included.

        Raises:
            RuntimeError: ``on`` while an activity is going (``<name> is running``),
                or the page is closed.
        """
        if on:
            self.refuse_if_busy()
            reason = self.lacks(Camera)
            if reason is not None:
                self.say(f"live: {reason}")
                return
            self._live_event = self._start_activity("live", self._live)
            return
        current = self._current_run
        if current is not None and current[1] is self._live_event:
            current[1].set()

    @property
    def is_live(self) -> bool:
        """Whether the activity going is the live view ``live(True)`` started: what the button reads."""
        current = self._current_run
        return current is not None and current[1] is self._live_event

    @property
    def handed_to_live(self) -> str | None:
        """The drive action Live's worker holds: the one that waits, else the one that runs (m5 §30.2 D6, #1090).

        ``None`` when it holds none. An action still waiting when Live ends is dropped (m5
        §6.3), so a view that is about to end Live for the operator reads this first and
        waits: ending it at once dropped the lock he had just asked for. The one that waits is
        named first because it is the one an end would drop. Both are read under ``_lock``,
        where the worker moves an action from one to the other, so an action is never found in
        neither; no device is called.
        """
        with self._lock:
            waiting = self._drive_waiting
            return self._drive_running if waiting is None else waiting.name

    def frame(self) -> Frame | None:
        """The latest frame, ``None`` before the first; the same for every session.

        A frame a run handed since the last call becomes the latest here, on the
        first session's tick that finds it (m3 §25.5): the copy is made on the
        server's loop, for the frames drawn only, and never on the run's thread.
        Every other session reads the same ``Frame`` (FM-151).
        """
        with self._lock:
            failed = self._keep_shown()
            frame = self._frame
        if failed is not None:
            log.warning("%s", failed)
        return frame

    def _keep_shown(self) -> str | None:
        """Turn the frame a run handed, if any, into the latest, numbered after it; the caller holds ``_lock``.

        A copy that fails (memory) drops that frame and keeps the latest as it
        was: on the server's loop it would fail the tick, and in ``_work``'s
        ``finally`` it would skip the count of the activity's end and its outcome's
        log line. It returns the text to log, the first time since the activity
        began, for the caller to log once ``_lock`` is released (FM-62); the
        error itself is never kept (FM-98).
        """
        shown = self._shown.take()
        if shown is None:
            return None
        previous = self._frame
        try:
            self._frame = _frame_of(
                shown, 1 if previous is None else previous.number + 1
            )
        except Exception as exc:
            if self._shown.first_drop():
                return (
                    f"the page could not keep a frame of {shown.plugin} "
                    f"({type(exc).__name__}: {_one_line(exc)}); it is not shown"
                )
        return None

    def _live(self, event: threading.Event) -> str:
        """Frames until ``event`` is set or one fails, and the outcome as text.

        The cap is a period: the wait is what is left of ``LIVE_PERIOD_S`` since the
        turn began, so a camera slower than that runs at its own rate, and the wait
        is on the event, so STOP ends it within one period (FM-83). A frame in flight
        when the event is set completes and is kept. Nothing is logged for a frame
        (FM-62, FM-148): the start, a drive action and the outcome are the log's.

        At the top of each turn, before the frame, the worker takes the drive action
        that waits (m5 §6.3) and runs it outside the lock: one thread on the
        devices, and the next frame shows where it went. A drive action that fails
        is its outcome, and live goes on; only a frame that fails, after the tries
        ``_live_frames`` gives a device fault, ends live.
        Whatever ends the loop, the event is set **first**, then the action still
        waiting is taken under the lock: a failed frame ends the loop without the
        event, and a ``_drive`` that took the lock after the drop would otherwise
        keep an action that no loop takes. ``_drive`` reads the event under the
        lock, so an action is either taken by the loop, run or dropped at the end,
        or refused. **A switch-off is run** (``light off``, ``autofocus
        disengage``, #295), after the lock is released and as any drive action runs;
        every other action is dropped and never sent (FM-88: a move, a turn or an
        engage must not be sent after a STOP). A switch-off is the safe call the
        facade never refuses, also halted, and it sends no move, so what makes a
        drop right for the others does not apply: dropping it left the light on
        after a STOP. STOP does not wait for it (``stop()`` joins nothing, FM-70);
        ``close()`` waits for it as for a frame. The outcome ends with what the end
        did: ``; <the switch-off's outcome>`` or ``; <name> was not run``.
        """
        log.info("live: started from the plate page")
        ran: str | None = None
        try:
            outcome = self._live_frames(event)
        finally:
            event.set()
            with self._lock:
                waiting, self._drive_waiting = self._drive_waiting, None
                if waiting is not None and waiting.switch_off:
                    # Held in the same critical section as the take, so a capture
                    # never finds the action neither waiting nor running.
                    self._drive_running = waiting.name
            if waiting is not None and waiting.switch_off:
                ran = self._run_handed(waiting)
            elif waiting is not None and waiting.name == ENGAGE_ACTIVITY:
                # The press ends with the autofocus not locked: kept like any other end
                # (#1134), here so that no way out of live leaves it unanswered.
                self._keep_engage(False, f"{waiting.name} was not run")
        if waiting is None:
            return outcome
        if ran is not None:
            return f"{outcome}; {ran}"
        # The press is answered in the journal too: a drop is how it ended.
        self.journal.ended(waiting.told, "stopped", f"{waiting.name} was not run")
        return f"{outcome}; {waiting.name} was not run"

    def _run_handed(self, handed: _Handed) -> str:
        """Run an action handed to the live worker, outside ``_lock``; its outcome text, kept and logged.

        Whoever took ``handed`` from ``_drive_waiting`` set ``_drive_running`` in
        the same critical section; it is cleared here whatever the action does, so
        that an escaping ``BaseException`` never leaves a capture refused for ever.
        A drive action is logged (a frame never is, FM-148), after its outcome is
        kept (FM-62).
        """
        try:
            done = handed.run()
        except BaseException:
            with self._lock:
                self._drive_running = None
            raise
        with self._lock:
            self._drive_running = None
            self._outcome = done
        self.journal.ended(handed.told, None, done)
        log.info("%s", done)
        return done

    def _live_frames(self, event: threading.Event) -> str:
        """``_live``'s loop: a waiting drive action, then a frame, then the rest of the period.

        Its text is live's own, then ``; <outcome of the last action it ran>`` when
        there was one (#295): the earlier ones were on the strip while live went,
        and the log has every one.

        Every frame carries a series number (m5 §24.4): a new one at the start and
        right after each action this loop ran, so that a view's mean never blends
        the frames before a move with the ones after it. The switch-off ``_live``
        runs when the loop has ended takes none: no frame follows it. A failed snap
        takes none either: nothing moved, and the frames around it are one view.

        A snap that fails with a device fault (``_DeviceFault``) is tried again, up to
        ``LIVE_SNAP_RETRIES`` times in a row, ``LIVE_RETRY_WAIT_S`` apart (#843: the
        lamp's error -9 ended live five times in two minutes at the Ti2-E, and the next
        snap worked). Each failure is one WARNING with its text, and the run line says
        it. The wait is on ``event``, so STOP and End live end it at once; the next
        turn of the loop takes a waiting drive action, as between two frames. A good
        frame starts the count again. Any other failure, and the last of the tries,
        ends live with the error.
        """
        started = time.monotonic()
        frames = 0
        failed_in_row = 0
        last: str | None = None
        series = self._next_series()
        while not event.is_set():
            began = time.monotonic()
            with self._lock:
                waiting = None
                if not event.is_set():
                    waiting, self._drive_waiting = self._drive_waiting, None
                    if waiting is not None:
                        self._drive_running = waiting.name
            if waiting is not None:
                last = self._run_handed(waiting)
                # A new series whatever the outcome says: a refusal or a failure
                # may have moved the stand part of the way, and the view's mean must
                # not blend the frames from before the action with the ones after it.
                series = self._next_series()
                if event.is_set():
                    # STOP during the action: the stand is halted, and a frame now
                    # would end live with the halt's refusal instead of the stop.
                    break
            taken = self._take_frame(series=series)
            if isinstance(taken, str):
                if not isinstance(taken, _DeviceFault) or event.is_set():
                    # Not a fault a second snap can mend, or live was ended while this
                    # snap was in flight: nothing is tried again, and the fault is the
                    # end's text as before (a retry would be logged and never made).
                    return _then(f"live ended after {frames} frames: {taken}", last)
                if failed_in_row >= LIVE_SNAP_RETRIES:
                    # With no tries at all (a test's setting) there is no count to say.
                    tries = (
                        f" (the snap failed {failed_in_row + 1} times in a row)"
                        if failed_in_row
                        else ""
                    )
                    return _then(
                        f"live ended after {frames} frames: {taken}{tries}", last
                    )
                failed_in_row += 1
                # What the strip says is kept first, then logged (FM-62, FM-148): a console
                # that blocks holds the worker in the log call, and must not hide the fault.
                self._report_live(
                    frames,
                    f"frames; the camera failed, trying again "
                    f"({failed_in_row} of {LIVE_SNAP_RETRIES})",
                )
                # One line per failed snap, with the fault's own text: a frame never logs
                # (FM-148), and a failure is at most four lines in a row.
                log.warning(
                    "live: the snap failed after %d frames (try %d of %d): %s",
                    frames,
                    failed_in_row,
                    LIVE_SNAP_RETRIES,
                    taken,
                )
                # On the event, so that STOP and End live end the wait at once (FM-83);
                # the top of the loop then takes a waiting drive action, as between two
                # frames: live goes on, and an action is dropped only when it ends.
                event.wait(LIVE_RETRY_WAIT_S)
                continue
            frames += 1
            failed_in_row = 0
            self._report_live(frames, "frames")
            event.wait(max(0.0, LIVE_PERIOD_S - (time.monotonic() - began)))
        return _then(
            f"live ended: {frames} frames in {time.monotonic() - started:.1f} s", last
        )

    def _report_live(self, frames: int, message: str) -> None:
        """Live's line while it goes: ``live: <frames> <message>``.

        Not on the progress queue: its only reader is a session's tick, and a live view
        outlives every session, so with no tab open it would grow by ten items a second for
        as long as the camera runs. The latest count is all ``status()`` ever keeps of a
        queue.
        """
        with self._lock:
            self._progress = Progress(
                plugin="live", done=frames, total=None, message=message
            )

    def _next_series(self) -> int:
        """The next series number for a live's frames (m5 §24.4); the lock is held for the integer only.

        Numbers are the controller's and never repeat, so two lives with nothing
        between them never share one and a view never averages the end of the
        first with the start of the second.
        """
        with self._lock:
            self._series += 1
            return self._series

    def _snap(self, event: threading.Event) -> str:
        """One snap on the worker, and its outcome as text: no exception is kept (FM-98)."""
        log.info("snap: started from the plate page")
        taken = self._take_frame()
        if isinstance(taken, str):
            return f"snap: {taken}"
        return f"snap: {taken.summary}"

    def _take_frame(
        self,
        series: int | None = None,
        *,
        xy_um: tuple[float, float] | None = None,
    ) -> Frame | str:
        """One frame, kept as ``frame()`` and returned; or the failure as text, with no prefix.

        ``xy_um`` is a position the caller has just read back (the field editor's move, m5
        §36.2 D5): then no ``Microscope.state()`` is read, which reads every device (133 to
        464 ms at the Ti2-E), and the pixel size is the camera's own ``pixel_size_um()``.
        The step a snap and a live view share; ``series`` is the live's (m5 §24.4)
        and ``None`` for a snap. Read as ``smc snap`` reads: the
        exposure, the frame, then the stand's position and pixel size. The camera's
        array is copied: MMCore may hand out a view of its own buffer, and the page
        keeps the frame for as long as a session draws it. It logs nothing: a live
        view calls it ten times a second, and a console that blocks must not hold
        the worker (FM-62, FM-148). A failure is text, never the exception (FM-98),
        so no traceback keeps the facade, and so the core, alive.
        """
        try:
            microscope = self._stand()
            camera = microscope.require(Camera)
            exposure_ms = camera.exposure_ms()
            image = camera.snap()
            if not (
                image.ndim == 2
                and image.dtype.kind == "u"
                and image.dtype.itemsize <= 2
            ):
                return (
                    f"the camera returned a {image.dtype} frame of shape "
                    f"{image.shape}; the page shows 2-D uint8 or uint16 frames"
                )
            bit_depth = camera.bit_depth()
            if xy_um is None:
                state = microscope.state()
                pixel_size_um = state.pixel_size_um
                at_um = None if state.xy is None else (state.xy.x_um, state.xy.y_um)
            else:
                pixel_size_um = camera.pixel_size_um()
                at_um = xy_um
            kept = np.array(image)
            kept.flags.writeable = False
            height, width = kept.shape
            summary = (
                f"{height}x{width} {kept.dtype}, exposure {exposure_ms:g} ms, "
                f"min {int(kept.min())}, max {int(kept.max())}"
            )
            taken_utc = datetime.now(timezone.utc)
            with self._lock:
                previous = self._frame
                taken = Frame(
                    number=1 if previous is None else previous.number + 1,
                    image=cast("npt.NDArray[np.uint8] | npt.NDArray[np.uint16]", kept),
                    bit_depth=bit_depth,
                    exposure_ms=exposure_ms,
                    # 0.0 is the camera (or a failed read) saying "unknown".
                    pixel_size_um=pixel_size_um or 0.0,
                    xy_um=at_um,
                    taken_utc=taken_utc,
                    summary=summary,
                    series=series,
                )
                self._frame = taken
        except Exception as exc:
            text = f"{type(exc).__name__}: {_one_line(exc)}"
            return _DeviceFault(text) if type(exc) is HardwareError else text
        return taken

    @journalled("jog-xy", "dx_um", "dy_um")
    def jog_xy(
        self,
        dx_um: float,
        dy_um: float,
        *,
        wells: Sequence[WellGeometry] = (),
        placed: bool = False,
    ) -> None:
        """``smc stage jog dx dy``: one activity per click, or between two frames of live.

        With the autofocus on, a jog that may leave a well switches it off first
        (m5 §6.6): a lock carried over a wall drives Z to the next well's plane.
        ``wells`` and ``placed`` are the page's, read at the click: the wells the map draws
        and whether it places the plate (m5 §29.3). The stage's position is read on the
        worker, just before the move. With none, as a notebook calls it, every jog counts as
        one that may leave a well (FM-19).

        Raises:
            RuntimeError: Another activity is going (``<name> is running``), the
                page is closed, or live is ending or holds a waiting action.
        """
        geometries = tuple(wells)
        self._drive(
            "stage jog",
            XYStage,
            lambda: self._jog_xy_across_walls(dx_um, dy_um, geometries, placed),
        )

    def _jog_xy_across_walls(
        self,
        dx_um: float,
        dy_um: float,
        geometries: Sequence[WellGeometry],
        placed: bool,
    ) -> DriveResult:
        """``drive.jog_xy``, after switching an engaged autofocus off when the jog may leave a well (m5 §6.6 D2).

        On the worker, with no lock held across a device call (FM-70). Nothing is
        read from the autofocus in a dry run (a switch-off acts there, m2 §3.2) or
        on a stand without one. Searching counts as on (``is_engaged()``): PFS
        drives Z the moment it finds its reference. A read or a switch-off that
        fails, or one that does not hold, moves nothing and says so (D3); each text
        is built from the error inside the handler and returned after it (FM-98).
        ``drive.jog_xy`` stays the one call that moves.
        """
        stand = self._stand()
        af = stand.get(Autofocus)
        if stand.dry_run or af is None:
            return drive.jog_xy(stand, dx_um, dy_um)
        cause: str | None = None
        reason: str | None = None
        still_on = False
        try:
            # Off: no reason, and the jog below is made as before. The jog itself is
            # never inside this handler: its failure is not a switch-off's.
            if af.is_engaged():
                start = stand.require(XYStage).position_um()
                reason = jog_crossing(
                    geometries,
                    placed,
                    (start.x_um, start.y_um),
                    (start.x_um + dx_um, start.y_um + dy_um),
                )
                if reason is not None:
                    af.disengage()
                    still_on = af.is_engaged()
        except HardwareError as exc:
            cause = f"{type(exc).__name__}: {_one_line(exc)}"
        if cause is not None:
            return DriveResult(
                f"the autofocus could not be switched off before the move ({cause}): "
                "the stage did not move, and PFS may still be on: switch it off, then "
                "jog again",
                reached=False,
            )
        if reason is None:
            return drive.jog_xy(stand, dx_um, dy_um)
        if still_on:
            return DriveResult(
                "the autofocus still reads on after it was switched off before the "
                "move: the stage did not move: switch it off at the stand, then jog "
                "again",
                reached=False,
            )
        switched = (
            f"the autofocus was switched off before the move ({reason}), so that no "
            "lock crosses a well's wall"
        )
        failed: str | None = None
        try:
            jogged = drive.jog_xy(stand, dx_um, dy_um)
        except HardwareError as exc:
            failed = f"{type(exc).__name__}: {_one_line(exc)}"
        if failed is not None:
            return DriveResult(
                f"{switched}; then the jog failed: {failed}", reached=False
            )
        return DriveResult(
            f"{switched}: engage it again here; {jogged.text}", reached=jogged.reached
        )

    @journalled("jog-z", "dz_um")
    def jog_z(self, dz_um: float) -> None:
        """``smc z jog dz``; the layer's interlock suspends and relocks a locked autofocus (FM-12).

        Raises:
            RuntimeError: As ``jog_xy``.
        """
        self._drive("z jog", ZStage, lambda: drive.jog_z(self._stand(), dz_um))

    @journalled("objective", "label")
    def objective(
        self, label: str, *, confirm: bool, page: PageHooks = NO_PAGE
    ) -> None:
        """``smc objective set label``: the turret turns only with ``confirm`` (FM-14).

        The page passes the ``confirm`` its *Turn the turret* button gives; without
        it the layer refuses and the refusal is the outcome.

        The turn is capped at the registration's focus where the stand's profile
        puts the new objective's glass plane under it (m2 §15.7): the ceiling is
        built inside the action, from the run document as it is when the turn
        runs, never from the one the click saw, with ``page``'s registered plate (m5 §29.3).

        Raises:
            RuntimeError: As ``jog_xy``.
        """
        self._drive(
            "objective set",
            ObjectiveTurret,
            lambda: self._turn(label, confirm, page),
        )

    def _turn_body(self, label: str, *, confirm: bool) -> DriveResult:
        """The turn of ``objective()``, on the worker that runs it: the ceiling from the run document read now, then ``set_objective`` (m2 §15.7).

        The drive bar's button and the recipe's ``Turn`` both run it (m5 §28.3), so the two
        turns cannot differ in their ceiling or their confirmation's path.

        Raises:
            RuntimeError: ``NOT_CONNECTED``.
            HardwareError: What ``drive.set_objective`` raises.
            ValueError: As ``drive.set_objective``.
        """
        stand = self._stand()
        doc, unreadable = self.document()
        ceiling = turn_ceiling(
            stand.profile.focus_plane.glass_under_focus_of,
            self._registered_for(self._activity_page, doc),
            label,
        )
        done = drive.set_objective(stand, label, confirm=confirm, ceiling=ceiling)
        if unreadable is None or not stand.profile.focus_plane.glass_under_focus_of:
            return done
        # A document that could not be read (a sync client holding it,
        # FM-24) must not read as "no registration": say the check did not run.
        return DriveResult(
            f"{done.text}; not checked against the registration's focus: the "
            f"run document could not be read ({unreadable})",
            done.reached,
        )

    @journalled("autofocus", "on")
    def autofocus(self, on: bool) -> None:
        """``smc autofocus engage`` or ``disengage``; switching off runs while halted.

        An engage is held back by ``autofocus_engage_lacks()``: a disabled button
        is a courtesy (FM-169), and this is the guard that a click that gets
        through meets.

        Raises:
            RuntimeError: As ``jog_xy``.
        """
        if on:
            refused = self._drive(
                ENGAGE_ACTIVITY,
                Autofocus,
                self._engage_and_keep,
                lacks=self.autofocus_engage_lacks,
            )
            # After the call, so that one refused with a raise is not waited for.
            with self._lock:
                self._engages_asked += 1
            if refused is not None:
                self._keep_engage(False, refused)
        else:
            self._drive(
                "autofocus disengage",
                Autofocus,
                lambda: drive.disengage_autofocus(self._stand()),
                switch_off=True,
            )

    def autofocus_engage_lacks(self) -> str | None:
        """Why the page cannot switch the autofocus on, or ``None``: ``drive.ONE_SHOT_AUTOFOCUS`` for one that holds focus one shot at a time.

        ``None`` with the stand closed or with no autofocus too: ``lacks(Autofocus)``
        says those, and the bench reads it first. ``can_engage()`` is a constant of
        the autofocus (m4 §11.9 D1), so this takes no lock, reads no device and
        keeps no facade; it is read inside ``reading()`` so that a Disconnect that
        dropped the stand waits for it (FM-92). The bench asks every tick.
        """
        with self.reading() as microscope:
            if microscope is None:
                return None
            autofocus = microscope.get(Autofocus)
            if autofocus is None or autofocus.can_engage():
                return None
            return drive.ONE_SHOT_AUTOFOCUS

    @journalled("light", "on")
    def light(self, on: bool) -> None:
        """``smc light on`` or ``off``; on is held back by ``light_lacks()``, off never is.

        A light whose on/off smc does not know gets the facade's own error for an
        off, which says to use the shutter.

        Raises:
            RuntimeError: As ``jog_xy``.
        """
        self._drive(
            "light on" if on else "light off",
            LightSource,
            lambda: drive.switch_light(self._stand(), on),
            lacks=self.light_lacks if on else None,
            switch_off=not on,
        )

    def objective_labels(self) -> tuple[str, ...]:
        """The turret's labels in position order; ``()`` with the stand closed, without a turret or when the read fails.

        A failure is logged at WARNING **once** per failing streak (#295): the tick
        reads again while the choices are empty, and a line a tick would fill the
        log and block the loop that handles STOP (FM-62, FM-148). A read that
        succeeds ends the streak, and so do Connect and Disconnect (a new stand
        has not failed yet).
        """
        with self.reading() as microscope:
            return self._labels_of(microscope)

    def _labels_of(self, microscope: Microscope | None) -> tuple[str, ...]:
        """``objective_labels`` for a facade the caller already holds inside its own ``_reading()``."""
        if microscope is None:
            return ()
        turret = microscope.get(ObjectiveTurret)
        if turret is None:
            return ()
        try:
            labels = tuple(turret.labels())
        except Exception as exc:
            if not self._labels_failure_logged:
                self._labels_failure_logged = True
                log.warning(
                    "objective: its positions could not be read: %s: %s",
                    type(exc).__name__,
                    _one_line(exc),
                )
            return ()
        self._labels_failure_logged = False
        return labels

    @journalled("condenser", "label")
    def condenser(self, label: str) -> None:
        """``smc condenser set label``: the condenser's turret turns to ``label`` (m5 §31 D2, m2 §14.8).

        No confirmation, no ``lacks=`` and no ``switch_off``: a condenser turn drives nothing
        towards the sample (m2 §14.2 D4), and a stand without a condenser answers the one
        sentence of ``lacks(Condenser)`` as the other actions do. Refused while another activity
        than this page's Live goes (FM-169: the button's disabled state is a courtesy); during
        Live it runs between two frames. The outcome begins ``CONDENSER_ACTIVITY`` and a colon,
        which the tool's line routes by (display only).

        Raises:
            RuntimeError: As ``jog_xy``.
        """
        self._drive(
            CONDENSER_ACTIVITY,
            Condenser,
            lambda: drive.set_condenser(self._stand(), label),
        )

    def condenser_labels(self) -> tuple[str, ...]:
        """The condenser's labels in position order; ``()`` with the stand closed, without a condenser or when the read fails (m5 §31 D4).

        A failure is logged at WARNING **once** per failing streak, as ``objective_labels``
        logs its own (FM-62, FM-148): the bench reads again on each tick while the choices are
        empty. A read that succeeds ends the streak, and so do Connect and Disconnect. A
        stand with no condenser answers ``()`` with no device read and no log line.
        """
        with self.reading() as microscope:
            if microscope is None:
                return ()
            condenser = microscope.get(Condenser)
            if condenser is None:
                return ()
            try:
                labels = tuple(condenser.labels())
            except Exception as exc:
                if not self._condenser_labels_failure_logged:
                    self._condenser_labels_failure_logged = True
                    log.warning(
                        "condenser: its positions could not be read: %s: %s",
                        type(exc).__name__,
                        _one_line(exc),
                    )
                return ()
            self._condenser_labels_failure_logged = False
            return labels

    def condenser_for_objective(self, label: str) -> str | None:
        """The profile's condenser position for objective ``label``, or ``None`` (m5 §31 D9).

        ``Condenser.for_objective`` reads the profile only: no lock, no core call, so it
        answers while the stand is halted, in a dry run and while it moves. ``None`` for a
        closed stand, a stand with no condenser, a profile that names no position for
        ``label`` and a stand whose answer raises: the confirmation it feeds then says
        nothing of the condenser, which is today's text. Taken inside ``reading()`` so that a
        Disconnect that dropped the facade waits for it (FM-92).
        """
        with self.reading() as microscope:
            if microscope is None:
                return None
            condenser = microscope.get(Condenser)
            if condenser is None:
                return None
            try:
                return condenser.for_objective(label)
            except Exception:
                return None

    def light_lacks(self) -> str | None:
        """Why the light cannot be switched on from the page, or ``None``.

        ``lacks(LightSource)``, else a light source whose ``is_on()`` reads
        ``None`` (a ``State`` device such as the demo's ``LED``). A read that
        raises is ``None``: the click then says what fails. The answer is kept
        after the first read that does not raise, since a device's type does not
        change while the stand is held; Connect and Disconnect forget it. It
        takes no lock: the page calls it.

        One read a tick: ``status()`` reads ``is_on()`` on every tick and keeps
        the answer of a read that did not raise (``_note_light_read``), so this
        reads for itself only when no ``status()`` has read this stand's light,
        and not at all for a stand whose last ``status()`` read raised.
        """
        with self.reading() as microscope:
            lack = self._lacks(microscope, LightSource)
            if lack is not None or microscope is None:
                return lack
            found = self._light_lacks_found
            if found is not None:
                return found[0]
            raised = self._light_read_raised
            if raised is not None and raised() is microscope:
                return None
            light = microscope.get(LightSource)
            if light is None:  # unreachable once lacks() said it is there
                return None
            try:
                answer = _light_lacks_text(light, light.is_on())
            except Exception:
                return None
            if self._microscope is microscope:
                # Not kept for a facade dropped during the read: a Connect that ended
                # meanwhile has cleared the answer for its own stand.
                self._light_lacks_found = (answer,)
            return answer

    def _note_light_read(
        self,
        microscope: Microscope,
        light: LightSource,
        on: bool | None,
        *,
        raised: bool,
    ) -> None:
        """What ``status()``'s own read of ``microscope``'s light tells ``light_lacks()`` (one read a tick).

        A read that did not raise gives the answer, kept as ``light_lacks()`` keeps
        its own; one that raised makes ``light_lacks()`` answer ``None`` without a
        second read, until a read succeeds. Nothing is kept for a facade the page
        let go of during the read: its Connect or Disconnect has cleared both for
        its own stand.
        """
        if self._microscope is not microscope:
            return
        if raised:
            self._light_read_raised = weakref.ref(microscope)
            return
        self._light_read_raised = None
        if self._light_lacks_found is None:
            try:
                self._light_lacks_found = (_light_lacks_text(light, on),)
            except Exception:
                # ``device()`` failing is no reason to fail the tick: the answer is
                # not kept, and ``light_lacks()`` reads for itself, as it always did.
                return

    def jog_limits_um(self) -> tuple[float, float]:
        """The profile's XY and Z jog limits, in µm: what the page's steps are bounded by.

        The numbers are the ones of a ``Safety`` built from the profile's two,
        the class the facade enforces a jog with and the one that owns "no
        ``max_z_jog_um`` means the layer's assumed default": this page repeats no
        rule, and a test checks that what it offers the facade accepts. Built from
        the profile and not read from the facade, so the same with the stand closed
        (the page builds its steps before Connect, m5 §7.3).
        """
        safety = self._profile.safety
        guard = Safety(max_jog_um=safety.max_jog_um, max_z_jog_um=safety.max_z_jog_um)
        return (guard.max_jog_um, guard.max_z_jog_um)

    def _drive(
        self,
        name: str,
        capability: type,
        action: Callable[[], DriveResult],
        *,
        lacks: Callable[[], str | None] | None = None,
        switch_off: bool = False,
    ) -> str | None:
        """What every drive action does, in m5 §6.3's order.

        The page is closed; another activity than this page's live goes; the stand
        lacks the capability (an outcome, nothing starts or waits); live goes (the
        action is handed to its worker); else the action is an activity of its own.
        ``lacks`` is a second reason after ``lacks(capability)``. ``switch_off`` is
        ``True`` for ``light off`` and ``autofocus disengage`` only: handed to the
        live worker, such an action is still run when live ends (#295), where any
        other is dropped.

        Returns:
            The line it said for a stand that lacks what the action needs, so that
            the caller can keep it; ``None`` when the action started or was handed.

        Raises:
            RuntimeError: ``the page is closed``, ``<name> is running``, ``live is
                ending`` or ``<name> is waiting``.
        """
        if self._closed:
            raise RuntimeError("the page is closed")
        current = self._current_run
        live = current is not None and current[1] is self._live_event
        if current is not None and not live:
            raise RuntimeError(f"{current[0]} is running")
        reason = self.lacks(capability)
        if reason is None and lacks is not None:
            reason = lacks()
        if reason is not None:
            said = f"{name}: {reason}"
            self.say(said)
            return said

        def outcome() -> str:
            return self._drive_outcome(name, action)

        if live:
            with self._lock:
                now = self._current_run
                if now is None or now[1] is not self._live_event or now[1].is_set():
                    raise RuntimeError("live is ending")
                if self._drive_waiting is not None:
                    # Refused, never queued: a queue would move the stage after the
                    # operator stopped clicking.
                    raise RuntimeError(f"{self._drive_waiting.name} is waiting")
                self._drive_waiting = _Handed(name, outcome, switch_off, started())
            return None
        self._start_activity(name, lambda event: outcome())
        return None

    @staticmethod
    def _drive_outcome(name: str, action: Callable[[], DriveResult]) -> str:
        """Run ``action``; its outcome text, an exception kept only as text (FM-98)."""
        try:
            result = action()
        except Exception as exc:
            return f"{name}: {type(exc).__name__}: {_one_line(exc)}"
        return f"{name}: {result.text}"

    @journalled("stop")
    def stop(self) -> None:
        """Ask the run to stop, then stop the stand; say what the stop did, never "stopped" by default.

        The event is set first, so the plugin leaves its loop as the stand halts,
        and the log line comes after the stop (FM-62). It takes no lock the worker
        holds (FM-70) and never raises for a stop that is refused or fails
        (FM-117): the outcome is ``stop_note``. STOP with nothing running still
        halts the stand. With the stand closed it sets the event all the same (a
        ``connect`` that is opening halts the stand once it holds it), and the
        note says there was nothing to stop.

        STOP is a read that never waits (m5 §7.2): it registers, sends the stop to
        the facade it took and unregisters, so a Disconnect that began meanwhile
        waits for it and the stop reaches loaded devices. One that finds the facade
        dropped says there was nothing to stop, and ``Microscope.close()`` stops
        what still moves before it unloads.

        It also closes the shutters a snap may open (m4 §14.3 D6), **beside the
        stops**: the closes start on a daemon thread of their own before
        ``Microscope.stop()`` is called, take no microscope lock, and STOP waits
        for them after its stops for no longer than ``_GATE_CLOSE_WAIT_S``. A
        close waits for a Python shutter's own device lock, which a snap's open
        holds (5.5 s on ``FakeMTB`` for a 3 s open; the Colibri's is 10 s until
        #969): when the bound runs out the note says ``closing <names> is still
        waiting``, and the close goes on and says how it ended in the log.
        """
        current = self._current_run
        if current is not None:
            current[1].set()
        prefix = "" if current is None else f"{tool_title(current[0])} told to stop; "
        autofocus: str | None = None
        closing: _GateShuttersClosing | None = None
        with self.reading() as microscope:
            try:
                if microscope is None:
                    note = f"{prefix}{NOT_CONNECTED}: nothing to stop"
                else:
                    # A dict read, no device and no lock: the label of the autofocus
                    # the stop switches off first, for the refusal's note below.
                    autofocus = microscope.roles.get(Role.autofocus)
                    # Beside the stops, and before them (m4 §14.3 D6): a close waits
                    # for the device lock of a shutter whose open is in flight, and
                    # the stops' last line may block a console (FM-62); neither holds
                    # a shutter open for the other.
                    closing = _GateShuttersClosing(microscope)
                    closing.start()
                    microscope.stop()
                    note = f"{prefix}{_STOP_ACCEPTED}"
            except StopRefusedError as exc:
                # Built from the error's fields and the profile, never the facade's
                # sentence: it ends on a call of the API (FM-254). Nothing failed, or
                # this would not be a refusal, so the autofocus was switched off.
                note = prefix + stop_refused_text(
                    exc.refused,
                    autofocus=autofocus,
                    segments_um=_stop_segments_um(self._profile.safety),
                )
            except HardwareError as exc:
                note = f"{prefix}the stop failed: {_one_line(exc)}"
            if closing is not None:
                # Whatever the stop answered (m4 §14.3 D6): the Zeiss gate lights a
                # device no stop and no role reaches. Waited for, bounded.
                note = _note_with(note, closing.sentences())
        # Kept before it is logged: the stop is sent, and a handler that blocks (a
        # Windows console in QuickEdit) must not keep the page from its note (FM-148).
        self._stop_note = note
        log.info("stop: %s", note)

    @journalled("resume")
    def resume(self) -> None:
        """Clear the halt; refused while a run is going.

        Raises:
            RuntimeError: A run is going (``<plugin> is running``), or the stand is
                not connected (``NOT_CONNECTED``).
        """
        current = self._current_run
        if current is not None:
            raise RuntimeError(f"{current[0]} is running")
        self._stand().resume()
        self._stop_note = None

    def status(self) -> StandStatus:
        """The run now, and the stand: read now between activities, the latest read during one (m3 §15.4).

        The progress queue is drained and the latest ``Progress`` is kept, so that
        every session sees the same. With no activity going the stand is read on
        the caller's thread, as ``_read_stand`` says, and the read is kept. While
        an activity goes this calls **no device**: the tick that calls it is on the
        loop that also takes the click on STOP, and ``state()`` waits on the camera
        for as long as a snap (133 ms median, 464 ms at most at the Ti2-E). The
        stand's fields are then those of the latest read, one in flight at most on
        a daemon thread (``_read_stand_in_background``), unknown before any
        (``?``); a read that raised or that does not answer is said in ``problems``.
        """
        latest: Progress | None = None
        while True:
            try:
                latest = self._queue.get_nowait()
            except queue.Empty:
                break
        served: _StandRead | None = None
        start = False
        with self._lock:
            if latest is not None:
                self._progress = latest
            running = None if self._current_run is None else self._current_run[0]
            progress = self._progress
            outcome = self._outcome
            goto = self._goto
            goto_answer = self._goto_answer
            clock = self._clock()
            chain = self._chain
            worker = self._live_worker
            live_off = self._live_off
            recipe = self._recipe_line
            if running is not None:
                served, start = self._served_stand_read(time.monotonic())
        # The worker's snapshot after the page's lock is released: never one lock inside
        # the other (FM-70, m5 §27.2 D5).
        live = (
            None
            if worker is None
            else LiveCount(
                generation=worker.generation,
                started_utc=worker.started_utc,
                scanning=worker.scanning,
                snapshot=worker.live.snapshot(),
            )
        )
        stand = self._profile.microscope.name
        stop_refused = tuple(
            role.value for role in self._profile.safety.stop_refused_by
        )
        stop_segments_um = _stop_segments_um(self._profile.safety)
        if served is None:
            read = self._read_stand()
            self._keep_stand_read(read)
        else:
            read = served
            if start:
                self._start_stand_read()
        return StandStatus(
            stand=stand,
            dry_run=self._dry_run,
            running=running,
            progress=progress,
            outcome=outcome,
            stop_note=self._stop_note,
            xy_um=read.xy_um,
            z_um=read.z_um,
            objective=read.objective,
            autofocus=read.autofocus,
            light_on=read.light_on,
            moving=read.moving,
            halted=read.halted,
            stop_refused=stop_refused,
            problems=read.problems,
            connected=read.connected,
            auto_shutter=read.auto_shutter,
            goto=goto,
            clock=clock,
            chain=chain,
            goto_answer=goto_answer,
            stop_segments_um=stop_segments_um,
            autofocus_locked=read.autofocus_locked,
            live=live,
            live_off=live_off,
            recipe=recipe,
            condenser=read.condenser,
            z_in_doubt=read.z_in_doubt,
        )

    def live_cells_since(
        self, generation: int, index: int
    ) -> tuple[tuple[Cell, ...], int]:
        """``LiveCells.cells_since(index)`` of the worker of ``generation``; ``((), index)`` for another (m5 §27.2 D7).

        The worker is taken under the page's lock and asked after it (FM-70). Its cells are
        in stage µm and **not merged across fields**: a cell two fields saw is there twice
        until ``cells`` merges it. The tick streams them, the new ones only (FM-145).
        """
        with self._lock:
            worker = self._live_worker
        if worker is None or worker.generation != generation:
            return (), index
        return worker.live.cells_since(index)

    def _read_stand(self) -> _StandRead:
        """Read the stand once, as ``status()`` shows it (m3 §15.4 D2).

        Takes no lock and tolerates a failed device: what failed is in
        ``problems``. The facade is read once; when a ``disconnect`` dropped it
        during the read, the answer is the closed stand's, so a read of a released
        stand is never told as its fault (``another program holding it``). The whole
        read, from ``state()`` to the fields built for it, is registered: a
        Disconnect waits for it before it unloads (m5 §7.2). ``began_s`` is taken
        before the first device call, so that the newer of two reads is the one that
        began later (D3).
        """
        began_s = time.monotonic()
        with self.reading() as microscope:
            if microscope is not None:
                state = microscope.state()
                problems = list(state.errors)
                light_on: bool | None = None
                auto_shutter: bool | None = None
                light = microscope.get(LightSource)
                if light is not None:
                    try:
                        light_on = light.is_on()
                    except Exception as exc:
                        problems.append(
                            f"light: {type(exc).__name__}: {_one_line(exc)}"
                        )
                        self._note_light_read(microscope, light, None, raised=True)
                    else:
                        self._note_light_read(microscope, light, light_on, raised=False)
                        if light_on is False:
                            # Only then does it matter (a calibration waits for a light that
                            # reads off): the one flag of the core's, and no read when the
                            # light is on or unknown.
                            auto_shutter = self._auto_shutter_of(microscope)
                autofocus = (
                    describe_autofocus(state)
                    if microscope.has(Autofocus)
                    else "no autofocus"
                )
                # From the fields and not from the words (FM-155), and from this read:
                # a second ``is_locked()`` on the tick would be a device call the strip
                # does not need (FM-178, m5 §20 D1). Unknown stays ``None``, and so does
                # an autofocus that is on and not locked (PFS searching): no note may
                # advise a lock then, the scan refuses it and the engage is refused
                # at an offset not seen locked (FM-252).
                #
                # An autofocus that cannot engage (DF2: one shot at a time, m4 §11.9)
                # holds no lock: its periodic mode reads as engaged and locked while
                # another program's is on, and a note that said "lock it again" would
                # advise what the engage refuses. ``can_engage()`` reads no device.
                autofocus_locked: bool | None = None
                holder = (
                    microscope.get(Autofocus) if microscope.has(Autofocus) else None
                )
                if (
                    holder is not None
                    and holder.can_engage()
                    and autofocus_known(state)
                ):
                    if not state.autofocus_engaged:
                        autofocus_locked = False
                    elif state.autofocus_locked:
                        autofocus_locked = True
                z_in_doubt = self._read_z_doubt(microscope)
                if self._microscope is microscope:
                    return _StandRead(
                        began_s=began_s,
                        connected=True,
                        xy_um=None
                        if state.xy is None
                        else (state.xy.x_um, state.xy.y_um),
                        z_um=state.z_um,
                        objective=state.objective,
                        autofocus=autofocus,
                        light_on=light_on,
                        moving=tuple(state.moving),
                        halted=state.halted,
                        problems=tuple(problems),
                        autofocus_locked=autofocus_locked,
                        auto_shutter=auto_shutter,
                        # From the ``state()`` above: no device call is added to a tick.
                        condenser=state.condenser,
                        z_in_doubt=z_in_doubt,
                    )
        return _StandRead(
            began_s=began_s,
            connected=False,
            xy_um=None,
            z_um=None,
            objective=None,
            autofocus="?",
            light_on=None,
            moving=(),
            halted=False,
            problems=(),
        )

    def _read_z_doubt(self, microscope: Microscope) -> bool:
        """Whether Z is in doubt on ``microscope``: the frame read only while the last read was in doubt, or when none was made (D83).

        A tick adds no device call on a stand whose frame is absolute or not declared. The
        answer is kept only for the stand still held: a read that a Disconnect overtook says
        nothing of the next one. ``_lock`` is not held across the read (FM-70).
        """
        with self._lock:
            known = self._z_doubt
        if known is False:
            return False
        doubt = _z_in_doubt(microscope)
        with self._lock:
            if self._microscope is microscope:
                self._z_doubt = doubt
        return doubt

    def _served_stand_read(self, now: float) -> tuple[_StandRead, bool]:
        """The stand as ``status()`` shows it during an activity, and whether to start a read; the caller holds ``_lock`` (m3 §15.4 D1, D4 to D6).

        The latest stored read with the problems of the background read added: the
        text of the one that raised (D6), then, when the read in flight began
        ``_STAND_READ_LATE_S`` ago or more, that the stand has not answered (D5).
        With nothing stored (an activity that began before the first status) every
        field is unknown, and ``connected`` is whether the page holds a facade (D4):
        never a direct read, which is what this method exists to avoid. A stored
        read of a stand the page no longer holds, or does not hold yet (the closed
        read kept before a Connect, the connected one kept before a Disconnect), is
        no read either: serving it would say ``not connected`` of a page that holds a
        stand, until the first background read lands. When no read is in flight, the
        start of the new one is set here, in the same critical section as the check,
        so that two tabs never start two.
        """
        stored = self._stand_read
        if stored is not None and stored.connected != (self._microscope is not None):
            stored = None
        in_flight = self._stand_read_in_flight
        start = in_flight is None
        if start:
            self._stand_read_in_flight = now
        problems = [] if stored is None else list(stored.problems)
        if self._stand_read_error is not None:
            problems.append(self._stand_read_error)
        if in_flight is not None and now - in_flight >= _STAND_READ_LATE_S:
            problems.append(
                f"the stand has not answered a read for {now - in_flight:.0f} s; "
                "the strip shows its last answer"
            )
        if stored is None:
            read = _StandRead(
                began_s=now,
                connected=self._microscope is not None,
                xy_um=None,
                z_um=None,
                objective=None,
                autofocus="?",
                light_on=None,
                moving=(),
                halted=False,
                problems=tuple(problems),
                z_in_doubt=self._microscope is not None and self._z_doubt is True,
            )
        else:
            read = replace(stored, problems=tuple(problems))
        return read, start

    def _keep_stand_read(self, read: _StandRead) -> None:
        """Keep ``read`` unless it began before the one kept, and forget the text of a read that raised (m3 §15.4 D3).

        Both paths store: a background read that began before a direct one and ends
        after it never replaces it. Two reads that began at the same clock value
        keep the one that ends last: ``time.monotonic()`` ticks every 15.6 ms on
        Windows before Python 3.13 (FM-197), and a tie must never keep the older
        read of a stage that has moved since. A read that did not raise clears the
        text of the one that did. ``_lock`` is taken here and never held across a
        read.
        """
        with self._lock:
            kept = self._stand_read
            if kept is None or read.began_s >= kept.began_s:
                self._stand_read = read
            self._stand_read_error = None

    def _start_stand_read(self) -> None:
        """Start the one background read ``_served_stand_read`` asked for; never raises.

        A process that cannot start a thread is a read that raised: the text is
        kept, and the in-flight mark is cleared so that the next status tries again.
        """
        thread = threading.Thread(
            target=self._read_stand_in_background, name="smc-stand-read", daemon=True
        )
        try:
            thread.start()
        except Exception as exc:
            with self._lock:
                self._stand_read_in_flight = None
            self._note_stand_read_failed(
                f"stand read: {type(exc).__name__}: {_one_line(exc)}"
            )

    def _read_stand_in_background(self) -> None:
        """The body of ``smc-stand-read``: one stand read, kept, off the loop that handles STOP.

        A read that raises (a facade released under it, m5 §7.2; any device error
        ``state()`` did not tolerate) keeps nothing but its text, a string and never
        the exception (FM-98). The in-flight mark is cleared whatever happens, so
        that the next status starts a read again. It is registered through
        ``_reading()`` like every read, so a Disconnect waits for it.
        """
        try:
            self._keep_stand_read(self._read_stand())
        except Exception as exc:
            self._note_stand_read_failed(
                f"stand read: {type(exc).__name__}: {_one_line(exc)}"
            )
        finally:
            with self._lock:
                self._stand_read_in_flight = None

    def _note_stand_read_failed(self, text: str) -> None:
        """Keep ``text`` as the background read's failure, and log it once when it is a new one (FM-62).

        The line is written after the text is kept, and only when it differs from
        the text already kept: a stand that fails every second would otherwise
        write a line every second to a console that may block (FM-148).
        """
        with self._lock:
            new = text != self._stand_read_error
            self._stand_read_error = text
        if new:
            log.warning("%s", text)

    def _clock(self) -> RunClock | None:
        """The latest activity's clock, or ``None`` before any and for Live; the caller holds ``_lock`` (m5 §17.10.2).

        ``elapsed_s`` of an activity that goes is read now, and one that ended keeps its
        length: the Scan screen says how long the scan took after it. Live reports no
        clock, since it sets its own progress and runs until it is ended.
        """
        if self._clock_start is None or self._clock_of == "live":
            return None
        end = time.monotonic() if self._clock_end is None else self._clock_end
        return RunClock(
            elapsed_s=max(0.0, end - self._clock_start),
            first=self._first_report,
            last=self._last_report,
        )

    def join(self, timeout_s: float | None = None) -> bool:
        """Wait for the worker, in slices of 0.1 s; whether none is left alive.

        On Windows one long wait on a thread is not interrupted by Ctrl-C (FM-83),
        so the wait returns to Python between two slices.
        """
        worker = self._worker
        if worker is None:
            return True
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        while worker.is_alive():
            if deadline is None:
                worker.join(_WAIT_SLICE_S)
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            worker.join(min(_WAIT_SLICE_S, remaining))
        return not worker.is_alive()

    def close(self) -> None:
        """Stop a run that is going and wait for it; afterwards ``run`` refuses.

        Idempotent: the first call does the work, and a later one (the command's
        ``finally`` after ``serve`` already closed the page) returns at once, so a
        second Ctrl-C never waits twice. It never closes the stand (the command
        that serves the page owns it, through ``release()``) and never raises for a
        refused stop. What it tells the operator is ``close_lines``: what the stop
        did and how the run ended, never "stopped" by default (FM-117). A Ctrl-C
        during the wait is not caught: the stop was sent before it (FM-71).

        An activity that does not end within ``_CLOSE_WAIT_S`` is kept by name
        (``_gave_up``): a ``connect`` is waited for again by ``release()``, which
        adds a line for it to ``close_lines`` (m5 §7.2). A ``connect`` that ends
        after ``close()`` releases what it opened.
        """
        if self._closed:
            return
        self._closed = True
        current = self._current_run
        if current is None:
            self._close_cells()
            self.journal.close(_JOURNAL_CLOSE_WAIT_S)
            return
        plugin = current[0]
        self.stop()
        # After the stop: letting go of the model takes ``_lock``, which a slow write of
        # the run document may hold, and nothing may stand between a Ctrl-C and the stop
        # (FM-70).
        self._close_cells()
        ended = self.join(_CLOSE_WAIT_S)
        if not ended:
            self._gave_up = plugin
            with self._lock:
                # Not over an outcome the worker has just written: ``release()``
                # tells a connect's outcome as a closing line.
                if self._current_run is not None:
                    self._outcome = (
                        f"{tool_title(plugin)} did not end within {_CLOSE_WAIT_S:.0f} s"
                    )
        with self._lock:
            outcome = self._outcome
        note = self._stop_note
        if (
            ended
            and outcome == f"{tool_title(plugin)} stopped"
            and note == f"{tool_title(plugin)} told to stop; {_STOP_ACCEPTED}"
        ):
            # The stand took the stop and the run ended stopped: the one case in which
            # "was stopped" is the whole truth.
            lines: tuple[str, ...] = (f"{plugin} was stopped",)
        else:
            lines = tuple(line for line in (note, outcome) if line)
        self.close_lines = lines
        self.close_ended = ended
        # Last, after the stop's line and the activity's end are queued (m5 §44 D3).
        self.journal.close(_JOURNAL_CLOSE_WAIT_S)

    def refuse_if_moving(self) -> None:
        """Refuse a capture while the stage is about to move or moves (m5 §6.3, #295).

        A capture records the stage's position, so a position read while a move
        waits behind a frame, or runs on the live worker, is the one *before* the
        move. Refused: an activity other than this page's live (a run, a snap, a
        drive action of its own, ``connect``, ``disconnect``: ``goto-well`` and
        every plugin that moves the stage are runs), an action running on the live
        worker (``_drive_running``) and one waiting for it (``_drive_waiting``). A
        live with nothing handed to it does not refuse: a frame moves nothing.

        The three are read under ``_lock``, never across a device call, and the
        check is not atomic with the read that follows: the window is one
        ``position_um()``, for an operator clicking in two tabs.

        Raises:
            RuntimeError: ``<name> is running`` or ``<name> is waiting``.
        """
        with self._lock:
            current = self._current_run
            running = self._drive_running
            waiting = self._drive_waiting
        if current is not None and current[1] is not self._live_event:
            raise RuntimeError(f"{current[0]} is running")
        if running is not None:
            raise RuntimeError(f"{running} is running")
        if waiting is not None:
            raise RuntimeError(f"{waiting.name} is waiting")

    def refuse_if_busy(self) -> None:
        """Refuse a new activity: ``the page is closed`` after ``close()``, ``<name> is running`` while one goes (m5 §2.1).

        Read without the lock (FM-70): a click is answered at once, and ``_start_activity``
        asks again under the lock before anything starts.
        """
        if self._closed:
            raise RuntimeError("the page is closed")
        current = self._current_run
        if current is not None:
            raise RuntimeError(f"{current[0]} is running")

    def say(self, outcome: str) -> None:
        """Make ``outcome`` the strip's line: a refusal said before any thread starts, as every tab reads it (FM-151)."""
        with self._lock:
            self._outcome = outcome
        journal_refusal(outcome)

    def clear_outcome(self) -> None:
        """Forget the last activity's outcome, when no activity goes (m5 §8.8.3).

        The outcome stays on the strip until the next activity replaces it, so that
        ``cells: ... run scan again`` was still there after the chain had been run
        from a terminal and the page refreshed. Only the *Refresh* button calls
        this: ``view()``'s redraw is also what the end of a run triggers, and must
        not drop the outcome it is about to show. The stop note is not touched.

        The counts of the last counting scan go with it (m5 §27.2 D5, FM-244): the worker and
        ``live_off`` are dropped, and the Scan screen says nothing of them until the next scan.
        """
        with self._lock:
            if self._current_run is None:
                self._outcome = None
                self._goto = ""
                self._goto_answer = None
                self._live_worker = None
                self._live_off = ""

    @journalled("new-plate", words=BUSY_WORDS)
    def new_run(self, run_doc: Path) -> None:
        """Start the next plate: ``run_doc`` is the session's run document from now on, the stand still held (m5 §30 D10, #858).

        A run document is one plate's, and the recipe resumes from its timeline: a finished
        document runs nothing. The service is not restarted for the next plate, so the session
        switches documents in place and forgets what the last plate left on it (a status that
        still said ``scan 72/72`` would be the last plate's, written over the new one). The
        stand is not touched and nothing is written: the first stamp of the new timeline is the
        recipe's own, at the operator's next press.

        The order is the point (FM-238). The busy check comes **before** any file is looked at or
        made, so a press that arrives while a scan goes stats and makes nothing; the folder is
        made one level deep, never a tree (a runs folder that does not exist is a mistake that
        ``--run-doc`` refuses too), and the switch itself is one critical section that asks
        again whether the page is closed and whether an activity began meanwhile. An empty folder
        left by a press that lost that race is skipped by the next ``next_run_doc``, and one
        that is accepted here is empty: a folder that holds anything (a sync client restoring
        another plate's files, a second PC on the share) is not a new plate's, whatever it is
        called, and the frames of two plates never share one.

        What is cleared is what described the last document's activities: the progress, the
        clock, the reports, the attempts, the chain, the outcome, the drive's text, the counting
        worker and the recipe's line. What is kept is the operator's and the stand's: the halt and
        its note (STOP is the operator's last word until *Resume*), the stand's latest frame and
        the series counter (it never repeats), the worker's own last ending, and the stand, the
        profile and the registry.

        Raises:
            RuntimeError: An activity goes (``<name> is running``), the page is closed, or the
                folder could not be looked into or made (the system's reason, ``strerror``,
                after the plain path: ``str`` of the error would spell the path a second time
                with every backslash doubled, FM-288).
            ValueError: ``run_doc`` exists (a file or a folder), or its folder holds
                something: a plate never starts in a document or a folder that is in use.
        """
        self.refuse_if_busy()
        parent = run_doc.parent
        try:
            if run_doc.exists():
                raise ValueError(
                    f"{run_doc} exists already: a new plate never starts in a run document "
                    "or a folder that is there"
                )
            parent.mkdir(exist_ok=True)
            # A journal alone is no plate's files (m5 §44 D11).
            if not only_a_journal(path.name for path in parent.iterdir()):
                raise ValueError(
                    f"{parent} holds files already: a new plate never starts in a folder "
                    "that is in use"
                )
        except OSError as exc:
            raise RuntimeError(
                f"could not make or look into the folder {parent}: "
                f"{exc.strerror or type(exc).__name__}"
            ) from exc
        with self._lock:
            if self._closed:
                raise RuntimeError("the page is closed")
            if self._current_run is not None:
                raise RuntimeError(f"{self._current_run[0]} is running")
            self._run_doc = run_doc
            # The next plate has its own journal; the press that made it is in the old one.
            self.journal.use(run_doc)
            # A new document holds no mark and no registration: what was read, or judged, of
            # the last one refuses nothing here (timelapse §4.5.5 D90, D92).
            self._marks_before = frozenset()
            self._unwritten = None
            self._progress = None
            while True:
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    break
            self._clock_of = None
            self._clock_start = None
            self._clock_end = None
            self._first_report = self._last_report = None
            self._reported = {}
            self._stopped_activity = set()
            self._attempts = {}
            self._counted_over = None
            self._chain = None
            self._outcome = None
            # A drive's text never outlives the plate it was measured on (``_run_plugin``).
            self._goto = ""
            self._goto_answer = None
            self._live_worker = None
            self._live_off = ""
            # The last plate's wells are not this one's (m5 §30.11 D48).
            self._mosaics = None
            self._restored = None
            self._recipe_line = None
            # The last plate's field is not this one's (m5 §36.2 D5), nor the model
            # beside it (§41 D3).
            self._field_visit = None
            proposer, self._cells_proposer = self._cells_proposer, None
            self._cells_picture = None
            # The last plate's labels are its own file: a new book, and none of its frames
            # (m5 §42.1 D7, FM-322).
            self._labels = LabelBook(run_doc)
            self._labels_problem = self._labels_unlogged = ""
            self._field_frame = None
            self._kept_frames = {}
            self._frame_not_kept = False
            self._scan_digests = {}
        if proposer is not None:
            proposer.close()
        log.info("new plate: the run document is now %s", run_doc)

    @journalled("recipe")
    def run_recipe(
        self,
        recipe: Recipe = PLATE_TO_NIS,
        *,
        preset: LoadedPreset | None = None,
        page: PageHooks = NO_PAGE,
        again: bool = False,
    ) -> None:
        """*Run the recipe*: from where its timeline stands to its next ask or its end, as one activity (m5 §28.3).

        The click is stamped first: when the recipe waits at an ask, the answer it writes
        carries the time the operator pressed the button, not the time the worker got to it
        (ADR-0012 *The time budget*). Then the page is refused when an activity goes, Live
        included (``live is running``: the stand is the operator's until they end it, §5.2),
        the preset is read once, and one activity starts whose worker is ``_run_recipe``. The
        activity is named after the action going (``_begin_tool``), so that the strip, STOP and
        a second run name it; its outcome is the recipe's line, never an exception (FM-98).
        ``preset`` is the page's, read at the click; ``page`` lends the recipe its plate, its
        wells and its refusals (m5 §29.3). ``again`` is ``focus_first_again``'s press (m5
        §30.13.8 D90): the question that waits is set aside, not answered.

        Raises:
            RuntimeError: An activity is going (``<name> is running``), or the page is closed.
        """
        clicked = datetime.now(timezone.utc)
        self.refuse_if_busy()
        loaded = preset
        self._start_activity(
            RUN_THE_RECIPE,
            lambda event: self._run_recipe(recipe, clicked, loaded, event, again=again),
            page,
        )

    @journalled("focus-again")
    def focus_first_again(
        self, *, page: PageHooks = NO_PAGE, preset: LoadedPreset | None = None
    ) -> None:
        """*Focus {first} again* at another well's ``well-plane`` question: the recipe from the question, its questions started again (m5 §30.13.8 D90, #1046).

        Refused as ``choose_again`` is, in words on the strip (``say``), nothing started: a run
        document that cannot be read; a stand held by STOP (``SCAN_HALTED``); the recipe not
        waiting at a question of an ``AskFor`` that has a ``restart``, or waiting at its restart
        subject's own question (``FOCUS_AGAIN_REFUSED``). The state is read here, on the server
        (FM-169), and the worker reads it again (a second tab may have answered since).
        Otherwise the recipe's worker starts with ``again=True``: the question that waits is not
        answered, and the position's ``Run`` runs once with the ``AskFor``'s ``restart_pairs``.
        ``preset`` is the page's, as ``run_recipe``'s: the run is a resume of the one that
        asked, whose parameters the runner compares (#1046's Plan deviation).

        Raises:
            RuntimeError: An activity goes (``<name> is running``), or the page is closed.
        """
        self.refuse_if_busy()
        doc, unreadable = self.document()
        if unreadable is not None:
            self.say(f"{FOCUS_AGAIN_TITLE}: run document: {_flat(unreadable)}")
            return
        if self.halted():
            self.say(SCAN_HALTED)
            return
        timeline = doc.recipe
        recipe = None if timeline is None else recipe_named(timeline.recipe)
        if timeline is None or recipe is None or timeline.version != recipe.version:
            self.say(FOCUS_AGAIN_REFUSED)
            return
        facts = self._recipe_facts(page)
        if isinstance(facts, str):
            self.say(f"{FOCUS_AGAIN_TITLE}: run document: {_flat(facts)}")
            return
        if _restart_of(recipe, timeline, facts) is None:
            self.say(FOCUS_AGAIN_REFUSED)
            return
        self.run_recipe(recipe, preset=preset, page=page, again=True)

    @journalled("choose-again", "wall_margin_um", "drop_edits")
    def choose_again(
        self,
        wall_margin_um: float,
        *,
        page: PageHooks = NO_PAGE,
        drop_edits: bool = False,
    ) -> None:
        """*Choose again* at the recipe's question of the fields: ``route`` again, alone, with the band the operator typed (m5 §34 D4, #947).

        The state is read here, on the server, and never taken from what a tab drew (FM-169): a
        second tab, or a click that arrived after the operator saved, finds the recipe somewhere
        else and is refused in words, nothing started. A refusal is the strip's outcome, as
        ``run``'s are (``say``): a band that is not a finite number of ``0`` to ``MAX_BAND_UM``
        (a typed ``-1``, a paste of ``nan``), the recipe not waiting at ``CHOICE_ASK`` (the plate
        is not at the fields yet, or the list was written), and the pairs the recipe's own
        function refuses (no cells record any more). Only the busy case raises, as ``run`` does.

        The pairs are ``plate_to_nis.fields_pairs`` with this band: the very function the
        recipe's ``fields`` step runs, so that the choice made again and the step's own differ by
        the band alone (D4). They are the recipe's alone, with neither the profile's suggestion
        nor a preset (D52's rule): ``route`` is run as one activity named for it, over the
        records already there. Nothing is scanned and no object is detected again, and the
        recipe's timeline is not touched: the question stays asked, and the next press of the
        recipe saves what the latest ``route`` record holds, which is what the screen shows.

        The edits of the fields at the 40x belong to the choice they were made on (m5 §36.2
        D14): with edits in the document, read here, a choice made again is refused
        (``EDITS_WOULD_BE_LOST``) unless ``drop_edits``, the tool's second press; then, as
        whenever the document holds edits (all of them undone included), ``field_edits`` is
        written ``None`` before ``route`` runs, so that no redo reaches the new choice.

        Raises:
            RuntimeError: An activity goes (``<name> is running``), or the page is closed.
        """
        self.refuse_if_busy()
        if not (math.isfinite(wall_margin_um) and 0.0 <= wall_margin_um <= MAX_BAND_UM):
            self.say(BAND_NOT_VALID.format(band=wall_margin_um, maximum=MAX_BAND_UM))
            return
        doc, unreadable = self.document()
        if unreadable is not None:
            self.say(f"{CHOOSE_AGAIN_TITLE}: run document: {_flat(unreadable)}")
            return
        timeline = doc.recipe
        asked = pending_ask(PLATE_TO_NIS, timeline)
        if (
            timeline is None
            or (timeline.recipe, timeline.version)
            != (PLATE_TO_NIS.name, PLATE_TO_NIS.version)
            or asked is None
            or asked.key != CHOICE_ASK
        ):
            self.say(NOT_AT_THE_CHOICE)
            return
        edits = doc.field_edits
        made = 0 if edits is None else len(edits.done)
        if made and not drop_edits:
            self.say(EDITS_WOULD_BE_LOST.format(n=made))
            return
        facts = self._recipe_facts(page)
        if isinstance(facts, str):
            self.say(f"{CHOOSE_AGAIN_TITLE}: run document: {_flat(facts)}")
            return
        pairs = fields_pairs(facts, wall_margin_um=wall_margin_um)
        if isinstance(pairs, str):
            self.say(f"{CHOOSE_AGAIN_TITLE}: {pairs}")
            return
        if edits is not None:
            # Asked again just before the write: a busy page drops nothing.
            self.refuse_if_busy()
            failed: str | None = None
            try:
                write_field_edits(self._run_doc, None)
            except RunDocumentError as exc:
                failed = _flat(exc.reason)
            if failed is not None:
                self.say(f"{CHOOSE_AGAIN_TITLE}: the edits were not dropped: {failed}")
                return
        self.run("route", pairs, page=page)

    # -- The fields at the 40x: the editor's visits and edits (m5 §36) ---------------------

    def field_edits(self) -> tuple[FieldEdits | None, str | None]:
        """The run document's edits of the fields, read now, and why it could not be read (m5 §36.3)."""
        doc, unreadable = self.document()
        if unreadable is not None:
            return None, unreadable
        return doc.field_edits, None

    def field_visit(self) -> FieldVisit | None:
        """The editor's latest visit of a field, ``None`` before the first on this plate (m5 §36.2 D5)."""
        with self._lock:
            return self._field_visit

    def field_list(self, doc: RunDocument) -> tuple[RouteResult | None, str | None]:
        """The list of the fields as the tool draws it and ``fields-edit`` writes it, from ``doc``; one of the two is ``None`` (m5 §36.2 D3, D14).

        The proposal is the latest ``route`` record other than ``fields-edit``'s, judged as
        ``fields-edit`` reads it; the edits are applied by ``edited_route``, so the list shown
        is the list saved. Edits of another choice, or edits ``edited_route`` refuses, are the
        problem in words: what blocks *Save*, as the plugin would refuse it.
        """
        reason = self.unusable(doc, "route", reader=FieldsEditPlugin.name)
        record = doc.provider("route", excluding=FieldsEditPlugin.name)
        if reason is not None or record is None:
            return None, reason or "the route record is missing"
        problem = ""
        try:
            proposal = RouteResult.model_validate(record.result)
        except ValidationError as exc:
            problem = f"route: result does not validate: {_first_problem(exc)}"
        if problem:
            return None, problem
        edits = doc.field_edits
        if edits is None or not edits.done:
            return proposal, None
        if not edits_belong_to(edits, doc):
            return None, EDITS_OF_ANOTHER_CHOICE
        listed = self._field_list(proposal, edits.done, doc)
        if isinstance(listed, str):
            return None, listed
        return listed, None

    @journalled("visit-field", "name")
    def visit_field(
        self, name: str, *, page: PageHooks = NO_PAGE, asked_s: float | None = None
    ) -> None:
        """Go to the field ``name`` of the list at the 40x and take its frame (m5 §36.2 D5).

        One activity, ``FIELD_ACTIVITY``: an engaged autofocus switched off and read back,
        one absolute move to the stop plus the list's shift, one frame. Nothing is written.
        ``asked_s`` is ``time.monotonic()`` when the press was received, for a view that read
        the stand before asking (the walk button); ``None`` stamps here.

        Raises:
            RuntimeError: Live goes (``END_LIVE_FIRST``), another activity goes, or the page
                is closed. The other refusals are said (``say``), nothing started.
        """
        if asked_s is None:
            asked_s = time.monotonic()
        walk = self._field_walk()
        if walk is None:
            return
        stop = _stop_named(walk.route, name)
        if stop is None:
            self.say(NOT_IN_THE_LIST.format(name=name))
            return
        self._field_start(
            walk,
            _FieldGo(
                name=name,
                well=stop.well,
                at_um=(stop.x_um, stop.y_um),
                asked_s=asked_s,
                line=f"{name}: shown",
            ),
            page,
        )

    @journalled("visit-point", "well", "x_um", "y_um")
    def visit_point(
        self, well: str, x_um: float, y_um: float, *, page: PageHooks = NO_PAGE
    ) -> None:
        """Go to a point of ``well`` off every field, in the stops' frame, and take its frame (D8).

        Refused outside the well (``NOT_IN_THE_WELL``, margin 0); otherwise as ``visit_field``.

        Raises:
            RuntimeError: As ``visit_field``.
        """
        asked_s = time.monotonic()
        walk = self._field_walk()
        if walk is None:
            return
        geometry = walk.geometry.get(well)
        if (
            geometry is None
            or not (math.isfinite(x_um) and math.isfinite(y_um))
            or not geometry.contains(x_um, y_um)
        ):
            self.say(NOT_IN_THE_WELL)
            return
        self._field_start(
            walk,
            _FieldGo(
                name=None,
                well=well,
                at_um=(x_um, y_um),
                asked_s=asked_s,
                line=f"{well}: a point off the fields shown",
            ),
            page,
        )

    @journalled("move-field", "name", "dx_um", "dy_um")
    def recentre_field(
        self,
        name: str,
        dx_um: float,
        dy_um: float,
        *,
        frame_number: int | None,
        page: PageHooks = NO_PAGE,
    ) -> None:
        """Move the field ``name`` by ``(dx_um, dy_um)`` at the stage: a click in its frame or an arrow (D6).

        One relative move with no ``force``, so the jog limit holds; a frame; and the edit
        ``move`` from the stop to the stop plus the commanded offset, written only when the
        move reached its target. ``frame_number`` is the frame the click was on (``None`` for
        an arrow): another one is ``FRAME_CHANGED``. A field the view no longer shows
        (``FIELD_CHANGED``), or one the stage is not at (``NOT_THERE``), is refused.

        Raises:
            RuntimeError: As ``visit_field``.
        """
        asked_s = time.monotonic()
        walk = self._field_walk()
        if walk is None:
            return
        visit = self.field_visit()
        if visit is None or visit.name != name:
            self.say(FIELD_CHANGED)
            return
        if frame_number is not None and frame_number != visit.frame_number:
            self.say(FRAME_CHANGED)
            return
        stop = _stop_named(walk.route, name)
        if stop is None:
            self.say(NOT_IN_THE_LIST.format(name=name))
            return
        there = _shifted((stop.x_um, stop.y_um), walk.shift_um)
        if (
            visit.reached_um is None
            or math.dist(visit.reached_um, there) > REACHED_TOLERANCE_UM
        ):
            self.say(NOT_THERE.format(name=name))
            return
        if not (math.isfinite(dx_um) and math.isfinite(dy_um)):
            self.say(f"{name}: the move ({dx_um}, {dy_um}) um is not a number of um")
            return
        to_um = (stop.x_um + dx_um, stop.y_um + dy_um)
        edit = FieldEdit(
            kind="move",
            name=name,
            well=stop.well,
            utc=datetime.now(timezone.utc),
            from_um=(stop.x_um, stop.y_um),
            to_um=to_um,
        )
        self._field_start(
            walk,
            _FieldGo(
                name=name,
                well=stop.well,
                at_um=to_um,
                asked_s=asked_s,
                line=f"{name}: moved by ({dx_um:+.1f}, {dy_um:+.1f}) um",
                by_um=(dx_um, dy_um),
                write_if_reached=_with_edit(walk, edit),
            ),
            page,
        )

    @journalled("delete-field", "name")
    def delete_field(self, name: str, *, page: PageHooks = NO_PAGE) -> None:
        """Delete the field ``name`` and visit the one that followed it, the one before for the last (D6).

        The only field left is ``NO_FIELD_LEFT``: nothing written, nothing moved.

        Raises:
            RuntimeError: As ``visit_field``.
        """
        asked_s = time.monotonic()
        walk = self._field_walk()
        if walk is None:
            return
        visit = self.field_visit()
        if visit is None or visit.name != name:
            self.say(FIELD_CHANGED)
            return
        positions = walk.route.positions
        index = next((k for k, p in enumerate(positions) if p.name == name), None)
        if index is None:
            self.say(NOT_IN_THE_LIST.format(name=name))
            return
        if len(positions) == 1:
            self.say(NO_FIELD_LEFT)
            return
        stop = positions[index]
        # A visit that failed (a STOP, the jog limit) keeps the name it was going to: the
        # operator never saw that field, so it is not theirs to delete yet.
        reached = visit.reached_um
        there = _shifted((stop.x_um, stop.y_um), walk.shift_um)
        if reached is None or math.dist(reached, there) > REACHED_TOLERANCE_UM:
            self.say(NOT_THERE.format(name=name))
            return
        following = positions[index + 1 if index + 1 < len(positions) else index - 1]
        edit = FieldEdit(
            kind="delete",
            name=name,
            well=stop.well,
            utc=datetime.now(timezone.utc),
            from_um=(stop.x_um, stop.y_um),
        )
        self._field_start(
            walk,
            _FieldGo(
                name=following.name,
                well=following.well,
                at_um=(following.x_um, following.y_um),
                asked_s=asked_s,
                line=f"{name}: deleted; {following.name} shown",
                write_first=_with_edit(walk, edit),
            ),
            page,
        )

    @journalled("add-field")
    def add_field_here(self, *, page: PageHooks = NO_PAGE) -> None:
        """Add a field where the stage is: its position less the shift, in the well that holds it (D6).

        ``after`` is the visited field when it is of that well, else that well's last field
        in the list, else ``None``. The position is read on the worker; outside every well
        is ``NOT_IN_THE_WELL`` and nothing is written.

        Raises:
            RuntimeError: As ``visit_field``.
        """
        asked_s = time.monotonic()
        walk = self._field_walk()
        if walk is None:
            return
        visit = self.field_visit()
        self._field_start(
            walk,
            _FieldGo(
                name=None if visit is None else visit.name,
                well="" if visit is None else visit.well,
                at_um=None,
                asked_s=asked_s,
                line="added",
                add=True,
            ),
            page,
        )

    @journalled("undo-field")
    def undo_field_edit(self, *, page: PageHooks = NO_PAGE) -> None:
        """Undo the last edit, then visit the field it names, or its ``after``, or none (D6).

        Raises:
            RuntimeError: As ``visit_field``.
        """
        self._field_undo_redo(undo=True, page=page)

    @journalled("redo-field")
    def redo_field_edit(self, *, page: PageHooks = NO_PAGE) -> None:
        """Make the last edit undone again, then visit the field it names, or its ``after``, or none (D6).

        Raises:
            RuntimeError: As ``visit_field``.
        """
        self._field_undo_redo(undo=False, page=page)

    @journalled("retake-field")
    def retake_field(self, *, page: PageHooks = NO_PAGE) -> None:
        """Take the frame again where the stage is, after the operator focused with the stand's knob (D11).

        Raises:
            RuntimeError: As ``visit_field``.
        """
        asked_s = time.monotonic()
        walk = self._field_walk()
        if walk is None:
            return
        with self._lock:
            visit, listed = self._field_visit, self._field_listed
        self._field_start(
            walk,
            _FieldGo(
                name=None if visit is None else visit.name,
                well="" if visit is None else visit.well,
                at_um=None,
                asked_s=asked_s,
                line="the frame taken again",
                retake=True,
                target_um=None if visit is None else visit.target_um,
                listed=None if visit is None else listed,
            ),
            page,
        )

    def _field_undo_redo(self, *, undo: bool, page: PageHooks) -> None:
        """``undo_field_edit`` and ``redo_field_edit``: one edit between ``done`` and ``undone``."""
        asked_s = time.monotonic()
        walk = self._field_walk()
        if walk is None:
            return
        edits = walk.edits
        source = (
            ()
            if edits is None or not walk.ours
            else (edits.done if undo else edits.undone)
        )
        if edits is None or not source:
            self.say(NOTHING_TO_UNDO if undo else NOTHING_TO_REDO)
            return
        edit = source[-1]
        if undo:
            changed = edits.model_copy(
                update={"done": edits.done[:-1], "undone": (*edits.undone, edit)}
            )
        else:
            changed = edits.model_copy(
                update={"done": (*edits.done, edit), "undone": edits.undone[:-1]}
            )
        route = self._field_list(walk.proposal, changed.done)
        if isinstance(route, str):
            self.say(route)
            return
        stop = _stop_named(route, edit.name) or _stop_named(route, edit.after)
        verb = "undone" if undo else "done again"
        self._field_start(
            walk,
            _FieldGo(
                name=None if stop is None else stop.name,
                well=edit.well if stop is None else stop.well,
                at_um=None if stop is None else (stop.x_um, stop.y_um),
                asked_s=asked_s,
                line=f"the {edit.kind} of {edit.name} {verb}",
                write_first=changed,
            ),
            page,
        )

    def _field_walk(self) -> _FieldWalk | None:
        """D5's refusals and what a field's activity reads, on the server (FM-169); ``None`` once said.

        Raises:
            RuntimeError: Live goes (``END_LIVE_FIRST``), another activity goes, or the page
                is closed.
        """
        if self.is_live:
            raise RuntimeError(END_LIVE_FIRST)
        self.refuse_if_busy()
        if self._dry_run:
            self.say(DRY_RUN_NO_WALK)
            return None
        # Before any edit is decided: a delete, an undo or a redo is written before its move,
        # and a stand that cannot move would leave edits of fields nobody saw (D11). STOP's
        # note is the halt's own flag, read with no device call (``stop()`` sets it, ``resume()``
        # clears it): ``halted()`` reads every device.
        if self._microscope is None:
            self.say(NOT_CONNECTED)
            return None
        if self._stop_note is not None:
            self.say(SCAN_HALTED)
            return None
        doc, unreadable = self.document()
        if unreadable is not None:
            self.say(f"{WALK_LABEL}: run document: {_flat(unreadable)}")
            return None
        timeline = doc.recipe
        asked = pending_ask(PLATE_TO_NIS, timeline)
        if (
            timeline is None
            or (timeline.recipe, timeline.version)
            != (PLATE_TO_NIS.name, PLATE_TO_NIS.version)
            or asked is None
            or asked.key != CHOICE_ASK
        ):
            self.say(NOT_AT_THE_FIELDS)
            return None
        reason = self.unusable(doc, "route", reader=FieldsEditPlugin.name)
        record = doc.provider("route", excluding=FieldsEditPlugin.name)
        if reason is not None or record is None:
            self.say(f"{WALK_LABEL}: route: {_flat(reason or 'not run')}")
            return None
        problem = ""
        try:
            proposal = RouteResult.model_validate(record.result)
        except ValidationError as exc:
            problem = (
                f"{WALK_LABEL}: route: result does not validate: {_first_problem(exc)}"
            )
        if problem:
            self.say(problem)
            return None
        edits = doc.field_edits
        ours = edits is not None and edits_belong_to(edits, doc)
        if edits is not None and edits.done and not ours:
            self.say(EDITS_OF_ANOTHER_CHOICE)
            return None
        route = proposal
        if edits is not None and ours and edits.done:
            listed = self._field_list(proposal, edits.done, doc)
            if isinstance(listed, str):
                self.say(listed)
                return None
            route = listed
        problems: list[str] = []
        shift_um, _line = offset_for(
            proposal,
            self.slot(doc, "scan", ScanResult, problems),
            self.slot(doc, "objective-shift", ObjectiveShiftResult, problems),
        )
        plan = self.slot(doc, "scan-plan", ScanPlanResult, problems)
        wells = (
            *(p.well for p in proposal.positions),
            *proposal.uncovered,
            *(p.well for p in route.positions),
        )
        return _FieldWalk(
            proposal=proposal,
            proposal_read=ReadRecord(plugin=record.plugin, attempt=record.attempt),
            record=record,
            edits=edits,
            ours=ours,
            route=route,
            shift_um=shift_um,
            geometry=wells_geometry(plan, wells),
        )

    def _field_list(
        self,
        proposal: RouteResult,
        done: Sequence[FieldEdit],
        doc: RunDocument | None = None,
    ) -> RouteResult | str:
        """``edited_route`` of ``proposal`` and ``done``, or the problem in words (D3)."""
        if not done:
            return proposal
        if doc is None:
            doc, unreadable = self.document()
            if unreadable is not None:
                return f"{WALK_LABEL}: run document: {_flat(unreadable)}"
        cells = self._field_cells(doc)
        if isinstance(cells, str):
            return cells
        problem = ""
        try:
            return edited_route(proposal, done, cells=cells)
        except ValueError as exc:
            problem = f"{WALK_LABEL}: {_flat(str(exc))}"
        return problem

    def _field_cells(self, doc: RunDocument) -> tuple[Cell, ...] | str:
        """The cells the edited list is held with, read once a cells record (FM-145); or why not."""
        reason = self.unusable(doc, "cells")
        record = doc.provider("cells")
        if reason is not None or record is None:
            return f"{WALK_LABEL}: cells: {_flat(reason or 'not run')}"
        key = (str(self._run_doc), record.attempt, record.started_utc.isoformat())
        kept = self._field_cells_read
        if kept is not None and kept[0] == key:
            return kept[1]
        problem = ""
        cells: tuple[Cell, ...] = ()
        try:
            result = CellsResult.model_validate(record.result)
            cells = load_cells(self._run_doc.parent, result)
        except (ValueError, OSError) as exc:
            problem = f"{WALK_LABEL}: cells: {_flat(str(exc))}"
        if problem:
            return problem
        self._field_cells_read = (key, cells)
        return cells

    def _field_start(self, walk: _FieldWalk, go: _FieldGo, page: PageHooks) -> None:
        """Start ``go`` as the activity ``FIELD_ACTIVITY`` on the worker."""
        self._start_activity(
            FIELD_ACTIVITY, lambda _event: self._field_body(walk, go), page
        )

    def _field_body(self, walk: _FieldWalk, go: _FieldGo) -> str:
        """The worker of a field's activity: the write, the move, the frame and the visit, in that order (D5, D6).

        No lock is held across a device call (FM-70) and nothing is logged (FM-62); every
        failure is text built inside its handler and returned after it (FM-98). An edit that
        waits for its move (a recentre) is written only when the readback is within
        ``REACHED_TOLERANCE_UM`` of the target, so a STOP, the jog limit or a stage that
        stopped short leaves the list as it was. The STOP itself is ``Microscope.stop()``'s,
        which ends the move with ``MotionStoppedError``.
        """
        # The stand first: a stand closed while the worker waited would otherwise leave a
        # delete written for a field the stage never left for.
        stand = self._stand()
        if go.write_first is not None:
            failed = self._write_field_edits(walk, go.write_first)
            if failed:
                return self._field_said(failed)
        if go.add:
            return self._field_add(stand, walk, go)
        problem = ""
        target: tuple[float, float] | None
        reached: tuple[float, float] | None
        move_s = 0.0
        if go.at_um is not None:
            target = _shifted(go.at_um, walk.shift_um)
            started = time.monotonic()
            reached, problem = self._field_move(stand, target, go.by_um)
            move_s = time.monotonic() - started
            if reached is not None and not problem:
                miss = math.dist(reached, target)
                if miss > REACHED_TOLERANCE_UM:
                    problem = NOT_REACHED.format(miss=miss)
                elif go.write_if_reached is not None:
                    problem = self._write_field_edits(walk, go.write_if_reached)
        elif go.retake:
            reached, problem = self._field_position(stand)
            target = go.target_um if go.target_um is not None else reached
        else:
            # An undo or a redo whose field is in the list no more: the write alone.
            return go.line
        return self._field_seen(
            stand,
            walk,
            go,
            go.name,
            go.well,
            target,
            reached,
            move_s,
            problem,
            go.listed if go.listed is not None else walk.proposal_read,
        )

    def _field_add(self, stand: Microscope, walk: _FieldWalk, go: _FieldGo) -> str:
        """``add_field_here``'s worker: the position read, the field added in its well, the frame (D6)."""
        position, problem = self._field_position(stand)
        if position is None:
            return self._field_said(problem)
        point = _shifted(position, walk.shift_um, -1.0)
        well = next(
            (w for w, g in walk.geometry.items() if g.contains(point[0], point[1])),
            None,
        )
        if well is None:
            return self._field_said(NOT_IN_THE_WELL)
        given = dict(walk.edits.added_given) if walk.edits is not None else {}
        name = added_name(well, given)
        given[well] = given.get(well, 0) + 1
        names = [p.name for p in walk.route.positions if p.well == well]
        after = go.name if go.name in names else (names[-1] if names else None)
        edit = FieldEdit(
            kind="add",
            name=name,
            well=well,
            utc=datetime.now(timezone.utc),
            to_um=point,
            after=after,
        )
        edits = _with_edit(walk, edit, given)
        # The label names the frame taken there next, so it is written after it (§42.1 D4).
        failed = self._write_field_edits(walk, edits, label=False)
        if failed:
            return self._field_said(failed)
        line = f"{name}: added in {well}"
        outcome = self._field_seen(
            stand,
            walk,
            replace(go, line=line),
            name,
            well,
            position,
            position,
            0.0,
            "",
            walk.proposal_read,
        )
        self._label_edits(walk, edits)
        return outcome

    def _field_seen(
        self,
        stand: Microscope,
        walk: _FieldWalk,
        go: _FieldGo,
        name: str | None,
        well: str,
        target: tuple[float, float] | None,
        reached: tuple[float, float] | None,
        move_s: float,
        problem: str,
        listed: ReadRecord,
    ) -> str:
        """The frame where the stage is, the channel, and the visit kept; the outcome.

        ``listed`` is the ``route`` record the visit was made on (a retake keeps it), which the
        frame's cells keep (m5 §43 D2).
        """
        number: int | None = None
        frame_s = 0.0
        taken: Frame | str | None = None
        if reached is not None:
            started = time.monotonic()
            taken = self._take_frame(xy_um=reached)
            frame_s = time.monotonic() - started
            if isinstance(taken, Frame):
                number = taken.number
            else:
                problem = problem or f"the frame: {taken}"
        channel: str | None = None
        channels = stand.get(Channels)
        if channels is not None:
            try:
                channel = channels.current()
            except Exception:
                # The line then says the stand named none; the frame is the point.
                channel = None
        visit = FieldVisit(
            name=name,
            well=well,
            target_um=target if target is not None else (math.nan, math.nan),
            reached_um=reached,
            frame_number=number,
            asked_s=go.asked_s,
            move_s=move_s,
            frame_s=frame_s,
            channel=channel,
            problem=problem,
            auto_shutter=self._auto_shutter_of(stand),
        )
        field = _field_frame_of(walk, visit, taken, listed)
        with self._lock:
            self._field_visit, self._field_listed = visit, listed
            # One stay on a field keeps the frame it kept first; another field, or a list
            # chosen again, ends the stay.
            previous = self._field_frame
            if previous is not None and (previous.name, previous.listed) != (
                name,
                listed,
            ):
                previous = None
            if field is not None and previous is not None:
                field = replace(field, kept=previous.kept)
            self._field_frame = previous if field is None else field
        # The user was shown this field by itself (§42.1 D6).
        if field is not None and not problem:
            self._save_labels(lambda: self._shown_field(walk, field.name))
            self._log_the_labels_problem()
        if isinstance(taken, Frame):
            self._cells_frame(taken, name, listed)
        return f"{go.line}: {problem}" if problem else go.line

    def _shown_field(self, walk: _FieldWalk, name: str) -> tuple[LabelLine, ...]:
        """The lines of a field shown: the proposal it is of, and that it was seen."""
        proposal = fields_proposal(walk.record, walk.proposal)
        return (
            proposal,
            Shown(utc=datetime.now(timezone.utc), proposal=proposal.id, item=name),
        )

    def _field_said(self, problem: str) -> str:
        """A refusal on the worker: the visit keeps its field and says why; the outcome."""
        with self._lock:
            if self._field_visit is not None:
                self._field_visit = replace(self._field_visit, problem=problem)
        return problem

    # ------------------------------------------- the cells of the editor's frame (m5 §41)

    def start_cells(self) -> None:
        """Start the model beside the editor, or again after one that ended (D1, D3); nothing is loaded before a frame comes."""
        with self._lock:
            if self._closed:
                return
            self._cells_wanted = True
            if self._cells_proposer is None or self._cells_proposer.ended:
                self._cells_proposer = FrameProposer(self._cells_params).start()

    def field_cells(self) -> FieldCells | None:
        """The classes of the frame of the editor's latest visit, from memory (FM-145); ``None`` when it has none."""
        with self._lock:
            visit, picture = self._field_visit, self._cells_picture
            proposer = self._cells_proposer
        if (
            visit is None
            or picture is None
            or proposer is None
            or picture.frame.number != visit.frame_number
        ):
            return None
        proposal = proposer.proposal()
        if proposal is None or proposal.number != picture.frame.number:
            return None
        return FieldCells(proposal=proposal, check=picture.check, before=picture.before)

    @journalled("click-cell", "row", "col")
    def click_cell(self, row: float, col: float, *, frame_number: int) -> str:
        """Give the cell at the frame's pixel ``(row, col)`` its next class, or add one there (D4); ``""`` when written, else why not.

        ``frame_number`` is the frame the view shows: a click for a frame that is no longer
        the visit's labels nothing (§41.3).
        """

        def change(check: CellsCheck) -> CellsCheck | str:
            height, width = check.image_shape_px
            if not (0.0 <= row <= height and 0.0 <= col <= width):
                return OFF_FRAME
            clicked = click_change(check, row, col, utc=datetime.now(timezone.utc))
            if clicked is None:
                return "the model names no class"
            return CellsCheck.model_validate(
                dict(check)
                | {"changes": (*check.changes, clicked), "accepted_utc": None}
            )

        return journal_refusal(self._judge(frame_number, change))

    @journalled("accept-cells")
    def accept_cells(self, *, frame_number: int) -> str:
        """Every class of the frame as shown is right, a frame with no cell included (D5); ``""`` when written, else why not."""

        def change(check: CellsCheck) -> CellsCheck | str:
            return CellsCheck.model_validate(
                dict(check) | {"accepted_utc": datetime.now(timezone.utc)}
            )

        return journal_refusal(self._judge(frame_number, change))

    def _cells_frame(self, frame: Frame, name: str | None, listed: ReadRecord) -> None:
        """Give the visit's frame to the model, after the visit is kept (D1); on the worker.

        Never a Live frame: only a field's activity calls this. ``name`` is the field's, or
        ``None`` for a point off every field; ``listed`` is the ``route`` record the visit was
        made on.
        """
        with self._lock:
            if self._cells_proposer is None and self._cells_wanted and not self._closed:
                self._cells_proposer = FrameProposer(self._cells_params).start()
            proposer = self._cells_proposer
        if proposer is None:
            return
        before = False
        if name is not None:
            doc, unreadable = self.document()
            before = unreadable is None and any(
                check.field == name for check in doc.cells_checks
            )
        with self._lock:
            self._cells_picture = _CellsPicture(
                frame=frame, check=None, before=before, listed=listed
            )
        proposer.put(
            frame.number, frame.image, pixel_size_um=_known_um(frame.pixel_size_um)
        )

    def _close_cells(self) -> None:
        """Let go of the model beside the editor, never waiting for a call in flight (D3)."""
        with self._lock:
            proposer, self._cells_proposer = self._cells_proposer, None
            self._cells_picture = None
        if proposer is not None:
            proposer.close()

    def _cells_refusal(self, frame_number: int) -> str:
        """Why the cells of ``frame_number`` cannot be judged now, or ``""`` (D4, D7); the caller holds ``_lock``."""
        current = self._current_run
        if current is not None:
            if current[1] is self._live_event:
                return NO_LIVE_CELLS
            return f"{current[0]} is running: judge the cells when it ends"
        visit = self._field_visit
        if visit is None or visit.frame_number != frame_number:
            return FRAME_CHANGED
        if visit.name is None:
            return OFF_FIELD
        # Where the frame was taken, not where the stage is now (m5 §43 D1): T takes the frame
        # wherever the stage stands and keeps the field's name. ``not <=`` so that a ``nan``
        # target refuses.
        if visit.reached_um is None or not (
            math.dist(visit.reached_um, visit.target_um) <= REACHED_TOLERANCE_UM
        ):
            return FRAME_OFF_FIELD.format(name=visit.name)
        picture = self._cells_picture
        if picture is None or picture.frame.number != frame_number:
            return NOT_YET
        if picture.check is not None:
            return ""
        proposer = self._cells_proposer
        proposal = None if proposer is None else proposer.proposal()
        if proposal is None or proposal.number != frame_number:
            return NOT_YET
        if proposal.state == "looking":
            return NOT_YET
        if proposal.state == "failed":
            return cells_line(FieldCells(proposal, None, False), mode=False)
        return ""

    def _judge(
        self, frame_number: int, change: Callable[[CellsCheck], CellsCheck | str]
    ) -> str:
        """Write one judgement of the frame's cells, and only then show it (D6, D7); ``""``, or why not.

        The frame's pixels are written with the first judgement, outside the lock (one file
        of a few MB a frame judged), and removed again when the document cannot be written.
        A frame kept already, for the label of a field's edit (m5 §42.1 D4), is named and
        neither written again nor removed (FM-115). The document is then written under
        ``_lock``, as the marks are, after the refusals are asked again. A change that was
        not written is not shown.
        """
        with self._lock:
            refusal = self._cells_refusal(frame_number)
            picture, run_doc = self._cells_picture, self._run_doc
            shared = (
                None if picture is None else self._kept_frames.get(picture.frame.number)
            )
        if refusal or picture is None:
            return refusal or NOT_YET
        made = ""
        relative, digest = "", ""
        if picture.check is None and shared is not None:
            relative, digest = shared
        elif picture.check is None:
            made, why = _write_frame(
                run_doc.parent, CHECKED_FOLDER, picture.frame.image
            )
            if why:
                return f"the frame was not kept: {why}"
            relative, digest = made, frame_digest(picture.frame.image)
        with self._lock:
            problem, copy_kept = self._write_judgement(
                frame_number, run_doc, change, relative, digest
            )
            kept = self._cells_picture
        self._log_the_labels_problem()
        check = None if kept is None else kept.check
        # A copy of the document kept aside names the frame: it stays with it.
        if made and not copy_kept and (problem or check is None or check.frame != made):
            # Ours and not in the document: a frame nobody refers to is not left behind.
            with contextlib.suppress(OSError):
                (run_doc.parent / made).unlink(missing_ok=True)
        if problem:
            return problem
        if check is not None:
            log.info(
                "cells of %s: %d changes, %s",
                check.field,
                len(check.changes),
                "accepted" if check.accepted_utc is not None else "not accepted",
            )
        return ""

    def _write_judgement(
        self,
        frame_number: int,
        run_doc: Path,
        change: Callable[[CellsCheck], CellsCheck | str],
        relative: str,
        digest: str,
    ) -> tuple[str, bool]:
        """The write of ``_judge``, under ``_lock``: the refusals again, the check, the document, its labels.

        Returns ``""`` or why not, and whether a copy of the new document was kept aside (only the
        rename failed): that copy names the frame, which then stays.
        """
        refusal = self._cells_refusal(frame_number)
        picture, visit = self._cells_picture, self._field_visit
        if refusal or picture is None or visit is None or visit.name is None:
            return refusal or NOT_YET, False
        if self._run_doc != run_doc:
            return FRAME_CHANGED, False
        doc, unreadable = self.document()
        if unreadable is not None:
            return (
                f"the cells were not written: run document: {_flat(unreadable)}",
                False,
            )
        # A list chosen again (another tab, a run from the bench) since this frame was taken:
        # its first judgement would name the new list and a field of the old one (m5 §43 D2). A
        # frame judged before keeps its check, which names its own proposal. With no record,
        # ``_new_check`` says the classes are not there.
        if picture.check is None:
            record = doc.provider("route", excluding=FieldsEditPlugin.name)
            if record is not None and picture.listed != ReadRecord(
                plugin=record.plugin, attempt=record.attempt
            ):
                return CHOSEN_AGAIN, False
        try:
            check = picture.check or self._new_check(
                visit, picture.frame, doc, relative, digest
            )
            if check is None:
                return NOT_YET, False
            changed = change(check)
        except ValueError as exc:
            return f"the cells were not written: {_flat(str(exc))}", False
        if isinstance(changed, str):
            return changed, False
        try:
            write_cells_check(run_doc, changed)
        except RunDocumentError as exc:
            # The text, never the error (FM-98).
            if exc.kept is None:
                return (
                    f"the cells were not written: {' '.join(exc.reason.split())}",
                    False,
                )
            return (
                f"the cells were not written: {run_doc.name} could not be replaced; close "
                f"any program that holds it open and click again (the new text is kept "
                f"as {exc.kept})",
                True,
            )
        self._cells_picture = replace(picture, check=changed)
        self._label_cells(frame_number, picture.check, changed)
        return "", False

    def _label_cells(
        self, frame_number: int, before: CellsCheck | None, after: CellsCheck
    ) -> None:
        """The labels of one judgement of a frame's cells, once the document took it (m5 §42.1 D1); the caller holds ``_lock``.

        The frame is kept under its number, so that a field's label names the same file. A
        field's frame says more than the check does (the matrix and the shift), and is
        written first: the writer keeps the first of one file.
        """
        self._kept_frames[frame_number] = (after.frame, after.frame_sha256)
        field = self._field_frame
        rich: tuple[LabelLine, ...] = ()
        if field is not None and field.frame.number == frame_number:
            found = _label_frame(field, after.frame, after.frame_sha256)
            rich = (found,)
            if field.kept is None:
                self._field_frame = replace(field, kept=found)
        self._save_labels(lambda: (*rich, *cell_lines(before, after)))

    def _new_check(
        self,
        visit: FieldVisit,
        frame: Frame,
        doc: RunDocument,
        relative: str,
        digest: str,
    ) -> CellsCheck | None:
        """The first judgement of a frame: what the model proposed on it, the frame's file and the list it belongs to; ``None`` when one of them is not there."""
        proposer = self._cells_proposer
        proposal = None if proposer is None else proposer.proposal()
        record = doc.provider("route", excluding=FieldsEditPlugin.name)
        if proposal is None or proposal.number != frame.number:
            return None
        if record is None or visit.name is None or not relative:
            return None
        params = self._cells_params
        height, width = frame.image.shape
        return CellsCheck(
            field=visit.name,
            well=visit.well,
            proposal=ReadRecord(plugin=record.plugin, attempt=record.attempt),
            taken_utc=frame.taken_utc,
            stage_um=frame.xy_um if frame.xy_um is not None else visit.target_um,
            pixel_size_um=_known_um(frame.pixel_size_um),
            image_shape_px=(height, width),
            channel=visit.channel,
            frame=relative,
            frame_sha256=digest,
            model=proposal.model,
            identity=proposal.identity,
            runs_on=proposal.runs_on,
            device=proposal.device,
            score_threshold=params.score_threshold,
            max_overlap=params.max_overlap,
            seconds=proposal.seconds,
            classes=proposal.classes,
            proposed=tuple(
                CheckedCell(
                    box_px=(found.row0_px, found.col0_px, found.row1_px, found.col1_px),
                    label=found.label,
                    score=found.score,
                )
                for found in proposal.cells
            ),
        )

    def _field_move(
        self,
        stand: Microscope,
        target: tuple[float, float],
        by_um: tuple[float, float] | None,
    ) -> tuple[tuple[float, float] | None, str]:
        """One move to ``target`` (``by_um``: a relative one), the autofocus off first; the readback or why not (D5, D11).

        An engaged autofocus is switched off and read back as ``_jog_xy_across_walls`` does:
        the editor never lets PFS drive Z. A switch-off that fails or does not hold moves
        nothing. A relative move starts only from where the field was shown: a stage moved
        since (the drive pad, the stand's joystick) would put the edit somewhere else.
        """
        af = stand.get(Autofocus)
        cause = ""
        if af is not None and not stand.dry_run:
            try:
                if af.is_engaged():
                    af.disengage()
                    if af.is_engaged():
                        cause = "it still reads on after it was switched off"
            except HardwareError as exc:
                cause = f"{type(exc).__name__}: {_one_line(exc)}"
        if cause:
            return None, (
                f"the autofocus could not be switched off before the move ({cause}): "
                "the stage did not move: switch it off at the stand"
            )
        failed = ""
        landed: tuple[float, float] | None = None
        try:
            xy = stand.require(XYStage)
            if by_um is None:
                at = xy.move_to_um(target[0], target[1])
                landed = (at.x_um, at.y_um)
            else:
                before = xy.position_um()
                start = (target[0] - by_um[0], target[1] - by_um[1])
                if math.dist((before.x_um, before.y_um), start) > REACHED_TOLERANCE_UM:
                    failed = (
                        "the stage was moved since the field was shown: nothing moved, "
                        "and no edit was written"
                    )
                else:
                    at = xy.move_by_um(by_um[0], by_um[1])
                    landed = (at.x_um, at.y_um)
        except MotionStoppedError:
            failed = (
                "stopped: the stage did not reach the field, and no edit was written"
            )
        except HardwareError as exc:
            failed = f"{type(exc).__name__}: {_one_line(exc)}"
        if failed:
            return None, failed
        return landed, ""

    def _field_position(
        self, stand: Microscope
    ) -> tuple[tuple[float, float] | None, str]:
        """The stage's position, or why it could not be read."""
        failed = ""
        at: tuple[float, float] | None = None
        try:
            read = stand.require(XYStage).position_um()
            at = (read.x_um, read.y_um)
        except HardwareError as exc:
            failed = (
                f"the stage's position could not be read: {type(exc).__name__}: "
                f"{_one_line(exc)}"
            )
        return at, failed

    def _write_field_edits(
        self, walk: _FieldWalk, edits: FieldEdits, *, label: bool = True
    ) -> str:
        """Write ``edits`` into the run document, read fresh (D2), then their labels; ``""``, or why not.

        ``label=False`` leaves the labels to the caller, which has more to do first (an added
        field names the frame taken after it).
        """
        failed = ""
        try:
            write_field_edits(self._run_doc, edits)
        except RunDocumentError as exc:
            failed = f"the edit was not written: {_flat(exc.reason)}"
        if not failed and label:
            self._label_edits(walk, edits)
        return failed

    # ------------------------------------------- the labels of the user's corrections (m5 §42)

    def labels_problem(self) -> str:
        """``""``, or ``LABELS_NOT_SAVED`` filled from the first label of this plate that could not be written, until a new plate (m5 §42.1 D8)."""
        return self._labels_problem

    def mark_shown(self, name: str) -> None:
        """The stage was sent to the mark ``name``: the user is shown the object by itself (m5 §42.1 D6); never raises."""
        self._save_labels(
            lambda: (
                Shown(
                    utc=datetime.now(timezone.utc),
                    proposal=self._labels.object_proposals().get(name),
                    item=name,
                ),
            )
        )
        self._log_the_labels_problem()

    def _save_labels(self, lines: Callable[[], Sequence[LabelLine]]) -> None:
        """Write the lines ``lines`` builds; a label that cannot be written never stops the work (m5 §42.1 D8).

        The first failure of a plate is kept as ``labels_problem()``'s text, for the warning
        line and the log (FM-178); the next line is tried again. Building the lines is inside
        the guard: a line that cannot be built is a label that cannot be written. Nothing is
        logged here, since a caller may hold ``_lock`` (FM-62): ``_log_the_labels_problem``
        does it once the lock is free.
        """
        try:
            why = self._labels.write(*lines())
        except Exception as exc:
            why = f"{type(exc).__name__}: {_one_line(exc)}"
        if why and not self._labels_problem:
            self._labels_problem = self._labels_unlogged = LABELS_NOT_SAVED.format(
                why=why
            )

    def _log_the_labels_problem(self) -> None:
        """The warning of labels that cannot be written, once a plate; never called under ``_lock``."""
        text, self._labels_unlogged = self._labels_unlogged, ""
        if text:
            log.warning("%s", text)

    def _label_edits(self, walk: _FieldWalk, edits: FieldEdits) -> None:
        """The labels of one change of the edits, once the document took it (m5 §42.1 D1, D2); on the worker, with no lock."""
        before = walk.edits
        known = (
            ()
            if before is None or before.proposal != edits.proposal
            else (*before.done, *before.undone)
        )
        new = [edit for edit in edits.done if edit not in known]

        def lines() -> tuple[LabelLine, ...]:
            frame = self._edit_frame(new[0], edits.proposal) if len(new) == 1 else None
            return (
                fields_proposal(walk.record, walk.proposal),
                *field_lines(
                    before, edits, frame=frame, utc=datetime.now(timezone.utc)
                ),
            )

        self._save_labels(lines)
        self._log_the_labels_problem()

    def _edit_frame(self, edit: FieldEdit, listed: ReadRecord) -> LabelFrame | None:
        """The frame of ``edit``'s field that its label names, kept now if it must be; ``None`` when there is none (m5 §42.1 D4).

        The frame on the screen, if it is kept already (the cells judged on it): no frame is
        kept twice. Else the frame kept first in this stay on the field, while the field's
        centre is on it. Else the frame on the screen, written now.
        """
        with self._lock:
            field = self._field_frame
            known = None if field is None else self._kept_frames.get(field.frame.number)
            run_doc = self._run_doc
        if field is None or field.name != edit.name or field.listed != listed:
            return None
        if known is not None:
            found = _label_frame(field, *known)
        else:
            centre = edit.to_um if edit.from_um is None else edit.from_um
            if (
                field.kept is not None
                and centre is not None
                and on_frame(field.kept, centre)
            ):
                return field.kept
            relative, why = _write_frame(
                run_doc.parent, FIELDS_CHECKED_FOLDER, field.frame.image
            )
            if why:
                # Once a plate (FM-178): the label is written with no frame.
                if not self._frame_not_kept:
                    self._frame_not_kept = True
                    log.warning("a label's frame was not kept: %s", why)
                return None
            found = _label_frame(field, relative, frame_digest(field.frame.image))
        with self._lock:
            self._kept_frames[field.frame.number] = (found.file, found.digest or "")
            if self._field_frame is field and (field.kept is None or known is None):
                self._field_frame = replace(field, kept=found)
        return found

    def _mark_lines(
        self, run_doc: Path, doc: RunDocument, after: tuple[Mark, ...]
    ) -> tuple[LabelLine, ...]:
        """The lines of one change of the marks from ``doc``'s, with the frames they lie on; the caller holds ``_lock``."""
        before = doc.marks
        fields = {mark.field for mark in set(before) ^ set(after)}
        return mark_lines(
            before,
            after,
            proposals=self._labels.object_proposals(),
            frames=self._mark_frames(run_doc, doc, fields),
            utc=datetime.now(timezone.utc),
        )

    def _mark_frames(
        self, run_doc: Path, doc: RunDocument, fields: set[str]
    ) -> dict[str, LabelFrame]:
        """The frames of the map's scan that changed marks lie on, by field, each one's digest read once (m5 §42.1 D5).

        A scan record that does not validate gives none; a frame that cannot be read says so
        (``digest=None``) and the next change tries again. The caller holds ``_lock``.
        """
        record = doc.stages.get("scan")
        if record is None or record.result is None or not fields:
            return {}
        try:
            result = ScanResult.model_validate(record.result)
        except ValidationError:
            return {}
        found: dict[str, LabelFrame] = {}
        for frame in result.frames:
            if frame.name not in fields:
                continue
            key = (record.attempt, frame.name)
            digest = self._scan_digests.get(key)
            if digest is None:
                try:
                    digest = frame_digest(load_frame(run_doc.parent, frame))
                except Exception:
                    # Gone, held or corrupt: ``None`` says the pixels were not read.
                    digest = None
                else:
                    self._scan_digests[key] = digest
            found[frame.name] = scan_frame(frame, result, digest)
        return found

    def _run_recipe(
        self,
        recipe: Recipe,
        clicked: datetime,
        loaded: LoadedPreset | None,
        event: threading.Event,
        *,
        again: bool = False,
    ) -> str:
        """The recipe's worker: its steps from where the timeline stands; the outcome as text.

        Whatever the recipe's own code raises (a write of the timeline that failed, a bug of a
        step's text) is the outcome ``Run the recipe: <Type>: <message>``, the text and never
        the exception (FM-98); the action and the step it left open are ended ``failed`` when
        the timeline can still be written, so that their minutes are counted and the next click
        runs the step again.

        A place judged wrong and given back for this press is put aside again on every way out
        but its measure's ``done`` (timelapse §4.5.5 D89): the last verdict was "wrong".
        """
        at = _RecipeAt()
        try:
            return self._recipe_steps(recipe, clicked, loaded, event, at, again=again)
        except Exception as exc:
            text = f"{type(exc).__name__}: {_one_line(exc)}"
            log.warning("%s: %s", RUN_THE_RECIPE, text)
            self._judged_as = "failed"
            self._close_after_a_fault(recipe, at, text)
            self._publish_recipe(recipe, at, text)
            return f"{RUN_THE_RECIPE}: {text}"
        finally:
            if at.given_back and self._microscope is not None:
                self._microscope.withdraw_plate_place()

    def _recipe_steps(
        self,
        recipe: Recipe,
        clicked: datetime,
        loaded: LoadedPreset | None,
        event: threading.Event,
        at: _RecipeAt,
        *,
        again: bool = False,
    ) -> str:
        """``_run_recipe`` without its guard: m5 §28.3's worker, step by step.

        ``again`` (m5 §30.13.8 D90): the question that waits is set aside, never answered (no
        ``refuse_when``, no stamp), and the position's ``Run`` runs once with its ``AskFor``'s
        ``restart_pairs``; checked again here on the worker's facts (FM-169).
        """
        doc, unreadable = self.document()
        if unreadable is not None:
            # `_document()` answers an unreadable file with an empty one, whose timeline would
            # start the recipe again from the stand: refused, nothing written.
            return self._recipe_end(recipe, at, f"run document: {_flat(unreadable)}")
        timeline = doc.recipe
        if timeline is not None and (timeline.recipe, timeline.version) != (
            recipe.name,
            recipe.version,
        ):
            return self._recipe_end(
                recipe,
                at,
                f"this run document holds the timeline of {timeline.recipe} "
                f"v{timeline.version}",
            )
        if again and pending_ask(recipe, timeline) is None:
            # A press that found no question (a second tab answered it, or the recipe
            # ended): nothing to go back from, nothing written.
            return self._recipe_end(recipe, at, FOCUS_AGAIN_REFUSED)
        start = next_position(recipe, timeline)
        if start is None:
            return self._recipe_end(
                recipe,
                at,
                f"done: {self._recipe_file(recipe, doc)}{self._left_out(recipe, doc)}; "
                "start a new plate on the operator's tool",
            )
        if self.place_lost(recipe, timeline):
            # timelapse §4.5 D60: nothing is stamped, moved or answered (FM-353).
            return self._recipe_end(recipe, at, PLACE_LOST)
        # m5 §35 D5: the needs, before anything is stamped, moved or answered, so that a stand
        # that lacks one is refused with its words and the recipe stays to choose again
        # (FM-353); the stand closed at its connect is opened here, unstamped, so that the
        # stand's own needs are judged on the stand it is.
        timeline, refused_outright = self._recipe_needs(
            recipe, start, clicked, event, at, timeline
        )
        if refused_outright is not None:
            return refused_outright
        dropped = self._recipe_drops_a_checkpoint(recipe, start, doc)
        if dropped is not None:
            # A recipe is one click over tools the operator does not name, as a chain is: it
            # never puts out of date a checkpoint that Continue the scan or --resume could
            # still continue (FM-236, FM-172). Refused before anything is written, the
            # answer to an ask included.
            return self._recipe_end(recipe, at, dropped)
        asked = pending_ask(recipe, timeline)
        # The pairs the position's ``Run`` gets for one run only, and whether that run is the
        # press's (m5 §30.13.8 D90).
        extra: tuple[str, ...] = ()
        redo = False
        if asked is not None:
            if self.halted():
                # A STOP is the operator's last word until *Resume* (m5 §17.12 D17, D20): a
                # click that arrives anyway (a button drawn disabled still calls, FM-169, or a
                # press that waited for Live to end while STOP was pressed) would write the
                # answer to the question that waits, and the answer stands: *Try again* never
                # asks it again. Refused before anything is written. A click elsewhere in the
                # recipe is not refused here: its first action fails on the halt with the
                # words that say to press Resume (D20, #814), and the step runs again.
                return self._recipe_end(recipe, at, SCAN_HALTED)
            if again:
                # D90: the press is checked again on facts read now; the question that waits
                # is set aside, so neither its refusal (going back needs no lock) nor its
                # stamp runs: a stamp would record an answer the operator did not give.
                facts_now = self._recipe_facts()
                if isinstance(facts_now, str):
                    return self._recipe_end(
                        recipe, at, f"run document: {_flat(facts_now)}"
                    )
                found = _restart_of(recipe, timeline, facts_now)
                if found is None:
                    return self._recipe_end(recipe, at, FOCUS_AGAIN_REFUSED)
                extra, redo = found, True
            elif asked.refuse_when is not None:
                # m5 §28.13 D85: a question whose next step relies on what the operator did
                # refuses an answer given without it, on facts read at the click, on the
                # server (FM-169). Nothing is stamped, so the question stays asked and the
                # next press answers it again; nothing moves (FM-353).
                facts_now = self._recipe_facts()
                if isinstance(facts_now, str):
                    return self._recipe_end(
                        recipe, at, f"run document: {_flat(facts_now)}"
                    )
                refused = asked.refuse_when(facts_now)
                if refused is not None:
                    return self._recipe_end(recipe, at, refused)
            if not redo:
                # The answer carries what the operator had chosen at the click: a restart
                # reads the plate and the wells back from it (m5 §30.10 D33). A page with no
                # plate (a notebook) has none to carry, nor has a page that was not asked
                # for one.
                view = self._activity_page.recipe_view(doc)
                plate = None if view is None else view.plate
                timeline = self._recipe_event(
                    recipe,
                    "answered",
                    recipe.steps[start.step].key,
                    action_name(asked),
                    utc=clicked,
                    plate=plate,
                    wells=() if view is None or plate is None else tuple(view.wells),
                )
        dry_end = self._dry_run_end(recipe)
        while True:
            position = next_position(recipe, timeline)
            if position is None:
                return self._recipe_done(recipe, at, timeline)
            if dry_end is not None and position.step > dry_end:
                return self._recipe_end(recipe, at, self._dry_run_end_line(recipe))
            step = recipe.steps[position.step]
            if (
                step.misplaced is not None
                and self._microscope is not None
                and self._microscope.restore_plate_place()
            ):
                # timelapse §4.5.5 D73: the press after a refusal is the operator saying that
                # the well was the right one. Before the facts, which hold the place. Never
                # set back to ``False`` here: the loop passes at each turn, and only the first
                # call gives a place back (D89).
                at.given_back = True
            facts = self._recipe_facts()
            if isinstance(facts, str):
                # A run document held for longer than the retries (FM-24) reads as an empty
                # one: a check or a pair judged on it would be wrong. The click ends with the
                # document's words and writes nothing; the next one goes on from here.
                return self._recipe_end(recipe, at, f"run document: {_flat(facts)}")
            at.step, at.key, at.title = position.step, step.key, step.title(facts)
            is_open = _step_open(step.key, timeline)
            if not is_open or not _an_action_began(step.key, timeline):
                skipped = None if step.skip_when is None else step.skip_when(facts)
                if skipped is not None:
                    # m5 §35 D8 (§30.14 D76): a step skipped whole is stamped as an action
                    # skipped is (D32): started, then ended done with the words, no action
                    # run and no check read. A step that is open and has begun an action goes
                    # on where it was; one that is open with no action begun is the half of a
                    # skip (the ``ended`` write failed after the ``started`` one, FM-24) and
                    # is ended here, not run: its first action may be a turn that no ask named
                    # (FM-14).
                    if not is_open:
                        timeline = self._recipe_event(recipe, "started", step.key)
                    note = f"not needed: {skipped}"
                    timeline = self._recipe_event(
                        recipe, "ended", step.key, how="done", text=note
                    )
                    if step.misplaced is not None:
                        at.given_back = False
                    self._publish_recipe(recipe, at, note)
                    continue
            if not is_open:
                timeline = self._recipe_event(recipe, "started", step.key)
                at.open = True
                continue
            at.open = True
            if position.action == len(step.actions):
                # Every action is done: the step's check, on facts read now (D6).
                why = step.closed(facts)
                if why is None:
                    timeline = self._recipe_event(recipe, "ended", step.key, how="done")
                    at.open = False
                    if step.misplaced is not None:
                        at.given_back = False
                    continue
                if step.misplaced is not None and step.misplaced(facts):
                    try:
                        self._withdraw_the_plate(facts.document, why)
                    except RunDocumentError as exc:
                        # The place is withdrawn and the record is not: the refusal must
                        # still be read, and it says what is left (FM-24, FM-98).
                        why = (
                            f"{why}. The run document could not be written: this "
                            f"registration is not used, and is taken out of it before the "
                            f"next tool runs ({_one_line(exc)})"
                        )
                return self._recipe_stopped(recipe, at, "failed", why)
            action = step.actions[position.action]
            name = action_name(action)
            if event.is_set():
                # Looked at before every action (D8): a STOP between two actions, or on one
                # that ignored it and ended done, would otherwise be lost (FM-226's entry).
                self._recipe_event(
                    recipe,
                    "ended",
                    step.key,
                    how="stopped",
                    text=f"STOP was pressed before {name}",
                )
                self._judged_as = "stopped"
                at.open = False
                self._publish_recipe(
                    recipe, at, f"stopped before {name}: STOP was pressed"
                )
                return f"{RUN_THE_RECIPE} stopped before {name}: STOP was pressed"
            if isinstance(action, Ask):
                parts, text = _ask_words(action, facts)
                timeline = self._recipe_event(
                    recipe, "asked", step.key, name, text=text, ask=parts
                )
                # The activity ends here (D7): the stand is the operator's until the next click.
                self._publish_recipe(recipe, at, text, asking=True)
                return f"{RUN_THE_RECIPE}: {text}"
            timeline = self._recipe_event(recipe, "started", step.key, name)
            at.action = name
            # m3 §34.10 D24: why the usable record the document holds is not taken, read once
            # before the action, since the run replaces the record. Said on the line while it
            # runs (the going screen draws that line, FM-381) and at the head of what it came to.
            why = (
                action.not_taken(facts)
                if isinstance(action, Run) and action.not_taken is not None
                else None
            )
            head = "" if why is None else f"{why}; "
            self._publish_recipe(recipe, at, f"{head}{name}…")
            # The press's pairs go to the first action run, the position's ``Run``, and to
            # that run only (D90): the next resume runs with the recipe's pairs alone.
            pressed = redo and isinstance(action, Run)
            run_extra = extra if pressed else ()
            redo, extra = False, ()
            before = self._last_ended
            how, outcome = self._recipe_action(
                step, action, facts, timeline, loaded, event, extra=run_extra
            )
            # The kind of failure of *this* action's run, for the recipe's words (m5 §30.14
            # D111): an action that ran nothing (a folder not made) leaves the end of an earlier
            # press in ``_last_ended``, which is not its own.
            last = self._last_ended
            failure = None if last is None or last is before else last.failure
            outcome = f"{head}{outcome}"
            timeline = self._recipe_event(
                recipe, "ended", step.key, name, how=how, text=outcome
            )
            at.action = None
            if how == "failed" and isinstance(action, Run) and action.asks is not None:
                # m5 §28.9 D17: a run that ended waiting for the operator in one well, on facts
                # read after it, asks for that well, unless this step was answered for it.
                after = self._recipe_facts()
                if not isinstance(after, str):
                    well = action.asks.subject(after)
                    restart = (
                        None
                        if action.asks.restart is None
                        else action.asks.restart(after)
                    )
                    if pressed and well is not None and well == restart:
                        # D90: the press's run waits in the restart subject: its question is
                        # written at once, never through ``ask_after``, so that an earlier
                        # focus again's answer does not make it stand.
                        return self._recipe_ask_after(
                            recipe, at, after, asked_for(action.asks, well), well, event
                        )
                    # D94: the answers stand since the restart subject's latest question.
                    ask = ask_after(step, action, well, timeline, restart=restart)
                    if ask is not None and well is not None:
                        return self._recipe_ask_after(
                            recipe, at, after, ask, well, event
                        )
            if how != "done":
                # A failed or refused action ends its step and the recipe, with its own words
                # (D8): the next click runs the step again from its first action not an ask.
                # A run that failed and whose ``Run`` has ``failed_words`` ends the step in the
                # recipe's words (m5 §30.14 D72); the action's own event, written above, keeps
                # the plugin's.
                if how == "failed" and isinstance(action, Run):
                    outcome = self._failed_run_words(action, outcome, failure)
                return self._recipe_stopped(recipe, at, how, outcome)

    def _withdraw_the_plate(self, doc: RunDocument, why: str) -> None:
        """Take the plate's place and its ``plate`` record of ``doc`` out of use: the recipe's check judged them wrong (timelapse §4.5.5 D73).

        The place first: a document that cannot be written then leaves no wrong place in use.
        The record keeps when it was measured and ends ``failed`` with ``why``, so that neither
        the bench, nor ``goto-well``, nor a console reads its result. It is kept in memory from
        before the write to its end, so that a write that fails leaves the page with it (D92).

        Raises:
            RunDocumentError: The document cannot be read or written.
        """
        if self._microscope is not None:
            self._microscope.withdraw_plate_place()
        record = doc.provider("plate")
        if record is not None:
            judged = record.model_copy(
                update={
                    "status": StageStatus.failed,
                    "result": None,
                    "error": why,
                }
            )
            with self._lock:
                self._unwritten = judged
            write_stage(self._run_doc, judged)
            with self._lock:
                self._unwritten = None

    def _write_what_was_judged(self) -> str | None:
        """Write the registration judged wrong that could not be written then; why it still cannot be, or ``None`` (timelapse §4.5.5 D92).

        Under ``_lock`` as ``_write_marks`` is. A plate measured again since, by another process
        or in a file put in its place, is another attempt: that judgement was not of it, and it
        is left as it is. A document that holds no such record is a file that is not there (a
        share or a disk that dropped, read as a new document): the judgement is kept, since the
        file still says ``done`` when it comes back.
        """
        with self._lock:
            judged = self._unwritten
            if judged is None:
                return None
            try:
                held = RunDocument.load_or_new(self._run_doc).stages.get(judged.plugin)
                if held is None:
                    return None
                if held.attempt == judged.attempt:
                    write_stage(self._run_doc, judged)
            except RunDocumentError as exc:
                # The text, never the error (FM-98).
                return f"run document: {_one_line(exc)}"
            self._unwritten = None
        return None

    def _recipe_needs(
        self,
        recipe: Recipe,
        start: Position,
        clicked: datetime,
        event: threading.Event,
        at: _RecipeAt,
        timeline: RecipeTimeline | None,
    ) -> tuple[RecipeTimeline | None, str | None]:
        """D5's three rules, in order: the timeline as it stands and the outcome that ends the press, ``None`` when it goes on (m5 §35).

        1. The needs, on the stand as it is: a closed stand is judged on the profile's needs
           alone (``lacks``), so that a profile that lacks one is refused before the stand is
           opened. Any lack ends the press with ``lacks_line``: nothing is stamped, nothing
           moves, and the run document holds no timeline, so the tool's *Recipe* select still
           offers the recipe this stand can run.
        2. A stand closed at a ``Connect``: opened here, **unstamped**, then the needs judged
           again, on the stand held. A connect that fails ends the press with its words and
           writes nothing, where it used to end the ``stand`` step ``failed``; the stand is
           left held when it lacks a need, so that the tool can name it.
        3. The connect's stamps, written after the needs with their own times: ``started`` of
           the step (when it is not open) and of ``connect`` at the click, ``ended`` of
           ``connect`` at the moment the stand opened. The timeline reads as it did when the
           connect was stamped as it ran.

        Reads the facts twice on a closed stand (one turret read each); no wait is added.
        """
        facts = self._recipe_facts()
        if isinstance(facts, str):
            return timeline, self._recipe_end(
                recipe, at, f"run document: {_flat(facts)}"
            )
        lacking = lacks(recipe.needs, facts.stand_side())
        if lacking:
            return timeline, self._recipe_end(
                recipe, at, lacks_line(recipe.title, lacking)
            )
        step = recipe.steps[start.step]
        at_connect = start.action < len(step.actions) and isinstance(
            step.actions[start.action], Connect
        )
        if self._microscope is not None or not at_connect:
            return timeline, None
        self._publish_recipe(recipe, at, f"{action_name(Connect())}…")
        how, outcome = self._recipe_connect(event, named=False)
        opened = datetime.now(timezone.utc)
        if how != "done":
            return timeline, self._recipe_end(recipe, at, outcome)
        held = self._recipe_facts()
        if isinstance(held, str):
            return timeline, self._recipe_end(
                recipe, at, f"run document: {_flat(held)}"
            )
        lacking = lacks(recipe.needs, held.stand_side())
        if lacking:
            return timeline, self._recipe_end(
                recipe, at, lacks_line(recipe.title, lacking)
            )
        name = action_name(Connect())
        if not _step_open(step.key, timeline):
            timeline = self._recipe_event(recipe, "started", step.key, utc=clicked)
        self._recipe_event(recipe, "started", step.key, name, utc=clicked)
        timeline = self._recipe_event(
            recipe, "ended", step.key, name, how=how, text=outcome, utc=opened
        )
        return timeline, None

    def recipe_lacks(self, recipe: Recipe) -> tuple[str, ...]:
        """What this stand lacks of ``recipe``'s needs, read now (m5 §35 D6); ``()`` when nothing, or when the recipe declares none.

        The profile's needs always, the stand's only on a held stand (``lacks``). Read inside
        ``reading()`` so that a Disconnect that dropped the stand waits for it (FM-92); the
        autofocus is read through ``can_engage()``, a constant that reads no device, and the
        profile is in memory: the tool asks at every refresh and tick (FM-145), and a
        reconnected stand may be another device, so nothing is cached.
        """
        with self.reading() as microscope:
            return lacks(
                recipe.needs, drive.recipe_stand_side(self._profile, microscope)
            )

    def _failed_run_words(
        self, action: Run, words: str, failure: RunFailure | None
    ) -> str:
        """The step's words for a ``Run`` that ended ``failed``: the recipe's ``failed_words`` on facts read after the run, else the plugin's (m5 §30.14 D72).

        The facts are read again because the run wrote its record: the words may depend on
        what it left (the objects a route chose among, FM-125). They carry ``failure``, the
        kind of what ended this run (D111), so that the hook need not read the sentence. A
        document that cannot be read any more, or a hook that raises, leaves the plugin's
        words: the step must still end, and what the plugin said is true (FM-98).
        """
        if action.failed_words is None:
            return words
        again = self._recipe_facts()
        if isinstance(again, str):
            return words
        try:
            return action.failed_words(replace(again, run_failure=failure), words)
        except Exception:
            log.exception("failed_words of %s", action.plugin)
            return words

    def _recipe_ask_after(
        self,
        recipe: Recipe,
        at: _RecipeAt,
        facts: RecipeFacts,
        ask: Ask,
        well: str,
        event: threading.Event,
    ) -> str:
        """D17's drive and question after a ``Run`` that ended waiting for ``well`` (m5 §28.9).

        The run's own ``ended``, ``failed``, is written; the step's is not: the step stays open
        at the ``Run``, as at an ``Ask`` (D7), and the next click answers, stamped at the click,
        and resumes the run. STOP is looked at before the drive (D8). The drive is ``goto-well``
        to the well's centre with the parameters a click on the map sends, so that Live shows
        the well; a drive that does not reach it ends the step as any failed action does.
        """
        drive = action_name(GoTo())
        if event.is_set():
            self._recipe_event(
                recipe,
                "ended",
                at.key,
                how="stopped",
                text=f"STOP was pressed before {drive}",
            )
            self._judged_as = "stopped"
            at.open = False
            self._publish_recipe(
                recipe, at, f"stopped before {drive}: STOP was pressed"
            )
            return f"{RUN_THE_RECIPE} stopped before {drive}: STOP was pressed"
        self._recipe_event(recipe, "started", at.key, drive)
        at.action = drive
        self._publish_recipe(recipe, at, f"{drive}…")
        # m5 §30.13.8 D93: the plugin left its lock in that well for the question (the Ti2-E's
        # F8); a stage already there is not moved, and the lock is not switched off.
        how, outcome = self._recipe_goto(facts, event, well=well, unless_inside=True)
        self._recipe_event(recipe, "ended", at.key, drive, how=how, text=outcome)
        at.action = None
        if how != "done":
            return self._recipe_stopped(recipe, at, how, outcome)
        parts, text = _ask_words(ask, facts)
        self._recipe_event(
            recipe, "asked", at.key, action_name(ask), text=text, ask=parts
        )
        # The activity ends here (D7): the stand is the operator's until the next click.
        self._publish_recipe(recipe, at, text, asking=True)
        return f"{RUN_THE_RECIPE}: {text}"

    def _recipe_action(
        self,
        step: Step,
        action: Connect | GoTo | Turn | Engage | PlacePlate | Run,
        facts: RecipeFacts,
        timeline: RecipeTimeline,
        loaded: LoadedPreset | None,
        event: threading.Event,
        *,
        extra: tuple[str, ...] = (),
    ) -> tuple[RecipeEnd, str]:
        """One action on the worker: how it ended and its outcome, the plugin's own words (m5 §28.3).

        ``extra`` goes to a ``Run``'s own pairs, last (m5 §30.13.8 D90).
        """
        if isinstance(action, Connect):
            return self._recipe_connect(event)
        if isinstance(action, GoTo):
            return self._recipe_goto(facts, event)
        if isinstance(action, Turn):
            return self._recipe_turn(step, action, facts, timeline, event)
        if isinstance(action, Engage):
            return self._recipe_engage(facts, event)
        if isinstance(action, PlacePlate):
            return self._recipe_place_plate(facts, event)
        return self._recipe_run(
            step, action, facts, timeline, loaded, event, extra=extra
        )

    def _recipe_place_plate(
        self, facts: RecipeFacts, event: threading.Event
    ) -> tuple[RecipeEnd, str]:
        """``PlacePlate``: XY read once, and the plate's place kept on the open stand (timelapse §4.5 D58).

        It moves nothing, so a dry run does the same. An XY that cannot be read, or is no
        number, places nothing (FM-19): the step ends ``failed`` and the next press reads again.
        """
        name = action_name(PlacePlate())
        if self._microscope is None:
            return "refused", f"{name}: {NOT_CONNECTED}"
        self._begin_tool(name, event)
        stand = self._stand()
        failed = ""
        try:
            at = stand.require(XYStage).position_um()
            centre = plate_centre_shown(facts, at.x_um, at.y_um)
            if not isinstance(centre, str):
                stand.place_plate_um(*centre)
        except (HardwareError, ValueError) as exc:
            failed = f"{type(exc).__name__}: {_one_line(exc)}"
        if failed:
            return "failed", f"{name}: {failed}"
        if isinstance(centre, str):
            return "refused", f"{name}: {centre}"
        return (
            "done",
            f"{name}: {question_well(facts)} is at ({at.x_um:.0f}, {at.y_um:.0f}) um",
        )

    def _recipe_engage(
        self, facts: RecipeFacts, event: threading.Event
    ) -> tuple[RecipeEnd, str]:
        """``Engage``: the layer's engage at the offset the operator's lock made seen, with the profile's lock timeout (m5 §28.8 D12, D13).

        ``plate-walls`` switched the autofocus off for the walls and left it off (FM-223); the
        step's ``GoTo`` brought the stage back to the first well, where the operator locked, so
        PFS drives Z to that offset's plane there (FM-118). It asks the layer for no first lock
        (m5 §28.13 D87, m2 §12.15 D27): with no offset of the operator's to repeat, a first lock
        from the floor took Z 1.19 mm under the cells at the Ti2-E (2026-12-09). A lock that is
        refused (no offset seen at the map objective: the operator did not lock, or the stand
        was connected again since; or the offset is at its floor) or that does not come ends
        ``failed`` with the one thing to do
        and then the layer's words; the next click runs the step again from its ``GoTo`` (D6).
        The thing to do goes first because the timeline's cut (``RECIPE_TEXT_CHARS``) keeps the
        head of a long text and the Ti2-E's refusal alone is about 600 characters (#813,
        FM-205): the cut drops the middle of the stand's words, never the one thing to do, and
        the strip, which is not cut, loses nothing. The cut keeps the stand's last words too
        (m5 §28.11 D25), where the layer's own advice stands (#822). A halt or a motion stop
        is the stand's, as at a ``Turn`` (FM-64). ``_lock`` is not held across the engage
        (FM-70).

        The turret must read the map objective (m5 §28.12 D26, D33: where the operator locked),
        read with the facts before the action: the recipe engages at every restart of ``map``
        (m5 §28.10 D20), long after the turn to the map objective was checked, and an operator
        who turned to the 40x to look at the cells after a failure would otherwise have PFS
        drive Z there, at a working distance of a quarter of a millimetre, before the scan's
        own objective check refuses (the adversarial review of #814, measured on
        ``demo-sample``; FM-12, FM-118). Never at the registration objective either: the
        operator never locked there. Refused, nothing moved.

        In a dry run no lock is made by hand, so the layer lets this engage through while
        the autofocus reads off (m2 §12.15 D35, #1132) and the step ends ``done``: its
        text then says what the stand will need (m5 §28.13 D87), on every stand, so that
        a rehearsal does not read as a lock that a real run would take for granted
        (FM-155).
        """
        name = "autofocus engage"
        if self._microscope is None:
            return "refused", f"{name}: {NOT_CONNECTED}"
        mapped = facts.map_objective
        if mapped is not None and facts.objective != mapped:
            now = facts.objective or "no objective"
            return "refused", (
                f"{name}: the turret reads {now}, not {mapped}: turn it back to "
                f"{mapped}, then press {TRY_AGAIN}"
            )
        well = facts.wells[0] if facts.wells else "the first well clicked"
        by_hand = (
            f"lock the autofocus on the cells in {well} at "
            f"{mapped or 'the map objective'} by hand, then press {TRY_AGAIN}"
        )
        # The activity's name is the action's, as at a ``Turn``: the strip and STOP name what
        # the timeline names (#777's review).
        self._begin_tool(action_name(Engage()), event)
        try:
            done = drive.engage_autofocus(self._stand(), first_lock=False)
        except Exception as exc:
            if isinstance(exc, MotionStoppedError | MicroscopeHaltedError):
                if event.is_set():
                    return "stopped", f"{name} stopped by STOP"
                return "failed", f"{name}: {type(exc).__name__}: {_one_line(exc)}"
            if isinstance(exc, SafetyRefusedError):
                return "failed", f"{name}: {by_hand}; the stand said: {_one_line(exc)}"
            return "failed", f"{name}: {type(exc).__name__}: {_one_line(exc)}"
        if not done.reached:
            return "failed", f"{name}: {by_hand}; the stand said: {done.text}"
        text = done.text
        if facts.dry_run:
            text += f"; a real run goes on only from a lock made by hand in {well}"
        return "done", f"{name}: {text}"

    def _recipe_connect(
        self, event: threading.Event, *, named: bool = True
    ) -> tuple[RecipeEnd, str]:
        """``Connect``: the body ``connect()`` starts, when the stand is closed; done when it is open.

        ``named=False`` is the press's connect before the needs are judged (m5 §35 D5): it is
        unstamped, so the tool has no stamp to read the recipe going from, and the activity
        stays ``Run the recipe`` (which the tool reads as going) while the stand opens; named
        ``connect`` it would read as the plate screen with a button that waits (FM-326).
        """
        stand = self._profile.microscope.name
        if self._microscope is not None:
            return "done", f"connect: {stand} is already connected"
        if named:
            self._begin_tool("connect", event)
        outcome = self._connect(event)
        return ("done" if self._microscope is not None else "failed"), outcome

    def _recipe_goto(
        self,
        facts: RecipeFacts,
        event: threading.Event,
        *,
        well: str | None = None,
        unless_inside: bool = False,
    ) -> tuple[RecipeEnd, str]:
        """``GoTo``: the centre of the first well clicked, with the parameters a click on the map sends (``_goto_params``).

        ``well`` drives to that well instead: the one a ``Run`` ended waiting for (m5 §28.9 D17).
        ``unless_inside`` adds ``unless_inside=true`` to the click's pairs (m3 §5.6 D2): the drive
        before a question, which moves nothing when the stage already stands in the well.
        """
        title = tool_title("goto-well")
        target = well if well is not None else (facts.wells[0] if facts.wells else None)
        if target is None:
            return "refused", f"{title}: {SELECT_WELLS}"
        try:
            _name, params, _going, estimated = self._activity_page.goto_params(
                target, "centre"
            )
        except (ValueError, RuntimeError) as exc:
            return "refused", f"{title}: {_one_line(exc)}"
        if unless_inside and not estimated:
            # Only through a registered plate: ``goto-well`` refuses ``unless_inside`` on the
            # holder's estimate, whose well can be off by more than a wall, and a drive that
            # refuses would end the step for a question the estimate can still show.
            params = [*params, "unless_inside=true"]
        self._begin_tool("goto-well", event)
        prepared = self._prepare("goto-well", params)
        if isinstance(prepared, str):
            return "refused", prepared
        ended = self._run_plugin("goto-well", prepared.entry, prepared.parsed, event)
        return _ended_how(ended), ended.outcome

    def _recipe_turn(
        self,
        step: Step,
        action: Turn,
        facts: RecipeFacts,
        timeline: RecipeTimeline,
        event: threading.Event,
    ) -> tuple[RecipeEnd, str]:
        """``Turn``: nothing when the turret reads the label already, else ``objective()``'s turn, confirmed (D5, FM-14).

        The operator's answer to the first ask is the confirmation of every turn: it names
        them (m5 §28.12 D31), and this is the call site that reads as deliberate. A turn that
        did not reach what it was asked (Z not brought back, a ceiling not reached, a
        condenser that did not follow) ends the step with the layer's words, so that the
        operator reads them before focusing. The next click finds the label in place and turns
        nothing (the layer lowers and caps Z only within a turn), so it says the earlier words
        again with the label: they are what the focus that follows must take into account.

        The turn to the registration objective ends its line with why that objective (m5
        §28.12 D30), turned or already in place: the choice is the rule's, read from the kept
        calibrations, and the operator reads it where the turret turns for it.
        """
        name = "objective set"
        roles = {
            "register": facts.register_objective,
            "map": facts.map_objective,
            "scan": facts.scan_objective,
        }
        label = roles[action.to]
        if label is None:
            return "refused", f"{name}: the profile names no [recipe] objectives"
        why = (
            f"; {facts.register_why}"
            if action.to == "register" and facts.register_why
            else ""
        )
        if facts.objective == label:
            earlier = _last_end(timeline, step.key, action_name(action))
            if earlier is not None and earlier.how != "done":
                said = earlier.text.removeprefix(f"{name}: ")
                return "done", (
                    f"{name}: {label} already in place, after a turn that did not reach "
                    f"what it was asked: {said}"
                )
            return "done", f"{name}: {label} already in place{why}"
        if self._microscope is None:
            return "refused", f"{name}: {NOT_CONNECTED}"
        self._begin_tool(action_name(action), event)
        try:
            turned = self._turn_body(label, confirm=True)
        except Exception as exc:
            if event.is_set() and isinstance(
                exc, MotionStoppedError | MicroscopeHaltedError
            ):
                return "stopped", f"{name} stopped by STOP"
            return "failed", f"{name}: {type(exc).__name__}: {_one_line(exc)}"
        return (
            ("done" if turned.reached else "failed"),
            f"{name}: {turned.text}{why}",
        )

    def _recipe_run(
        self,
        step: Step,
        action: Run,
        facts: RecipeFacts,
        timeline: RecipeTimeline,
        loaded: LoadedPreset | None,
        event: threading.Event,
        *,
        extra: tuple[str, ...] = (),
    ) -> tuple[RecipeEnd, str]:
        """``Run``: the plugin with the three layers of pairs, as its own button runs it (m5 §28.3).

        ``extra`` is appended to the recipe's own pairs before the layers are merged: the
        ``AskFor``'s ``restart_pairs`` on the one run the tool's *Focus {first} again* starts
        (m5 §30.13.8 D90).

        ``merge_pairs(<the profile's [suggest.<plugin>]>, <the preset's>, <the recipe's>)``,
        then ``_prepare`` (a ``str`` is ``refused``) and ``_run_plugin``. A plugin this step
        already ran to a result that is still usable is not run again (FM-236: a step that
        restarts never replaces what it made, a scan above all), unless the ``Run`` is flagged
        ``rerun_unless_closed`` and the step's own check refuses it (``_keeps_what_it_made``,
        m5 §28.10 D21); the scan and a calibration into the objective's document have their
        own paths.

        A ``Run`` the facts skip (``skip_when``, m5 §28.12 D32) ends ``done`` first, with
        ``<tool title>: not needed: <text>``: no tool is begun, nothing prepared or run, and
        so no record is written (FM-236).

        A ``Run`` flagged ``own_pairs_only`` (m5 §30.12 D52) runs with the recipe's pairs
        alone: neither the profile's suggestion nor the preset's pairs are read for it, and
        its record names no preset.

        A tool left ``stopped`` or ``failed`` with a checkpoint the runner can still reach is
        continued (``resume=True``), as the scan is (D6, FM-172): the cells stage stopped in
        the ``objects`` step goes on from its partial file and does not detect the wells it
        had done again (m5 §30.12 D58). Without it, the next click was refused for the very
        checkpoint it was meant to continue.
        """
        if action.skip_when is not None:
            skipped = action.skip_when(facts)
            if skipped is not None:
                return "done", f"{tool_title(action.plugin)}: not needed: {skipped}"
        plugin = (
            action.in_dry_run
            if self._dry_run and action.in_dry_run is not None
            else action.plugin
        )
        own = action.pairs(facts)
        if isinstance(own, str):
            return "refused", f"{tool_title(plugin)}: {own}"
        own = (*own, *extra)
        pairs = (
            list(own)
            if action.own_pairs_only
            else merge_pairs(self._layered_pairs(plugin, loaded), own)
        )
        # The record names the preset only when its pairs were read: one that gave none would
        # pass its values for the ones that ran (D54's comparison of two lists).
        preset = None if loaded is None or action.own_pairs_only else loaded.file.name
        if action.into == "objective-doc":
            return self._recipe_calibrate_into(plugin, pairs, facts, preset, event)
        if plugin == "scan":
            return self._recipe_scan(
                step, action, pairs, facts, timeline, loaded, event
            )
        if self._keeps_what_it_made(plugin, step, action, facts, timeline):
            return "done", f"{tool_title(plugin)}: already done"
        resume = (
            reachable_checkpoint(
                plugin,
                facts.document,
                profile=self._profile.microscope.name,
                dry_run=self._dry_run,
            )
            is not None
        )
        self._begin_tool(plugin, event)
        prepared = self._prepare(plugin, pairs, resume=resume)
        if isinstance(prepared, str):
            return "refused", prepared
        ended = self._run_plugin(
            plugin, prepared.entry, prepared.parsed, event, preset, resume=resume
        )
        if (
            action.proposes_marks
            and not self._dry_run
            and ended.status == "done"
            and not ended.stopped_by_stop
        ):
            self._adopt_proposals()
        return _ended_how(ended), ended.outcome

    def _recipe_calibrate_into(
        self,
        plugin: str,
        pairs: Sequence[str],
        facts: RecipeFacts,
        preset: str | None,
        event: threading.Event,
    ) -> tuple[RecipeEnd, str]:
        """A calibration into the document of the objective in place, with every pair, a dry run too (m5 §28.3, D4).

        The document is the one ``_calibrate_position_target`` names for the turret's label
        read with the facts, the block's own last refusals included (a position not known, a
        halted stand); the bench's other refusals are the bench's: a reuse moves nothing a dry
        run must not, and the light is the plugin's check's to judge. The run is the block's
        (``_calibrate_into_body``): a record of another objective than the one read is not
        ``done``.
        """
        title = tool_title(plugin)
        now = facts.objective
        if now is None or not now.strip():
            return "refused", f"{title}: {CALIBRATE_NOT_KNOWN}"
        target = self.calibrate_position_target(now, facts.objective_labels)
        if isinstance(target, str):
            return "refused", f"{title}: {target}"
        self._begin_tool(plugin, event)
        prepared = self._prepare(plugin, pairs, doc_path=target)
        if isinstance(prepared, str):
            return "refused", prepared
        before = self._last_ended
        outcome = self._calibrate_into_body(
            target,
            now,
            prepared.entry,
            prepared.parsed,
            prepared.planned,
            preset,
            event,
        )
        # The run's own end (``_run_plugin`` keeps it), when the body got to the run.
        ended = self._last_ended
        if ended is not None and ended is not before and ended.outcome == outcome:
            return _ended_how(ended), outcome
        # The folder could not be made, or the record names another objective.
        return "failed", outcome

    def _recipe_scan(
        self,
        step: Step,
        action: Run,
        pairs: Sequence[str],
        facts: RecipeFacts,
        timeline: RecipeTimeline,
        loaded: LoadedPreset | None,
        event: threading.Event,
    ) -> tuple[RecipeEnd, str]:
        """The scan, the cells counted as it goes, as *Start the scan* runs it (m5 §27, §28.3).

        A scan left ``stopped`` or ``failed`` with a reachable checkpoint is continued
        (``resume=True``), as *Continue the scan* does (D6, FM-172): a click never discards
        one. The counting scan's body runs ``cells`` itself, so ``cells`` is never run again
        after it (FM-236); its end is read from the document. A scan this step already made,
        still usable, is not run again: only the cells that did not end are (a restart after a
        ``cells`` that failed). The exception is a flagged scan the step's check refuses
        (``_keeps_what_it_made``, m5 §28.10 D21: the map scan that kept no map): it is run
        again, afresh, since a ``done`` record holds no checkpoint. A dry run takes no frame
        and counts nothing (D9).
        """
        title = tool_title("scan")
        preset = None if loaded is None else loaded.file.name
        cells_pairs = self._layered_pairs("cells", loaded)
        counted = action.count_cells and not self._dry_run
        said: list[str] = []
        if self._keeps_what_it_made("scan", step, action, facts, timeline):
            said.append(f"{title}: already done")
        else:
            doc, _unreadable = self.document()
            resume = (
                reachable_checkpoint(
                    "scan",
                    doc,
                    profile=self._profile.microscope.name,
                    dry_run=self._dry_run,
                )
                is not None
            )
            self._begin_tool("scan", event)
            prepared = self._prepare("scan", pairs, resume=resume)
            if isinstance(prepared, str):
                return "refused", prepared
            counting = self._counting(cells_pairs) if action.count_cells else None
            if isinstance(counting, _Counting):
                outcome = self._count_as_it_scans(
                    counting,
                    prepared.entry,
                    prepared.parsed,
                    event,
                    preset,
                    resume,
                    prepared.planned,
                )
                return self._counted_scan_end(outcome, event), outcome
            with self._lock:
                # A scan that does not count: the last counting worker goes with the record it
                # counted (FM-244), and ``live_off`` says why this one counts nothing, as ``run``.
                self._live_worker = None
                self._live_off = "" if counting is None else counting
            ended = self._run_scan_with_mosaic(
                action, prepared, event, preset, resume, doc
            )
            if ended.status != "done" or ended.stopped_by_stop:
                return _ended_how(ended), ended.outcome
            said.append(ended.outcome)
        if counted and not self._made_by_step("cells", step.key, timeline):
            if event.is_set():
                return "stopped", "; ".join([*said, "STOP was pressed before cells"])
            self._begin_tool("cells", event)
            prepared = self._prepare("cells", cells_pairs)
            if isinstance(prepared, str):
                return "refused", "; ".join([*said, prepared])
            ended = self._run_plugin(
                "cells", prepared.entry, prepared.parsed, event, preset
            )
            said.append(ended.outcome)
            if ended.status != "done" or ended.stopped_by_stop:
                return _ended_how(ended), "; ".join(said)
        return "done", "; ".join(said)

    def _run_scan_with_mosaic(
        self,
        action: Run,
        prepared: _Prepared,
        event: threading.Event,
        preset: str | None,
        resume: bool,
        doc: RunDocument,
    ) -> _Ended:
        """The scan that does not count, with the wells' mosaics built as it goes when the recipe asks for them (m5 §30.11 D37, D42).

        The builder is the second listener of the scan's frames, beside the page's holder, and
        ``finish`` runs in a ``finally`` on the worker after the scan returned, whatever the
        scan did (an exception counts as ``failed``): it writes the pictures and their records,
        and what could not be written is a sentence of the outcome, never a failure of the scan.
        A dry run takes no frame and draws nothing; a plan that cannot be read draws nothing and
        says so, since the scan itself was checked a moment ago and only a document changed
        between the check and the click can have broken it.
        """
        mosaics, note = self._mosaic_builder(action, doc, resume)
        if mosaics is None:
            ended = self._run_plugin(
                "scan",
                prepared.entry,
                prepared.parsed,
                event,
                preset,
                resume=resume,
                planned=prepared.planned,
            )
            return ended._replace(outcome=f"{ended.outcome}; {note}") if note else ended
        ended = _Ended("Scan failed: it did not start", "failed")
        feed = _FrameListeners(self._shown.put, mosaics.put)
        try:
            ended = self._run_plugin(
                "scan",
                prepared.entry,
                prepared.parsed,
                event,
                preset,
                resume=resume,
                planned=prepared.planned,
                on_frame=feed.put,
            )
        finally:
            said = self._finish_mosaics(
                mosaics, ended.status, listener_dropped=mosaics.put in feed.dropped
            )
        if not said:
            return ended
        return ended._replace(outcome="; ".join([ended.outcome, *said]))

    def _mosaic_builder(
        self, action: Run, doc: RunDocument, resume: bool
    ) -> tuple[WellMosaics | None, str]:
        """The builder this scan draws into, kept as the session's, or why there is none (m5 §30.11 D37, D48).

        Read as ``_counting`` reads the plan: the document's ``scan-plan`` record. A resumed scan
        seeds it with the wells the stopped run recorded **and the checkpoint says it finished**
        (``_recorded_by_the_checkpoint``): the resume scans the others again from their first
        field, and a record of an older scan for such a well is not a picture of this one.
        """
        if not action.mosaic or self._dry_run:
            return None, ""
        record = doc.provider("scan-plan")
        plan = None if record is None else _scan_plan_of(record)
        if plan is None:
            with self._lock:
                self._mosaics = None
            return None, MOSAIC_NO_PLAN
        built = WellMosaics(self.run_doc.parent, plan)
        if resume:
            built.seed(_recorded_by_the_checkpoint(doc))
        with self._lock:
            self._mosaics = built
        return built, ""

    def _finish_mosaics(
        self,
        mosaics: WellMosaics,
        ended: Literal["done", "stopped", "failed"],
        *,
        listener_dropped: bool = False,
    ) -> tuple[str, ...]:
        """Write the pictures and their records after a scan; the sentences of what could not be written or drawn, and never an exception (D42, #960).

        The wells the scan's checkpoint lists are finished first (``mark_checkpointed``): the
        scan counts a well whose last field failed as done and never scans it again, so its
        picture is written whatever its placed count. A builder whose listener was dropped
        part way (the runner's guard) is said first: its wells are half fed and recorded with
        the fields they lack. A bug of the builder's own is logged by its text (FM-98) and
        costs the scan nothing: the frames are the data, the mosaic is a view of them.
        """
        said: list[str] = [MOSAIC_LISTENER_DROPPED] if listener_dropped else []
        try:
            mosaics.mark_checkpointed(self._checkpointed_wells())
        except Exception as exc:
            log.warning(
                "the well mosaics could not take the checkpoint's wells (%s: %s)",
                type(exc).__name__,
                _one_line(exc),
            )
        try:
            said.extend(mosaics.finish(ended, self.run_doc))
        except Exception as exc:
            log.warning(
                "the well mosaics were not finished (%s: %s)",
                type(exc).__name__,
                _one_line(exc),
            )
        return tuple(said)

    def _checkpointed_wells(self) -> tuple[str, ...]:
        """The wells the document's ``scan`` checkpoint lists as done, read after the scan returned; ``()`` for none or a document that cannot be read (said in the log: a well whose last field failed is then not drawn)."""
        doc, unreadable = self.document()
        if unreadable is not None:
            log.warning(
                "the well mosaics could not read the scan's checkpoint (%s): a well "
                "whose last field failed is not drawn",
                _flat(unreadable),
            )
            return ()
        read = _checkpoint_of(doc)
        return () if read is None else read[1]

    def mosaics(self) -> WellMosaics | None:
        """The wells' mosaics a tool draws: the builder of the latest map scan, else the run document's records read back, else ``None`` (m5 §30.11 D48).

        A service restarted after the map has no builder: the pictures are read back from the
        document's ``mosaics`` (their PNGs), once per document state. Called at every tick of
        a view that shows the image, so it costs one ``stat`` while nothing changed (FM-145);
        the records' ``(well, made_utc)`` decide whether a changed document needs its pictures
        read again, and a document that cannot be read keeps what was read last. Only the
        records of the document's current scan and plan are offered
        (``_records_of_the_current_scan``). A PNG that was refused at the first read (locked
        for a moment) is read again, once and with no wait, at each call: it is cached with
        its builder and would otherwise stay a gap until the document changed (#960).
        """
        builder = self._current_mosaics()
        if builder is not None:
            builder.read_again()
        return builder

    def _current_mosaics(self) -> WellMosaics | None:
        """``mosaics`` before the re-read: the builder in hand, the cached restored one, or one made of the document's records now."""
        with self._lock:
            held = self._mosaics
            path = self._run_doc
            cached = self._restored
        if held is not None:
            return held
        if cached is not None and cached.path != path:
            cached = None
        try:
            status = path.stat()
        except OSError:
            return None if cached is None else cached.builder
        stamp = (status.st_mtime_ns, status.st_size)
        if cached is not None and cached.stamp == stamp:
            return cached.builder
        doc, unreadable = self.document()
        if unreadable is not None:
            return None if cached is None else cached.builder
        records = _records_of_the_current_scan(doc)
        key = tuple((m.well, m.made_utc) for m in records)
        if cached is not None and cached.key == key:
            builder = cached.builder
        elif records:
            builder = WellMosaics.from_records(path.parent, records)
        else:
            builder = None
        with self._lock:
            if self._mosaics is None and self._run_doc == path:
                self._restored = _Restored(path, stamp, key, builder)
        return builder

    def marks(self) -> tuple[Mark, ...]:
        """The run document's marks, in the order they were placed (timelapse §3.3, D26).

        Called at every tick of a view that draws them, so it costs one ``stat`` while the file
        did not change (FM-145), as ``mosaics`` does: the marks are read again when its
        ``(mtime, size)`` changed. A document that cannot be read keeps the marks read last
        (the view's problems say why), kept under its stamp too: the bench reads a document it
        cannot read once a tick (m5 D35), and a second read here would double it. A file a
        sync client held is often released with the same stamp: every read of ``document``
        that succeeds files its marks under the stamp it read (``_file_marks``), so the next
        tick after the release has them. A document that does not exist yet has none.
        """
        with self._lock:
            path = self._run_doc
            cached = self._marks_read
        if cached is not None and cached[0] != path:
            cached = None
        try:
            status = path.stat()
        except FileNotFoundError:
            return ()
        except OSError:
            # A share that dropped, a file being deleted: the marks read last, as a document
            # that cannot be read keeps them (and ``mosaics`` its builder).
            return () if cached is None else cached[2]
        stamp = (status.st_mtime_ns, status.st_size)
        if cached is not None and cached[1] == stamp:
            return cached[2]
        # ``document`` files what it reads under the stamp it took first (``_file_marks``).
        doc, unreadable = self.document()
        if unreadable is None:
            return doc.marks
        kept = () if cached is None else cached[2]
        with self._lock:
            if self._run_doc == path:
                self._marks_read = (path, stamp, kept)
        return kept

    @journalled("place-mark", "well", "x_um", "y_um")
    def place_mark(self, well: str, x_um: float, y_um: float) -> str:
        """Mark the object at the stage point of ``well``'s mosaic; the line: what was marked, or why not (timelapse D23, D24, D26).

        The mark lies on the field of the well's mosaic under the point and takes the Z the map's
        scan read with that field's frame: off every field, or on a frame with no Z, nothing is
        marked (``NO_FRAME_HERE``), and nor is a point once ``MAX_MARKS`` ticked marks are
        placed (``TOO_MANY_MARKS``: the cap counts the ticked ones, a proposal waiting for its
        tick is not one yet, timelapse D48). The mark is born ticked. Refused while an activity
        other than ``live`` goes, whose plugin writes the document then (``_write_marks``).
        """

        def change(doc: RunDocument) -> tuple[tuple[Mark, ...], str] | str:
            if sum(mark.ticked for mark in doc.marks) >= MAX_MARKS:
                return journal_refusal(TOO_MANY_MARKS.format(n=MAX_MARKS))
            field = self._field_under(doc, well, x_um, y_um)
            mark = new_mark(
                well,
                x_um,
                y_um,
                field=field,
                frames=_map_frames(doc),
                given=doc.marks_given,
            )
            if mark is None:
                return journal_refusal(NO_FRAME_HERE)
            return (
                (*doc.marks, mark),
                f"{mark.name} marked at ({mark.x_um:.0f}, {mark.y_um:.0f}) µm, "
                f"Z {mark.z_um:.1f} µm",
            )

        return self._write_marks(change)

    @journalled("remove-mark", "name")
    def remove_mark(self, name: str) -> str:
        """Remove the mark ``name``; the line: what was removed, or why not (timelapse D3, D26).

        Its number stays given (``RunDocument.marks_given``): the name is never given again in
        this run. Refused as ``place_mark`` is.
        """

        def change(doc: RunDocument) -> tuple[tuple[Mark, ...], str] | str:
            kept = tuple(m for m in doc.marks if m.name != name)
            if len(kept) == len(doc.marks):
                return journal_refusal(f"{name} is not a mark of this plate")
            return kept, f"{name} removed"

        return self._write_marks(change)

    @journalled("tick-mark", "name", "ticked")
    def tick_mark(self, name: str, ticked: bool) -> str:
        """Tick or untick the mark ``name``: the time-lapse images the ticked ones; the line (timelapse D48, D53).

        Read fresh under the writer's lock, as every change of the marks is (FM-151, FM-169): a
        mark another tab removed is ``{name} is not a mark of this plate`` and nothing is
        written. The 49th tick is refused with ``TOO_MANY_MARKS`` (the cap counts the ticked
        marks). A tick that changes nothing writes nothing and says the same line. Refused as
        ``place_mark`` is, while an activity other than ``live`` goes.
        """
        line = f"{name} will be imaged" if ticked else f"{name} will not be imaged"

        def change(doc: RunDocument) -> tuple[tuple[Mark, ...], str] | str:
            mark = next((m for m in doc.marks if m.name == name), None)
            if mark is None:
                return journal_refusal(f"{name} is not a mark of this plate")
            if mark.ticked == ticked:
                return line
            if ticked and sum(m.ticked for m in doc.marks) >= MAX_MARKS:
                return journal_refusal(TOO_MANY_MARKS.format(n=MAX_MARKS))
            return (
                tuple(
                    m.model_copy(update={"ticked": ticked}) if m is mark else m
                    for m in doc.marks
                ),
                line,
            )

        return self._write_marks(change)

    def _adopt_proposals(self) -> None:
        """Write the objects ``well-objects`` found as the document's marks, unticked, and name the attempt (timelapse D47).

        The session is the marks' one writer (D26): the plugin returns its objects and this
        writes them, under ``_lock`` with the document read fresh, as ``_write_marks`` does. It
        skips that method's refusal on purpose: the activity that goes is this run's own end,
        and nobody else writes the document at that moment. A second writer that skipped the
        refusal elsewhere would race a plugin's stage write.

        The record is read as data (FM-125): a result that does not validate, a record that is
        stale or not ``done``, or a document that cannot be read adopts nothing and says so in
        the log by its text (FM-98). A write that fails leaves ``marks_proposed_from`` as it
        was, so that the recipe's step finds the proposal not adopted (``PROPOSALS_AGAIN``) and
        *Try again* runs it again. The marks the operator placed or ticked are never dropped
        (``adopt_proposals``).
        """
        with self._lock:
            path = self._run_doc
            doc, unreadable = self.document()
            if unreadable is not None:
                log.warning(
                    "the proposals were not adopted: run document: %s",
                    _flat(unreadable),
                )
                return
            record = doc.provider("well-objects")
            problem = self.unusable(doc, "well-objects")
            result: WellObjectsResult | None = None
            params = WellObjectsParams.model_validate({})
            if record is None or record.result is None:
                problem = problem or "it holds no result"
            elif problem is None:
                try:
                    result = WellObjectsResult.model_validate(record.result)
                    params = WellObjectsParams.model_validate(record.params)
                except ValidationError as exc:
                    first = exc.errors()[0]
                    where = ".".join(str(part) for part in first["loc"])
                    problem = _flat(f"{where}: {first['msg']}")
            if record is None or result is None or problem:
                log.warning(
                    "the proposals were not adopted: well-objects: %s",
                    problem or "no record",
                )
                return
            marks, counts = adopt_proposals(
                doc.marks,
                doc.marks_given,
                result.objects,
                frames=_map_frames(doc),
                fields=lambda well, x_um, y_um: self._field_under(
                    doc, well, x_um, y_um
                ),
                merge_um=params.merge_um,
            )
            try:
                written = write_proposed_marks(path, marks, record.attempt)
            except RunDocumentError as exc:
                log.warning(
                    "the proposals were not adopted: the marks were not written: %s",
                    " ".join(exc.reason.split()),
                )
                return
            self._remember_marks(path, written)
            old = {mark.name for mark in doc.marks}
            added = [mark for mark in written.marks if mark.name not in old]
            if added:
                stage, found = record, result
                self._save_labels(lambda: (objects_proposal(stage, found, added),))
        self._log_the_labels_problem()
        log.info(
            "%d proposed objects adopted as marks (%d unticked proposals of before dropped, "
            "%d left out near a mark, %d on no field, no Z or an unlocked frame)",
            counts["added"],
            counts["dropped"],
            counts["near"],
            counts["off_field"],
        )

    def _remember_marks(self, path: Path, written: RunDocument) -> None:
        """File the marks just written under the stamp of their file, so that the next tick reads none again (FM-145); the caller holds ``_lock``."""
        try:
            status = path.stat()
        except OSError:
            self._marks_read = None
        else:
            self._marks_read = (
                path,
                (status.st_mtime_ns, status.st_size),
                written.marks,
            )

    @journalled("goto-point", "x_um", "y_um", "z_um")
    def goto_point(
        self, x_um: float, y_um: float, z_um: float | None
    ) -> threading.Event:
        """Drive the stage to the point and its Z with ``goto-point``, an activity like *Go to* (timelapse D25).

        A run with the strings ``smc run`` takes, so the record, the refusals and STOP are a
        run's: a STOP pressed after the click ends it before its move (FM-310). ``repr`` keeps
        each number as the mark holds it. It is ``run`` for this one tool, plus one answer:
        whether the stage moved.

        Returns:
            An event the worker sets, before the activity ends, when the run did not end
            ``done`` and XY reads where it read before the drive (``XY_UNMOVED_UM``): the
            point was never reached, so a caller keeps what was current before (D79). XY
            alone: it says which point the stage is over, and a Z held by an engaged
            autofocus moves by itself. Unset for every other end, a reading that fails and
            a run refused before it started included.

        Raises:
            RuntimeError: As ``run``: an activity goes (``<name> is running``, Live included),
                or the page is closed.
        """
        pairs = [f"x_um={x_um!r}", f"y_um={y_um!r}"]
        if z_um is not None:
            pairs.append(f"z_um={z_um!r}")
        unmoved = threading.Event()
        self.refuse_if_busy()
        prepared = self._prepare(
            "goto-point", pairs, resume=False, afresh=False, page=NO_PAGE
        )
        if isinstance(prepared, str):
            self.say(prepared)
            return unmoved

        def body(event: threading.Event) -> str:
            before = self._xy_reading()
            ended = self._run_plugin(
                "goto-point", prepared.entry, prepared.parsed, event
            )
            if ended.status != "done" and before is not None:
                after = self._xy_reading()
                if (
                    after is not None
                    and math.dist((before.x_um, before.y_um), (after.x_um, after.y_um))
                    <= XY_UNMOVED_UM
                ):
                    unmoved.set()
            return ended.outcome

        self._start_activity("goto-point", body)
        return unmoved

    def _xy_reading(self) -> XY | None:
        """Where XY reads now, or ``None`` when it cannot be read; never raises (FM-227).

        A reading beside a drive, on the worker, never in a tick (FM-145): a read that
        fails must not end the activity without its outcome, and the drive's own words say
        what stopped it. The error is logged by its text, never kept (FM-98).
        """
        try:
            return self._stand().require(XYStage).position_um()
        except Exception as exc:
            log.warning(
                "XY could not be read: %s: %s", type(exc).__name__, _one_line(exc)
            )
            return None

    def _write_marks(
        self, change: Callable[[RunDocument], tuple[tuple[Mark, ...], str] | str]
    ) -> str:
        """Apply ``change`` to the run document's marks, read fresh, and write them; the line (D26, FM-115, FM-169).

        One writer: ``_lock`` is held from the check that no activity but ``live`` goes to the
        end of the write, so that no plugin starts between the two and writes its record from a
        document read before the marks (``write_stage`` reads fresh, but two writers that both
        read before either writes lose one). The write is one small file; ``stop()`` never
        takes ``_lock`` (FM-70). ``change`` returns the new marks and the line, or the line of a
        refusal, which writes nothing.
        """
        with self._lock:
            current = self._current_run
            if current is not None and current[1] is not self._live_event:
                return journal_refusal(f"{current[0]} is running: mark when it ends")
            path = self._run_doc
            doc, unreadable = self.document()
            if unreadable is not None:
                return journal_refusal(
                    f"the marks were not changed: run document: {unreadable}"
                )
            changed = change(doc)
            if isinstance(changed, str):
                return changed
            marks, line = changed
            try:
                written = write_marks(path, marks)
            except RunDocumentError as exc:
                # The text, never the error (FM-98).
                return journal_refusal(
                    f"the marks were not changed: {' '.join(exc.reason.split())}"
                )
            self._remember_marks(path, written)
            self._save_labels(lambda: self._mark_lines(path, doc, written.marks))
        log.info("%s", line)
        self._log_the_labels_problem()
        return line

    def _field_under(
        self, doc: RunDocument, well: str, x_um: float, y_um: float
    ) -> MosaicField | None:
        """The field of ``well``'s mosaic under the stage point: the document's record's, else the builder's in hand (D24); the caller holds ``_lock``.

        The record is the one the tool draws after the map's scan (``_records_of_the_current_scan``),
        and ``field_of`` keeps ``field_at``'s rule, so a mark lies on the same field whichever of
        the two it was placed with. ``field_at`` takes the builder's own lock, never ``_lock``.
        """
        for record in _records_of_the_current_scan(doc):
            if record.well == well:
                return field_of(record, x_um, y_um)
        builder = self._mosaics
        return None if builder is None else builder.field_at(well, x_um, y_um)

    def _counted_scan_end(self, outcome: str, event: threading.Event) -> RecipeEnd:
        """How a counting scan ended, from its records: its body returns a line, and ran ``cells`` itself (FM-236)."""
        if event.is_set():
            return "stopped"
        doc, unreadable = self.document()
        if unreadable is not None:
            return "failed"
        scan = doc.stages.get("scan")
        if scan is None or scan.status is not StageStatus.done:
            stopped = scan is not None and scan.status is StageStatus.stopped
            return "stopped" if stopped else "failed"
        if self.unusable(doc, "cells") is not None:
            return "failed"
        return "done"

    def _made_by_step(self, plugin: str, step: str, timeline: RecipeTimeline) -> bool:
        """Whether ``plugin``'s record was made since ``step`` first started, ended ``done`` and is still the usable provider of its slot.

        What a step that restarts must not run again (FM-236). The step's first ``started`` and
        the record's start are both the PC's UTC clock. A record from before the step (the
        bench, an earlier recipe) is never taken for the step's own.
        """
        first = next(
            (
                event.utc
                for event in timeline.events
                if event.step == step
                and event.action is None
                and event.kind == "started"
            ),
            None,
        )
        doc, unreadable = self.document()
        record = doc.stages.get(plugin)
        if first is None or unreadable is not None or record is None:
            return False
        if record.status is not StageStatus.done or record.started_utc < first:
            return False
        provider = doc.provider(record.provides)
        return (
            provider is not None
            and (provider.plugin, provider.attempt) == (plugin, record.attempt)
            and self.unusable(doc, record.provides) is None
        )

    def _keeps_what_it_made(
        self,
        plugin: str,
        step: Step,
        action: Run,
        facts: RecipeFacts | None,
        timeline: RecipeTimeline,
    ) -> bool:
        """Whether a restart of ``step`` takes ``plugin``'s record as the step's own and runs nothing (m5 §28.10 D21).

        ``_made_by_step`` (FM-236), and, for a ``Run`` flagged ``rerun_unless_closed``, the
        step's own check passing on ``facts``, read before the action. Without the second
        test a step whose check refused what it made (the map scan with no kept copy, FM-296,
        or no locked frame, FM-154; a calibration of another objective, #800) took the same
        record at every click and failed on the same words, with no way out from the button.
        ``facts`` ``None`` (a document that could not be read for them) is a check that does
        not pass: the tool runs. The run and the checkpoint guard both ask this, so that they
        agree on which tool the recipe goes on with (FM-297).
        """
        if not self._made_by_step(plugin, step.key, timeline):
            return False
        if not action.rerun_unless_closed:
            return True
        return facts is not None and step.closed(facts) is None

    def _layered_pairs(self, plugin: str, loaded: LoadedPreset | None) -> list[str]:
        """The profile's ``[suggest.<plugin>]`` pairs, then the preset's, the preset's winning by key (m5 §10.5, §28.3)."""
        suggestion = self._suggested.get(plugin)
        suggested = (
            [] if suggestion is None else [f"{k}={v}" for k, v in suggestion.pairs]
        )
        from_preset = (
            []
            if loaded is None
            else [f"{k}={v}" for k, v in loaded.fields.get(plugin, {}).items()]
        )
        return merge_pairs(suggested, from_preset)

    def _recipe_facts(self, page: PageHooks | None = None) -> RecipeFacts | str:
        """What the recipe's texts, pairs and checks read, read now on the worker (m5 §28.3); a ``str`` when the run document cannot be read.

        The turret's label and labels come from one read a Disconnect waits for; the run
        document is read once; the plate, the orientation, the wells and the corners are the
        page's (``recipe_view``, m5 §29.3), and with no page there is no plate, no wells and no
        corners, and the orientation is the profile's usual one. ``page`` is ``None`` for the
        page of the activity that goes. The holder's centre is the place found on the held
        stand, else the profile's (``plate_centre_um``), whatever the sample:
        ``registration_refs`` estimates where the stand puts the plate, as ``goto-well`` does. A document that cannot be read is its reason and never the empty
        document ``document()`` answers with: a check judged on that would say a slot is
        missing that is on the disk (FM-24, FM-98).
        """
        hooks = self._activity_page if page is None else page
        doc, unreadable = self.document()
        if unreadable is not None:
            return unreadable
        # The frame with the turret, from one read: the kept calibrations are judged on it
        # (m5 §28.12 D28).
        objective, labels, frame = self.plan_reading()
        view = hooks.recipe_view(doc)
        if view is None:
            holder = self._profile.holder
            view = RecipeView(
                plate=None,
                orientation=usual_orientation(holder.back, holder.right),
                wells=(),
                reachable_corners=(),
            )
        section = self._profile.recipe
        map_label = section.map_label
        register, why = self._register_choice(
            labels, frame, view.plate, _first_ask(doc.recipe)
        )
        locked, at_floor = self._autofocus_lock()
        return RecipeFacts(
            connected=self._microscope is not None,
            dry_run=self._dry_run,
            document=doc,
            plate=view.plate,
            orientation=view.orientation,
            wells=view.wells,
            holder_centre_um=self.plate_centre_um,
            reachable_corners=view.reachable_corners,
            objective=objective,
            map_objective=map_label,
            register_objective=register,
            scan_objective=section.scan_objective,
            scan_calibration_problem=self._objective_calibration_problem(
                section.scan_objective, labels
            ),
            profile=self._profile.microscope.name,
            objective_labels=labels,
            autofocus_locked=locked,
            autofocus_can_engage=self._autofocus_can_engage(),
            autofocus_at_floor=at_floor,
            focus_map_problem=self._focus_map_problem(map_label, doc),
            register_why=why,
            map_calibration_problem=self._objective_calibration_problem(
                map_label, labels
            ),
            map_calibration_document=self._objective_document(map_label, labels),
            scan_calibration_document=self._objective_document(
                section.scan_objective, labels
            ),
            measure_objective_shift=section.measure_objective_shift,
            # The stand's layout, which places the holder's estimate (m3 §35 D9).
            mirrored=self._profile.holder.stage_mirrored is True,
            xy_restarts=self._profile.holder.xy_restarts_at_power_on,
            z_in_doubt=self._z_in_doubt_now(),
        )

    def _z_in_doubt_now(self) -> bool:
        """Whether the frame of Z is in doubt, read live for the recipe's facts (timelapse §4.9 D84); ``False`` with no stand.

        Never the kept answer of ``status()``: these facts refuse an answer and a time-lapse.
        """
        with self.reading() as microscope:
            return microscope is not None and _z_in_doubt(microscope)

    def _objective_document(
        self, objective: str | None, labels: Sequence[str]
    ) -> Path | None:
        """``objective``'s own calibration document, ``calibrations/position-<n>.json`` of its turret position; ``None`` when not known (m3 §34 D9).

        The path as the page has it, never resolved (FM-24, FM-50): ``objective-shift`` reads
        it as the tool reads a path it is given. Whether it is usable is
        ``_objective_calibration_problem``'s to say.
        """
        if objective is None:
            return None
        position = turret_position(labels, objective)
        if position is None:
            return None
        return self.calibrations_folder / calibration_file(position)

    def _register_choice(
        self,
        labels: Sequence[str],
        frame: tuple[int, int] | None,
        plate: str | None,
        asked: str | None,
    ) -> tuple[str | None, str]:
        """The registration objective and why, for the recipe's facts (m5 §28.12 D27, D34).

        The profile's ``[recipe] register_objective`` when named, else the rule's choice
        (``choose_register_objective``) over the turret's labels, when the stand is connected
        and not a dry run. A dry run turns no turret and measures nothing, so it registers at
        the map objective (D34). A stand not connected has no turret to choose from: the
        override or the map objective, with no why (the turn refuses before any line). The
        choice is made again at every read (the kept store changes only when an expert
        measures on the bench), never frozen in the timeline.

        ``asked`` is the text of the first ask once it was posted: its answer confirms every
        turn (D31, FM-14). The rule's choice depends on the plate, which the operator chooses
        after that ask or changes later, so a choice the ask did not name falls back to the
        map objective, which it always names: the turret never turns to an objective the
        operator did not read (the adversarial review of #846).
        """
        section = self._profile.recipe
        map_label = section.map_label
        override = section.register_objective
        if map_label is None:
            return override, ""
        if self._microscope is None:
            return (override or map_label), ""
        if self._dry_run:
            return map_label, REGISTER_DRY_RUN_WHY
        if override is not None:
            choice = choose_register_objective(
                (), map_objective=map_label, override=override, well_diameter_um=None
            )
            return choice.label, choice.why
        choice = choose_register_objective(
            self._register_candidates(labels, frame, map_label),
            map_objective=map_label,
            override=None,
            well_diameter_um=_well_diameter_um(plate),
        )
        if (
            asked is not None
            and choice.label != map_label
            and not _names(asked, choice.label)
        ):
            return map_label, REGISTER_NOT_ASKED_WHY.format(
                label=choice.label, why=choice.why
            )
        return choice.label, choice.why

    def _register_candidates(
        self, labels: Sequence[str], frame: tuple[int, int] | None, map_label: str
    ) -> list[ObjectiveCandidate]:
        """The turret's labels the rule chooses among, in the turret's order (m5 §28.12 D27, D28).

        Every label but the scan objective's that has a pixel size in the profile, and the map
        objective's (whose size is what "lower" is measured against; its own kept calibration
        is not asked, ``calibrate-map`` and ``calibrate-register`` refuse in their own words).
        Each other label's kept calibration is judged as ``from_kept`` judges it before its
        check on the plate (``_kept_for_registration``).
        """
        sizes = self._profile.camera.pixel_size_um
        scan = self._profile.recipe.scan_objective
        root: Path | None = None
        store_problem: str | None = None
        try:
            root = stand_data_root()
        except RuntimeError as exc:  # StandDataError too, which is one
            store_problem = f"the stand's store cannot be read ({_one_line(exc)})"
        ordered = list(dict.fromkeys(labels))
        if map_label not in ordered:
            ordered.append(map_label)
        candidates: list[ObjectiveCandidate] = []
        for label in ordered:
            size = sizes.get(label)
            if label == map_label:
                candidates.append(ObjectiveCandidate(label, size, None, None))
                continue
            if label == scan or size is None:
                continue
            if root is None:
                kept, problem = None, store_problem
            else:
                kept, problem = self._kept_for_registration(label, frame, root)
            candidates.append(ObjectiveCandidate(label, size, kept, problem))
        return candidates

    def _kept_for_registration(
        self, label: str, frame: tuple[int, int] | None, root: Path
    ) -> tuple[CameraCalibration | None, str | None]:
        """The kept camera calibration at ``label`` when ``from_kept`` would take it, else why not (m5 §28.12 D28).

        ``from_kept``'s own refusals before its check on the plate (m3 §30.5 steps 1 to 3),
        in a few words each: the record read (``KeptError``) and present, its result a
        ``CameraCalibration`` of that objective, of the camera's frame, and no older than
        ``[kept] camera_calibration_max_age_days`` nor dated after this PC's clock. The check
        on the plate is not run: it moves the stage. A frame that could not be read is a
        refusal: unknown beats guessed, and a calibration of another binning is silently wrong.
        """
        name = "camera-calibration"
        profile = self._profile.microscope.name
        try:
            record = read_kept(name, profile=profile, objective=label, root=root)
        except KeptError as exc:
            return None, exc.reason
        if record is None:
            return None, REGISTER_NOTHING_KEPT
        try:
            kept = CameraCalibration.model_validate(record.result)
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(part) for part in first["loc"]) or "result"
            return None, f"its result: {where}: {first['msg']}"
        if kept.objective != label:
            return None, f"its result is of {kept.objective or 'no objective'}"
        if frame is None:
            return None, "the camera's frame could not be read"
        if kept.image_shape_px != frame:
            (kept_h, kept_w), (h, w) = kept.image_shape_px, frame
            return None, (
                f"it is of a {kept_h} x {kept_w} frame, the camera gives {h} x {w}"
            )
        date = record.measured_utc.date().isoformat()
        age_days = (
            datetime.now(timezone.utc) - record.measured_utc
        ).total_seconds() / 86400.0
        if age_days < -_KEPT_FUTURE_TOLERANCE_DAYS:
            return None, f"dated {date}, after this PC's clock"
        max_age = self._profile.kept.camera_calibration_max_age_days
        if age_days > max_age:
            return None, f"measured {date}, {age_days:.1f} days ago, over {max_age:g}"
        return kept, None

    def _autofocus_lock(self) -> tuple[bool | None, bool]:
        """The autofocus's lock for the recipe's facts, and whether it is held at the offset's floor (m5 §28.13.5).

        ``(False, False)`` with no stand or no autofocus. The offset is read only under a
        lock, in the same ``reading()``: a lock at the floor is one the map's ``Engage``
        never repeats (m2 §12.15.5 D40). A failure of either read is ``(None, False)``, a
        lock that could not be read and never one that reads off (FM-19): the map's
        ``Engage`` reads the offset too, and could not lock again without it.

        A failure is logged at WARNING once per failing streak, as ``_labels_of`` does: the
        recipe reads its facts at every step, and the line would repeat at each one.
        """
        with self.reading() as microscope:
            if microscope is None:
                return False, False
            autofocus = microscope.get(Autofocus)
            if autofocus is None:
                return False, False
            try:
                locked = bool(autofocus.is_locked())
                at_floor = locked and drive.offset_at_its_floor(microscope)
            except Exception as exc:
                if not self._lock_read_failure_logged:
                    self._lock_read_failure_logged = True
                    log.warning(
                        "autofocus: its lock could not be read: %s: %s",
                        type(exc).__name__,
                        _one_line(exc),
                    )
                return None, False
        self._lock_read_failure_logged = False
        return locked, at_floor

    def _autofocus_can_engage(self) -> bool:
        """Whether the autofocus holds focus continuously, for the recipe's facts (m5 §28.13 D86).

        ``Autofocus.can_engage()`` is a constant of the autofocus that reads no device and never
        raises (m4 §11.9); ``False`` with no stand or no autofocus, so that the focus question
        does not ask a stand that holds focus one shot at a time for a lock it cannot take.
        """
        with self.reading() as microscope:
            if microscope is None:
                return False
            autofocus = microscope.get(Autofocus)
            return autofocus is not None and bool(autofocus.can_engage())

    def _focus_map_problem(self, register: str | None, doc: RunDocument) -> str | None:
        """Why the page's kept focus map cannot be the 40x scan's, in the words the ``map`` step closes with; ``None`` when it can (m5 §28.8.3, §28.10.3).

        ``register`` is the map objective (m5 §28.12 D26: version 4's registration objective,
        where the map is scanned); the name stays the texts' placeholder's.
        When the run document's last scan is ``done`` at the map objective (``ours``)
        and the kept copy is not that scan, the file beside the document is none or an older
        map, and a step that closed on it would hand the 40x scan Z values from another scan
        (#777's review). Then the words say why this scan kept no copy (m5 §28.10 D22): no frame
        with the autofocus locked (FM-154), else a copy that could not be written (FM-296).
        They replace ``FOCUS_MAP_NONE`` there, which sends the operator to the bench; the
        recipe's ``map`` adds what the next click does. A copy is that scan when it holds its
        end byte for byte (``scanned_utc``). The order is the design's and fixed.
        """
        at = register or "the map objective"
        last = doc.provider("scan")
        ours = (
            last is not None
            and last.status is StageStatus.done
            and last.result is not None
            and last.result.get("objective") == register
        )
        if ours and last is not None and not _holds_a_locked_frame(last):
            return MAP_NO_LOCKED_FRAME.format(register=at)
        not_copied = MAP_NOT_COPIED.format(register=at, file=self.focus_map_path.name)
        kept = self.kept_focus_map()
        if kept is None:
            return not_copied if ours else FOCUS_MAP_NONE
        if kept.problem is not None:
            return f"the kept focus map {kept.file} cannot be read ({kept.problem})"
        if kept.objective != register:
            scanned = kept.objective or "no named objective"
            return (
                f"the kept focus map {kept.file} was scanned at {scanned}, not at {at}"
            )
        if ours and last is not None and last.finished_utc != kept.scanned_utc:
            return not_copied
        return None

    def _recipe_drops_a_checkpoint(
        self, recipe: Recipe, start: Position, doc: RunDocument
    ) -> str | None:
        """Why the recipe from ``start`` would put a reachable checkpoint out of date, or ``None`` (FM-236, FM-172).

        The tools left are those of the ``Run`` actions from ``start`` on, into the page's own
        document (a calibration into an objective's document makes nothing of it stale), with
        ``cells`` after a counting scan. A stage the recipe goes on with at once, the tools of
        the action at ``start``, is the recipe's to continue (a stopped scan is resumed, D6);
        every other stage with a checkpoint ``--resume`` can reach is protected by the chain's
        own rule and words (``_chain_drops_a_checkpoint``), whichever of the left tools feeds it
        first.

        A step that restarts runs again from its first action that is not an ``Ask`` (D6), and
        its tools that already made a usable result since the step started are not run again
        (``_made_by_step``): they are not left, and the first tool of the step that will run is
        the one the recipe goes on with. Without this, the focus map's step stopped in its scan
        (#777) restarted at its ``scan-plan``, already done, and the click was refused for a
        ``scan-plan`` it would not run, with the stopped scan it would continue behind it.

        A ``Run`` flagged ``rerun_unless_closed`` is asked as the run asks it
        (``_keeps_what_it_made``, m5 §28.10 D21): one its step's check refuses runs again, so
        it is left (FM-297: a guard that asked only ``_made_by_step`` would let a click through
        that then puts a checkpoint out of date). A ``Run`` of the start step that the facts
        skip (``skip_when``, D32) runs nothing, and is not left either: the time-lapse's step
        skips its camera calibration when the registration made it, and the click that continues
        a stopped time-lapse was refused for the calibration it would not run. The facts for
        those checks are read once, and only when the start step holds such a ``Run``; a
        document they cannot be read from is a check that does not pass, so the tool counts as
        one that will run.
        """
        tools: list[str] = []
        going_on: tuple[str, ...] | None = None
        timeline = doc.recipe
        facts: RecipeFacts | None = None
        if timeline is not None and any(
            isinstance(action, Run)
            and (action.rerun_unless_closed or action.skip_when is not None)
            for action in recipe.steps[start.step].actions[start.action :]
        ):
            read = self._recipe_facts()
            facts = None if isinstance(read, str) else read
        for index in range(start.step, len(recipe.steps)):
            step = recipe.steps[index]
            first = start.action if index == start.step else 0
            for action in step.actions[first:]:
                if not isinstance(action, Run) or action.into != "run-doc":
                    continue
                if (
                    index == start.step
                    and action.skip_when is not None
                    and facts is not None
                    and action.skip_when(facts) is not None
                ):
                    continue
                plugin = (
                    action.in_dry_run
                    if self._dry_run and action.in_dry_run is not None
                    else action.plugin
                )
                ran = [plugin]
                if action.count_cells and not self._dry_run:
                    ran.append("cells")
                if index == start.step:
                    if timeline is not None:
                        ran = [
                            tool
                            for tool in ran
                            if not (
                                self._keeps_what_it_made(
                                    tool, step, action, facts, timeline
                                )
                                if tool == plugin
                                else self._made_by_step(tool, step.key, timeline)
                            )
                        ]
                    if not ran:
                        continue
                    if going_on is None:
                        going_on = tuple(ran)
                tools.extend(ran)
        if going_on is None:
            going_on = ()
        if not tools:
            return None
        return self._chain_drops_a_checkpoint(
            tuple(dict.fromkeys(tools)), doc, running=going_on
        )

    def _objective_calibration_problem(
        self, objective: str | None, labels: Sequence[str]
    ) -> str | None:
        """Why ``objective``'s own calibration document cannot be used, ``None`` when it can (m5 §18.6 D21, §28.3, §28.12 D32).

        For the scan objective (``calibrate-scan``) and the map objective (``calibrate-map``):
        both are given to ``scan-plan`` at an objective other than the plate's.

        The document of the objective's turret position (``calibrations/position-<n>.json``),
        read as the tool reads it, of this stand and this dry run, holding the objective's own
        calibration: what ``scan-plan`` is given (``plan_calibration``), short of the frame,
        which only the click reads. A record that failed says the tool's words.
        """
        if objective is None:
            return "the profile names no [recipe] objectives"
        position = turret_position(labels, objective)
        if position is None:
            return calibrate_position_unknown(objective)
        path = self.calibrations_folder / calibration_file(position)
        read = _read_calibration(
            str(path), profile=self._profile.microscope.name, dry_run=self._dry_run
        )
        if read.problem is not None:
            failed = _failed_calibration_words(path)
            return read.problem if failed is None else calibration_failed(failed)
        if read.objective != objective:
            return plan_calibration_other_objective(path.name, read.objective)
        return None

    def _dry_run_end(self, recipe: Recipe) -> int | None:
        """The index of the last step a dry run makes, or ``None`` on a stand that is not a dry run (D9)."""
        if not self._dry_run or recipe.dry_run_ends_after is None:
            return None
        keys = [step.key for step in recipe.steps]
        if recipe.dry_run_ends_after not in keys:
            return None
        return keys.index(recipe.dry_run_ends_after)

    def _dry_run_end_line(self, recipe: Recipe) -> str:
        """D14's line, with the profile's scan objective in place of ``the 40x`` (m5 §28.8); the time-lapse recipe has its own: it turns to no scan objective (timelapse D14)."""
        if recipe.name == PLATE_TO_TIMELAPSE.name:
            return RECIPE_DRY_RUN_END_TIMELAPSE
        scan = self._profile.recipe.scan_objective or "scan objective's"
        return RECIPE_DRY_RUN_END.format(scan=scan)

    def _recipe_file(self, recipe: Recipe, doc: RunDocument) -> str:
        """What the recipe ended with, as its last line names it: the time-lapse's folder, or the NIS list (``_export_file``)."""
        if recipe.name == PLATE_TO_TIMELAPSE.name:
            companion = timelapse_companion(doc)
            if companion is None:
                return "the time-lapse"
            return f"the time-lapse in {PurePosixPath(companion).parent}"
        return self._export_file(doc)

    def _export_file(self, doc: RunDocument) -> str:
        """The NIS list the recipe ended with, as the card names a file; the step's title when no record names one."""
        record = doc.stages.get("nis-export")
        file = (
            None
            if record is None or record.result is None
            else record.result.get("file")
        )
        if not isinstance(file, str) or not file:
            return "the list for NIS-Elements"
        return _file_path(file, self.run_doc.parent)

    def _recipe_event(
        self,
        recipe: Recipe,
        kind: RecipeEventKind,
        step: str,
        action: str | None = None,
        *,
        how: RecipeEnd | None = None,
        text: str = "",
        utc: datetime | None = None,
        plate: str | None = None,
        wells: tuple[str, ...] = (),
        ask: AskText | None = None,
    ) -> RecipeTimeline:
        """Append one stamp to the recipe's timeline in the run document (FM-38); the timeline written.

        Stamped now unless ``utc`` is given (an answer carries its click's). ``plate`` and
        ``wells`` are what the operator had chosen at an answer, which a restart reads back
        (m5 §30.10 D33). ``ask`` is the question's parts on an ``asked`` event, ``text``
        keeping their sentence (m5 §30.15 D100). Only the recipe's worker writes the
        timeline, between plugin runs: one writer at a time (m3 §1.13).

        Raises:
            RunDocumentError: The document cannot be read or written, or holds another
                recipe's timeline.
        """
        written = append_recipe_event(
            self._run_doc,
            recipe=recipe.name,
            version=recipe.version,
            event=RecipeEvent(
                utc=datetime.now(timezone.utc) if utc is None else utc,
                kind=kind,
                step=step,
                action=action,
                how=how,
                text=text,
                plate=plate,
                wells=wells,
                ask=ask,
            ),
        )
        if written.recipe is None:  # unreachable: the writer just wrote one
            raise RunDocumentError(self._run_doc, "the timeline was not written")
        return written.recipe

    def _recipe_stopped(
        self, recipe: Recipe, at: _RecipeAt, how: RecipeEnd, outcome: str
    ) -> str:
        """End the open step ``how`` with ``outcome``, say it on the line, and return the strip's outcome."""
        self._recipe_event(recipe, "ended", at.key, how=how, text=outcome)
        self._judged_as = "failed" if how == "refused" else how
        at.open = False
        self._publish_recipe(recipe, at, f"stopped: {outcome}")
        return f"{RUN_THE_RECIPE} stopped at {at.title}: {outcome}"

    def _recipe_done(
        self, recipe: Recipe, at: _RecipeAt, timeline: RecipeTimeline | None
    ) -> str:
        """Every step ended ``done`` in this click: the minutes, the operator's actions, the file and the wells it leaves out (ADR-0012)."""
        self._judged_as = "done"
        summary = None if timeline is None else timeline_summary(timeline)
        minutes = 0.0 if summary is None else (summary.total_minutes or 0.0)
        actions = 0 if summary is None else summary.operator_actions
        doc, unreadable = self.document()
        file = self._recipe_file(recipe, doc)
        if unreadable is None:
            # A document that cannot be read says nothing of a dry run's records: no time is
            # kept rather than one that may be a dry run's (m5 §40 D2). Before the line is
            # published, which makes each tab read the store again.
            self._keep_recipe_times(recipe, timeline, doc)
        elif not self._dry_run:
            # A dry run keeps no time whatever its document says: it has its own reason.
            log.warning(
                "%s: the time each step took was not kept: the run document cannot be read: %s",
                RUN_THE_RECIPE,
                _flat(unreadable),
            )
        return self._recipe_end(
            recipe,
            at,
            f"done in {minutes:.1f} min, {actions} operator actions: {file}"
            f"{self._left_out(recipe, doc)}",
        )

    def _keep_recipe_times(
        self, recipe: Recipe, timeline: RecipeTimeline | None, doc: RunDocument
    ) -> None:
        """Keep smc's seconds per step of this finished run for the next one's *time left* (m5 §40 D2).

        Never on a dry run, nor for a document that holds a dry run's record: a dry run takes
        no frame, and its times would tell the next run it is nearly done. A record that stops a
        run on a stand from being kept is said in one log line, else the tool's *time left not
        known yet* has nothing to say why. What it raises is one log line and nothing else: the
        time left is a comfort, not a result, so it never changes how the recipe ended (FM-98).
        """
        if self._dry_run or timeline is None or not timeline.events:
            return
        dry = sorted(key for key, record in doc.stages.items() if record.dry_run)
        if dry:
            log.warning(
                "%s: the time each step took was not kept: the run document holds a dry run's record (%s)",
                RUN_THE_RECIPE,
                _flat(", ".join(dry)),
            )
            return
        try:
            seconds = smc_seconds(timeline)
            keep_times(
                RecipeTimes(
                    profile=self._profile.microscope.name,
                    recipe=recipe.name,
                    recipe_version=recipe.version,
                    ended_utc=timeline.events[-1].utc,
                    wells=wells_answered(timeline),
                    seconds={
                        step.key: seconds.get(step.key, 0.0) for step in recipe.steps
                    },
                )
            )
        except Exception as exc:
            log.warning(
                "%s: the time each step took was not kept: %s: %s",
                RUN_THE_RECIPE,
                type(exc).__name__,
                _one_line(exc),
            )

    def recipe_times(self, recipe: Recipe) -> RecipeTimes | None:
        """The times of the last finished run of ``recipe`` on this stand, or ``None`` (m5 §40 D3).

        ``None`` in a dry run (its scans take no frame and it ends at the map), when nothing is
        kept, for another version of the recipe, for steps that are not the recipe's, and for a
        file that cannot be read or validated, logged once per text. A kept time is used or it
        is not there: the tool says the time is not known rather than a number that is not
        measured. Reads one file: the tool calls it when it reads the document, never at a
        tick (FM-145).
        """
        if self._dry_run:
            return None
        try:
            times = read_times(
                profile=self._profile.microscope.name,
                recipe=recipe.name,
                recipe_version=recipe.version,
            )
        except (KeptError, RuntimeError, OSError) as exc:
            problem = _one_line(exc)
            if problem not in self._times_problems:
                self._times_problems.add(problem)
                log.warning("the kept times are not used: %s", problem)
            return None
        if times is None or set(times.seconds) != {step.key for step in recipe.steps}:
            return None
        return times

    def _left_out(self, recipe: Recipe, doc: RunDocument) -> str:
        """What the recipe's last line adds for the wells left out of the list, or ``""``; the time-lapse recipe writes no list, so nothing is left out of one.

        A version 6 scan's wells (``_left_out_of_the_list``, which says nothing of a map's
        scan), then each well of the map that the route has no stop in, with its cause (m5
        §30.12 D57's ``wells_left_out``). The other lines of the run's end (the shift, the Z)
        are the tool's done screen's, not this line's.
        """
        if recipe.name == PLATE_TO_TIMELAPSE.name:
            return ""
        section = self._profile.recipe
        notes = wells_left_out(
            doc,
            map_objective=section.map_label,
            scan_objective=section.scan_objective,
        )
        scanned = _left_out_of_the_list(doc)
        if not notes:
            return scanned
        joined = "; ".join(notes)
        if scanned:
            return f"{scanned}; {joined}"
        return f"; left out of the list: {joined}"

    def _recipe_end(self, recipe: Recipe, at: _RecipeAt, text: str) -> str:
        """An outcome with no event of its own: said on the line and the strip, ``Run the recipe: <text>``."""
        self._publish_recipe(recipe, at, text)
        return f"{RUN_THE_RECIPE}: {text}"

    def _publish_recipe(
        self, recipe: Recipe, at: _RecipeAt, detail: str, *, asking: bool = False
    ) -> None:
        """Replace ``StandStatus.recipe`` whole, under ``_lock`` and for one assignment (FM-70, FM-151)."""
        count = len(recipe.steps)
        index = 0 if at.step is None else at.step
        text = (
            f"Step {index + 1} of {count}, {at.title}: {detail}" if at.title else detail
        )
        line = RecipeLine(
            recipe=recipe.title,
            step=index + 1,
            steps=count,
            title=at.title,
            text=text,
            asking=asking,
        )
        with self._lock:
            self._recipe_line = line

    def _close_after_a_fault(self, recipe: Recipe, at: _RecipeAt, text: str) -> None:
        """After a fault of the recipe's own code: end what it left open, ``failed``, when the timeline can still be written."""
        closing: list[str | None] = []
        if at.action is not None:
            closing.append(at.action)
        if at.open:
            closing.append(None)
        for action in closing:
            try:
                self._recipe_event(
                    recipe, "ended", at.key, action, how="failed", text=text
                )
            except Exception as exc:
                # The fault may be the write itself (a document held open): the next click
                # finds the step open and runs it again (D6).
                log.info(
                    "%s: the timeline was not closed: %s",
                    RUN_THE_RECIPE,
                    type(exc).__name__,
                )
                return
        at.action = None
        at.open = False

    def drop_another_scans_worker(self, doc: RunDocument) -> None:
        """Drop the kept counting worker when the scan record it counted is gone or out of date (FM-244, m5 §27.2 D5).

        The worker keeps the attempt the scan's record held when its scan ended. A record of
        another attempt (a terminal's ``smc run scan``, a scan this page ran since by another
        way), no record, or a ``done`` record made stale by a tool that ran after it (the fields
        laid out again) is no longer what the counts and the dots were of: they go, as with
        *Refresh*. A ``stopped`` or ``failed`` record of the same attempt keeps them, since
        they name what that scan's STOP left. Nothing is dropped while an activity goes (the
        counting scan's own record is being written then) nor before the scan has ended.
        """
        record = doc.stages.get("scan")
        stale = record is not None and (
            record.status is StageStatus.done and doc.is_stale("scan")
        )
        with self._lock:
            worker = self._live_worker
            if (
                worker is None
                or worker.attempt is None
                or self._current_run is not None
            ):
                return
            if record is None or record.attempt != worker.attempt or stale:
                self._live_worker = None

    def scan_end(self, doc: RunDocument) -> ScanEnd | None:
        """How the latest ``scan`` record ended, when it is ``stopped`` or ``failed`` (m5 §17.12 D17).

        The record says the status and the error; this page says whether STOP was pressed in
        that scan (``_stopped_activity``: a STOP in a move is a ``failed`` record, FM-64) and
        how far it got (the last report it kept of it, ``_reported``). Both are read in one
        section under ``_lock`` with the attempt they belong to (FM-151), and are used only
        when that attempt is this record's (m5 §17.12.11 D34): a later record of the scan that
        this page did not run (a terminal's ``smc run scan --resume`` that failed for another
        reason) says its own end, as a new page does, with no count and its status's words.
        Whether the checkpoint can be continued is ``reachable_checkpoint``'s, the test the
        runner's resume passes from the document.
        """
        record = doc.stages.get("scan")
        if record is None or record.status not in (
            StageStatus.stopped,
            StageStatus.failed,
        ):
            return None
        with self._lock:
            reported = self._reported.get("scan")
            stopped_here = "scan" in self._stopped_activity
            ours = self._attempts.get("scan") == record.attempt
        if not ours:
            reported = None
            stopped_here = False
        kind: Literal["stopped", "failed"] = (
            "stopped"
            if record.status is StageStatus.stopped or stopped_here
            else "failed"
        )
        kept = reachable_checkpoint(
            "scan", doc, profile=self._profile.microscope.name, dry_run=self._dry_run
        )
        return ScanEnd(
            kind=kind,
            done=None if reported is None or reported.total is None else reported.done,
            total=None if reported is None else reported.total,
            text=page_words(record.error or ""),
            resumable=kept is not None,
            map_focus=record.params.get("cell_focus") == "map",
        )

    def _check_suggestions(
        self, profile: Profile
    ) -> tuple[dict[str, _Suggestion], tuple[str, ...]]:
        """The profile's ``[suggest]`` entries that name a registered plugin and its parameters.

        The profile checks the shape of the pairs and imports no plugin; this is
        where the plugin and its keys are checked, once. An entry that fails is a
        line of ``view().problems`` and is ignored whole, so that no step offers a
        value the plugin would refuse by key. A value is not checked: a value the
        plugin refuses is that run's own ``ParamsError``, which names the
        profile's mistake when the step is run.
        """
        if not profile.suggest:
            return {}, ()
        plugins = self.registry().plugins
        found: dict[str, _Suggestion] = {}
        problems: list[str] = []
        for name, entry in profile.suggest.items():
            where = f"profile [suggest.{name}]"
            registered = plugins.get(name)
            if registered is None:
                problems.append(f"{where}: no plugin named {name}")
                continue
            fields = registered.plugin.Params.model_fields
            pairs: list[tuple[str, str]] = []
            wrong: list[str] = []
            for item in entry.params:
                key, _separator, value = item.partition("=")
                if key not in fields:
                    wrong.append(
                        f"{where}: {key} is not a parameter of {name} "
                        f"(keys: {', '.join(fields)})"
                    )
                elif key in PAGE_PARAMS.get(name, ()):
                    wrong.append(f"{where}: {key} is filled by the page")
                pairs.append((key, value))
            if wrong:
                problems += wrong
            else:
                found[name] = _Suggestion(tuple(pairs), entry.why)
        return found, tuple(problems)

    @property
    def calibrations_folder(self) -> Path:
        """The folder beside the run document that holds one calibration document per turret position (m5 §18.6 D11).

        The page's own path, **as the page was given the run document** and never resolved
        (FM-24, FM-50): a relative ``run.json`` gives a relative ``calibrations``, read from where
        ``smc ui`` was started, as the tool reads a path it is given. It is beside ``run.json``
        and never inside it: a calibration run into ``run.json`` replaces the one the plate was
        registered with and makes the plate out of date (FM-216).
        """
        return self._run_doc.parent / CALIBRATIONS_FOLDER

    @journalled("calibrate", "expected", "pairs")
    def calibrate_into(
        self,
        path: Path,
        expected: str,
        pairs: Sequence[str],
        *,
        preset: LoadedPreset | None = None,
        page: PageHooks = NO_PAGE,
    ) -> None:
        """Start ``camera-calibration`` into the position's document ``path``: the tail both calibrate buttons share (m5 §18.6 D13, D14, D19, D21).

        The folder is made on the worker, the run is ``_prepare(..., doc_path=path)`` and the
        activity is named ``camera-calibration`` (the strip, STOP, a second run refused, the
        clock: as any run). **After a run that ended ``done``** the record it wrote is read
        again and, when it names another objective than ``expected`` (the label the button
        showed), the outcome is the page's words and not ``done``: the operator can turn the
        turret at the handset between the click's read and the tool's own, and what is on the
        disk is then the other objective's calibration in this position's file (D21, FM-177).
        The page cannot undo it, and a record it cannot read is the tool's outcome to say.
        ``preset`` and ``page`` are as ``run``'s.
        """
        named = None if preset is None else preset.file.name
        prepared = self._prepare("camera-calibration", pairs, doc_path=path, page=page)
        if isinstance(prepared, str):
            self.say(prepared)
            return
        entry, parsed, planned = prepared
        self._start_activity(
            "camera-calibration",
            lambda event: self._calibrate_into_body(
                path, expected, entry, parsed, planned, named, event
            ),
            page,
        )

    def _calibrate_into_body(
        self,
        path: Path,
        expected: str,
        entry: PluginEntry,
        parsed: PluginParams,
        planned: int | None,
        preset: str | None,
        event: threading.Event,
    ) -> str:
        """The worker's part of ``_calibrate_into``: the folder, the run into ``path`` and the check of its objective; the outcome (m5 §18.6 D14, D21).

        The block's and the Stand screen's buttons run it as an activity of its own, and the
        recipe's ``Run`` into the objective's document runs it inside its activity (m5 §28.3),
        so the folder, the run and the check after it are one code for all three.
        """
        title = tool_title("camera-calibration")
        folder = self.calibrations_folder
        # Made on the worker: a folder on a share that does not answer must not hold the
        # loop that handles STOP (FM-238). One left behind is no harm: the next click finds
        # it (FM-210). The run document's own folder exists, so no parents are made.
        try:
            folder.mkdir(exist_ok=True)
        except OSError as exc:
            return f"{title} failed: could not make {folder}: {_one_line(exc)}"
        ended = self._run_plugin(
            "camera-calibration",
            entry,
            parsed,
            event,
            preset,
            planned=planned,
            doc_path=path,
        )
        if ended.status != "done":
            return ended.outcome
        read = _read_calibration(
            str(path), profile=self._profile.microscope.name, dry_run=self._dry_run
        )
        if read.problem is None and read.objective != expected:
            return f"{title}: {calibrate_measured_other(expected, read.objective, path.name)}"
        return ended.outcome

    def calibrate_position_target(self, now: str, labels: Sequence[str]) -> Path | str:
        """The document of the position ``now`` is at, or the text that refuses a run into it: the refusals both calibrate buttons end with (m5 §18.6 D13, D19, FM-169).

        The position is not known (the labels could not be read, two positions carry the label,
        or it is past ``MAX_POSITIONS``), or the stand is halted: the tool would switch the
        autofocus off and fail at its first move, and its failed record would replace the
        position's usable document. The halt is read last and only here, after a busy page has
        been refused: it reads every device (``_halted``), which a drawer must never do (FM-145).
        """
        position = turret_position(labels, now)
        if position is None:
            return calibrate_position_unknown(now)
        if self.halted():
            return SCAN_HALTED
        return self.calibrations_folder / calibration_file(position)

    def turret_reading(self) -> tuple[str | None, tuple[str, ...], bool | None]:
        """The objective in place, every position's label and the light, read together inside one read a Disconnect waits for (m5 §18.6 D13, D20).

        ``(None, (), None)`` with the stand closed. The label is ``None`` for a turret that cannot
        be read or reads nothing (``_objective_in_place``); the labels are ``()`` when they cannot
        be read (``objective_labels``). The position is the label's index in these labels, so
        the two come from one read and not from two ticks apart. The light is
        ``LightSource.is_on()`` **now**, never the tick's copy (FM-177: the operator may have
        switched it off since the last tick): ``None`` when the stand has no light source, when
        its switch is not one smc knows, or when the read raises (FM-98, nothing is kept), and
        an unknown light refuses nothing (``calibrate_wait``).
        """
        with self.reading() as microscope:
            if microscope is None:
                return None, (), None
            return (
                _objective_in_place(microscope),
                self._labels_of(microscope),
                self._light_in_place(microscope),
            )

    def plan_reading(
        self,
    ) -> tuple[str | None, tuple[str, ...], tuple[int, int] | None]:
        """The objective in place, every position's label and the camera's frame, read together inside one read a Disconnect waits for (m5 §18.6 D25, #617).

        ``_turret_reading`` without the light and with the frame: ``(None, (), None)`` with the stand
        closed. The frame is ``Camera.image_shape()`` **now**, as ``(height, width)`` of ints,
        never a tick's copy (FM-177, FM-151): ``None`` for no camera, a read that raised (one
        WARNING with the error's class and one line, nothing kept: FM-98) or a side under 1, and
        then the page adds nothing and refuses nothing about the frame (unknown beats guessed).
        Nothing here moves or turns anything (FM-14, FM-88): a read is not a move.
        """
        with self.reading() as microscope:
            if microscope is None:
                return None, (), None
            return (
                _objective_in_place(microscope),
                self._labels_of(microscope),
                self._frame_in_place(microscope),
            )

    @staticmethod
    def _frame_in_place(microscope: Microscope) -> tuple[int, int] | None:
        """The camera's frame as ``(height, width)`` px now, or ``None``: no camera, a read that raised, or a side under 1 (m5 §18.6 D25)."""
        camera = microscope.get(Camera)
        if camera is None:
            return None
        try:
            height, width = (int(side) for side in camera.image_shape())
        except Exception as exc:
            log.warning(
                "camera: its frame could not be read before a scan plan: %s: %s",
                type(exc).__name__,
                _one_line(exc),
            )
            return None
        if height < 1 or width < 1:
            return None
        return height, width

    @staticmethod
    def _light_in_place(microscope: Microscope) -> bool | None:
        """Whether the light reads on now as ``calibrate_wait`` takes it, or ``None``: no light source, no switch smc knows, a read that raised, or a light that reads off while the core's auto-shutter opens it for the exposure (m5 §18.6 D20).

        The last is ``calibration_light``'s: on the Ti2-E the lamp is the core's shutter and
        auto-shutter is on, so it reads closed at rest and open for the camera's own snap, and a
        refusal would be false (found by the review of #557).
        """
        light = microscope.get(LightSource)
        if light is None:
            return None
        try:
            on = light.is_on()
        except Exception as exc:
            log.warning(
                "light: its state could not be read before a calibration: %s: %s",
                type(exc).__name__,
                _one_line(exc),
            )
            return None
        return calibration_light(
            on, StandSession._auto_shutter_of(microscope) if on is False else None
        )

    @staticmethod
    def _auto_shutter_of(microscope: Microscope) -> bool | None:
        """Whether the core opens the shutter around each exposure, or ``None``: no shutter, or a read that raised (nothing is kept)."""
        shutter = microscope.get(Shutter)
        if shutter is None:
            return None
        try:
            return shutter.auto_shutter()
        except Exception as exc:
            log.warning(
                "shutter: its auto-shutter could not be read: %s: %s",
                type(exc).__name__,
                _one_line(exc),
            )
            return None

    def registry(self) -> Registry:
        """The plugins, found once: a registration changes only with an install (FM-112)."""
        if self._registry_found is None:
            self._registry_found = discover(self._entry_points)
        return self._registry_found

    def offline_tools(self) -> frozenset[str]:
        """The names of the plugins that never drive the stand: those whose class says ``offline = True`` (m5 §30.15 D104).

        Read with ``getattr`` as the CLI reads it (``offline`` is no member of the ``Plugin``
        protocol) and kept with the registry, which is found once. The tool says *the stand
        does not move* only of an activity in this set: a plugin that does not declare it is
        never said to be still, so a third party's tool that moves the stand is not claimed
        to leave it (FM-155).
        """
        if self._offline_found is None:
            self._offline_found = frozenset(
                name
                for name, entry in self.registry().plugins.items()
                if getattr(entry.plugin, "offline", False) is True
            )
        return self._offline_found

    def document(self) -> tuple[RunDocument, str | None]:
        """The run document as it is now, or a new one and why the file could not be read.

        A read that succeeds files its marks for ``marks`` (``_file_marks``). A registration
        judged wrong whose record could not be written is answered as judged, in place of the
        file's record of the same attempt (timelapse §4.5.5 D92). It takes no lock:
        ``_write_marks`` calls it with ``_lock`` held.
        """
        # Before the file is read: read after it, a write that ended in between would leave
        # the record of before with nothing to answer in its place.
        judged = self._unwritten
        path = self._run_doc
        try:
            status = path.stat()
        except OSError:
            status = None
        try:
            doc = RunDocument.load_or_new(path)
        except RunDocumentError as exc:
            # The text, never the error: a kept error keeps its traceback (FM-98).
            return RunDocument.new(), str(exc)
        if status is not None:
            self._file_marks(path, (status.st_mtime_ns, status.st_size), doc.marks)
        if judged is not None:
            held = doc.stages.get(judged.plugin)
            if held is not None and held.attempt == judged.attempt:
                stages = {**doc.stages, judged.plugin: judged}
                doc = doc.model_copy(update={"stages": stages})
        return doc, None

    def _file_marks(
        self, path: Path, stamp: tuple[int, int], marks: tuple[Mark, ...]
    ) -> None:
        """Keep ``marks``, read from ``path`` after its ``stat`` gave ``stamp``, for ``marks()`` (FM-145).

        The ``stat`` comes before the read, so the marks are at least as new as their stamp: a
        write between the two gives the next ``stat`` another stamp, and ``marks()`` reads
        again. No lock: ``document`` is called with ``_lock`` held (``_write_marks``), and
        the one assignment is atomic; a filing that loses a race to a newer one is undone
        the same way, by the next ``stat``.
        """
        if self._run_doc == path:
            self._marks_read = (path, stamp, marks)

    def unusable(
        self, doc: RunDocument, slot: str, reader: str | None = None
    ) -> str | None:
        """``RunDocument.unusable`` of ``slot`` for this stand's profile and dry run: why it cannot be read, or ``None``."""
        # `reader` only for a tool's own reads: the page's map and checklist judge
        # the latest provider of all, as every consumer reads it (m3 §24 D8).
        return doc.unusable(
            slot,
            profile=self._profile.microscope.name,
            dry_run=self._dry_run,
            reader=reader,
        )

    def slot(
        self, doc: RunDocument, slot: str, model: type[Any], problems: list[str]
    ) -> Any | None:
        """The result of a usable ``slot`` as ``model``; ``None`` and a problem when it refuses."""
        if self.unusable(doc, slot) is not None:
            return None
        provider = doc.provider(slot)
        if provider is None:  # unreachable once the slot is usable
            return None
        try:
            return model.model_validate(provider.result)
        except ValidationError as exc:
            problem = _first_problem(exc)
        problems.append(f"{slot}: result does not validate: {problem}")
        return None

    def checklist(self, doc: RunDocument) -> tuple[CheckItem, ...]:
        """M3's slots in their order, then every other slot a record of the document provides.

        A third-party plugin's stage shows without a line in ``_CHECKLIST``: the
        extra slots are optional (no workflow of ours needs them) and by name.
        """
        named = {slot for slot, _optional in _CHECKLIST}
        extra = sorted({r.provides for r in doc.stages.values()} - named)
        items: list[CheckItem] = []
        for slot, optional in (*_CHECKLIST, *((slot, True) for slot in extra)):
            if doc.provider(slot) is None:
                items.append(CheckItem(slot, optional, "not run", None))
                continue
            reason = self.unusable(doc, slot)
            if reason is None:
                items.append(CheckItem(slot, optional, "ok", None))
            else:
                items.append(CheckItem(slot, optional, "unusable", reason))
        return tuple(items)
