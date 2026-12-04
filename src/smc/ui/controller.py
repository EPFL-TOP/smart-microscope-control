"""What the plate page shows and does, with no Panel in sight (m3 §15, ADR-0006).

The page is a view over plugins and capabilities, so everything it decides is
here and testable on the demo devices: which well a click lands on, what a stage
of the workflow can run now and why not, what a stop did. ``plate_page.py`` only
turns these values into widgets.

The page runs a plugin exactly as ``smc run`` does (``load``, ``parse_params``,
``check_ready``, ``run_plugin``), in one daemon worker thread, so every button
has its command-line equivalent. Three rules shape the code:

* **The stop path takes no lock** (FM-70). ``stop()`` reads one attribute, sets
  an event and calls ``Microscope.stop()``; the lock guards the few attributes a
  worker and a status poll both write and is never held across a device call.
* **No exception is kept** (FM-98). A run's failure becomes one line of text in
  ``outcome`` before the worker ends, so no traceback keeps the facade, and so
  the core, alive after the page is closed.
* **A view's life is not the work's.** The controller belongs to the server: a
  closed or reloaded browser tab never stops a scan; only STOP, the end of the
  server (``close()``) and the plugin's own end do.
"""

from __future__ import annotations

import json
import logging
import queue
import struct
import threading
import time
import weakref
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from importlib.metadata import EntryPoint
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, TypeVar, cast

import numpy as np
import numpy.typing as npt
import tifffile
import useq
from pydantic import BaseModel, ValidationError

from smc import drive
from smc.drive import DriveResult
from smc.hardware.capabilities import (
    Autofocus,
    Camera,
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
    ProfileError,
    StopRefusedError,
)
from smc.hardware.microscope import autofocus_known, describe_autofocus
from smc.hardware.profile import Profile, SafetySection
from smc.hardware.roles import Role
from smc.hardware.safety import Safety
from smc.plugins import (
    ParamsError,
    PluginEntry,
    PluginError,
    PluginParams,
    PluginRunError,
    Progress,
    Registry,
    check_ready,
    check_run_doc,
    describe_params,
    discover,
    load,
    parse_params,
    run_plugin,
)
from smc.plugins.api import ShownFrame
from smc.plugins.camera_calibration.plugin import (
    calibration_dated,
    measured_of_a_reuse,
)
from smc.plugins.cells.live import LiveCells, LiveSnapshot
from smc.plugins.cells.plugin import CellsParams
from smc.plugins.frames import stage_side_of_image_side
from smc.plugins.geometry import Matrix2
from smc.plugins.objective_offsets.algorithm import MAX_TARGETS
from smc.plugins.objective_offsets.profile_offsets import (
    OffsetsPlan,
    OffsetsWriteError,
    plan_offsets,
)
from smc.plugins.objective_offsets.profile_offsets import (
    write_offsets as write_offsets_block,
)
from smc.plugins.objectives import turn_ceiling
from smc.plugins.presets import (
    NOT_IN_PARAMS,
    Preset,
    PresetCheck,
    PresetError,
    PresetFile,
    check_name,
    check_preset,
    list_presets,
    registered_plate,
)
from smc.plugins.presets import load_preset as read_preset
from smc.plugins.presets import save_preset as write_preset
from smc.plugins.runner import reachable_checkpoint
from smc.plugins.scan_plan.plugin import ScanPlanParams
from smc.plugins.scan_plan.wells import parse_wells
from smc.plugins.slots import (
    IMAGE_SIDES,
    CameraCalibration,
    Cell,
    CellsResult,
    DensityResult,
    ImageSide,
    ObjectiveOffsetsResult,
    PlateResult,
    RouteResult,
    ScanPlanResult,
    ScanResult,
    WallSide,
    WallTouch,
    WellGeometry,
    WellRef,
    holder_estimate,
    load_cells,
    load_frame,
    normalise_well,
    well_geometry,
)
from smc.plugins.slots.plate import (
    ORIENTATION_DEG,
    PlateOrientation,
    turned_well,
)
from smc.recipes import (
    PLATE_TO_NIS,
    Ask,
    Connect,
    GoTo,
    Position,
    Recipe,
    RecipeEnd,
    RecipeFacts,
    Run,
    Step,
    Turn,
    action_name,
    merge_pairs,
    next_position,
    pending_ask,
    timeline_summary,
)
from smc.run import (
    RecipeEvent,
    RecipeTimeline,
    RunDocument,
    RunDocumentError,
    StageRecord,
    StageStatus,
    append_recipe_event,
)
from smc.run.document import RecipeEventKind
from smc.run.files import (
    AtomicWriteError,
    retry_on_permission_error,
    write_atomically,
)
from smc.selection import SelectionError, registry
from smc.ui.frames import Box, Frame
from smc.ui.guide import (
    ASSUMED_LINE_CHARS,
    CALIBRATE_NAMES_NONE,
    CALIBRATE_NO_OFFER,
    CALIBRATE_NOT_KNOWN,
    CALIBRATE_REUSE_ROUTED,
    CALIBRATIONS_FOLDER,
    CAPTURE_WELLS,
    COUNT_CELLS_DRY,
    COUNT_CELLS_UNPARSED,
    DRY_RUN_NO_FRAME,
    GOTO_ESTIMATED,
    GOTO_REFUSED_DURING_LIVE,
    GOTO_UNPLACED,
    GOTO_WALL_NEEDS_REGISTRATION,
    MAP_FIELDS_UP_TO,
    MAX_POSITIONS,
    MEASURE_NOT_IN_A_DRY_RUN,
    NO_CALIBRATION_FOR_SIDES,
    NOT_CONNECTED,
    OFFSETS_DRY_RUN,
    OFFSETS_NO_DOCUMENT,
    OFFSETS_NO_FILE,
    OFFSETS_NOTHING_ARMED,
    OFFSETS_PLAN_CHANGED,
    OFFSETS_RESTART_FIRST,
    OFFSETS_TOO_MANY,
    OFFSETS_TURRET_UNREAD,
    PLAN_CALIBRATION_NONE_MADE,
    PLATE_NOT_CHOSEN,
    RECIPE_DRY_RUN_END,
    RUN_ALL_LABEL,
    RUN_THE_RECIPE,
    SCAN_CHECKPOINT_KEPT,
    SCAN_HALTED,
    SELECT_WELLS,
    SELECTION_KEPT_ITS_NAMES,
    STAND_HALTED,
    WALLS_DRY_RUN,
    WALLS_NEED_CALIBRATION,
    CalibrationNote,
    CalibrationNumbers,
    GotoAnswer,
    KeptMap,
    NextStep,
    a1_corner,
    busy_note,
    calibrate_changed,
    calibrate_measured_other,
    calibrate_position_unknown,
    calibrate_wait,
    calibration_at_its_position,
    calibration_denied,
    calibration_failed,
    calibration_file,
    calibration_goes_to_a_document,
    calibration_light,
    calibration_paths,
    centres_reach_note,
    checkpoint_note,
    command_line,
    error_words,
    focus_map_file,
    local_time,
    next_slot,
    offsets_card_lines,
    offsets_changed,
    offsets_in_two_documents,
    offsets_is_the_plates,
    offsets_no_objective,
    offsets_not_on_turret,
    offsets_plate_refusal,
    page_words,
    plan_calibration_frame,
    plan_calibration_missing,
    plan_calibration_other_objective,
    plan_calibration_used,
    register_objective_refusal,
    replace_note,
    scan_plan_card_lines,
    side_words,
    stop_refused_text,
    suggested_centres,
    tool_title,
    turret_position,
    usual_orientation,
    walls_card_lines,
    walls_centres_problem,
    walls_square_wells,
)
from smc.ui.plate_drawing import (
    MAP_CELLS_UP_TO,
    FieldShape,
    MapCell,
    MapFlips,
    field_shape,
    operator_flips,
    thin_cells,
)
from smc.ui.scan_drawing import cell_boxes
from smc.ui.selection import AlgorithmChoice

if TYPE_CHECKING:
    from types import TracebackType

    from smc.hardware.microscope import Microscope
    from smc.hardware.profile import HolderSection

__all__ = [
    "CALIBRATE_FIELDS",
    "FIELD_SCAN_CHANGED",
    "JOG_WALL_MARGIN_UM",
    "KEY_PARAMS",
    "LIVE_FINISH_TIMEOUT_S",
    "LIVE_PERIOD_S",
    "MORE_STAGE",
    "NOT_CONNECTED",
    "PAGE_PARAMS",
    "STAGES",
    "CalibrationRead",
    "ChainEnd",
    "ChainStatus",
    "CheckItem",
    "FieldFrame",
    "HeldCalibration",
    "ImagedFrame",
    "LiveCount",
    "LoadedPreset",
    "MapCells",
    "OffsetsOffer",
    "OffsetsPlanView",
    "OffsetsStep",
    "PageServerError",
    "PageStatus",
    "PlanCalibration",
    "PlanLayer",
    "PlatePage",
    "PlateView",
    "RecipeLine",
    "ResultCard",
    "RouteStop",
    "RunClock",
    "ScanEnd",
    "ScanSummary",
    "ToolView",
    "WellView",
    "jog_crossing",
    "plan_calibration",
    "stand_calibration",
]

log = logging.getLogger("smc.ui")

#: The fields of the ``camera-calibration`` form that a click into an objective's own document sends
#: (m5 §18.6 D13, D19): the step and the settle, so that a stand that needs a settle has it. The
#: form's advanced ``from_run_doc`` is never sent there, and the controller drops every other pair.
CALIBRATE_FIELDS = ("step_um", "settle_ms")

#: The tools of the workflow in the order the page shows them, grouped by stage.
#: Every other registered plugin is on the page too, under ``MORE_STAGE``, by name
#: (m5 §2.3): a plugin nobody listed here is usable all the same.
STAGES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "Set up",
        (
            "camera-calibration",
            "plate-registration",
            "plate-walls",
            "plate-finding",
            "timing",
        ),
    ),
    ("Choose", ("scan-plan",)),
    ("Acquire", ("scan",)),
    ("Find", ("cells", "density", "route")),
    ("Report", ("report", "nis-export")),
)

#: The stage of a tool that ``STAGES`` does not name: the literal name the page shows.
MORE_STAGE = "More"

#: The parameters worth a field of their own, in the order the page shows them;
#: every other parameter is under the tool's *Advanced* fold, except a required one,
#: which is never folded.
KEY_PARAMS: dict[str, tuple[str, ...]] = {
    "camera-calibration": ("step_um",),
    "scan-plan": ("objective", "overlap", "coverage"),
    "scan": ("autofocus",),
    "cells": ("detector", "score_threshold"),  # detector: #260
    "route": ("labels", "fields_per_well"),
}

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

#: ``objective-offsets``' refusal of spreads names every well of every target (about 230
#: characters a target: five targets and six wells come to about 1 400), and its end says
#: which target to measure again: a cut at ``_CARD_TEXT_CHARS`` would clip it (m5 §18.2 D6).
_OFFSETS_ERROR_CHARS = 2000

#: The strip says a finished run's first assumption, cut here: a pointer to the card, which
#: holds every line at ``_CARD_TEXT_CHARS`` (m5 §8.8.2).
_STRIP_ASSUMED_CHARS = ASSUMED_LINE_CHARS

#: Two reference centres are the same when they differ by at most this: a JSON dump
#: rounds, and a capture made by hand is never within a hundredth of a micrometre of the
#: sample's (m5 §8.8.4).
_SAME_REF_UM = 0.01

#: The keys of a ``done`` result that name a file or a folder the tool wrote: ``scan``'s
#: ``folder`` and the ``file`` of ``cells``, ``report`` and ``nis-export``. A third party
#: that follows the convention is shown the same way (m5 §8.4).
_FILE_KEYS = ("file", "folder")

#: A card's time when its record's date cannot be put in UTC: unknown, never a guess.
_UNKNOWN_TIME = "????-??-?? ??:??:??"

#: How long ``close`` waits for a stopped run to end, in seconds.
_CLOSE_WAIT_S = 10.0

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

#: A live view takes a frame at most once in this many seconds: the cap is a period,
#: so a camera slower than 10 frames a second runs at its own rate (m5 §5.1).
LIVE_PERIOD_S = 0.1

#: How long a counting scan waits, after the scan's stage, for the frames still waiting to
#: be detected (m5 §27.2 D3), **chosen**: the backlog holds at most 64 Prime 95B frames, 54 s
#: on the Ti2-E's CPU (§27.1), and the bound also covers a served call held longer than its
#: own timeout until #711 gives it a deadline. A frame it cuts off is detected by ``cells``,
#: so it costs no cell. A module attribute read at each call, so that a test sets its own.
LIVE_FINISH_TIMEOUT_S = 120.0

#: What ``stop`` says when the stand took the stop: the one wording that may be told
#: as "stopped" (FM-117).
_STOP_ACCEPTED = f"stopped: {STAND_HALTED}"


#: Wells built for a plate are kept (339 ms for 1536 of them); a registration
#: changes the key rarely, so a handful is plenty.
_GEOMETRY_KEPT = 4

#: How far inside one well a jog must start and end for PFS to stay on, in µm.
#: Chosen (m5 §6.6 D1): the holder's estimate can be a few hundred µm off, and the
#: map draws a registered plate at its registration's positions, not shifted to the
#: objective in use; a jog that ends this close to a wall switches PFS off a step early.
JOG_WALL_MARGIN_UM = 500.0

_Capture = TypeVar("_Capture", WellRef, WallTouch)

#: "No ``view()`` has read the run document yet": not an attempt, and not ``None`` (no provider).
_UNSEEN = object()


#: The providers of ``plate`` whose ``plate`` parameter is the plate on the stage. Another
#: provider's parameter of that name means something else (``plate-finding``'s sizes its
#: survey), so what it holds is read from its result only (``_plate_named_by``).
_PLATE_PARAM_PLUGINS = ("plate-registration", "plate-walls")


def _needs_plate(plugin: str) -> bool:
    """Whether the page fills ``plugin``'s ``plate`` itself, so that it needs a plate the operator chose (m5 §11.3).

    Read from ``PAGE_PARAMS``, so that a tool the page learns to fill the plate for
    (``plate-walls``, #346) is gated by naming ``plate`` there, with no further code.
    """
    return "plate" in PAGE_PARAMS.get(plugin, ())


def _turned_name(plate: str, well: str) -> str:
    """``turned_well``, or ``well`` as it was when it is not on ``plate``.

    A capture read back from the run document is validated as a model and not as a
    well of the plate: one that names no well of it has no place to turn to, and
    a rename must not fail the turn that the run document already holds.
    """
    try:
        return turned_well(plate, well)
    except ValueError:
        return well


def _image_side(side: str, extra: tuple[str, ...] = ()) -> ImageSide:
    """``side`` as a side of the image, or a ``ValueError`` that lists the words the caller takes.

    ``extra`` are the other words the caller accepts and has already handled (the
    drive's ``centre``): they only shape the message. Looping over the sides, and not
    asking ``side in IMAGE_SIDES``, is what narrows the type for mypy.
    """
    for known in IMAGE_SIDES:
        if side == known:
            return known
    raise ValueError(
        f"side must be one of {', '.join((*extra, *IMAGE_SIDES))}, got {side!r}"
    )


class PageServerError(RuntimeError):
    """The page's server ended without the operator stopping it."""


@dataclass(frozen=True, slots=True)
class WellView:
    """One well as the map draws it, in stage µm; ``None`` is unknown, never zero."""

    well: str
    center_um: tuple[float, float]
    size_um: tuple[float, float]
    circular: bool
    rotation_deg: float
    selected: bool
    counts: dict[str, int] | None
    per_mm2: dict[str, float] | None


@dataclass(frozen=True, slots=True)
class RouteStop:
    """One stop of the route, in stage µm, with what the selector said of it.

    ``name``, ``score`` and ``measures`` are the record's own (algorithms §5.2): the map's
    hover says them (m5 §21, D10). ``score`` is ``None`` when the selector gave none, and a
    score of ``0.0`` is a score; ``measures`` are sorted by key. All three have defaults so that
    a stop built by position stays valid.
    """

    order: int
    well: str
    x_um: float
    y_um: float
    name: str = ""
    score: float | None = None
    measures: tuple[tuple[str, float], ...] = ()


@dataclass(frozen=True, slots=True)
class CheckItem:
    """One slot of the run document: ``reason`` is ``RunDocument.unusable``'s words for it."""

    slot: str
    optional: bool
    state: Literal["ok", "not run", "unusable"]
    reason: str | None


@dataclass(frozen=True, slots=True)
class ResultCard:
    """What a tool's last record says, as lines of text: never markup (FM-139).

    ``lines`` are the result's values and are empty unless the record ended
    ``done``: a stopped or failed record's values are not a result (FM-154).
    ``assumed`` are the result's own ``assumed`` lines, under the same rule.
    ``stale`` marks a ``done`` record that read an input produced again since.
    ``files`` are ``<key>: <path>`` for each file the result names, under the same
    rule as ``lines``: where the result is, so that the operator can open it.
    Every text is bounded, whatever the record holds: the card is a summary.
    ``when_local`` is ``when_utc``'s time in the PC's zone to the minute (``guide.local_time``),
    which the guided screens say; the expert view's cards keep ``when_utc`` (m5 §17.12 D20).
    ``""`` for a card built without it.
    """

    plugin: str
    status: str
    when_utc: str
    profile: str
    dry_run: bool
    lines: tuple[str, ...]
    assumed: tuple[str, ...]
    error: str | None
    stale: bool = False
    files: tuple[str, ...] = ()
    when_local: str = ""


@dataclass(frozen=True, slots=True)
class PlanLayer:
    """The usable scan plan as the map draws it, in stage µm (m5 §14.1).

    ``count`` is every field of the plan, drawn or not, and ``wells`` the number of
    wells it visits: the title and the card quote them. ``fov_um`` is the footprint's
    bounding box in stage axes, the width and height of the rectangle drawn at each
    field. ``fields`` are the ``(x_um, y_um)`` centres in visiting order, or ``()``
    past ``MAP_FIELDS_UP_TO``: a first part of a large plan would pass for all of it.

    The Wells and Scan screens (m5 §17.10.2) read five more, each defaulted: ``well_names``
    are the plan's wells in visiting order (the title names them in plate order), ``objective``
    the objective the plan was made for and ``estimate_s`` its estimate, ``None`` when no
    timing was measured: an unknown, never a zero (FM-170). ``estimate_without_autofocus_s``
    is the same time with the autofocus not used (m3 §7.4), ``None`` for a plan written
    before it existed: the Wells screen's *Time* line follows the ``autofocus`` field with
    the two figures. ``imaged`` are the ``(x_um, y_um)``
    of the plan's fields the usable ``scan`` of this plan holds a frame for, ``()`` while
    there is none, for a dry run, and past ``MAP_FIELDS_UP_TO`` as ``fields`` are.

    The map draws each field as its camera's frame (m5 §24.5, D13): ``field_shape`` is the
    plan's camera, and ``frame_shape`` the usable scan's (FM-124: the frames were taken with
    the scan's camera, not the plan's copy of it), each ``None`` when the matrix gives no
    rectangle. ``frames`` are the usable scan's frames at their readbacks with their index,
    ``()`` while there is none, when the plan is not drawn, and past ``MAP_FIELDS_UP_TO``
    frames (FM-140).
    """

    count: int
    wells: int
    fov_um: tuple[float, float]
    fields: tuple[tuple[float, float], ...]
    well_names: tuple[str, ...] = ()
    objective: str | None = None
    estimate_s: float | None = None
    estimate_without_autofocus_s: float | None = None
    imaged: tuple[tuple[float, float], ...] = ()
    field_shape: FieldShape | None = None
    frames: tuple[ImagedFrame, ...] = ()
    frame_shape: FieldShape | None = None


@dataclass(frozen=True, slots=True)
class ImagedFrame:
    """A frame of the usable scan as the map draws it (m5 §24.5): where it was taken and which it is.

    ``index`` is the frame's place in ``ScanResult.frames``, as ``Cell.frame`` is; ``x_um``
    and ``y_um`` are the stage's readback, where the frame was taken, not the plan's target.
    """

    index: int
    well: str
    name: str
    x_um: float
    y_um: float


@dataclass(frozen=True, slots=True)
class FieldFrame:
    """A scanned field's frame read back from the run folder, for the image view (m5 §24.5 D11).

    ``image`` is the file's pixels, ``None`` with a ``problem`` (why it is not shown, never
    an exception); ``pixel_size_um`` is the scan's; ``boxes`` are its cells', and ``title``
    names the field and says what the cells record gave.
    """

    image: npt.NDArray[Any] | None
    pixel_size_um: float
    title: str
    boxes: tuple[Box, ...] = ()
    problem: str | None = None


#: What a click on a field says when the run document's scan is not the one the map drew
#: (m5 §24.5 D11, FM-177): the frame at that index is another field's, or there is none.
FIELD_SCAN_CHANGED = "the scan has changed since the map was drawn: press Refresh"


def _field_problem(problem: str, title: str) -> FieldFrame:
    """A field's frame that is not shown, and why (D11): no pixels, an unknown pixel size."""
    return FieldFrame(image=None, pixel_size_um=0.0, title=title, problem=problem)


@dataclass(frozen=True, slots=True)
class ScanSummary:
    """What the usable ``scan`` record holds, for the Scan screen's result line (m5 §17.10.2).

    ``frames`` and ``failed`` are the counts of the record's own lists: a field that failed
    has no frame, and a dry run takes none (``dry_run``), which is not a scan that failed.
    """

    frames: int
    failed: int
    dry_run: bool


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


#: How the map's plate was placed (m5 §15 D3): *registered* by a tool that measured it,
#: *seed* by one well the operator gave, *estimated* from the stand's holder, or
#: *unplaced* when the stand says nothing and A1 is drawn at the stage's origin.
PoseKind = Literal["registered", "seed", "estimated", "unplaced"]


@dataclass(frozen=True, slots=True)
class MapPose:
    """Where the map draws the plate and on what that rests: what the title and the label say.

    A name read off an estimate is trusted, so the pose travels with the wells and
    never apart from them (m5 §15, FM-217). ``holder_centre_um`` is the stand's
    ``[holder] plate_centre_xy_um`` and is set for ``estimated`` only; ``seed_well``
    is the one reference well of a ``seed`` (``""`` when the slot has none).
    ``orientation`` is the registered plate's, or the one the operator declared for
    the estimate (m5 §16 D4), and ``a1_corner`` the corner A1 is at in the words of
    ``guide.a1_corner`` (``""``: nothing to say, as on an *unplaced* map). ``facing`` is
    true when the map is drawn as the operator faces the plate (``operator_flips`` found
    flips, none included: the demo's), where the estimate's title says A1's corner in the
    stand's words and not the map's own (m5 §26 D5).
    """

    kind: PoseKind
    holder_centre_um: tuple[float, float] | None = None
    seed_well: str = ""
    orientation: PlateOrientation = "not-turned"
    a1_corner: str = ""
    facing: bool = False


@dataclass(frozen=True, slots=True)
class SideLabel:
    """A side of the stand as the map labels it, in stage µm (m5 §16 D8): plain text (FM-139).

    ``angle_deg`` is the text's turn, counter-clockwise: the labels at the left and the right of
    the wells are turned 90° along the plate's sides, so that a long side such as ``operator's
    left`` fits the frame's margin (m5 §17.12 D16); the others read as text does.
    """

    text: str
    x_um: float
    y_um: float
    angle_deg: float = 0.0


@dataclass(frozen=True, slots=True)
class OffsetsOffer:
    """The offsets block is offered: the plate was registered from its walls, with this objective (m5 §18.2 D2).

    ``plate_objective`` is the objective the plate's centres were measured with, and the one
    every other objective's offset is measured from in this run. Nothing else is in it: the
    turret's other labels are read from the stand when the block is drawn.
    """

    plate_objective: str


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
class HeldCalibration:
    """A calibration document the page holds, for one turret position (m5 §18.6 D15).

    ``position`` is the turret position (1 to ``MAX_POSITIONS``) whose file
    ``calibrations/position-<n>.json`` this is, and ``read`` what the document says: the
    page's own path to it, its objective and date, or why it cannot be used (for a record that
    ended ``failed`` the tool's own words).
    """

    position: int
    read: CalibrationRead


@dataclass(frozen=True, slots=True)
class OffsetsStep:
    """What the block's *Measure the offsets* would run, and what it waits for (m5 §18.3).

    ``reads`` has one entry for each typed path (at most ``MAX_TARGETS``) and ``targets`` are
    the objectives of those documents, in line order: the objectives the turret would turn to.
    ``wait`` is the first reason there is nothing to run (the stand, the plate, a document, a
    refusal of the page's own); with one, ``pairs`` is empty, else it is the ``targets`` and
    ``calibrations`` pairs of ``smc run objective-offsets``, JSON so that a Windows path's
    backslashes are doubled by the encoder and not by the operator.
    """

    pairs: tuple[str, ...]
    targets: tuple[str, ...]
    reads: tuple[CalibrationRead, ...]
    wait: str | None


@dataclass(frozen=True, slots=True)
class OffsetsPlanView:
    """What writing the offsets would put into the profile, as the block draws it (m5 §18.3, D7).

    ``file`` is the profile's file name (``""`` for a profile with no file), ``lines`` the
    preview of ``plan_offsets``, as they are, with the old values in them; ``problem`` is why
    there is nothing to write (the library's words, or the page's) and then ``lines`` is
    empty; ``written`` says the usable result is the one this page wrote into this file.
    Everything empty and no problem: there is no usable result to preview.
    """

    file: str
    lines: tuple[str, ...]
    problem: str | None
    written: bool


@dataclass(frozen=True, slots=True)
class PlateView:
    """A snapshot of what the run document says, as the page needs it (a pure read).

    ``nominal`` is true when the wells are not a registered plate's: those of the plate
    type with no rotation, A1 at the stage's origin (``pose.kind`` *unplaced*) or placed
    from the stand's holder (*estimated*, m5 §15). A drive click on an *estimated* map
    drives ``goto-well`` to the holder's estimate of the well's centre, and its record
    says so; on an *unplaced* map it is refused (m3 §5.5 D6). ``pose`` says which of the
    four the map is drawn in. ``blocked`` maps a registered
    tool to why it cannot run now: what it reads, what the stand lacks, or a
    stopped or failed run's checkpoint that ``smc run --resume`` could continue
    (``run()`` refuses to start such a stage afresh). ``problems`` are what
    ``view()`` could not read and did not hide. ``cards`` has one card for each
    tool that has a record in the run document, and none for the others.
    ``next_step`` is the tool the run document needs next and the values to run it
    with (m5 §8.3), built here from this read and never by the tick. ``replaces``
    maps each tool that provides the ``plate`` slot to what a Run of it would replace,
    while that slot is usable (m5 §11.4); a tool never refused for it, and no other
    slot has one. ``camera_matrix`` is the matrix of the latest usable
    ``camera-calibration`` (whatever its objective: rotation and mirror belong to the
    optical path), ``None`` when there is none or its result does not validate; the
    page says from it what each side of the image is and what the arrows do to it
    (m5 §13). ``plan`` is the fields of the usable ``scan-plan`` and the same
    rule as the density: ``None`` when the slot is stale, of another profile, a dry
    run on a page that is not one, does not validate or has a field of view that is
    not positive (m5 §14.1). ``orientation`` is ``PlatePage.orientation`` as this read
    found it, what the *Plate lies* select shows (m5 §16 D2); ``sides`` are the stand's
    sides around the wells, empty when the profile does not say them (§16 D8).
    ``camera_calibration`` is the objective and the time of the same usable
    ``camera-calibration`` as ``camera_matrix``, for the Stand screen's "known" block
    (m5 §17.4.1); ``registered`` is the usable ``plate`` slot when it names the page's
    plate, the Plate screen's result line (§17.4.2): ``None`` when there is none, it
    names another plate, or its result does not validate (the problem is in ``problems``).
    ``registered_by`` is the tool that wrote that result (``plate-registration``,
    ``plate-walls``...), so that the Plate screen shows the ``assumed`` lines of that tool's
    card and not an older tool's; ``None`` exactly when ``registered`` is. ``scanned`` is what
    the usable ``scan`` holds, for the Scan screen's result line (m5 §17.10.2): ``None`` when
    there is none (stale, made on another profile, or one that does not validate: its
    problem is in ``problems``) or when it did not end ``done``. ``register_refusal`` is why
    *Register the plate* would be refused for the objectives of the page's captures (m5
    §17.12 D13), the text ``run`` gives as its outcome, drawn before the click; ``None`` when
    it would not, and while no centre is captured. ``frame_wells`` are the wells of the latest
    scan plan the run document holds, **usable or not**: the map frames them on the Wells, Scan
    and Results screens (m5 §17.12 D16), and an out-of-date plan is still the wells the
    operator laid out. ``()`` when there is none or it does not validate. ``scan_end`` is how
    the latest ``scan`` record ended when it is ``stopped`` or ``failed`` (m5 §17.12 D17):
    the Scan screen says it and, with a reachable checkpoint, offers *Continue the scan* and
    *Start again*; ``None`` for no record, one that goes or one that ended ``done``.
    ``offsets`` is the offsets block's offer (m5 §18.2 D2): the usable ``plate`` slot is the
    page's plate, was registered from images (``walls``) and records the objective it was
    registered with; ``None`` otherwise, and the block is hidden. ``checkpoint_notes`` maps each
    registered tool whose single run would put a stopped or failed stage's reachable checkpoint
    out of date to the note that says so (m5 §17.12.11 D30): the page draws it under *Lay out
    the fields* and under the expert view's *Run* of that tool. The run is not refused (FM-236);
    the map is empty when no stage holds a checkpoint ``--resume`` can continue.
    ``calibrations`` are the camera-calibration documents the page holds, one per turret
    position at most (m5 §18.6 D15): read here, beside the run document, and only when the
    block is offered; ``()`` otherwise, and a tick never reads them (FM-145).
    ``calibrations_denied`` is one line about the folder when the page could not look into it
    (``None`` otherwise, and with no offer, m5 §18.6 D22): no position is listed for it, and the
    block lists no objective as having no calibration while it is set.
    ``calibration_failed`` is the tool's own words of the run document's latest
    ``camera-calibration`` record when it ended ``failed`` with an error (m5 §22.2 D2, D3), read
    from the document ``view()`` holds and never from the stand (FM-145): the Stand screen's
    *Calibrate the camera* writes into that document when the click is not routed, and the
    strip's outcome is gone at the next activity. ``None`` for no record, one that did not fail
    and one with no error; a calibration of that document that ends ``done`` takes it away.
    ``facing`` is how the map is drawn so as to face the operator (``operator_flips`` of the
    profile's ``[holder] back`` and ``right``, m5 §26 D2): the axes it draws backwards, none
    included; ``None`` is the stage's axes, because the profile names no side or names them
    on the other axes. Every tab draws the same flips from it (FM-151).
    """

    plate: str
    nominal: bool
    wells: tuple[WellView, ...]
    labels: tuple[str, ...]
    route: tuple[RouteStop, ...]
    checklist: tuple[CheckItem, ...]
    blocked: dict[str, str]
    problems: tuple[str, ...]
    cards: dict[str, ResultCard]
    next_step: NextStep | None = None
    replaces: Mapping[str, str] = field(default_factory=dict)
    camera_matrix: Matrix2 | None = None
    plan: PlanLayer | None = None
    pose: MapPose = field(default_factory=lambda: MapPose("unplaced"))
    orientation: PlateOrientation = "not-turned"
    sides: tuple[SideLabel, ...] = ()
    camera_calibration: CalibrationNote | None = None
    registered: PlateResult | None = None
    registered_by: str | None = None
    scanned: ScanSummary | None = None
    register_refusal: str | None = None
    frame_wells: tuple[str, ...] = ()
    scan_end: ScanEnd | None = None
    offsets: OffsetsOffer | None = None
    checkpoint_notes: Mapping[str, str] = field(default_factory=dict)
    calibrations: tuple[HeldCalibration, ...] = ()
    calibrations_denied: str | None = None
    calibration_failed: str | None = None
    facing: MapFlips | None = None


@dataclass(frozen=True, slots=True)
class ToolView:
    """A tool the page can run: its rows are ``describe_params`` rows (name, type, default, notes).

    ``suggested`` are the ``(key, value)`` pairs the profile suggests for the tool
    and ``suggested_why`` its one-line reason: the page starts those fields with
    their value, so a click on the tool's own *Run* sends what the next step shows.
    """

    name: str
    summary: str
    stage: str
    key: tuple[tuple[str, str, str, str], ...]
    advanced: tuple[tuple[str, str, str, str], ...]
    suggested: tuple[tuple[str, str], ...] = ()
    suggested_why: str | None = None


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


class _Handed(NamedTuple):
    """A drive action handed to the live worker, waiting for the next turn of its loop (m5 §6.3).

    ``run`` returns the outcome text and never raises an ``Exception``. ``switch_off``
    is ``True`` for the two switch-offs, ``light off`` and ``autofocus disengage``:
    the one kind of action that is still run when live ends, because the facade
    never refuses it, also halted, and it sends no move (#295).
    """

    name: str
    run: Callable[[], str]
    switch_off: bool


class _Held(NamedTuple):
    """What a look into the calibrations folder found: the documents it read, and the one line for a folder it could not look into (m5 §18.6 D22).

    ``denied`` is ``calibration_denied``'s line when the look met a ``PermissionError`` at any
    position, and ``None`` otherwise; the documents are the positions the look reached.
    """

    documents: tuple[HeldCalibration, ...]
    denied: str | None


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
    copies them into its ``ChainEnd`` (m5 §17.12.11 D32).
    """

    outcome: str
    status: Literal["done", "stopped", "failed"]
    stopped_by_stop: bool = False
    detail: str = ""
    assumed: tuple[str, ...] = ()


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
    edited, when one is dropped.
    """

    __slots__ = ("_listeners",)

    def __init__(self, *listeners: Callable[[ShownFrame], None]) -> None:
        self._listeners: tuple[Callable[[ShownFrame], None], ...] = listeners

    def put(self, shown: ShownFrame) -> None:
        """Hand ``shown`` to every listener still kept; never raises."""
        for listener in self._listeners:
            try:
                listener(shown)
            except Exception as exc:
                self._listeners = tuple(
                    kept for kept in self._listeners if kept is not listener
                )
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
class MapCells:
    """The cells file's cells for the map, thinned (m5 §27.2 D7)."""

    cells: tuple[MapCell, ...]
    every: int
    total: int
    ended_utc: datetime  # the cells record's end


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
class PageStatus:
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
    off only (m5 §20 D1, as amended by the owner's decision on #546). A decision (a note that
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
    process's first *Run the recipe*, and kept after its activity ends.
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
    """One read of the stand: the fields of ``PageStatus`` that come from a device (m3 §15.4 D2).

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

    Every line the page builds from an error goes through here, so the layer's advice to a
    program (``call resume()``) is said once as *press Resume* (``page_words``, FM-254).
    """
    try:
        return page_words(" ".join(str(error).split()))
    except (
        Exception
    ):  # a message that cannot be printed is not worth losing the outcome
        return ""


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
    action started and not ended.
    """

    step: int | None = None
    key: str = ""
    title: str = ""
    open: bool = False
    action: str | None = None


def _step_open(key: str, timeline: RecipeTimeline | None) -> bool:
    """Whether the step's own last event is a ``started`` with no ``ended`` after it (m5 §28.3).

    Then the recipe waited at its ask, or the process ended inside it, and it resumes inside
    the step without a second ``started``.
    """
    if timeline is None:
        return False
    own = [e for e in timeline.events if e.step == key and e.action is None]
    return bool(own) and own[-1].kind == "started"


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


def _then(text: str, last: str | None) -> str:
    """``text``, then ``; <last>`` when there is a last drive action's outcome to keep."""
    return text if last is None else f"{text}; {last}"


def _flat(text: str) -> str:
    """``text`` on one line: its line breaks are spaces."""
    return " ".join(text.splitlines())


def _cut(text: str, limit: int = _CARD_CHARS) -> str:
    """``text`` of at most ``limit`` characters, and a ``…`` when it was longer."""
    return text if len(text) <= limit else text[:limit] + "…"


def _value_line(key: str, value: object) -> str:
    """One ``<key>: <value>`` line of a result card; a list or an object is only counted.

    A value is shown by what it is, never by a ``repr`` that could be as long as the
    result: the card is a summary, and the run document holds the rest.
    """
    label = _cut(_flat(key))
    if isinstance(value, str):
        return f"{label}: {_cut(_flat(value))}"
    if isinstance(value, bool | int) or value is None:
        return f"{label}: {value}"
    if isinstance(value, float):
        return f"{label}: {value:g}"
    if isinstance(value, list):
        return f"{label}: {len(value)} items"
    if isinstance(value, dict):
        return f"{label}: {len(value)} entries"
    return f"{label}: {type(value).__name__}"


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


def _plate_from_images(result: Mapping[str, Any]) -> PlateResult | None:
    """``result`` as a ``PlateResult`` that holds ``walls``, or ``None``: anything else is the generic card.

    A document is data (FM-125): a result that does not validate, or a plate
    registered by another method, is no case for the card of this one, and the
    validation is tried only when the result carries a ``walls`` object.
    """
    if not isinstance(result.get("walls"), dict):
        return None
    try:
        found = PlateResult.model_validate(result)
    except ValidationError:
        return None
    return found if found.walls is not None else None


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


def _offsets_of(record: StageRecord) -> ObjectiveOffsetsResult | None:
    """``record``'s result as an ``ObjectiveOffsetsResult``, or ``None``: anything else is the generic card.

    Tried only for the record that provides ``objective-offsets`` and never an exception
    for a document that is data (FM-125): a result that does not validate keeps the generic
    card, and the block's preview says why it has nothing to write (m5 §18.2 D6).
    """
    if record.provides != "objective-offsets" or record.result is None:
        return None
    try:
        return ObjectiveOffsetsResult.model_validate(record.result)
    except ValidationError:
        return None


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


def _measured_times(measured: str) -> tuple[str, str]:
    """A document's time as the Stand screen says it: the card's UTC form and the PC's local form (m5 §23.2 D4).

    ``measured`` is what ``calibration_from`` returns, the record's time as ``isoformat(timespec=
    "seconds")`` or ``at an unknown time``. A text that is not an ISO time is the card's unknown
    time and no local one, never an exception (FM-98, FM-125): the page says it as the known block
    says an unknown time. A time with no zone is UTC, as every time of a run document is, and one
    that UTC cannot hold (year 1 under an offset) is the unknown time too.
    """
    try:
        when = datetime.fromisoformat(measured)
    except ValueError:
        return _UNKNOWN_TIME, ""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    try:
        utc = when.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, ValueError):
        utc = _UNKNOWN_TIME
    return utc, local_time(when)


def _run_calibration_note(
    calibration: CameraCalibration, record: StageRecord, where: str
) -> CalibrationNote:
    """The Stand screen's note of the run document's own calibration, ``where`` as the page was given the document (FM-24).

    A measurement is dated by the record's own time, as every card says it. A reuse
    (``reused_from``) is dated by its measurement, read as the document held for a
    position is (``calibration_dated``), and by an unknown time when its lines do not
    say: the record's stamp is the copy's (#735).
    """
    if calibration.reused_from is None:
        when_utc, when_local = _when_utc(record), _when_local(record)
    else:
        when_utc, when_local = _measured_times(measured_of_a_reuse(calibration.assumed))
    return CalibrationNote(
        objective=calibration.objective,
        when_utc=when_utc,
        when_local=when_local,
        numbers=_numbers_of(calibration),
        notes=_calibration_notes(calibration),
        where=where,
    )


def stand_calibration(
    *,
    objective: str | None,
    plate_objective: str | None,
    run_calibration: CalibrationNote | None,
    labels: Sequence[str],
    documents: Sequence[HeldCalibration],
) -> CalibrationNote | None:
    """The calibration the Stand screen gives the numbers of: the one of the objective in place, as the page itself would use it (m5 §23.2 D1, FM-216).

    The first that holds. The objective is not known (a closed stand, a turret that does not
    answer, an empty position): the run document's calibration, which is what the known block's
    ``Camera:`` line speaks of. No registration from the plate's walls (``plate_objective`` is
    ``None``) or the objective in place is the plate's: the run document's calibration, **when its
    objective is the one in place or is not recorded**, since the numbers of another objective's
    calibration are never shown as this one's. Otherwise: the document held at the turret position
    of the objective, **when it is usable, has numbers and is the position's**
    (``calibration_at_its_position``, D21 of §18.6, the check ``plan_calibration`` and the click make);
    a position the page cannot name, no document, a problem or a document of another objective give
    ``None``. A rule of the pane: it does not replace D19 (where a click writes) or D24 (which
    document ``scan-plan`` is given), which read the same position by the same check.

    No hardware, no file and no widget: ``documents`` are what ``_held_calibrations`` read, ``labels``
    what the turret reads, ``run_calibration`` the run document's note ``view()`` built.
    """
    if objective is None or not objective.strip():
        return run_calibration
    if not calibration_goes_to_a_document(plate_objective, objective):
        if run_calibration is None:
            return None
        if (
            run_calibration.objective is not None
            and run_calibration.objective != objective
        ):
            return None
        return run_calibration
    position = turret_position(labels, objective)
    if position is None:
        return None
    held = next((doc for doc in documents if doc.position == position), None)
    if held is None:
        return None
    read = held.read
    if read.problem is not None or read.numbers is None:
        return None
    if calibration_at_its_position(labels, position, read.objective) is not True:
        return None
    utc, local = _measured_times(read.measured)
    return CalibrationNote(
        objective=read.objective,
        when_utc=utc,
        when_local=local,
        numbers=read.numbers,
        notes=read.notes,
        where=read.path,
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


def _offsets_offer_of(registered: PlateResult | None) -> OffsetsOffer | None:
    """The offsets block's offer for a usable plate that is the page's: registered from images, with its objective recorded (m5 §18.2 D2).

    A plate registered by eye, fitted by ``plate-finding`` or registered before the objective
    was recorded is no case for the tool (m3 §20.6 item 3): the block is hidden, and the
    accordion's section gives the tool's own refusal. A plate whose wall images name another
    objective is offered, and the block's wait says so (``offsets_plate_refusal``).
    """
    if registered is None or registered.walls is None or not registered.objective:
        return None
    return OffsetsOffer(registered.objective)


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


def plan_calibration(
    *,
    plate_objective: str | None,
    objective: str | None,
    given: bool,
    labels: Sequence[str],
    documents: Sequence[HeldCalibration],
    denied: str | None,
    frame_px: tuple[int, int] | None,
) -> PlanCalibration:
    """The camera calibration the page gives ``scan-plan`` for a plan at ``objective``, decided in one place: the click, the Wells screen's note and the command read it (m5 §18.6 D24, FM-169, FM-216).

    After a registration under the 10X, a plan at the 40X used the profile's size, rotation 0 and
    no mirror, where the 40X's own calibration sat in ``calibrations/position-<n>.json``. The
    first of D24's items that holds decides: no offer (``plate_objective`` is ``None``), a
    calibration or pixel size typed (``given``), no objective, the plate's own objective (its
    calibration is the run document's): nothing, no note. Then the position of ``objective`` on
    the turret, and the document held there: each way it cannot be used is nothing and a note
    that says why (the tool's own ``assumed`` lines stay, after the plan). A document of another
    frame than ``frame_px`` is the one **refusal**, which only the click can make because only the
    click reads the camera (``frame_px`` is ``None`` for the tick, or when the camera could not
    be read: unknown beats guessed, and the tool decides). The frames are compared as the tool
    compares them, ``(height, width)`` with ``==`` (FM-73). Else the document, as an absolute
    path.

    No hardware, no file and no widget: ``documents`` and ``denied`` are what ``_held_calibrations``
    read, ``labels`` what the turret reads.
    """
    if plate_objective is None or given:
        return PlanCalibration()
    if objective is None or not objective.strip():
        return PlanCalibration()
    if not calibration_goes_to_a_document(plate_objective, objective):
        return PlanCalibration()
    position = turret_position(labels, objective)
    if position is None:
        return PlanCalibration(
            note=plan_calibration_missing(
                objective, calibrate_position_unknown(objective)
            )
        )
    held = next((doc for doc in documents if doc.position == position), None)
    if held is None:
        # A folder that could not be looked into says so for every position it did not
        # reach (D22): what is not known is not "none has been made".
        why = PLAN_CALIBRATION_NONE_MADE if denied is None else denied
        return PlanCalibration(note=plan_calibration_missing(objective, why))
    read = held.read
    if read.problem is not None:
        return PlanCalibration(note=plan_calibration_missing(objective, read.problem))
    file = calibration_file(position)
    if calibration_at_its_position(labels, position, read.objective) is not True:
        return PlanCalibration(
            note=plan_calibration_missing(
                objective, plan_calibration_other_objective(file, read.objective)
            )
        )
    if (
        frame_px is not None
        and read.image_shape_px is not None
        and read.image_shape_px != frame_px
    ):
        return PlanCalibration(
            refusal=plan_calibration_frame(
                objective, file, read.image_shape_px, frame_px
            )
        )
    return PlanCalibration(
        path=Path(read.path).absolute(),
        note=plan_calibration_used(objective, file, read.measured, read.reused),
    )


def _plan_layer(
    plan: ScanPlanResult | None, scan: ScanResult | None, problems: list[str]
) -> PlanLayer | None:
    """The layer the map draws for a usable scan plan, ``None`` for no plan or one it cannot draw (m5 §14.1).

    The model does not bound ``fov_um``, and a rectangle of zero or negative size is
    invisible or flipped: it is a problem line and no layer, never an exception
    (FM-125). Past ``MAP_FIELDS_UP_TO`` the layer keeps the count and no field, so
    that the payload is bounded whatever a document holds (FM-140).

    ``scan`` is the usable ``scan`` of this plan, ``None`` when there is none (stale, of
    another profile, not ``done``, not valid). A plan's field is *imaged* when the scan has
    a frame with its name (m5 §17.10.2): a field that failed has none and a dry run takes
    none, and the map claims only what the record holds. The plan's order is kept, and the
    bound is the fields' own.
    """
    if plan is None:
        return None
    width_um, height_um = plan.fov_um
    if not (width_um > 0.0 and height_um > 0.0):
        problems.append(
            f"scan-plan: fov_um {plan.fov_um} is not positive; its fields are not drawn"
        )
        return None
    count = len(plan.fields)
    drawn = count <= MAP_FIELDS_UP_TO
    framed = (
        frozenset(frame.name for frame in scan.frames)
        if drawn and scan is not None
        else frozenset[str]()
    )
    frames = (
        tuple(
            ImagedFrame(index, f.well, f.name, f.x_um, f.y_um)
            for index, f in enumerate(scan.frames)
        )
        if drawn and scan is not None and len(scan.frames) <= MAP_FIELDS_UP_TO
        else ()
    )
    return PlanLayer(
        count=count,
        wells=len(plan.wells),
        fov_um=plan.fov_um,
        fields=tuple((f.x_um, f.y_um) for f in plan.fields) if drawn else (),
        well_names=tuple(plan.wells),
        objective=plan.objective,
        estimate_s=plan.estimate_s,
        estimate_without_autofocus_s=plan.estimate_without_autofocus_s,
        imaged=tuple((f.x_um, f.y_um) for f in plan.fields if f.name in framed),
        field_shape=field_shape(plan.matrix_um_per_px, plan.image_shape_px),
        frames=frames,
        frame_shape=(
            None
            if scan is None
            else field_shape(scan.matrix_um_per_px, scan.image_shape_px)
        ),
    )


def _when_utc(record: StageRecord) -> str:
    """When ``record`` ended, or started, in UTC as a card prints it; the unknown time when UTC cannot hold it.

    One place for the result cards and the Stand screen's calibration line, so that
    the two never say two times for one record. A date a model accepts (year 1 with an
    offset) that UTC cannot hold must not stop ``view()``, which raises nothing for a
    hand-edited document.
    """
    when = record.finished_utc or record.started_utc
    try:
        return when.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, ValueError):
        return _UNKNOWN_TIME


def _when_local(record: StageRecord) -> str:
    """``_when_utc``'s time in the PC's zone, to the minute, for the guided screens (m5 §17.12 D20)."""
    return local_time(record.finished_utc or record.started_utc)


def _card(
    record: StageRecord, *, stale: bool = False, run_dir: PurePath | None = None
) -> ResultCard:
    """The card of ``record``; its values only when it ended ``done`` (FM-154).

    ``stale`` is ``RunDocument.is_stale`` of the record, and marks only a ``done``
    one: a record that did not end done has no values to mislead, and its status
    already says to run it again. The stale card keeps its values (they are a result,
    of inputs that are no longer the document's).

    A ``_FILE_KEYS`` key with a text in it is a file, not a value: it is a
    ``files`` entry, and does not count against the card's lines. A number, a
    list or a blank text under such a key is no path and stays a line (FM-125).

    A result that is a plate registered from images (``PlateResult`` with
    ``walls``) shows the wells measured and the plate instead of its first keys,
    which cut the walls away (m5 §12.6); its frames' folder is a file. A result that
    does not validate as one is the generic card, never an exception (FM-125).

    A ``scan-plan`` result shows its wells, fields, field and estimate instead of
    its first keys, which cut ``estimate_s`` away (m5 §14.3); the same rule. An
    ``objective-offsets`` result shows each target's shift, spread, wells and bound, the
    offsets to write and where the turret is left, instead of ``measures: 2 items`` (m5
    §18.2 D6), and its ``error`` is kept to ``_OFFSETS_ERROR_CHARS``: the tool's refusal
    of spreads names every well of every target.
    """
    when_utc = _when_utc(record)
    lines: list[str] = []
    files: list[str] = []
    assumed: tuple[str, ...] = ()
    if record.status is StageStatus.done and record.result is not None:
        from_images = _plate_from_images(record.result)
        planned = _scan_plan_of(record)
        offsets = _offsets_of(record)
        if from_images is not None:
            lines = [_cut(_flat(line)) for line in walls_card_lines(from_images)]
            folder = None if from_images.walls is None else from_images.walls.folder
            if folder is not None and folder.strip():
                files.append(
                    _cut(
                        _flat(f"folder: {_file_path(folder, run_dir)}"),
                        _CARD_TEXT_CHARS,
                    )
                )
        elif planned is not None:
            # Cut at a diagnosis's limit, not a value's 80: the clipped `fields:` line is
            # 90 characters and its end says why the two counts differ (#320 deviation).
            lines = [
                _cut(_flat(line), _CARD_TEXT_CHARS)
                for line in scan_plan_card_lines(planned)
            ]
        elif offsets is not None:
            lines = [
                _cut(_flat(line), _CARD_TEXT_CHARS)
                for line in offsets_card_lines(offsets)
            ]
        else:
            for key, value in record.result.items():
                if key == "assumed":
                    continue
                if key in _FILE_KEYS and isinstance(value, str) and value.strip():
                    files.append(
                        _cut(
                            _flat(f"{key}: {_file_path(value, run_dir)}"),
                            _CARD_TEXT_CHARS,
                        )
                    )
                else:
                    lines.append(_value_line(key, value))
        if len(lines) > _CARD_LINES:
            lines = [*lines[:_CARD_LINES], f"… {len(lines) - _CARD_LINES} more"]
        found = record.result.get("assumed")
        if isinstance(found, list):
            items = [
                _cut(_flat(str(item)), _CARD_TEXT_CHARS)
                for item in found[:_CARD_ASSUMED_LINES]
            ]
            if len(found) > _CARD_ASSUMED_LINES:
                items.append(f"… {len(found) - _CARD_ASSUMED_LINES} more")
            assumed = tuple(items)
        elif found is not None:
            assumed = (_cut(_flat(str(found)), _CARD_TEXT_CHARS),)
    return ResultCard(
        plugin=record.plugin,
        status=record.status.value,
        when_utc=when_utc,
        profile=_cut(_flat(record.profile)),
        dry_run=record.dry_run,
        lines=tuple(lines),
        assumed=assumed,
        error=(
            None
            if record.error is None
            else _cut(
                page_words(_flat(record.error)),
                _OFFSETS_ERROR_CHARS
                if record.provides == "objective-offsets"
                else _CARD_TEXT_CHARS,
            )
        ),
        stale=stale and record.status is StageStatus.done,
        files=tuple(files),
        when_local=_when_local(record),
    )


def _sample_refs_text(refs: Sequence[WellRef]) -> str:
    """Where references that are the profile's ``[sample]``'s come from: the step's line and the card's.

    One text, so that the step before the click and the card after it say the
    same thing (m5 §8.8.4): the plugin was given the references and cannot tell a
    synthetic plate's from a measured one, so the page says it.
    """
    return (
        f"refs: the centres of {', '.join(ref.well for ref in refs)} where the "
        "profile's [sample] puts the plate; this stand's plate is synthetic, so "
        "they are known, not measured"
    )


def _well_or_as_given(well: str) -> str:
    """``well`` as the page names wells (``normalise_well``), or as it was given when it names none: a refusal still answers the row."""
    try:
        return normalise_well(well)
    except ValueError:
        return well


def _refs_pair(params: Sequence[str]) -> object | None:
    """The ``refs=`` pair of ``params`` read as JSON, as ``parse_params`` would read it; ``None`` when there is none or it is not JSON.

    The last pair wins, as it does for the parser. A value that is not JSON is the
    parser's refusal to make, not this reader's: it says nothing.
    """
    found: object | None = None
    for item in params:
        key, separator, value = item.partition("=")
        if separator and key == "refs":
            try:
                found = json.loads(value)
            except (ValueError, RecursionError):
                found = None
    return found


def _are_the_refs(found: object, refs: Sequence[WellRef]) -> bool:
    """Whether ``found``, a record's ``params["refs"]`` as it came, is ``refs`` within ``_SAME_REF_UM``.

    A run document is a file an operator may have edited: anything that is not a
    list of objects with a text ``well`` and numbers ``x_um`` and ``y_um``, with
    the wells of ``refs`` and no other, is not the sample's, and is never an
    exception (FM-125). A flag is not a number.
    """
    if not isinstance(found, list) or len(found) != len(refs):
        return False
    centres: dict[str, tuple[float, float]] = {}
    for item in found:
        if not isinstance(item, dict):
            return False
        well = item.get("well")
        if not isinstance(well, str):
            return False
        numbers: list[float] = []
        for value in (item.get("x_um"), item.get("y_um")):
            if isinstance(value, bool) or not isinstance(value, int | float):
                return False
            numbers.append(value)
        centres[well] = (numbers[0], numbers[1])
    return len(centres) == len(refs) and all(
        ref.well in centres
        and abs(centres[ref.well][0] - ref.x_um) <= _SAME_REF_UM
        and abs(centres[ref.well][1] - ref.y_um) <= _SAME_REF_UM
        for ref in refs
    )


def _assumed_tail(record: StageRecord) -> str:
    """What the strip adds to a ``done`` run: its first assumption, and how many more the card holds.

    A dry-run ``scan`` ended ``scan done in 0.0 s`` while its record said ``dry run:
    36 fields walked, no frame taken``, which only the card showed (m5 §8.8.2). The
    lines are the card's, so they are flat, bounded and never markup (FM-125,
    FM-139), and empty unless the record ended ``done`` (FM-154).
    """
    return _assumed_tail_of(_card(record).assumed)


def _calibrate_label_refusal(expected: str, now: str) -> str | None:
    """Why a calibration click is refused for the label its button showed, or ``None``: the one check both calibrate buttons make (m5 §18.6 D12, D19, FM-177, FM-169).

    The button named none, or another objective than the turret reads now: a label drawn up to a
    second ago is not what the turret says, and the destination (and the document) was chosen for
    it.
    """
    if not expected.strip():
        return CALIBRATE_NAMES_NONE
    if expected != now:
        return calibrate_changed(expected, now)
    return None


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


class _Reading:
    """A read of the stand that takes no lock, registered so that a Disconnect can wait for it (m5 §7.2).

    The facade's reads (``state()``, the light's and the turret's, a capture's
    position, STOP) take no lock by design (FM-70), so ``unloadAllDevices`` could
    run while one was inside the core. ``__enter__`` adds a token to the page's
    ``_readers`` **first**, then returns the facade the page holds, or ``None``:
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

    def __init__(self, page: PlatePage) -> None:
        self._page = page
        self._token = object()

    def __enter__(self) -> Microscope | None:
        self._page._readers.add(self._token)
        return self._page._microscope

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._page._readers.discard(self._token)


class PlatePage:
    """The plate page's logic over one stand and one run document.

    The stand's lifetime is the operator's (m5 §7): ``connect()`` opens the
    profile's stand and ``disconnect()`` releases it, each an activity, so a stand
    held by smc can be handed to NIS-Elements or ZEN without stopping the server.
    ``PlatePage(microscope, ...)`` starts connected to that facade;
    ``PlatePage.closed(profile, ...)``, what ``smc ui`` builds, starts with none.
    The profile is the page's from the start, so the map, the checklist and the
    cards work with the stand closed. Everything an operator does here is a
    plugin run with the strings ``smc run`` takes, or a read of a capability.

    The facade may be dropped by a ``disconnect`` between two reads on the
    server's loop: a method that reads it there takes it into a local once, never
    ``self._microscope`` twice, and an activity reaches it through ``_stand()``.

    Attributes:
        selection: The wells the operator chose, in the order they chose them.
        refs: The wells centred under the objective, for plate registration.
        walls: The wall touches, for plate registration.
        current: The well last clicked or driven to; where *Capture* and
            *Forget* act.
        close_lines: What ``close()`` has to tell the operator about the run it
            stopped, as lines: ``<plugin> was stopped`` when the stand took the
            stop and the run ended stopped, else what the stop did and how the run
            ended. ``()`` when no run was going: what ``smc ui`` says last.
        close_ended: ``False`` when the run it stopped was still alive after the
            wait.
    """

    selection: tuple[str, ...]
    refs: tuple[WellRef, ...]
    walls: tuple[WallTouch, ...]
    current: str | None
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
        """Start connected to ``microscope``, from the run document: its plate, the wells chosen and the references taken.

        ``opener`` is what a ``connect()`` after a ``disconnect()`` calls; it
        defaults to ``Microscope.open`` of the facade's profile and dry run.
        Never raises for a document: one that cannot be read starts the page
        empty, and ``view()`` says why in its ``problems``.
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
    ) -> PlatePage:
        """A page with the stand closed: ``connect()`` opens it with ``opener``.

        What ``smc ui`` builds, so that a service that starts at boot, or restarts
        after a crash, never takes the stand from the vendor's software (m5 §7).
        ``opener`` defaults to ``Microscope.open(profile, dry_run=dry_run)``,
        looked up when Connect calls it.
        """
        page = cls.__new__(cls)
        page._setup(
            None,
            profile,
            dry_run,
            run_doc,
            opener=opener,
            entry_points=entry_points,
        )
        return page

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
        """What both constructors do; the profile and the dry run are the page's, held or not."""
        self._microscope: Microscope | None = microscope
        # The reads in flight, one token each (``_Reading``): no lock, so that STOP
        # can register (FM-70). A Disconnect waits for it to empty (``_wait_for_reads``).
        self._readers: set[object] = set()
        self._profile = profile
        self._dry_run = dry_run
        self._opener: Callable[[], Microscope] = (
            (lambda: _open_stand(profile, dry_run)) if opener is None else opener
        )
        self._run_doc = run_doc
        # A list, so that a generator handed in is not spent by the first use.
        self._entry_points = None if entry_points is None else list(entry_points)
        self._registry_found: Registry | None = None
        self._tools_found: tuple[tuple[ToolView, ...], tuple[str, ...]] | None = None
        # The selectors and the orderers `route` can be given by name, read with the
        # tools and never again: entry points change only with an install (FM-112).
        self._algorithms_found: (
            tuple[dict[str, tuple[AlgorithmChoice, ...]], tuple[str, ...]] | None
        ) = None
        # Checked once, against the registry, before any tool is described: a tool's
        # form starts with a suggested value (m5 §8.3).
        self._suggested, self._suggest_problems = self._check_suggestions(profile)
        # The preset loaded on this page, shared by every tab and kept under
        # ``_lock``, as the plate and the selection are (m5 §10.5).
        self._preset: LoadedPreset | None = None
        self._geometry: dict[
            tuple[str, tuple[float, float], float], tuple[WellGeometry, ...]
        ] = {}
        self._names: dict[str, frozenset[str]] = {}
        # What a worker and a status poll both write, under ``_lock``; never held
        # across a device call, and ``stop()`` never takes it (FM-70).
        self._lock = threading.Lock()
        self._current_run: tuple[str, threading.Event] | None = None
        # The stand as the latest read saw it, what ``status()`` serves while an
        # activity goes (m3 §15.4): the newest read by ``began_s``, the start
        # (``time.monotonic()``) of the one read in flight off the loop, or ``None``,
        # and the text of the last background read that raised, a string and never
        # the exception (FM-98). All three under ``_lock``, never held across a read.
        self._stand_read: _StandRead | None = None
        self._stand_read_in_flight: float | None = None
        self._stand_read_error: str | None = None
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
        # What this page wrote into a profile's file, under ``_lock``: the ``finished_utc`` of the
        # ``objective-offsets`` result and the file (m5 §18.2 D7). The block says *Written* while
        # the usable result is that one, and no longer once the tool has run again.
        self._offsets_written: tuple[datetime, Path] | None = None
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
        # The latest provider of ``plate`` as the last ``view()`` found it, to see a registration
        # that another process made (``_note_plate_attempt``).
        self._plate_attempt: tuple[str, str] | object | None = _UNSEEN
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
        # ``scan`` counted nothing, and the cells file's cells for the map, keyed by the cells
        # record's end and read once for every session (D7, FM-151).
        self._live_worker: _LiveWorker | None = None
        self._live_generation = 0
        self._live_off = ""
        self._map_cells: MapCells | None = None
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
        self._closed = False
        # The name of the activity ``close()`` gave up waiting for, so that
        # ``release()`` waits for a ``connect`` whether it ended before it began or not.
        self._gave_up: str | None = None
        self._ended = 0
        # A plain attribute, written by ``stop()`` and ``resume()``, which take no lock.
        self._stop_note: str | None = None
        self.current = None
        self.close_lines = ()
        self.close_ended = True
        self.selection = ()
        self.refs = ()
        self.walls = ()
        # The turret label read at each centre this page captured (m5 §17.4.2): a third
        # piece of capture state beside ``refs``, replaced whole and never edited in
        # place, so that a tab reading it between two writes sees one or the other
        # (FM-151). A capture restored from a run document has no entry: unknown.
        self._capture_objectives: dict[str, str | None] = {}
        doc, _unreadable = self._document()
        self._plate, self._plate_chosen = self._initial_plate(doc)
        # The orientation the operator declared, for an estimate and the next fit (m5
        # §16 D4), and the registered plate's as last read: ``(plate, orientation)``,
        # so that the tick compares it without reading the document (FM-145).
        self._registered: tuple[str, PlateOrientation] | None = None
        self._orientation: PlateOrientation = self._read_orientation(doc)
        self._restore(doc)

    # --- plate and selection -------------------------------------------------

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

    @property
    def profile_argument(self) -> str:
        """What ``-p`` takes in a command typed for this page: the profile's file when it has one, its name otherwise.

        The one spelling of the page's commands (``command_for``, the next step, the offsets
        block's how-to), so that none of them names the stand another way (m5 §18.2 D9).
        """
        source = self._profile.source
        return self._profile.microscope.name if source is None else str(source)

    @property
    def stand_name(self) -> str:
        """The stand's name, the profile's ``microscope.name`` (m5 §17.6).

        Read from the profile and never from the stand: the step bar names it on every
        ``refresh()``, which must not call ``status()`` (its cost during Live on the
        Ti2-E, #333), and a stand that is not connected still has a name.
        """
        return self._profile.microscope.name

    @property
    def plate(self) -> str:
        """The plate the page is about, a name of ``useq``'s registry."""
        return self._plate

    @property
    def plate_chosen(self) -> bool:
        """Whether something named the plate: the run document, the profile's sample, or the operator.

        ``False`` is the placeholder (m5 §11.3): the page shows a 96-well that
        nothing said was on the stage, and a tool that takes the plate does not run
        on it.
        """
        return self._plate_chosen

    def choose_plate(self, name: str) -> None:
        """Change the plate; the selection, the captures and ``current`` belong to the old one.

        Choosing the plate already shown confirms it (``plate_chosen``) and clears
        nothing: it is the operator saying that the placeholder is right.

        Raises:
            ValueError: ``name`` is not a plate of ``useq``'s registry; the
                message lists them.
        """
        plates = sorted(useq.registered_well_plate_keys())
        if name not in plates:
            raise ValueError(
                f"{name!r} is not a plate; the plates are {', '.join(plates)}"
            )
        self._plate_chosen = True
        if name == self._plate:
            return
        # The next plate is likely put down the way the last one was (m5 §16 D4): the
        # orientation shown, a registered plate's included, stays declared.
        self._orientation = self.orientation
        self._plate = name
        self.selection = ()
        self.refs = ()
        self.walls = ()
        self._capture_objectives = {}
        self.current = None
        # A drive's text never outlives the plate it was measured on (m5 §17.12.3).
        with self._lock:
            self._goto = ""
            self._goto_answer = None

    @property
    def sample_plate(self) -> str | None:
        """The plate of the profile's ``[sample]``, or ``None``: what the Plate screen's *from …* line reads (m5 §17.2 D7).

        A read of the profile, which is the page's for its whole life, as ``holder``
        and ``stand_name`` are: it asks nothing of the stand.
        """
        sample = self._profile.sample
        return None if sample is None else sample.plate

    @property
    def registers_from_sample(self) -> bool:
        """Whether *Register the plate* would run from the profile's ``[sample]``, not from captures (m5 §8.3, §17.4.2).

        When the plate is chosen, nothing is captured (centres or walls) and the
        profile's sample is of this plate: its centres are known, not measured. The
        sample branch of ``registration_step`` holds exactly when this does (a test
        pins it), so that a row never says ``known from the profile's sample`` for a
        plate the button would not register from it.
        """
        return (
            self._plate_chosen
            and not (self.refs or self.walls)
            and self.sample_plate == self._plate
        )

    def _reach_inputs(
        self,
    ) -> tuple[
        tuple[float, float] | None,
        tuple[tuple[float, float], tuple[float, float]] | None,
    ]:
        """The holder's centre and the soft limits the Plate screen's rows are cut by, as the profile has them (m5 §19.3).

        Both are the profile's, which is the page's for its whole life, and never the
        connected ``Microscope``'s: a closed stand draws the same rows (D2). A profile whose
        ``[sample]`` is of the page's plate gives neither (D7): the sample's own references
        are the plate's corners, and the test is the profile's (``sample_plate == plate``),
        never ``registers_from_sample``, which turns false at the first capture and would
        reshuffle the rows then.
        """
        if self.sample_plate == self._plate:
            return None, None
        profile = self._profile
        return profile.holder.plate_centre_xy_um, profile.safety.xy_soft_limits_um

    def suggested_centres(self) -> tuple[str, ...]:
        """The wells the Plate screen's rows suggest: the plate's far corners, cut by what the stand reaches (m5 §19.3).

        The holder's estimate for the page's plate and orientation, whatever the pose
        (D2: the rows do not move under the operator's hands when a capture or a
        registration changes the page's idea of A1), against ``[safety] xy_soft_limits_um``.
        A courtesy: the layer's refusal of a target outside the soft limits stays the guard
        (FM-169). Computed on an event, never on the tick (FM-145): 4 ms for 1536 wells, so
        there is no cache.
        """
        centre, limits = self._reach_inputs()
        return suggested_centres(
            self._plate,
            holder_centre_um=centre,
            orientation=self.orientation,
            xy_limits_um=limits,
        )

    def centres_reach_note(self) -> str:
        """Why the rows are not the plate's far corners, or ``""`` when they are (m5 §19.2 D5)."""
        centre, limits = self._reach_inputs()
        return centres_reach_note(
            self._plate,
            holder_centre_um=centre,
            orientation=self.orientation,
            xy_limits_um=limits,
        )

    @property
    def holder(self) -> HolderSection:
        """The profile's ``[holder]``: what the view words the *Plate lies* choices with (m5 §16 D3).

        Read-only, as the profile is the page's for its whole life.
        """
        return self._profile.holder

    @property
    def orientation(self) -> PlateOrientation:
        """Which way the plate lies: the registered plate's when one names the page's plate, else the declared one (m5 §16 D4).

        The registered plate's as the page last read it (a view, a choice, a run's
        end): the tick compares this every second and never reads the document for
        it (FM-145); a turn made in a terminal shows at the next refresh.
        """
        registered = self._registered
        if registered is not None and registered[0] == self._plate:
            return registered[1]
        return self._orientation

    def choose_orientation(self, orientation: PlateOrientation) -> None:
        """Say which way the plate lies (m5 §16 D4).

        On a registered plate of another orientation, it runs ``plate-orientation``,
        the path of every tool, so the run document says it (ADR-0006, principle 5):
        the wells are renamed when that run ends, nothing is measured and nothing
        moves. A refusal there (no stand, an activity going) changes nothing and is
        the outcome; this checks the stand and the activity itself, whatever state
        the select was drawn in (FM-169). The orientation the plate already has does
        nothing. Without a registered plate (an estimate, an unplaced map) it is the
        declared orientation, which the estimate and the next fit's parameters read.

        Raises:
            ValueError: ``orientation`` is not one of ``ORIENTATION_DEG``'s.
            RuntimeError: The page is closed.
        """
        if orientation not in ORIENTATION_DEG:
            raise ValueError(
                f"orientation must be one of {', '.join(ORIENTATION_DEG)}, "
                f"got {orientation!r}"
            )
        doc = self._document()[0]
        registered = self._registered_plate(doc)
        if registered is None:
            self._orientation = orientation
            return
        if registered.orientation == orientation:
            return
        if self._closed:
            raise RuntimeError("the page is closed")
        current = self._current_run
        if current is not None:
            self._set_outcome(f"plate-orientation: {current[0]} is running")
            return
        self.run("plate-orientation", [f"orientation={orientation}"])

    def _registered_plate(self, doc: RunDocument) -> PlateResult | None:
        """The usable ``plate`` slot when it names the page's plate, kept as the one ``orientation`` reads."""
        registered = self._slot(doc, "plate", PlateResult, [])
        self._note_registered(registered)
        if registered is None or registered.plate != self._plate:
            return None
        return cast("PlateResult", registered)

    def _note_plate_attempt(self, record: StageRecord | None) -> None:
        """A registration the page did not run itself (``smc run`` in a terminal) ends a drive's text too (m5 §17.12.3).

        The page clears the text when a run of its own provides ``plate`` (``_run_plugin``); this
        is the same rule for one written to the run document meanwhile, found when a view reads it:
        ``... not registered`` must not stay under ``Registered:`` whoever registered. The first
        read only notes the attempt, since nothing was said before it.
        """
        seen = None if record is None else (record.plugin, record.attempt)
        previous, self._plate_attempt = self._plate_attempt, seen
        if previous is not _UNSEEN and previous != seen:
            with self._lock:
                self._goto = ""
                self._goto_answer = None

    def _note_registered(self, registered: PlateResult | None) -> None:
        """Keep the registered plate's orientation for ``orientation``; one assignment, read without a lock."""
        self._registered = (
            None
            if registered is None
            else (str(registered.plate), registered.orientation)
        )

    def _read_orientation(self, doc: RunDocument) -> PlateOrientation:
        """The orientation the page starts with: the ``plate`` slot's when it names the page's plate, else the stand's usual pose (m5 §26 D4).

        The usual pose is the one that lays A1 at the back left (``usual_orientation``):
        ``turned-180`` on the Ti2-E, ``not-turned`` on a stand with no sides. Every session
        of the Ti2-E that laid a plate down laid it so, and the page opened on the other
        choice each time, so that a first drive on an estimate went to another well (#613).
        """
        registered = self._registered_plate(doc)
        if registered is None:
            holder = self._profile.holder
            return usual_orientation(holder.back, holder.right)
        return registered.orientation

    def select_text(self, text: str) -> None:
        """Replace the selection by the wells ``text`` names (``A1:D6``, ``C*``, ``all``).

        A blank text (empty, or only white space) is the *Wells* box emptied: no
        wells, so the selection is cleared and nothing is raised (m5 §8.8.5).
        ``parse_wells`` itself refuses an empty text, which is right for ``smc run
        scan-plan --param wells=``: that is not a selection but a missing value.

        Raises:
            ValueError: ``parse_wells``' message for any other text that names no
                well; the selection is as it was.
        """
        if text.strip() == "":
            self.selection = ()
        else:
            self.selection = parse_wells(self._plate, text)
        self._drop_unselected_current()

    def toggle(self, well: str) -> None:
        """Add ``well`` to the selection, or remove it; removing the well that is ``current`` drops it.

        Raises:
            ValueError: The well is not on the plate; the selection is as it was.
        """
        name = self._on_plate(well)
        if name in self.selection:
            self.selection = tuple(w for w in self.selection if w != name)
            # Only the well that was deselected: a deselect of another well leaves
            # ``current`` (a well driven to is not selected, and stays) (m5 §11.1).
            if self.current == name:
                self._drop_unselected_current()
        else:
            self.selection = (*self.selection, name)

    def _drop_unselected_current(self) -> None:
        """``current`` is dropped when the selection no longer holds it (m5 §11.1).

        ``current`` is the well *Capture* and *Forget* act on, and the page names it
        on their labels: a well the map shows as deselected must not stay the one a
        capture is recorded under. One helper called wherever the selection is
        replaced, so that no path forgets it.
        """
        if self.current is not None and self.current not in self.selection:
            self.current = None

    def click(
        self, x_um: float, y_um: float, *, drive: bool, side: str = "centre"
    ) -> str | None:
        """The well under a point of the map: selected, or (``drive``) driven to.

        A point that is on no well, or is not finite, does nothing and returns
        ``None``. In select mode nothing moves, whatever the map shows. A drive on an
        *estimated* map goes to the holder's estimate of the well's centre (``goto``).

        Raises:
            ValueError: ``drive`` on a map of another plate than the registered
                one, on an *unplaced* map, or what else ``goto`` refuses.
            RuntimeError: ``drive`` while a run is going, or after ``close``.
        """
        geometries, _pose = self._geometries(self._document()[0])
        for geometry in geometries:
            if geometry.contains(x_um, y_um):
                well = geometry.well
                break
        else:
            return None
        if drive:
            self.goto(well, side)
        else:
            self.toggle(well)
            # After the toggle: a click that deselects sets nothing, and the one that
            # selects makes this well the one the captures act on (m5 §11.1).
            if well in self.selection:
                self.current = well
        return well

    def restore_selection(self, selection: Sequence[str], current: str | None) -> None:
        """Give back a selection and its ``current`` as they were (m5 §24.5 D10): a double-click's undo of its first click.

        Each well is named as the plate names it; ``current`` is kept only when it is in the
        restored selection, as every other change of the selection keeps it (m5 §11.1).

        Raises:
            ValueError: A well is not on the plate (another tab chose another plate between
                the two clicks); the selection and ``current`` are as they were.
        """
        names = tuple(self._on_plate(well) for well in selection)
        self.selection = names
        self.current = current if current in names else None

    def field_frame(self, well: str, name: str, index: int) -> FieldFrame:
        """The frame of a scanned field the map drew, read from the run folder with its cells' boxes (m5 §24.5 D11).

        The run document is read again and its usable ``scan`` taken: the frame at ``index``
        must still be ``well`` and ``name``, or the map was drawn from another scan (FM-177),
        and the answer says to press *Refresh*. The pixels are the file's (``load_frame``),
        never the camera's. Every failure is a ``problem``, never an exception: a frame file
        and a cells file are data (FM-125). It reads files on a click, never at a tick
        (FM-145).
        """
        title = f"{well} {name}"
        doc, unreadable = self._document()
        if unreadable is not None:
            return _field_problem(f"run document: {unreadable}", title)
        problems: list[str] = []
        scan: ScanResult | None = self._slot(doc, "scan", ScanResult, problems)
        if (
            scan is None
            or not 0 <= index < len(scan.frames)
            or (scan.frames[index].well, scan.frames[index].name) != (well, name)
        ):
            return _field_problem(FIELD_SCAN_CHANGED, title)
        frame = scan.frames[index]
        run_dir = self.run_doc.parent
        try:
            image = load_frame(run_dir, frame)
        except (OSError, ValueError, tifffile.TiffFileError, struct.error) as exc:
            # ``TiffFileError`` is a ``ValueError`` only from tifffile 2026, and a file cut
            # inside its header raises ``struct.error`` (as ``smc.data``'s ``Scan.image``).
            return _field_problem(
                f"its frame file could not be read: {_one_line(exc)}", title
            )
        if image.ndim != 2 or image.dtype not in (np.uint8, np.uint16):
            return _field_problem(
                f"its frame file holds {image.dtype} pixels of shape {image.shape}, "
                f"not a 2-D 8- or 16-bit frame",
                title,
            )
        boxes, cells_note = self._field_cells(doc, run_dir, index)
        return FieldFrame(
            image=image,
            pixel_size_um=scan.pixel_size_um,
            title=f"{title}; {cells_note}",
            boxes=boxes,
        )

    def _field_cells(
        self, doc: RunDocument, run_dir: Path, index: int
    ) -> tuple[tuple[Box, ...], str]:
        """The boxes of frame ``index``'s cells and what the title says of them (D11).

        ``<n> cells`` from the usable ``cells`` record, ``no cells record`` when the document
        has none, ``cells not read: <why>`` when it has one that cannot be used or read.
        """
        if doc.provider("cells") is None:
            return (), "no cells record"
        reason = self._unusable(doc, "cells")
        if reason is not None:
            return (), f"cells not read: {page_words(reason)}"
        problems: list[str] = []
        result: CellsResult | None = self._slot(doc, "cells", CellsResult, problems)
        if result is None:
            why = problems[0] if problems else "the record holds no result"
            return (), f"cells not read: {why}"
        try:
            cells = load_cells(run_dir, result)
        except ValueError as exc:
            return (), f"cells not read: {_one_line(exc)}"
        mine = [cell for cell in cells if cell.frame == index]
        count = len(mine)
        return cell_boxes(
            mine, result.classes
        ), f"{count} cell{'' if count == 1 else 's'}"

    def goto(self, well: str, side: str = "centre") -> None:
        """Run ``goto-well`` for ``well``: through the registered plate, or to the holder's estimate.

        ``goto-well`` takes a well's name and reads the registered plate, while the
        map of a plate chosen with ``choose_plate`` is the nominal one when the
        registered plate is another: a click on C5 of the nominal 96-well map would
        drive the stage to C5 of the registered 384-well plate with nothing on the
        page to say so. So it refuses that mismatch before anything changes.

        Without a registered plate, the map's pose decides (m3 §5.5 D6): an
        *estimated* map drives to the well's centre where the stand's holder puts the
        page's plate (the run gets ``plate`` and ``orientation``), never to a wall,
        and never with the placeholder plate nothing named; an *unplaced* map, whose
        stand does not say where its plate lies, refuses (``GOTO_UNPLACED``). Each
        refusal the page can foresee comes here, before a thread starts (FM-206).

        ``side`` is ``centre`` or a side **on the image**, as the operator names a wall
        (m5 §13.1): ``goto-well`` takes stage directions, so the side is mapped with
        the latest usable ``camera-calibration`` and the run gets the stage's. The
        mapping comes after the plate's checks and before ``current`` changes and a
        run starts, so a refusal leaves the page as it was.

        What it came to is ``status().goto`` (m3 §5.5 D7): the refusal's text, or what
        it is going to, then the run's outcome.

        Raises:
            ValueError: A usable ``plate`` slot names another plate than ``plate``;
                an unplaced map (``GOTO_UNPLACED``); an estimated map of the
                placeholder plate (``PLATE_NOT_CHOSEN``) or with a wall
                (``GOTO_WALL_NEEDS_REGISTRATION``); ``side`` is not ``centre`` or a
                side of the image; an image side with no usable calibration
                (``NO_CALIBRATION_FOR_SIDES``), or one whose camera is off a quarter
                turn (``frames``' own text).
            RuntimeError: A run is going (while Live runs, ``GOTO_REFUSED_DURING_LIVE``:
                why the stage did not move and what to press), or the page is closed.
        """
        # Live is the one activity whose refusal says what to press (m5 §23.2 D6): ``is_live``
        # is read here, at the call, never from the label a tab drew (FM-177), and Live is
        # never ended for the click (§5.2). A closed page says it is closed, below.
        if not self._closed and self.is_live:
            raise RuntimeError(GOTO_REFUSED_DURING_LIVE)
        # A click refused because an activity runs leaves the page's drive text as it was
        # (the running drive's own, #444's Report): it is not an answer to this click.
        self._refuse_if_busy()
        try:
            name, params, going, estimated = self._goto_params(well, side)
        except (ValueError, RuntimeError) as exc:
            self._answer_goto(_well_or_as_given(well), "refused", False, _one_line(exc))
            raise
        self.current = name
        with self._lock:
            self._goto = going
            self._goto_answer = GotoAnswer(name, "going", estimated, "")
            ended = self._ended
        try:
            self.run("goto-well", params)
        except RuntimeError as exc:
            # An activity another tab started since the checks above, or the page
            # closed: "going to" must not stay on a drive that never started.
            self._answer_goto(name, "refused", estimated, _one_line(exc))
            raise
        with self._lock:
            # ``run`` refused without starting anything (no stand, a parameter, a
            # checkpoint): its outcome is the answer. An activity that started, or has
            # already ended and said its own outcome, is left alone.
            if self._current_run is None and self._ended == ended:
                self._goto = self._outcome or going
                if self._outcome:
                    self._goto_answer = GotoAnswer(
                        name,
                        "refused",
                        estimated,
                        self._outcome.removeprefix("goto-well: "),
                    )

    def _answer_goto(
        self,
        well: str,
        phase: Literal["refused", "failed"],
        estimated: bool,
        text: str,
    ) -> None:
        """What a refused click says: the drive bar's line and the row's answer, one value each, together."""
        with self._lock:
            self._goto = text
            self._goto_answer = GotoAnswer(well, phase, estimated, text)

    def _goto_params(self, well: str, side: str) -> tuple[str, list[str], str, bool]:
        """``goto``'s checks in m3 §5.5 D6's order; the well, the run's parameters, what the drive says it is doing and whether it goes to the holder's estimate.

        One read of the run document for the plate's check and the pose, so that a
        click never judges two documents. A document that cannot be read is said
        first, in ``view().problems``' words: read as empty, it would be judged a map
        with no registered plate (``GOTO_UNPLACED``), and no run could write to it.
        So is a usable ``plate`` whose result its model refuses: the map draws no
        registered plate for it, but the plate is there, and ``goto-well`` refuses it
        whatever the parameters (FM-206), in the words of ``view().problems``. The check
        that an activity runs is ``goto``'s, made before this and outside its handler.
        """
        doc, unreadable = self._document()
        if unreadable is not None:
            # The text `_document` took where it caught the error (FM-98).
            raise ValueError(f"run document: {unreadable}")
        self._refuse_another_registered_plate(doc)
        problems: list[str] = []
        self._slot(doc, "plate", PlateResult, problems)
        if problems:
            raise ValueError(problems[0])
        _geometries, pose = self._geometries(doc)
        if pose.kind == "unplaced":
            raise ValueError(GOTO_UNPLACED)
        estimated = pose.kind == "estimated"
        if estimated and not self._plate_chosen:
            raise ValueError(PLATE_NOT_CHOSEN)
        if estimated and side != "centre":
            raise ValueError(GOTO_WALL_NEEDS_REGISTRATION)
        stage_side = (
            "centre"
            if side == "centre"
            else self._stage_side(_image_side(side, ("centre",)))
        )
        name = normalise_well(well)
        params = [f"well={name}", f"side={stage_side}"]
        if not estimated:
            return name, params, f"going to {name}", False
        return (
            name,
            [*params, f"plate={self._plate}", self._orientation_pair()],
            GOTO_ESTIMATED.format(well=name),
            True,
        )

    def _stage_side(self, side: ImageSide) -> WallSide:
        """The stage side that ``side`` of the image is, from the document as it is now (m5 §13.1).

        The operator names a wall as the image shows it (FM-189), and only a
        camera calibration's rotation and mirror say which stage side that is. The
        document is read at the press and the matrix is never kept: a capture is
        refused while a run goes, so no calibration can change during one (FM-177).
        A refusal is a ``ValueError`` whose text is taken where it is caught and
        raised outside the handler (FM-98).

        Raises:
            ValueError: The run document cannot be read (``run document: <why>``, the
                line ``view().problems`` has: the advice to run a calibration cannot
                work when nothing can be written to it); no usable
                ``camera-calibration`` (``NO_CALIBRATION_FOR_SIDES``, the same when
                its result does not validate); or its matrix is refused by ``frames``
                (a camera off a quarter turn, a matrix that cannot be inverted or
                whose axes lie on one stage axis): ``frames``' own text.
        """
        doc, unreadable = self._document()
        if unreadable is not None:
            # `unreadable` is the text `_document` took where it caught the error
            # (FM-98): raised here, outside any handler, it keeps no traceback.
            raise ValueError(f"run document: {unreadable}")
        calibration = self._slot(doc, "camera-calibration", CameraCalibration, [])
        if calibration is None:
            raise ValueError(NO_CALIBRATION_FOR_SIDES)
        try:
            return stage_side_of_image_side(side, calibration.matrix_um_per_px)
        except ValueError as exc:
            problem = str(exc)
        raise ValueError(problem)

    # --- captures --------------------------------------------------------------

    def capture_centre(self, well: str) -> WellRef:
        """Record the stage position as the centre of ``well``; a second capture replaces the first.

        Raises:
            ValueError: The well is not on the plate.
            RuntimeError: The stand is not connected (``NOT_CONNECTED``), or the
                stage is about to move or moves (``<name> is running`` or ``<name>
                is waiting``, ``_refuse_if_moving``).
            CapabilityMissingError: The stand has no XY stage.
        """
        name = self._on_plate(well)
        self._refuse_if_moving()
        with self._reading() as microscope:
            if microscope is None:
                raise RuntimeError(NOT_CONNECTED)
            position = microscope.require(XYStage).position_um()
            # After the XY read, in the same block: the label is the turret's at this
            # capture, so that a turn between two captures shows on the Plate screen.
            objective = self._objective_in_place(microscope)
        ref = WellRef(well=name, x_um=position.x_um, y_um=position.y_um)
        kept = tuple(r for r in self.refs if normalise_well(r.well) != name)
        # The objective first: a tab that reads between the two writes sees a well with
        # no entry (unknown), never a new centre with the old objective (FM-151).
        self._capture_objectives = {
            **{w: o for w, o in self._capture_objectives.items() if w != name},
            name: objective,
        }
        self.refs = (*kept, ref)
        self._drop_goto_answer()
        return ref

    @property
    def goto_answer(self) -> GotoAnswer | None:
        """What the last *Go to* said for the row of its well, as it is now (m5 §17.12.3).

        The same value ``status().goto_answer`` carries, without reading the stand: a redraw
        that follows a capture or a registration shows the row's new answer at once and not at
        the next tick.
        """
        with self._lock:
            return self._goto_answer

    def _drop_goto_answer(self) -> None:
        """The row's answer to the last *Go to* is about the centres as they were: a capture or a forgotten centre ends it (m5 §17.12.3).

        For every tab at once, and not a marker each tab keeps (FM-225): ``At A1.`` is true
        until the operator captures A1 or forgets it, and a refusal for an unplaced map is not
        the word of a map whose centres changed. The drive bar's own line, ``goto``, stays
        until the next drive, a plate change, a registration or *Refresh*.
        """
        with self._lock:
            self._goto_answer = None

    @staticmethod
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

    @property
    def capture_objectives(self) -> Mapping[str, str | None]:
        """The turret label read when each captured centre was taken, by well (m5 §17.4.2).

        Only for the wells still in ``refs``: a centre forgotten or dropped with its
        plate leaves no label behind, whichever path dropped it. A well absent from the
        mapping has no recorded objective (a capture restored from a run document), and
        ``None`` is a capture whose label could not be read: the Plate screen says
        ``the objective not known`` for both, never the one in place now.
        """
        held = self._capture_objectives
        return {ref.well: held[ref.well] for ref in self.refs if ref.well in held}

    def capture_wall(self, well: str, side: str) -> WallTouch:
        """Record the stage position as a point of ``well``'s wall at ``side`` of the image.

        ``side`` is a side as the operator sees it on the image (m5 §13.1); the touch
        is recorded in the stage's frame, which is the one the layer takes, mapped with
        the latest usable ``camera-calibration`` at the press. It replaces the earlier
        touch of the same well and the same **stage** side: after a camera turn and a
        new calibration, two image sides can name the same wall.

        Raises:
            ValueError: ``side`` is not left, right, top or bottom; the well is not on
                the plate; no usable calibration (``NO_CALIBRATION_FOR_SIDES``), or a
                camera off a quarter turn (``frames``' own text). Nothing is recorded.
            RuntimeError: As ``capture_centre``.
            CapabilityMissingError: The stand has no XY stage.
        """
        image_side = _image_side(side)
        name = self._on_plate(well)
        self._refuse_if_moving()
        # After the checks above and before the stage is read: a wall that cannot be
        # mapped is refused before it is touched (FM-169: this is the guard, the
        # button's state a courtesy).
        stage_side = self._stage_side(image_side)
        # The mapping read the run document, so the guard above is out of date by a
        # disk read: a jog another tab started meanwhile must be seen before the
        # stage is read, or the wall is recorded where the stage was (FM-181). The
        # first call stays where it is: a busy stage is answered before a missing
        # calibration.
        self._refuse_if_moving()
        with self._reading() as microscope:
            if microscope is None:
                raise RuntimeError(NOT_CONNECTED)
            position = microscope.require(XYStage).position_um()
        touch = WallTouch(
            well=name, side=stage_side, x_um=position.x_um, y_um=position.y_um
        )
        kept = tuple(
            w
            for w in self.walls
            if not (normalise_well(w.well) == name and w.side == stage_side)
        )
        self.walls = (*kept, touch)
        return touch

    def forget(self, well: str | None = None) -> None:
        """Drop the captures of ``well`` (its centre and its walls), or all of them."""
        if well is None:
            self.refs = ()
            self.walls = ()
            self._capture_objectives = {}
            self._drop_goto_answer()
            return
        name = normalise_well(well)
        self.refs = tuple(r for r in self.refs if normalise_well(r.well) != name)
        self.walls = tuple(w for w in self.walls if normalise_well(w.well) != name)
        self._capture_objectives = {
            w: o for w, o in self._capture_objectives.items() if w != name
        }
        self._drop_goto_answer()

    def page_params(self, plugin: str) -> list[str]:
        """The ``key=value`` pairs the page fills itself for ``plugin`` (``PAGE_PARAMS``).

        Raises:
            ValueError: ``scan-plan`` with nothing selected, or with a selection
                on another plate than the registered one; a tool that takes the
                plate while nothing named it (``PLATE_NOT_CHOSEN``);
                ``plate-walls`` on a dry-run page or a square-welled plate
                (``_walls_refusal``), then with fewer than two centres captured or
                more than six, after the plate's gate (m5 §12.3).
        """
        if _needs_plate(plugin) and not self._plate_chosen:
            raise ValueError(PLATE_NOT_CHOSEN)
        if plugin == "plate-walls":
            # The click shows what the button's reason shows: the mode and the plate
            # before the count (m5 §12.3, #375).
            refusal = self._walls_refusal()
            if refusal is not None:
                raise ValueError(refusal)
            # One read of the captures for the count and the pairs: another tab may
            # capture between two reads of `self.refs`.
            refs = self.refs
            problem = walls_centres_problem(len(refs))
            if problem is not None:
                raise ValueError(problem)
            return self._walls_pairs(refs)
        return self._page_pairs(plugin)

    def _page_pairs(self, plugin: str) -> list[str]:
        """``page_params`` without the plate's gate: what the page would fill if the plate were chosen.

        Without the count of ``plate-walls``' centres either: that is the gate's
        (``page_params``), as the plate's is, so that a preset's check of the
        tool's other fields is not refused for it (m5 §12.2).
        """
        if plugin == "scan-plan":
            if not self.selection:
                raise ValueError("select at least one well first")
            self._refuse_another_registered_plate(self._document()[0])
            return [f"wells={','.join(self.selection)}"]
        if plugin == "plate-registration":
            return self._registration_pairs(self.refs, self.walls)
        if plugin == "plate-walls":
            return self._walls_pairs(self.refs)
        if plugin in ("plate-finding", "plate-orientation"):
            return [self._orientation_pair()]
        return []

    def _orientation_pair(self) -> str:
        """``orientation=<value>``, the *Plate lies* choice as every plate tool takes it (m5 §16 D5).

        Read from the run document at the click, as ``goto`` reads the plate: a turn
        made since the last view is the one a fit or a rename is given.
        """
        self._registered_plate(self._document()[0])
        return f"orientation={self.orientation}"

    def _dump_refs(self, refs: Sequence[WellRef]) -> list[str]:
        """The ``plate`` and ``refs`` pairs of the two tools that register from captured centres.

        One place dumps them, so that ``plate-registration`` and ``plate-walls``
        are given the same text for the same captures, and a step and a click agree.
        """
        dumped = json.dumps([r.model_dump(mode="json") for r in refs])
        return [f"plate={self._plate}", f"refs={dumped}"]

    def _walls_pairs(self, refs: Sequence[WellRef]) -> list[str]:
        """The pairs of ``plate-walls`` for this plate: the centres, and the orientation they are named for (m5 §16 D5)."""
        return [*self._dump_refs(refs), self._orientation_pair()]

    def _registration_pairs(
        self, refs: Sequence[WellRef], walls: Sequence[WallTouch]
    ) -> list[str]:
        """The pairs of ``plate-registration`` for this plate: one place dumps them, so a step and a click agree.

        The captures are named for the orientation the page shows (a turn renames
        them, m5 §16 D6), so the fit is told the same one.
        """
        dumped_walls = json.dumps([w.model_dump(mode="json") for w in walls])
        return [
            *self._dump_refs(refs),
            f"walls={dumped_walls}",
            self._orientation_pair(),
        ]

    # --- presets (m5 §10.5) -----------------------------------------------------------

    @property
    def preset(self) -> LoadedPreset | None:
        """The preset loaded on the page, or ``None``; every tab sees it."""
        with self._lock:
            return self._preset

    def presets(self) -> tuple[PresetFile, ...]:
        """The presets of this stand's folders, a broken file with its error (never read by the tick)."""
        return list_presets(self._profile)

    def load_preset(self, source: str) -> LoadedPreset:
        """Apply the preset ``source`` names (a name or a ``.toml`` path) and keep it as the loaded one.

        The plate and the wells are applied, and the pairs are for the view to put
        in the tools' fields; every mismatch is a line of the result, never a
        refusal. It needs no stand and is allowed while an activity goes: it reaches
        no device, and a run in flight has already read its pairs.

        A plate that this page holds captures on is not changed for a preset of
        another one, and neither are its wells: ``choose_plate`` would drop the
        captures, which are measured and cannot be brought back by a click.

        Raises:
            PresetError: No such preset, or the file cannot be read or is invalid;
                the message is the diagnosis, on one line.
        """
        file = read_preset(source, self._profile)
        models: dict[str, type[BaseModel]] = {
            name: entry.plugin.Params
            for name, entry in self._registry().plugins.items()
        }
        check = check_preset(
            file,
            models,
            stand=self._profile.microscope.name,
            registered=registered_plate(self._document()[0]),
        )
        mismatches = list(check.mismatches)
        plate, wells = check.plate, check.wells
        if plate is not None and plate != self._plate and (self.refs or self.walls):
            mismatches.append(
                f"preset {file.name} is for a {plate} plate; this page has captures "
                f"on a {self._plate} plate: its plate and wells are not applied"
            )
            plate = wells = None
        if plate is not None:
            self.choose_plate(plate)
        selection: tuple[str, ...] | None = None
        if wells is not None:
            try:
                self.select_text(wells)
            except ValueError as exc:
                mismatches.append(f"preset {file.name}: wells {wells}: {exc}")
            else:
                selection = self.selection
        loaded = LoadedPreset(
            file=file,
            check=check,
            fields={
                plugin: dict(item.split("=", 1) for item in items)
                for plugin, items in check.params.items()
            },
            selection=selection,
            mismatches=tuple(mismatches),
        )
        with self._lock:
            self._preset = loaded
        return loaded

    def forget_preset(self) -> None:
        """No preset is loaded: a run records none, and the next step suggests none."""
        with self._lock:
            self._preset = None

    def save_preset(
        self,
        name: str,
        fields: Mapping[str, Sequence[str]],
        wells: str,
        *,
        overwrite: bool = False,
    ) -> LoadedPreset:
        """Save the page's choices as the preset ``name`` and make it the loaded one.

        ``fields`` are the ``key=value`` pairs of each tool's non-empty fields, as
        a run collects them. Each tool's pairs must be ones its ``Params`` accepts,
        so that a preset its next run would refuse is never written. What the page
        itself fills when a tool runs (``PAGE_PARAMS``: the wells, the plate and the
        captures) is added for that check only, since a tool's other fields cannot
        be checked without it; the wells it adds when none are selected are a
        stand-in, and the preset keeps none.

        ``wells`` is the *Wells* box's text: kept as typed when it names exactly the
        selection (``A1:D6`` stays ``A1:D6``), else the selection is joined. With
        no selection the preset has no wells.

        Raises:
            PresetError: The name or a value is refused (nothing is written), the
                file cannot be written, or the name is taken and ``overwrite`` is
                false (``PresetExistsError``).
        """
        check_name(name)
        plugins = self._registry().plugins
        params: dict[str, tuple[str, ...]] = {}
        for plugin, pairs in fields.items():
            if not pairs:
                continue
            entry = plugins.get(plugin)
            if entry is None:
                raise PresetError(f"no plugin named {plugin}; nothing saved")
            for pair in pairs:
                key = pair.partition("=")[0]
                if key in NOT_IN_PARAMS.get(plugin, {}):
                    raise PresetError(
                        f"{plugin}: {key} is not kept under params: "
                        f"{NOT_IN_PARAMS[plugin][key]}; nothing saved"
                    )
            try:
                parse_params(
                    entry.plugin.Params, [*pairs, *self._pairs_the_page_adds(plugin)]
                )
            except ParamsError as exc:
                raise PresetError(
                    f"{plugin}: {'; '.join(exc.problems)}; nothing saved"
                ) from None
            params[plugin] = tuple(pairs)
        preset = Preset(
            stand=self._profile.microscope.name,
            # The placeholder is not a plate anyone named: written down, it would be
            # read back as a deliberate choice, and the load that follows (and any
            # later load) would confirm it and open the gate (m5 §11.3).
            plate=self._plate if self._plate_chosen else None,
            wells=self._wells_to_save(wells),
            saved_utc=datetime.now(timezone.utc).replace(microsecond=0),
            params=params,
        )
        path = write_preset(name, preset, self._profile, overwrite=overwrite)
        return self.load_preset(str(path))

    def _pairs_the_page_adds(self, plugin: str) -> list[str]:
        """What a run of ``plugin`` adds to its fields, so that its other fields can be checked alone."""
        if plugin not in PAGE_PARAMS:
            return []
        try:
            return self._page_pairs(plugin)
        except ValueError:
            # `scan-plan` with nothing selected, or a selection on another plate than
            # the registered one: a run is refused for that, a preset is not (it keeps
            # no wells then). Its other fields still need a well to be looked at. The
            # plate's gate is not asked: a preset is not a run (m5 §11.3), and the
            # fields are checked against the pairs the page would fill.
            return ["wells=A1"]

    def _wells_to_save(self, text: str) -> str | None:
        """The ``wells`` a preset keeps: the box's text when it names the selection, else the selection."""
        if not self.selection:
            return None
        typed = text.strip()
        if typed and "\n" not in typed and "\r" not in typed:
            try:
                if parse_wells(self._plate, typed) == self.selection:
                    return typed
            except ValueError:
                pass
        return ",".join(self.selection)

    # --- runs, stop, status ---------------------------------------------------------

    def run(
        self,
        plugin: str,
        params: Sequence[str],
        *,
        resume: bool = False,
        afresh: bool = False,
        count_cells: Sequence[str] | None = None,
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
        self._refuse_if_busy()
        # Read at the click, not when the worker starts: the preset the operator
        # saw loaded is the one the record names (m5 §10.5).
        loaded = self.preset
        preset = None if loaded is None else loaded.file.name
        prepared = self._prepare(plugin, params, resume=resume, afresh=afresh)
        if isinstance(prepared, str):
            self._set_outcome(prepared)
            return
        entry, parsed, planned = prepared
        counting: _Counting | str | None = None
        if count_cells is not None:
            counting = self._counting(count_cells)
        if isinstance(counting, _Counting):
            self._start_activity(
                plugin,
                lambda event: self._count_as_it_scans(
                    counting, entry, parsed, event, preset, resume, planned
                ),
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
                plugin, entry, parsed, event, preset, resume=resume, planned=planned
            ).outcome

        self._start_activity(plugin, body)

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
        doc, unreadable = self._document()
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
        """
        if self._microscope is None:
            return f"{plugin}: {NOT_CONNECTED}"
        if (resume or afresh) and self._halted():
            # The run would fail at its first move: a resume's record keeps its checkpoint,
            # but a run afresh has already written over it by then (m5 §17.12 D17). The
            # buttons wait for *Resume*; a click that arrives anyway is refused here (FM-169).
            return f"{tool_title(plugin)}: {SCAN_HALTED}"
        if _needs_plate(plugin) and not self._plate_chosen:
            # The controller's own refusal (FM-169): a click on a disabled button
            # still arrives here, and so does a call that spells `plate=` itself. The
            # stand's being closed is the reason that holds longer, so it came first.
            return f"{plugin}: {PLATE_NOT_CHOSEN}"
        if plugin == "plate-walls" and (refusal := self._walls_refusal()) is not None:
            # The plugin refuses a dry run and square wells too, but its refusal is a
            # `failed` record, and the latest attempt decides the `plate` slot (m5
            # §11.4): a usable plate would be replaced by a failure. The page refuses
            # first, nothing written, before the parameters are read (FM-169, m5 §12.3).
            return f"{plugin}: {refusal}"
        if plugin == "timing" and (refusal := self._timing_refusal()) is not None:
            # `timing` refuses a dry run too, and its refusal is a `failed` record that
            # replaces any usable `timings` (§11.4): *Measure the time*'s view waits for it,
            # but a click that arrives anyway (FM-169) or a tab on another page's state would
            # write one. Refused here first, nothing written, before the parameters are read
            # (m5 §17.12.11 D33). It says the tool by its title, as the outcome line does (D20).
            return f"{tool_title(plugin)}: {refusal}"
        if plugin == "objective-offsets" and (
            refusal := self._offsets_refusal(self._document()[0])
        ):
            # The tool refuses a dry run and a plate it cannot measure from too, but its refusal
            # is a `failed` record that replaces a usable result (§11.4): the page refuses first,
            # nothing written, before the parameters are read (FM-169, FM-206, m5 §18.2 D8). A
            # document that cannot be read is read again below, and refused with its error.
            return f"{tool_title(plugin)}: {refusal}"
        if plugin == "plate-registration" and (
            refusal := self._registration_objective_refusal(params)
        ):
            # The centres were captured with another objective than the one in place, or
            # with two (m5 §17.12 D13, #373): the same refusal the view shows before the
            # click, here before anything starts or is written (FM-169). It says the tool
            # by its title, as the outcome line does (D20).
            return f"{tool_title(plugin)}: {refusal}"
        profile = self._profile.microscope.name
        dry_run = self._dry_run
        if doc_path is None:
            # A map scan of the page's own document is given the focus map the page kept, before
            # the pairs are parsed (m5 §25 D3): the tool refuses ``cell_focus=map`` without one.
            params = self._with_kept_focus_map(plugin, params)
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
                chosen = self._plan_calibration_for(doc, parsed)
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

    def _halted(self) -> bool:
        """Whether the stand is halted now (a STOP not yet cleared by ``resume()``), read inside a read a Disconnect waits for.

        It reads ``Microscope.state()``, which reads every device, for one executor flag, and
        there is no ``halted`` on the facade to read instead (m5 §17.12.11, measured on
        ``main`` at ``909db32``): ``Executor.halted`` is private to ``Microscope``, and a
        property on the facade would be a public accessor in ``smc.hardware`` for 0.4 ms at an
        idle click (FM-239). ``run()`` has refused a busy page before it gets here
        (``_refuse_if_busy``), so no activity holds the camera and the read waits for nothing.
        It runs only for a resume or a run afresh, once per click.
        """
        with self._reading() as microscope:
            return microscope is not None and microscope.state().halted

    def _registration_objective_refusal(self, params: Sequence[str]) -> str | None:
        """Why the registration of the page's own captures is refused for their objectives, or ``None`` (m5 §17.12 D13).

        Only when the ``refs`` of ``params`` are the page's captures (``_are_the_refs``): a
        registration from the profile's sample, or from references typed in a terminal's
        words, is not about captures made on this page. The objective in place is read now,
        as ``capture_centre`` reads it, inside a read a Disconnect waits for. A turret that
        cannot be read, or a stand that is closed, refuses nothing here: the stand's own
        refusal comes first, and the tool's ``assumed`` says the objective.
        """
        refs = self.refs
        if not refs:
            return None
        found = _refs_pair(params)
        if found is None or not _are_the_refs(found, refs):
            return None
        return register_objective_refusal(self.capture_objectives, self._turret_label())

    def _turret_label(self, *, log_failure: bool = True) -> str | None:
        """The objective in place, read from the turret now; ``None`` when the stand is closed or the read fails."""
        with self._reading() as microscope:
            if microscope is None:
                return None
            return self._objective_in_place(microscope, log_failure=log_failure)

    def run_chain(
        self,
        plugins: Sequence[str],
        params: Mapping[str, Sequence[str]],
        *,
        label: str = RUN_ALL_LABEL,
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

        Raises:
            RuntimeError: An activity is going (``<name> is running``), or the page is
                closed.
        """
        self._refuse_if_busy()
        if self._microscope is None:
            self._set_outcome(f"{label}: {NOT_CONNECTED}")
            return
        if not plugins:
            # The view passes none when no Results tool loaded, and a click on its disabled
            # button still arrives here (FM-169): "every step is done" would be false.
            self._set_outcome(f"{label}: no step was asked for")
            return
        # Read now and not from a view's list, which a second tab may have made stale: a tool
        # that is `ok` here is never run again by the chain.
        doc, unreadable = self._document()
        if unreadable is not None:
            # `_document()` answers an unreadable file with an empty one, which would read every
            # tool as `not run` and run the ones that are `ok` again over a lock that is gone by
            # the time `_prepare` reads it (FM-24). `_prepare` refuses such a document at the
            # first tool; the chain refuses it before it decides what is left.
            self._set_outcome(f"{label}: {_flat(unreadable)}")
            return
        left = self._chain_left(plugins, doc)
        if not left:
            self._set_outcome(f"{label}: nothing is left: every step is done")
            return
        if (dropped := self._chain_drops_a_checkpoint(left, doc)) is not None:
            # A chain is one click: it never makes out of date a checkpoint that `--resume`
            # (or *Continue the scan*) could still continue (FM-172, adversarial review of
            # #470: *Measure the time* lays the fields out again, and the stopped scan read them).
            self._set_outcome(f"{label}: {dropped}")
            return
        # Read at the click, as `run` reads it: every record of the chain names the preset
        # the operator saw loaded (m5 §10.5).
        loaded = self.preset
        preset = None if loaded is None else loaded.file.name
        pairs = {tool: tuple(given) for tool, given in params.items()}
        self._start_activity(
            left[0], lambda event: self._run_chain(left, pairs, preset, event, label)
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
        checklist = {item.slot: item.state for item in self._checklist(doc)}
        registry = self._registry().plugins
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
        feeders = self._checkpoint_feeders(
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
                f"{self._end_word(stage, status, doc)} {tool_title(stage)} out of date: {way}"
            )
        return None

    def _end_word(self, stage: str, status: StageStatus, doc: RunDocument) -> str:
        """The word for how ``stage`` ended: the Scan screen's for the scan, else the record's status (found on the one-off session of #499).

        A STOP that lands in a move ends the scan's record ``failed`` (FM-64) and the Scan screen
        says ``Stopped by STOP``: a note that said ``the failed scan`` beside it would name one
        state two ways. The scan's ``ScanEnd.kind`` is the word the screen uses; any other stage
        has only its record.
        """
        if stage == "scan":
            end = self._scan_end(doc)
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
        plugins = self._registry().plugins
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

    def _checkpoint_feeders(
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
        registry = self._registry().plugins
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
            if turn is not None and (not ended or ended[-1].plugin != turn):
                ended.append(
                    ChainEnd(turn, "failed", f"{tool_title(turn)} failed: {text}")
                )
            return f"{label}: {text}"
        finally:
            with self._lock:
                self._chain = ChainStatus(tools, tuple(ended), None, label)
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
        self, name: str, body: Callable[[threading.Event], str]
    ) -> threading.Event:
        """Start the activity ``name`` on the daemon worker; ``body`` returns its outcome text.

        Returns the activity's event, which ends it when set: a caller that must
        tell its own activity from another one (``live``) keeps it.

        Every action that reaches the stand through a call that may last is such
        an activity (m5 §2.1): it holds ``_current_run`` under its name, so that a
        second one is refused and ``stop()``, ``resume()``, ``close()`` and
        ``join()`` treat it as they treat a run. The lock discipline is that of the
        class: ``_lock`` guards the activity's name, the progress, the outcome and
        what the activity keeps, and is never held across a device call.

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
                args=(name, body, event),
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
    ) -> None:
        """The worker's body: the activity, and its outcome as text before anything else ends."""
        outcome = f"{name}: ended without an outcome"
        try:
            outcome = body(event)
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
                # The run's last frame is kept although no session took it, and
                # nothing of the run is left to replace a later snap's (m3 §25.5).
                failed = self._keep_shown()
                # After the activity's own writes (a run's record is on disk by now),
                # so a session that sees the count change reads them.
                self._ended += 1
            if failed is not None:
                log.warning("%s", failed)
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
            return GotoAnswer(asked.well, "at", asked.estimated, "")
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
        its worker (m5 §27.2 D6).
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

    def _with_kept_focus_map(self, plugin: str, params: Sequence[str]) -> list[str]:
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
            doc, unreadable = self._document()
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
    ) -> _Ended:
        """``_run_plugin`` without what it does after the run: the run and its outcome.

        The run document is ``doc_path`` when one is given and the page's own otherwise (m5
        §18.6 D14); a plate tool's follow-up reads the page's own document after it, so it is
        for a run into that document alone.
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
        # The orientation the page names the captures for, read before a rename runs:
        # what its end compares with (m5 §16 D6). Any provider of `plate` refreshes the
        # orientation kept for the tick, so only the rename needs the one before.
        turned_from = (
            self._read_orientation(self._document()[0])
            if plugin == "plate-orientation"
            else None
        )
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
            note = ""
            if record.provides == "plate" and doc_path is None:
                note = self._follow_plate(turned_from)
            # The card's lines, read once: the strip's tail and a chain's both say them.
            assumed = _card(record).assumed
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
        return _Ended(f"{title} failed: {line}", "failed", detail=line)

    def _follow_plate(self, turned_from: PlateOrientation | None) -> str:
        """After a ``done`` provider of ``plate``: keep its orientation, and follow a turn; what the strip adds.

        On the worker, before the activity ends: no capture can be taken meanwhile
        (``_refuse_if_moving`` refuses one while an activity goes), and the tabs
        redraw from the renamed captures when they see the end.

        A turn (``turned_from`` is the orientation before a ``plate-orientation`` run,
        and the plate now lies the other way) renames the captures through
        ``turned_well``: they are positions, which a turn does not move, and their
        names follow the plate (m5 §16 D6). ``current`` is cleared, since the well the
        buttons named is not the one under them any more. The selection keeps its
        names (a well chosen as B3 is the printed B3, m3 §24 D10), and the strip says
        so once, when there is one.
        """
        registered = self._registered_plate(self._document()[0])
        if (
            turned_from is None
            or registered is None
            or registered.orientation == turned_from
        ):
            return ""
        self._orientation = registered.orientation
        self._rename_captures()
        self.current = None
        return f"; {SELECTION_KEPT_ITS_NAMES}" if self.selection else ""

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

    def _reading(self) -> _Reading:
        """The registration of a lock-free read: ``with self._reading() as microscope:``.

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

    def connect(self) -> None:
        """Open the profile's stand on the worker, as the activity ``connect``.

        Its outcome is ``connect: <stand> connected, <n> devices``, or what the
        opener raised, as one line (a stand that NIS-Elements holds). STOP pressed
        while it opens halts the new facade once it is kept. A connect that ends
        after ``close()`` gave up waiting releases what it opened: a stand is never
        left open with no owner. ``release()`` waits for it once more, bounded, and
        says what became of it, because that late release only runs while the
        process lives.

        Raises:
            RuntimeError: The page is closed, or an activity is going (``<name> is
                running``).
        """
        self._refuse_if_busy()
        if self._microscope is not None:
            self._set_outcome(
                f"connect: {self._profile.microscope.name} is already connected"
            )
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
            return f"connect: {type(exc).__name__}: {_one_line(exc)}"
        with self._lock:
            closed = self._closed
            if not closed:
                self._microscope = microscope
                # A new facade is not halted, and its light is read again.
                self._stop_note = None
                self._light_lacks_found = None
                self._light_read_raised = None
                self._labels_failure_logged = False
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
        self._refuse_if_busy()
        if self._microscope is None:
            self._set_outcome(f"disconnect: {NOT_CONNECTED}")
            return
        self._start_activity("disconnect", self._disconnect)

    def _disconnect(self, event: threading.Event) -> str:
        """``disconnect``'s body on the worker: the drop under the lock, the wait and the close outside it."""
        with self._lock:
            microscope, self._microscope = self._microscope, None
            self._light_lacks_found = None
            self._light_read_raised = None
            self._labels_failure_logged = False
        if microscope is None:  # unreachable: only an activity drops it
            return f"disconnect: {NOT_CONNECTED}"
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
        self._refuse_if_busy()
        reason = self.lacks(Camera)
        if reason is not None:
            self._set_outcome(f"snap: {reason}")
            return
        self._start_activity("snap", self._snap)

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
            self._refuse_if_busy()
            reason = self.lacks(Camera)
            if reason is not None:
                self._set_outcome(f"live: {reason}")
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
        is its outcome, and live goes on; only a frame that fails ends live.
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
        if waiting is None:
            return outcome
        if ran is not None:
            return f"{outcome}; {ran}"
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
        runs when the loop has ended takes none: no frame follows it.
        """
        started = time.monotonic()
        frames = 0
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
                return _then(f"live ended after {frames} frames: {taken}", last)
            frames += 1
            # Not on the progress queue: its only reader is a session's tick, and a
            # live view outlives every session, so with no tab open it would grow by
            # ten items a second for as long as the camera runs. The latest count is
            # all ``status()`` ever keeps of a queue.
            with self._lock:
                self._progress = Progress(
                    plugin="live", done=frames, total=None, message="frames"
                )
            event.wait(max(0.0, LIVE_PERIOD_S - (time.monotonic() - began)))
        return _then(
            f"live ended: {frames} frames in {time.monotonic() - started:.1f} s", last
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

    def _take_frame(self, series: int | None = None) -> Frame | str:
        """One frame, kept as ``frame()`` and returned; or the failure as text, with no prefix.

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
            state = microscope.state()
            kept = np.array(image)
            kept.flags.writeable = False
            height, width = kept.shape
            summary = (
                f"{height}x{width} {kept.dtype}, exposure {exposure_ms:g} ms, "
                f"min {int(kept.min())}, max {int(kept.max())}"
            )
            taken_utc = datetime.now(timezone.utc)
            xy_um = None if state.xy is None else (state.xy.x_um, state.xy.y_um)
            with self._lock:
                previous = self._frame
                taken = Frame(
                    number=1 if previous is None else previous.number + 1,
                    image=cast("npt.NDArray[np.uint8] | npt.NDArray[np.uint16]", kept),
                    bit_depth=bit_depth,
                    exposure_ms=exposure_ms,
                    # 0.0 is the camera (or a failed read) saying "unknown".
                    pixel_size_um=state.pixel_size_um or 0.0,
                    xy_um=xy_um,
                    taken_utc=taken_utc,
                    summary=summary,
                    series=series,
                )
                self._frame = taken
        except Exception as exc:
            return f"{type(exc).__name__}: {_one_line(exc)}"
        return taken

    # --- drive (m5 §6.3) ---------------------------------------------------------

    def jog_xy(self, dx_um: float, dy_um: float) -> None:
        """``smc stage jog dx dy``: one activity per click, or between two frames of live.

        With the autofocus on, a jog that may leave a well switches it off first
        (m5 §6.6): a lock carried over a wall drives Z to the next well's plane. The
        wells and whether the map places the plate are read here, at the click, as
        ``goto`` reads them; the stage's position is read on the worker, just before
        the move. An unreadable run document counts as a map that does not place the
        plate (FM-19).

        Raises:
            RuntimeError: Another activity is going (``<name> is running``), the
                page is closed, or live is ending or holds a waiting action.
        """
        doc, unreadable = self._document()
        geometries, pose = self._geometries(doc)
        placed = unreadable is None and (
            pose.kind in ("registered", "seed")
            or (pose.kind == "estimated" and self._plate_chosen)
        )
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

    def jog_z(self, dz_um: float) -> None:
        """``smc z jog dz``; the layer's interlock suspends and relocks a locked autofocus (FM-12).

        Raises:
            RuntimeError: As ``jog_xy``.
        """
        self._drive("z jog", ZStage, lambda: drive.jog_z(self._stand(), dz_um))

    def objective(self, label: str, *, confirm: bool) -> None:
        """``smc objective set label``: the turret turns only with ``confirm`` (FM-14).

        The page passes the ``confirm`` its *Turn the turret* button gives; without
        it the layer refuses and the refusal is the outcome.

        The turn is capped at the registration's focus where the stand's profile
        puts the new objective's glass plane under it (m2 §15.7): the ceiling is
        built inside the action, from the run document as it is when the turn
        runs, never from the one the click saw.

        Raises:
            RuntimeError: As ``jog_xy``.
        """
        self._drive(
            "objective set",
            ObjectiveTurret,
            lambda: self._turn_body(label, confirm=confirm),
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
        doc, unreadable = self._document()
        ceiling = turn_ceiling(
            stand.profile.focus_plane.glass_under_focus_of,
            self._registered_plate(doc),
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

    def autofocus(self, on: bool) -> None:
        """``smc autofocus engage`` or ``disengage``; switching off runs while halted.

        Raises:
            RuntimeError: As ``jog_xy``.
        """
        if on:
            self._drive(
                "autofocus engage",
                Autofocus,
                lambda: drive.engage_autofocus(self._stand()),
            )
        else:
            self._drive(
                "autofocus disengage",
                Autofocus,
                lambda: drive.disengage_autofocus(self._stand()),
                switch_off=True,
            )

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
        with self._reading() as microscope:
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
        with self._reading() as microscope:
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
    ) -> None:
        """What every drive action does, in m5 §6.3's order.

        The page is closed; another activity than this page's live goes; the stand
        lacks the capability (an outcome, nothing starts or waits); live goes (the
        action is handed to its worker); else the action is an activity of its own.
        ``lacks`` is a second reason after ``lacks(capability)``. ``switch_off`` is
        ``True`` for ``light off`` and ``autofocus disengage`` only: handed to the
        live worker, such an action is still run when live ends (#295), where any
        other is dropped.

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
            self._set_outcome(f"{name}: {reason}")
            return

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
                self._drive_waiting = _Handed(name, outcome, switch_off)
            return
        self._start_activity(name, lambda event: outcome())

    @staticmethod
    def _drive_outcome(name: str, action: Callable[[], DriveResult]) -> str:
        """Run ``action``; its outcome text, an exception kept only as text (FM-98)."""
        try:
            result = action()
        except Exception as exc:
            return f"{name}: {type(exc).__name__}: {_one_line(exc)}"
        return f"{name}: {result.text}"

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
        """
        current = self._current_run
        if current is not None:
            current[1].set()
        prefix = "" if current is None else f"{tool_title(current[0])} told to stop; "
        autofocus: str | None = None
        with self._reading() as microscope:
            try:
                if microscope is None:
                    note = f"{prefix}{NOT_CONNECTED}: nothing to stop"
                else:
                    # A dict read, no device and no lock: the label of the autofocus
                    # the stop switches off first, for the refusal's note below.
                    autofocus = microscope.roles.get(Role.autofocus)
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
        # Kept before it is logged: the stop is sent, and a handler that blocks (a
        # Windows console in QuickEdit) must not keep the page from its note (FM-148).
        self._stop_note = note
        log.info("stop: %s", note)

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

    def status(self) -> PageStatus:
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
        return PageStatus(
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

    def map_cells(self) -> MapCells | None:
        """D7: ``None`` when ``cells`` is not usable; read once per record, for a redraw.

        The run document is read and its usable ``cells`` record taken; the cells file is read
        only when that record's end is not the one kept, and the cells are thinned to every
        k-th over ``MAP_CELLS_UP_TO``. The result is kept under the page's lock and shared by
        every session (FM-151); the file is never read on a tick (FM-145). A file that cannot
        be read is no cells for the map, never an exception: it is data (FM-125), and the
        Results screen says what is wrong with it.
        """
        doc, unreadable = self._document()
        if unreadable is not None:
            return None
        record = doc.provider("cells")
        if record is None or self._unusable(doc, "cells") is not None:
            return None
        ended = record.finished_utc
        if ended is None:
            return None
        with self._lock:
            kept = self._map_cells
        if kept is not None and kept.ended_utc == ended:
            return kept
        problems: list[str] = []
        result: CellsResult | None = self._slot(doc, "cells", CellsResult, problems)
        if result is None:
            return None
        try:
            cells = load_cells(self.run_doc.parent, result)
        except ValueError as exc:
            log.info("the map shows no cells: %s", _one_line(exc))
            return None
        thinned, every = thin_cells(
            [MapCell(cell.x_um, cell.y_um) for cell in cells], MAP_CELLS_UP_TO
        )
        found = MapCells(cells=thinned, every=every, total=len(cells), ended_utc=ended)
        with self._lock:
            self._map_cells = found
        return found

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
        with self._reading() as microscope:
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
                autofocus_locked: bool | None = None
                if microscope.has(Autofocus) and autofocus_known(state):
                    if not state.autofocus_engaged:
                        autofocus_locked = False
                    elif state.autofocus_locked:
                        autofocus_locked = True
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
            return
        plugin = current[0]
        self.stop()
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

    def _refuse_if_moving(self) -> None:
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

    def _refuse_if_busy(self) -> None:
        if self._closed:
            raise RuntimeError("the page is closed")
        current = self._current_run
        if current is not None:
            raise RuntimeError(f"{current[0]} is running")

    def _set_outcome(self, outcome: str) -> None:
        with self._lock:
            self._outcome = outcome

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

    # --- the recipe (m5 §28) -------------------------------------------------------------

    def run_recipe(self, recipe: Recipe = PLATE_TO_NIS) -> None:
        """*Run the recipe*: from where its timeline stands to its next ask or its end, as one activity (m5 §28.3).

        The click is stamped first: when the recipe waits at an ask, the answer it writes
        carries the time the operator pressed the button, not the time the worker got to it
        (ADR-0012 *The time budget*). Then the page is refused when an activity goes, Live
        included (``live is running``: the stand is the operator's until they end it, §5.2),
        the preset is read once, and one activity starts whose worker is ``_run_recipe``. The
        activity is named after the action going (``_begin_tool``), so that the strip, STOP and
        a second run name it; its outcome is the recipe's line, never an exception (FM-98).

        Raises:
            RuntimeError: An activity is going (``<name> is running``), or the page is closed.
        """
        clicked = datetime.now(timezone.utc)
        self._refuse_if_busy()
        loaded = self.preset
        self._start_activity(
            RUN_THE_RECIPE,
            lambda event: self._run_recipe(recipe, clicked, loaded, event),
        )

    def _run_recipe(
        self,
        recipe: Recipe,
        clicked: datetime,
        loaded: LoadedPreset | None,
        event: threading.Event,
    ) -> str:
        """The recipe's worker: its steps from where the timeline stands; the outcome as text.

        Whatever the recipe's own code raises (a write of the timeline that failed, a bug of a
        step's text) is the outcome ``Run the recipe: <Type>: <message>``, the text and never
        the exception (FM-98); the action and the step it left open are ended ``failed`` when
        the timeline can still be written, so that their minutes are counted and the next click
        runs the step again.
        """
        at = _RecipeAt()
        try:
            return self._recipe_steps(recipe, clicked, loaded, event, at)
        except Exception as exc:
            text = f"{type(exc).__name__}: {_one_line(exc)}"
            log.warning("%s: %s", RUN_THE_RECIPE, text)
            self._close_after_a_fault(recipe, at, text)
            self._publish_recipe(recipe, at, text)
            return f"{RUN_THE_RECIPE}: {text}"

    def _recipe_steps(
        self,
        recipe: Recipe,
        clicked: datetime,
        loaded: LoadedPreset | None,
        event: threading.Event,
        at: _RecipeAt,
    ) -> str:
        """``_run_recipe`` without its guard: m5 §28.3's worker, step by step."""
        doc, unreadable = self._document()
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
        start = next_position(recipe, timeline)
        if start is None:
            return self._recipe_end(
                recipe,
                at,
                f"done: {self._export_file(doc)}; a new plate needs a new run document",
            )
        dropped = self._recipe_drops_a_checkpoint(recipe, start, doc)
        if dropped is not None:
            # A recipe is one click over tools the operator does not name, as a chain is: it
            # never puts out of date a checkpoint that Continue the scan or --resume could
            # still continue (FM-236, FM-172). Refused before anything is written, the
            # answer to an ask included.
            return self._recipe_end(recipe, at, dropped)
        asked = pending_ask(recipe, timeline)
        if asked is not None:
            timeline = self._recipe_event(
                recipe,
                "answered",
                recipe.steps[start.step].key,
                action_name(asked),
                utc=clicked,
            )
        dry_end = self._dry_run_end(recipe)
        while True:
            position = next_position(recipe, timeline)
            if position is None:
                return self._recipe_done(recipe, at, timeline)
            if dry_end is not None and position.step > dry_end:
                return self._recipe_end(recipe, at, RECIPE_DRY_RUN_END)
            step = recipe.steps[position.step]
            facts = self._recipe_facts()
            if isinstance(facts, str):
                # A run document held for longer than the retries (FM-24) reads as an empty
                # one: a check or a pair judged on it would be wrong. The click ends with the
                # document's words and writes nothing; the next one goes on from here.
                return self._recipe_end(recipe, at, f"run document: {_flat(facts)}")
            at.step, at.key, at.title = position.step, step.key, step.title(facts)
            if not _step_open(step.key, timeline):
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
                    continue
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
                at.open = False
                self._publish_recipe(
                    recipe, at, f"stopped before {name}: STOP was pressed"
                )
                return f"{RUN_THE_RECIPE} stopped before {name}: STOP was pressed"
            if isinstance(action, Ask):
                text = action.text(facts)
                timeline = self._recipe_event(
                    recipe, "asked", step.key, name, text=text
                )
                # The activity ends here (D7): the stand is the operator's until the next click.
                self._publish_recipe(recipe, at, text, asking=True)
                return f"{RUN_THE_RECIPE}: {text}"
            timeline = self._recipe_event(recipe, "started", step.key, name)
            at.action = name
            self._publish_recipe(recipe, at, f"{name}…")
            how, outcome = self._recipe_action(
                step, action, facts, timeline, loaded, event
            )
            timeline = self._recipe_event(
                recipe, "ended", step.key, name, how=how, text=outcome
            )
            at.action = None
            if how != "done":
                # A failed or refused action ends its step and the recipe, with its own words
                # (D8): the next click runs the step again from its first action not an ask.
                return self._recipe_stopped(recipe, at, how, outcome)

    def _recipe_action(
        self,
        step: Step,
        action: Connect | GoTo | Turn | Run,
        facts: RecipeFacts,
        timeline: RecipeTimeline,
        loaded: LoadedPreset | None,
        event: threading.Event,
    ) -> tuple[RecipeEnd, str]:
        """One action on the worker: how it ended and its outcome, the plugin's own words (m5 §28.3)."""
        if isinstance(action, Connect):
            return self._recipe_connect(event)
        if isinstance(action, GoTo):
            return self._recipe_goto(facts, event)
        if isinstance(action, Turn):
            return self._recipe_turn(step, action, facts, timeline, event)
        return self._recipe_run(step, action, facts, timeline, loaded, event)

    def _recipe_connect(self, event: threading.Event) -> tuple[RecipeEnd, str]:
        """``Connect``: the body ``connect()`` starts, when the stand is closed; done when it is open."""
        stand = self._profile.microscope.name
        if self._microscope is not None:
            return "done", f"connect: {stand} is already connected"
        self._begin_tool("connect", event)
        outcome = self._connect(event)
        return ("done" if self._microscope is not None else "failed"), outcome

    def _recipe_goto(
        self, facts: RecipeFacts, event: threading.Event
    ) -> tuple[RecipeEnd, str]:
        """``GoTo``: the centre of the first well clicked, with the parameters a click on the map sends (``_goto_params``)."""
        title = tool_title("goto-well")
        if not facts.wells:
            return "refused", f"{title}: {SELECT_WELLS}"
        try:
            _name, params, _going, _estimated = self._goto_params(
                facts.wells[0], "centre"
            )
        except (ValueError, RuntimeError) as exc:
            return "refused", f"{title}: {_one_line(exc)}"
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

        The operator's answer to the first ask is the confirmation of both turns: it names
        them, and this is the call site that reads as deliberate. A turn that did not reach
        what it was asked (Z not brought back, a ceiling not reached, a condenser that did
        not follow) ends the step with the layer's words, so that the operator reads them
        before focusing. The next click finds the label in place and turns nothing (the
        layer lowers and caps Z only within a turn), so it says the earlier words again with
        the label: they are what the focus that follows must take into account.
        """
        name = "objective set"
        label = (
            facts.register_objective
            if action.to == "register"
            else facts.scan_objective
        )
        if label is None:
            return "refused", f"{name}: the profile names no [recipe] objectives"
        if facts.objective == label:
            earlier = _last_end(timeline, step.key, action_name(action))
            if earlier is not None and earlier.how != "done":
                said = earlier.text.removeprefix(f"{name}: ")
                return "done", (
                    f"{name}: {label} already in place, after a turn that did not reach "
                    f"what it was asked: {said}"
                )
            return "done", f"{name}: {label} already in place"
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
        return ("done" if turned.reached else "failed"), f"{name}: {turned.text}"

    def _recipe_run(
        self,
        step: Step,
        action: Run,
        facts: RecipeFacts,
        timeline: RecipeTimeline,
        loaded: LoadedPreset | None,
        event: threading.Event,
    ) -> tuple[RecipeEnd, str]:
        """``Run``: the plugin with the three layers of pairs, as its own button runs it (m5 §28.3).

        ``merge_pairs(<the profile's [suggest.<plugin>]>, <the preset's>, <the recipe's>)``,
        then ``_prepare`` (a ``str`` is ``refused``) and ``_run_plugin``. A plugin this step
        already ran to a result that is still usable is not run again (FM-236: a step that
        restarts never replaces what it made, a scan above all); the scan and a calibration into
        the objective's document have their own paths.
        """
        plugin = (
            action.in_dry_run
            if self._dry_run and action.in_dry_run is not None
            else action.plugin
        )
        own = action.pairs(facts)
        if isinstance(own, str):
            return "refused", f"{tool_title(plugin)}: {own}"
        pairs = merge_pairs(self._layered_pairs(plugin, loaded), own)
        preset = None if loaded is None else loaded.file.name
        if action.into == "objective-doc":
            return self._recipe_calibrate_into(plugin, pairs, facts, preset, event)
        if plugin == "scan":
            return self._recipe_scan(step, action, pairs, timeline, loaded, event)
        if self._made_by_step(plugin, step.key, timeline):
            return "done", f"{tool_title(plugin)}: already done"
        self._begin_tool(plugin, event)
        prepared = self._prepare(plugin, pairs)
        if isinstance(prepared, str):
            return "refused", prepared
        ended = self._run_plugin(plugin, prepared.entry, prepared.parsed, event, preset)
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
        target = self._calibrate_position_target(now, facts.objective_labels)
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
        ``cells`` that failed). A dry run takes no frame and counts nothing (D9).
        """
        title = tool_title("scan")
        preset = None if loaded is None else loaded.file.name
        cells_pairs = self._layered_pairs("cells", loaded)
        counted = action.count_cells and not self._dry_run
        said: list[str] = []
        if self._made_by_step("scan", step.key, timeline):
            said.append(f"{title}: already done")
        else:
            doc, _unreadable = self._document()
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
            ended = self._run_plugin(
                "scan",
                prepared.entry,
                prepared.parsed,
                event,
                preset,
                resume=resume,
                planned=prepared.planned,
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

    def _counted_scan_end(self, outcome: str, event: threading.Event) -> RecipeEnd:
        """How a counting scan ended, from its records: its body returns a line, and ran ``cells`` itself (FM-236)."""
        if event.is_set():
            return "stopped"
        doc, unreadable = self._document()
        if unreadable is not None:
            return "failed"
        scan = doc.stages.get("scan")
        if scan is None or scan.status is not StageStatus.done:
            stopped = scan is not None and scan.status is StageStatus.stopped
            return "stopped" if stopped else "failed"
        if self._unusable(doc, "cells") is not None:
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
        doc, unreadable = self._document()
        record = doc.stages.get(plugin)
        if first is None or unreadable is not None or record is None:
            return False
        if record.status is not StageStatus.done or record.started_utc < first:
            return False
        provider = doc.provider(record.provides)
        return (
            provider is not None
            and (provider.plugin, provider.attempt) == (plugin, record.attempt)
            and self._unusable(doc, record.provides) is None
        )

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

    def _recipe_facts(self) -> RecipeFacts | str:
        """What the recipe's texts, pairs and checks read, read now on the worker (m5 §28.3); a ``str`` when the run document cannot be read.

        The turret's label and labels come from one read a Disconnect waits for; the run
        document is read once; the orientation is the page's as ``_orientation_pair`` reads it
        (a registration made since the last view counts). The holder's centre is the profile's,
        whatever the sample: ``registration_refs`` estimates where the stand puts the plate, as
        ``goto-well`` does. A document that cannot be read is its reason and never the empty
        document ``_document()`` answers with: a check judged on that would say a slot is
        missing that is on the disk (FM-24, FM-98).
        """
        doc, unreadable = self._document()
        if unreadable is not None:
            return unreadable
        objective, labels, _light = self._turret_reading()
        self._registered_plate(doc)
        plate = self._plate if self._plate_chosen else None
        corners: tuple[str, ...] = ()
        if plate is not None:
            try:
                corners = self.suggested_centres()
            except ValueError:
                corners = ()
        section = self._profile.recipe
        return RecipeFacts(
            connected=self._microscope is not None,
            dry_run=self._dry_run,
            document=doc,
            plate=plate,
            orientation=self.orientation,
            wells=self.selection,
            holder_centre_um=self._profile.holder.plate_centre_xy_um,
            reachable_corners=corners,
            objective=objective,
            register_objective=section.register_objective,
            scan_objective=section.scan_objective,
            scan_calibration_problem=self._scan_calibration_problem(
                section.scan_objective, labels
            ),
            profile=self._profile.microscope.name,
            objective_labels=labels,
        )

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
        """
        tools: list[str] = []
        going_on: tuple[str, ...] = ()
        for index in range(start.step, len(recipe.steps)):
            step = recipe.steps[index]
            first = start.action if index == start.step else 0
            for position, action in enumerate(step.actions[first:], start=first):
                if not isinstance(action, Run) or action.into != "run-doc":
                    continue
                plugin = (
                    action.in_dry_run
                    if self._dry_run and action.in_dry_run is not None
                    else action.plugin
                )
                ran = [plugin]
                if action.count_cells and not self._dry_run:
                    ran.append("cells")
                if index == start.step and position == start.action:
                    going_on = tuple(ran)
                tools.extend(ran)
        if not tools:
            return None
        return self._chain_drops_a_checkpoint(
            tuple(dict.fromkeys(tools)), doc, running=going_on
        )

    def _scan_calibration_problem(
        self, objective: str | None, labels: Sequence[str]
    ) -> str | None:
        """Why the scan objective's own calibration document cannot be used, ``None`` when it can (m5 §18.6 D21, §28.3).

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
    ) -> RecipeTimeline:
        """Append one stamp to the recipe's timeline in the run document (FM-38); the timeline written.

        Stamped now unless ``utc`` is given (an answer carries its click's). Only the recipe's
        worker writes the timeline, between plugin runs: one writer at a time (m3 §1.13).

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
        at.open = False
        self._publish_recipe(recipe, at, f"stopped: {outcome}")
        return f"{RUN_THE_RECIPE} stopped at {at.title}: {outcome}"

    def _recipe_done(
        self, recipe: Recipe, at: _RecipeAt, timeline: RecipeTimeline | None
    ) -> str:
        """Every step ended ``done`` in this click: the minutes, the operator's actions and the file (ADR-0012)."""
        summary = None if timeline is None else timeline_summary(timeline)
        minutes = 0.0 if summary is None else (summary.total_minutes or 0.0)
        actions = 0 if summary is None else summary.operator_actions
        file = self._export_file(self._document()[0])
        return self._recipe_end(
            recipe, at, f"done in {minutes:.1f} min, {actions} operator actions: {file}"
        )

    def _recipe_end(self, recipe: Recipe, at: _RecipeAt, text: str) -> str:
        """An outcome with no event of its own: said on the line and the strip, ``Run the recipe: <text>``."""
        self._publish_recipe(recipe, at, text)
        return f"{RUN_THE_RECIPE}: {text}"

    def _publish_recipe(
        self, recipe: Recipe, at: _RecipeAt, detail: str, *, asking: bool = False
    ) -> None:
        """Replace ``PageStatus.recipe`` whole, under ``_lock`` and for one assignment (FM-70, FM-151)."""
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

    # --- the view ---------------------------------------------------------------

    def tools(self) -> tuple[ToolView, ...]:
        """Every registered tool: those ``STAGES`` names in the workflow's order, then the others under ``More``, by name.

        A stage with no registered tool has none in the result; the stage's name
        is on each tool. A tool's ``key`` rows are ``KEY_PARAMS``' in its order and
        then every **required** field it does not name, so a plugin with no line
        in ``KEY_PARAMS`` is usable all the same; ``advanced`` is the rest. A
        plugin whose parameters cannot be described is left out and is a line of
        ``view().problems``, never an error here (FM-113).
        """
        return self._tools_and_problems()[0]

    def _tools_and_problems(self) -> tuple[tuple[ToolView, ...], tuple[str, ...]]:
        """The tools and what could not be read for them, built once: the registry does not change (FM-112)."""
        if self._tools_found is None:
            plugins = self._registry().plugins
            staged = {name: stage for stage, names in STAGES for name in names}
            order = [
                name for _stage, names in STAGES for name in names if name in plugins
            ]
            order += sorted(name for name in plugins if name not in staged)
            views: list[ToolView] = []
            problems: list[str] = []
            for name in order:
                entry = plugins[name]
                try:
                    described = describe_params(entry.plugin.Params)
                except Exception as exc:
                    # Third-party code: a model whose defaults or types cannot be
                    # described is a finding, not the end of the page (FM-113).
                    problems.append(
                        f"plugin {name}: {type(exc).__name__}: {_one_line(exc)}"
                    )
                    continue
                hidden = PAGE_PARAMS.get(name, ())
                rows = [r for r in described if r[0] not in hidden]
                by_name = {row[0]: row for row in rows}
                keys = [k for k in KEY_PARAMS.get(name, ()) if k in by_name]
                # What the stand suggests is never folded under *Advanced*, even for a
                # key `KEY_PARAMS` does not name.
                suggestion = self._suggested.get(name)
                suggested = () if suggestion is None else suggestion.pairs
                keys += [k for k, _value in suggested if k in by_name and k not in keys]
                keys += [
                    row[0]
                    for row in rows
                    if row[2] == "(required)" and row[0] not in keys
                ]
                views.append(
                    ToolView(
                        name=name,
                        summary=entry.plugin.summary,
                        stage=staged.get(name, MORE_STAGE),
                        key=tuple(by_name[k] for k in keys),
                        advanced=tuple(r for r in rows if r[0] not in keys),
                        suggested=suggested,
                        suggested_why=None if suggestion is None else suggestion.why,
                    )
                )
            self._tools_found = (tuple(views), tuple(problems))
        return self._tools_found

    def algorithms(
        self, kind: Literal["selector", "orderer"]
    ) -> tuple[AlgorithmChoice, ...]:
        """The installed selectors or orderers of ``route``, by name, each with its summary and its parameters' rows (m5 §21, D7).

        Read once, with the tools: the page's tick never reads the registry (FM-145). ``()``
        when ``route`` did not load or its parameters have no such name (a ``route`` of another
        kind), and for a kind with no algorithm that loads; what could not be read is a line of
        ``view().problems``, never an error here (FM-113).
        """
        return self._algorithms_and_problems()[0][kind]

    def _algorithm_problems(self) -> tuple[str, ...]:
        """A line for each algorithm that did not load, and for a kind with none registered."""
        return self._algorithms_and_problems()[1]

    def _algorithms_and_problems(
        self,
    ) -> tuple[dict[str, tuple[AlgorithmChoice, ...]], tuple[str, ...]]:
        if self._algorithms_found is None:
            self._algorithms_found = self._read_algorithms()
        return self._algorithms_found

    def _read_algorithms(
        self,
    ) -> tuple[dict[str, tuple[AlgorithmChoice, ...]], tuple[str, ...]]:
        """What the registry holds for each name of ``route`` that has a field, and the findings.

        The names first (nothing is imported), then each algorithm on its own: a class that
        does not import, breaks a rule or has parameters that cannot be described is a finding
        and the others load, as a plugin's is (FM-113). A finding is text, never the exception
        (FM-98): the registry's message as it stands for what it refused, ``<kind> <name>:
        <Type>: <message>`` for anything else. A kind with no name at all gets the refusal the
        registry gives for the route's default name, which says to reinstall (FM-112).
        """
        found: dict[str, tuple[AlgorithmChoice, ...]] = {"selector": (), "orderer": ()}
        problems: list[str] = []
        route = self._registry().plugins.get("route")
        if route is None:
            return found, ()
        fields = route.plugin.Params.model_fields
        for kind, names, load_one in (
            ("selector", registry.selector_names, registry.selector),
            ("orderer", registry.orderer_names, registry.orderer),
        ):
            if kind not in fields:
                continue
            installed = names()
            if not installed:
                try:
                    load_one(str(fields[kind].get_default(call_default_factory=True)))
                except SelectionError as exc:
                    problems.append(_one_line(exc))
                except Exception as exc:
                    problems.append(f"{kind}: {type(exc).__name__}: {_one_line(exc)}")
                continue
            choices: list[AlgorithmChoice] = []
            for name in installed:
                try:
                    algorithm = load_one(name)
                    model = algorithm.Params
                    # `describe_params` is typed for PluginParams and reads only
                    # `model_fields`, which a selector's or an orderer's Params has too.
                    rows = describe_params(cast("type[PluginParams]", model))
                    summary = algorithm.summary
                except SelectionError as exc:
                    problems.append(_one_line(exc))
                    continue
                except Exception as exc:
                    # Third-party code: a `Params` that cannot be described is a finding,
                    # not the end of the page (FM-113).
                    problems.append(
                        f"{kind} {name}: {type(exc).__name__}: {_one_line(exc)}"
                    )
                    continue
                choices.append(AlgorithmChoice(name, summary, tuple(rows), model))
            found[kind] = tuple(choices)
        return found, tuple(problems)

    def _drop_another_scans_worker(self, doc: RunDocument) -> None:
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

    def view(self) -> PlateView:
        """A snapshot built from a fresh read of the run document; it raises nothing for it.

        An unreadable document, or a result its model refuses, is a line in
        ``problems`` and is drawn as absent (FM-125); the file is never written.

        The counts of the last counting scan go when the scan record they counted is no longer
        the document's (``_drop_another_scans_worker``): this is the redraw that reads it.
        """
        doc, unreadable = self._document()
        if unreadable is None:
            self._drop_another_scans_worker(doc)
        run_dir = self.run_doc.parent
        problems: list[str] = []
        if unreadable is not None:
            problems.append(f"run document: {unreadable}")
        registered = self._slot(doc, "plate", PlateResult, problems)
        self._note_registered(registered)
        density = self._slot(doc, "density", DensityResult, problems)
        route = self._slot(doc, "route", RouteResult, problems)
        calibration = self._slot(doc, "camera-calibration", CameraCalibration, problems)
        # The scan beside the plan: its frames mark the plan's fields on the map and its
        # counts are the Scan screen's result line. Usable by the same rule as the plan, so
        # a scan of an earlier plan (the plan was laid out again) is neither (m5 §17.10.2).
        scan = self._slot(doc, "scan", ScanResult, problems)
        plan = _plan_layer(
            self._slot(doc, "scan-plan", ScanPlanResult, problems), scan, problems
        )
        scan_record = None if scan is None else doc.provider("scan")
        geometries, pose = self._registered_geometries(registered)
        selected = frozenset(self.selection)
        measured = {} if density is None else {w.well: w for w in density.wells}
        wells: list[WellView] = []
        for geometry in geometries:
            found = measured.get(geometry.well)
            wells.append(
                WellView(
                    well=geometry.well,
                    center_um=geometry.center_um,
                    size_um=geometry.size_um,
                    circular=geometry.circular,
                    rotation_deg=geometry.rotation_deg,
                    selected=geometry.well in selected,
                    counts=None if found is None else dict(found.counts),
                    per_mm2=(
                        None
                        if found is None or found.per_mm2 is None
                        else dict(found.per_mm2)
                    ),
                )
            )
        stops = (
            ()
            if route is None
            else tuple(
                RouteStop(
                    p.order,
                    p.well,
                    p.x_um,
                    p.y_um,
                    name=p.name,
                    score=p.score,
                    measures=tuple(sorted(p.measures.items())),
                )
                for p in sorted(route.positions, key=lambda p: p.order)
            )
        )
        checklist = self._checklist(doc)
        blocked = self._blocked(doc)
        cards = {
            tool.name: _card(
                doc.stages[tool.name],
                stale=doc.is_stale(tool.name),
                run_dir=run_dir,
            )
            for tool in self.tools()
            if tool.name in doc.stages
        }
        cards = self._with_sample_source(doc, cards)
        # The same usable slot as the matrix, so that what the Stand screen says of the
        # calibration is what the arrows' note reads (m5 §17.4.1).
        calibration_record = (
            None if calibration is None else doc.provider("camera-calibration")
        )
        # The latest provider of `plate`, when its usable result is the page's plate's.
        plate_record = (
            doc.provider("plate")
            if registered is not None and registered.plate == self._plate
            else None
        )
        self._note_plate_attempt(plate_record)
        offer = self._offsets_offer(registered)
        # Beside the run document, which it is read with, and only for the block that lists
        # them (m5 §18.6 D15): the tick reads nothing of it.
        held = _Held((), None) if offer is None else self._held_calibrations()
        return PlateView(
            plate=self._plate,
            nominal=pose.kind in ("estimated", "unplaced"),
            wells=tuple(wells),
            labels=() if density is None else density.labels,
            route=stops,
            checklist=checklist,
            blocked=blocked,
            problems=(
                *problems,
                *self._plugin_problems(),
                *self._algorithm_problems(),
                *self._suggest_problems,
            ),
            cards=cards,
            next_step=self._next_step(checklist, blocked, cards, doc),
            replaces=self._replace_notes(doc),
            camera_matrix=None if calibration is None else calibration.matrix_um_per_px,
            plan=plan,
            pose=pose,
            orientation=pose.orientation,
            sides=self._sides(geometries),
            camera_calibration=(
                None
                if calibration is None or calibration_record is None
                else _run_calibration_note(
                    calibration, calibration_record, str(self._run_doc)
                )
            ),
            registered=None if plate_record is None else registered,
            registered_by=None if plate_record is None else plate_record.plugin,
            scanned=(
                None
                if scan is None or scan_record is None
                else ScanSummary(
                    frames=len(scan.frames),
                    failed=len(scan.failed),
                    dry_run=scan_record.dry_run,
                )
            ),
            register_refusal=self._register_refusal(),
            frame_wells=self._frame_wells(doc),
            scan_end=self._scan_end(doc),
            offsets=offer,
            checkpoint_notes={
                tool: checkpoint_note(stage, self._end_word(stage, status, doc))
                for tool, (stage, status) in self._checkpoint_feeders(doc).items()
            },
            calibrations=held.documents,
            calibrations_denied=held.denied,
            # The latest record of the document the click writes to: a ``done`` one, or
            # none, gives nothing, so a calibration that ends well takes the line away (D4).
            calibration_failed=_failed_words(doc.provider("camera-calibration")),
            facing=operator_flips(
                self._profile.holder.back, self._profile.holder.right
            ),
        )

    def _scan_end(self, doc: RunDocument) -> ScanEnd | None:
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

    @staticmethod
    def _frame_wells(doc: RunDocument) -> tuple[str, ...]:
        """The wells of the latest ``scan-plan`` record of ``doc`` that validates, whatever its state (m5 §17.12 D16)."""
        record = doc.provider("scan-plan")
        planned = None if record is None else _scan_plan_of(record)
        return () if planned is None else tuple(planned.wells)

    def _register_refusal(self) -> str | None:
        """Why *Register the plate* is refused for the objectives of the page's captures, for ``view()``; ``None`` for no captures (m5 §17.12 D13).

        The same ``register_objective_refusal`` ``run`` asks, with the objective in place read
        from the turret now: a turn made since the last tick shows at the next redraw, and the
        click asks again. The read does not log a failure (``log_failure=False``): a redraw
        is frequent, and a capture that could not read its label already said so.
        """
        if not self.refs:
            return None
        return register_objective_refusal(
            self.capture_objectives, self._turret_label(log_failure=False)
        )

    def run_file(self, relative: str) -> Path | None:
        """The path of ``<the run document's folder>/<relative>`` when the run document names that file, else ``None`` (m5 §17.12 D21).

        What the page's ``/run-files/`` route serves, and the only thing it serves: a file
        that a result card of the run document lists under a ``file`` key and that lies
        inside the run document's folder. The list is **read now**, at each request, with the
        cards' own rules (``_card``: only a record that ended ``done`` has files), so that a
        tool run again after the page drew its link is served the new file, and a file no
        record names is served never: not a sibling, not a parent, not the scan's frames
        folder, not a folder's listing (FM-175's cousin: a route that serves files from a
        folder serves the folder).

        ``relative`` arrives with ``/``, whatever the OS. It is rebuilt from its parts and
        compared **resolved**, so that a ``..`` that the URL layer left, a symlink, an
        absolute path or a drive letter cannot name a file the list does not; on Windows the
        comparison keeps its case rules. Never raises for a bad path: ``None``.
        """
        try:
            posix = PurePosixPath(relative)
            if (
                not relative
                or "\x00" in relative
                or posix.is_absolute()
                or PureWindowsPath(relative).is_absolute()
                or PureWindowsPath(relative).drive
                or ".." in posix.parts
                or ".." in PureWindowsPath(relative).parts
            ):
                return None
            run_dir = self.run_doc.parent
            wanted = (run_dir / Path(*posix.parts)).resolve()
            root = run_dir.resolve()
            if not wanted.is_relative_to(root):
                return None
            doc, unreadable = self._document()
            if unreadable is not None:
                # Fails closed, and says why in the log (FM-229): an unreadable document is no
                # empty one, and a 404 alone reads as a file that is gone.
                log.info(
                    "run-files: the run document could not be read: %s", unreadable
                )
                return None
            named = self._named_files(doc, run_dir)
            return wanted if wanted in named and wanted.is_file() else None
        except (OSError, ValueError, RuntimeError):
            return None

    def _named_files(self, doc: RunDocument, run_dir: Path) -> set[Path]:
        """The resolved paths of the files of ``doc`` that lie inside ``run_dir``, for ``run_file``.

        An entry is judged **lexically first** (``relative_to`` the run folder, no ``..``) and
        resolved only when it is inside: ``nis-export --param out=`` may name a share, and a
        ``resolve()`` of an offline UNC path or a mapped drive raises (FM-116) and, on Windows,
        waits on the network on the server's loop (FM-62). One such entry must not take the
        report's link with it, so each resolve is its own ``try``.
        """
        named: set[Path] = set()
        for entry in self._file_entries(doc, run_dir):
            key, separator, path = entry.partition(": ")
            if not separator or key != "file":
                continue
            try:
                inside = Path(path).relative_to(run_dir)
            except ValueError:
                continue
            if ".." in inside.parts:
                continue
            try:
                named.add(Path(path).resolve())
            except (OSError, RuntimeError):
                continue
        return named

    def _file_entries(self, doc: RunDocument, run_dir: Path) -> list[str]:
        """The ``files`` entries of every card ``view()`` would draw, built the same way."""
        entries: list[str] = []
        for tool in self.tools():
            record = doc.stages.get(tool.name)
            if record is not None:
                entries.extend(_card(record, run_dir=run_dir).files)
        return entries

    def _sides(self, geometries: Sequence[WellGeometry]) -> tuple[SideLabel, ...]:
        """The stand's sides around the drawn wells, when the profile says them (m5 §16 D8).

        Each at the middle of a side of the wells' bounding box, half a well pitch
        outside it: by the wells, and never on one. The words are found by the stage
        direction each side faces (``guide.side_words``), so a stand whose back is -X
        has it on the left of the map. A plate whose wells cannot be drawn has none.

        The places are stage µm and so are the map's data; the text's **turn** is the
        screen's, so it is found from the side of the map the label lands on once the map
        faces the operator (m5 §26 D6): ``+X`` is on the right unless X is drawn backwards.
        """
        holder = self._profile.holder
        words = side_words(holder.back, holder.right)
        if not words or not geometries:
            return ()
        left = min(g.center_um[0] - g.size_um[0] / 2.0 for g in geometries)
        right = max(g.center_um[0] + g.size_um[0] / 2.0 for g in geometries)
        bottom = min(g.center_um[1] - g.size_um[1] / 2.0 for g in geometries)
        top = max(g.center_um[1] + g.size_um[1] / 2.0 for g in geometries)
        pitch_x_mm, pitch_y_mm = useq.WellPlate.from_str(self._plate).well_spacing
        out_x, out_y = pitch_x_mm * 500.0, pitch_y_mm * 500.0  # half a pitch, in µm
        middle_x, middle_y = (left + right) / 2.0, (bottom + top) / 2.0
        places = {
            "+X": (right + out_x, middle_y),
            "-X": (left - out_x, middle_y),
            "+Y": (middle_x, top + out_y),
            "-Y": (middle_x, bottom - out_y),
        }
        # The left side reads upwards and the right one downwards, as an axis's label does:
        # by the side of the screen it is drawn on, which a flipped X exchanges.
        flips = operator_flips(holder.back, holder.right) or MapFlips()
        turned = {
            "+X": 90.0 if flips.x else -90.0,
            "-X": -90.0 if flips.x else 90.0,
            "+Y": 0.0,
            "-Y": 0.0,
        }
        return tuple(
            SideLabel(words[direction], x_um, y_um, turned[direction])
            for direction, (x_um, y_um) in places.items()
        )

    def _replace_notes(self, doc: RunDocument) -> dict[str, str]:
        """What a Run of each tool that provides ``plate`` would replace, while the slot is usable (m5 §11.4).

        For the ``plate`` slot only: a card already says the last result of every
        other slot, and a note under every tool would teach the operator to read
        none of them. The slot's problem, if its result does not validate, is
        ``view()``'s line already; it is not said twice.
        """
        result = self._slot(doc, "plate", PlateResult, [])
        record = doc.provider("plate")
        if result is None or record is None:
            return {}
        plugins = self._registry().plugins
        # The second sentence of the note says the captures stay: true of the tools
        # that run from them (their pairs hold `refs`), false of plate-finding (m5 §12.7).
        return {
            tool.name: replace_note(
                result,
                record.started_utc,
                keeps_captures="refs" in PAGE_PARAMS.get(tool.name, ()),
            )
            for tool in self.tools()
            if plugins[tool.name].plugin.provides == "plate"
        }

    # --- the next step (m5 §8.3) ---------------------------------------------------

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
        plugins = self._registry().plugins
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

    def command_for(
        self,
        plugin: str,
        params: Sequence[str],
        *,
        resume: bool = False,
        run_doc: Path | None = None,
    ) -> str:
        """The ``smc run`` command that makes the call of ``plugin`` with ``params`` on this page (ADR-0006, principle 5).

        What a screen's *Command* disclosure shows under its button: the same line the
        next step builds, with the profile's file when there is one (a name otherwise),
        this page's run document, its dry run and the loaded preset. One builder, so
        that a button's command and the next step's cannot say two things. ``resume``
        names ``--resume``: the command of *Continue the scan* (m5 §17.12 D17). ``run_doc``
        is the document the call is run into when it is not the page's own: the Stand
        screen's *Calibrate the camera* into an objective's document (m5 §18.6 D19), made
        absolute where the server runs, as the page's own is.
        """
        return self._command(
            plugin, params, self.preset, resume=resume, run_doc=run_doc
        )

    def _command(
        self,
        plugin: str,
        params: Sequence[str],
        loaded: LoadedPreset | None,
        *,
        resume: bool = False,
        run_doc: Path | None = None,
    ) -> str:
        """``command_for`` for the preset the caller already read: a step's pairs and its command name one preset (FM-151).

        The call of the page's own document gets the focus map the click would give a map scan,
        so that the line shown is the call made (m5 §25 D3, FM-247); the call into another
        document (``run_doc``) is a calibration's and gets none.
        """
        if run_doc is None:
            params = self._with_kept_focus_map(plugin, params)
        return command_line(
            plugin,
            params,
            profile=self.profile_argument,
            run_doc=self.run_doc if run_doc is None else run_doc.absolute(),
            dry_run=self._dry_run,
            preset=None if loaded is None else str(loaded.file.path),
            resume=resume,
        )

    def _next_step(
        self,
        checklist: Sequence[CheckItem],
        blocked: dict[str, str],
        cards: dict[str, ResultCard],
        doc: RunDocument,
    ) -> NextStep:
        """The tool the run document needs next, with the values to run it and why each (m5 §8.3).

        Computed from this ``view()``'s read, never by the tick. The pairs are the
        call the page's button makes and the command names, so what the operator
        reads is what runs. The step never reads the tool's form. A tool whose stopped
        or failed record holds a checkpoint ``--resume`` can reach names ``smc run <tool>
        --resume``: the same command without it drops the checkpoint (m5 §17.12 D17).
        """
        item = next_slot(checklist)
        if item is None:
            files = tuple(entry for card in cards.values() for entry in card.files)
            return NextStep(
                plugin=None,
                params=(),
                why=("every stage of the workflow is done; what it wrote:", *files),
                command="",
                blocked=None,
            )
        plugins = self._registry().plugins
        providers = [
            tool
            for tool in self.tools()
            if plugins[tool.name].plugin.provides == item.slot
        ]
        if not providers:
            return NextStep(
                plugin=None,
                params=(),
                why=(
                    f"no registered plugin provides {item.slot}; "
                    "smc run --list shows the plugins",
                ),
                command="",
                blocked=None,
            )
        tool, others = providers[0], providers[1:]
        if self._walls_is_next(providers):
            # The operator took the path of m5 §12.4: the centres of 2 or more wells,
            # no wall touched. The other providers stay as the `or ...` lines.
            tool = next(p for p in providers if p.name == "plate-walls")
            others = [p for p in providers if p is not tool]
        why = [
            item.reason
            if item.state == "unusable" and item.reason
            else f"the run document has no {item.slot} yet"
        ]
        pairs: list[str] = []
        stuck: str | None = None
        if tool.name == "plate-registration":
            pairs, stuck = self._registration_step(why)
        elif tool.name == "plate-walls":
            pairs, stuck = self._walls_step(why)
        elif tool.name == "scan-plan":
            try:
                pairs = self.page_params("scan-plan")
            except ValueError as exc:
                # `page_params` refuses an empty selection, and a selection on another
                # plate than the registered one: the first says what to do, the second
                # says what is wrong. Text only (FM-98).
                stuck = SELECT_WELLS if not self.selection else str(exc)
            else:
                why.append(
                    f"wells: the {len(self.selection)} wells selected on the map"
                )
        if (
            stuck is None
            and self._dry_run
            and (
                tool.name == "scan"
                or (
                    "scan" in plugins[tool.name].plugin.reads
                    and "scan" in cards
                    and cards["scan"].dry_run
                )
            )
        ):
            # By the plugin's name, not by a capability: `scan-plan` also requires a
            # camera and computes the same in a dry run. A dry run may read a real
            # scan, so `cells` is stuck only when the scan it would read was a dry run.
            stuck = DRY_RUN_NO_FRAME
        # The preset wins over the profile's suggestion key by key (m5 §10.5): a
        # suggestion the preset gives another value for is not offered at all.
        loaded = self.preset
        from_preset = (
            [] if loaded is None else list(loaded.fields.get(tool.name, {}).items())
        )
        suggestion = self._suggested.get(tool.name)
        if suggestion is not None:
            overridden = {key for key, _value in from_preset}
            given = [
                f"{key}={value}"
                for key, value in suggestion.pairs
                if key not in overridden
            ]
            if given:
                pairs += given
                why.append(
                    f"{' '.join(given)}: suggested by the profile "
                    f"{self._profile.microscope.name}: {suggestion.why}"
                )
        if loaded is not None and from_preset:
            named = [f"{key}={value}" for key, value in from_preset]
            pairs += named
            why.append(f"{' '.join(named)}: from the preset {loaded.file.name}")
        why += [f"or {other.name}: {_flat(other.summary)}" for other in others]
        kept = reachable_checkpoint(
            tool.name,
            doc,
            profile=self._profile.microscope.name,
            dry_run=self._dry_run,
        )
        command = self._command(tool.name, pairs, loaded, resume=kept is not None)
        # What the run document or the stand says first wins: it is the reason that holds.
        return NextStep(
            plugin=tool.name,
            params=tuple(pairs),
            why=tuple(why),
            command=command,
            blocked=blocked.get(tool.name) or stuck,
        )

    def _timing_refusal(self) -> str | None:
        """Why the page does not run ``timing`` on this page, or ``None``: a dry run has no time to measure (m5 §17.12.11 D33).

        The tool refuses a dry run itself, before it moves anything, but the refusal is a
        ``failed`` record, and the latest attempt decides the ``timings`` slot (m5 §11.4): a
        usable measurement would be replaced by a failure. One source for ``_prepare``, for
        ``_blocked`` (the expert view's *Run* and *Measure the time* wait with it) and so for
        the button's wait (FM-169, FM-182).
        """
        return MEASURE_NOT_IN_A_DRY_RUN if self._dry_run else None

    def _walls_refusal(self) -> str | None:
        """Why the page does not run ``plate-walls`` in this mode or on this plate, or ``None`` (m5 §12.3, #375).

        A dry run, then square wells: the two refusals of the plugin that depend on
        what the page holds alone, asked before the calibration, the stand and the
        centres. The plugin refuses both before it moves, but its refusal is a
        ``failed`` record, and the latest attempt decides the ``plate`` slot (§11.4):
        a usable plate would be replaced by a failure the page could foresee. One
        source for the button's reason (``_blocked``), the click (``page_params``
        and ``run()``) and the next step, so that they agree (FM-169, FM-182).

        It reads the page's plate, never the pairs' ``plate=``: ``self._plate`` is a
        name of ``useq``'s registry on every path that sets it (``choose_plate``,
        ``_initial_plate``), so ``from_str`` cannot raise, and it costs a microsecond.
        """
        if self._dry_run:
            return WALLS_DRY_RUN
        if not useq.WellPlate.from_str(self._plate).circular_wells:
            return walls_square_wells(self._plate)
        return None

    def _offsets_refusal(self, doc: RunDocument) -> str | None:
        """Why the page does not run ``objective-offsets`` in this mode or on this plate, or ``None`` (m5 §18.2 D8, FM-206).

        A dry run first, then, **when the ``plate`` slot of ``doc`` is usable**, the tool's three
        refusals of a plate that is not from the walls, records no objective, or whose wall images
        name another one (m3 §20.6 item 3, in the tool's words). The tool refuses all of them
        before it turns anything, but its refusal is a ``failed`` record, and the latest attempt
        decides the slot (§11.4): a usable result of the tool would be replaced by a failure the
        page could foresee. One source for the accordion's reason (``_blocked``), the click
        (``_prepare``) and the block's wait (``offsets_step``), so that they agree (FM-169).

        An unusable or absent plate is ``None``: the reason that follows it in ``_blocked`` comes
        from ``reads``, as for every tool. So is a document that could not be read: ``_document()``
        answers it with an empty one and the error beside it, and a decision from the empty
        document alone would read the plate as absent (FM-229); the callers that need to say why
        take the error too (``offsets_step``) or let the next read refuse with it (``_prepare``).
        What depends on the stand or on a document alone (a calibration of another frame, a Z that
        moves) is the tool's, after the click.
        """
        if self._dry_run:
            return OFFSETS_DRY_RUN
        plate = self._slot(doc, "plate", PlateResult, [])
        return None if plate is None else offsets_plate_refusal(plate)

    def _walls_is_next(self, providers: Sequence[ToolView]) -> bool:
        """Whether ``plate-walls`` is the tool of the ``plate`` slot's step, not the first provider (m5 §12.4).

        All of these hold: the plate is chosen (else the registration's own reason
        stays the step's); the page is not a dry run and the plate's wells are round
        (``_walls_refusal``; FM-182: the plugin refuses both, so the page does not
        offer it there, as it does not offer ``scan``; the step stays
        ``plate-registration``, which takes a square-welled plate, found by the
        adversarial review of #346); the stand can image, or is not connected (the
        step is then drawn for the stand the operator is about to open); no wall is
        captured (touching walls is ``plate-registration``'s own path); and the
        centres captured are a count the tool takes. It reads the page's captures as
        ``_registration_step`` does, and takes no lock.
        """
        if not any(p.name == "plate-walls" for p in providers):
            return False
        if not self._plate_chosen or self.walls:
            return False
        if self._walls_refusal() is not None:
            return False
        microscope = self._microscope
        if microscope is not None:
            # What the tool requires of the stand, from the plugin itself: the page
            # does not offer a path whose own refusal is the stand's lack.
            requires = self._registry().plugins["plate-walls"].plugin.requires
            if any(self._lacks(microscope, capability) for capability in requires):
                return False
        return walls_centres_problem(len(self.refs)) is None

    def _walls_step(self, why: list[str]) -> tuple[list[str], str | None]:
        """The pairs of ``plate-walls`` and a line of ``why`` for them: the plate and the centres on this page.

        Called when ``plate-walls`` is the step: after ``_walls_is_next``, or because it
        is the first provider of the slot (``plate-registration`` did not load). In
        the second case the plate may be the placeholder and the centres may be
        none: nothing is then offered, as ``_registration_step`` offers nothing
        (m5 §11.3), and the sentence that says what to do is the step's. The same
        holds for a dry-run page and a square-welled plate (``_walls_refusal``): the
        plugin refuses them, so the page fills no pair (``plate``, ``refs``) for it
        (#375). A profile's suggestion or a preset may still add its own pairs after
        this, in ``next_step``, as they do under the placeholder plate: the step is
        blocked by the same reason, which is also the tool's own ``blocked`` and wins
        there. What else can block it (the calibration, a closed stand) is that
        ``blocked``, which the step carries.
        """
        if not self._plate_chosen:
            return [], PLATE_NOT_CHOSEN
        refusal = self._walls_refusal()
        if refusal is not None:
            return [], refusal
        refs = self.refs
        problem = walls_centres_problem(len(refs))
        if problem is not None:
            return [], problem
        centres = ", ".join(ref.well for ref in refs)
        why.append(
            f"plate, refs: the {len(refs)} centres of {centres} captured on this "
            "page; plate-walls images each well's four walls around its centre and "
            "moves the stage in X and Y only"
        )
        return self._walls_pairs(refs), None

    def registration_step(self) -> tuple[tuple[str, ...], str | None]:
        """The pairs the Plate screen's *Register the plate* runs, and what it waits for (m5 §17.4.2).

        The public form of the next step's own computation, with its ``why`` lines
        dropped: the same pairs and the same wait, so that the button and the next step
        of the expert view cannot disagree. The view draws them at a ``refresh()`` and
        runs the pairs it drew, never pairs recomputed at the click (#287). With a wait
        the pairs are empty: nothing is offered while the plate is the placeholder
        (m5 §11.3) or while no centre is captured and no sample gives them.
        """
        pairs, wait = self._registration_step([])
        return tuple(pairs), wait

    # --- the camera calibration of each objective (m5 §18.6, #501) ---------------------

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

    def calibrate_objective(self, expected: str, pairs: Sequence[str] = ()) -> None:
        """Run ``camera-calibration`` at the objective in place into the document of its turret position, if it is the one the button named (m5 §18.6 D12, D13).

        The block's *Calibrate the camera at <objective>*: ``expected`` is the label the button
        showed when it was pressed, and the turret is read again here: a label drawn up to a
        second ago is not what the turret says now (FM-177). ``pairs`` are the ``key=value`` of
        the tool's own form (``step_um``, ``settle_ms``). **Nothing in it turns the turret**: the
        tool moves the stage a probe in +X, a probe in +Y and back, so there is no confirmation
        (FM-14 is about turns); the stage's own guards are the layer's.

        The run is into ``calibrations/position-<n>.json`` (``doc_path``) and the page's own run
        document is neither read nor written by it (FM-216). Every refusal the page can foresee
        is the outcome ``Camera calibration: <text>`` with nothing written and nothing started,
        in this order: the stand is closed, the run document cannot be read (not an empty one,
        FM-229), the plate is not registered from its walls, a dry run, an objective not known or
        the plate's own (``calibrate_wait``), the button named none or another objective than the
        turret reads, the position is not known, the stand is halted. A new calibration replaces
        its position's document, and a failed or stopped one leaves it with none: the button says
        so before the click (FM-172).

        Raises:
            RuntimeError: An activity is going (``<name> is running``), or the page is closed.
        """
        self._refuse_if_busy()
        found = self._calibrate_target(expected)
        if isinstance(found, str):
            self._set_outcome(f"{tool_title('camera-calibration')}: {found}")
            return
        self._calibrate_into(found, expected, pairs)

    def _calibrate_into(self, path: Path, expected: str, pairs: Sequence[str]) -> None:
        """Start ``camera-calibration`` into the position's document ``path``: the tail both calibrate buttons share (m5 §18.6 D13, D14, D19, D21).

        The folder is made on the worker, the run is ``_prepare(..., doc_path=path)`` and the
        activity is named ``camera-calibration`` (the strip, STOP, a second run refused, the
        clock: as any run). **After a run that ended ``done``** the record it wrote is read
        again and, when it names another objective than ``expected`` (the label the button
        showed), the outcome is the page's words and not ``done``: the operator can turn the
        turret at the handset between the click's read and the tool's own, and what is on the
        disk is then the other objective's calibration in this position's file (D21, FM-177).
        The page cannot undo it, and a record it cannot read is the tool's outcome to say.
        """
        loaded = self.preset
        preset = None if loaded is None else loaded.file.name
        prepared = self._prepare("camera-calibration", pairs, doc_path=path)
        if isinstance(prepared, str):
            self._set_outcome(prepared)
            return
        entry, parsed, planned = prepared
        self._start_activity(
            "camera-calibration",
            lambda event: self._calibrate_into_body(
                path, expected, entry, parsed, planned, preset, event
            ),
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

    def _calibrate_target(self, expected: str) -> Path | str:
        """The document a calibration at the objective in place is run into, or the text that refuses it (m5 §18.6 D13).

        One place for every refusal the page foresees, in D13's order, so that the block's
        button and a click that arrives anyway (a stale tab, a script) agree (FM-169). The
        turret's label and labels are read together, in one read a Disconnect waits for; the
        halt is read last and only here, after ``calibrate_objective`` has refused a busy page:
        it reads every device (``_halted``), which a drawer must never do (FM-145).
        """
        if self._microscope is None:
            return NOT_CONNECTED
        doc, unreadable = self._document()
        if unreadable is not None:
            return f"run document: {_flat(unreadable)}"
        offer = self._offsets_offer(self._slot(doc, "plate", PlateResult, []))
        if offer is None:
            return CALIBRATE_NO_OFFER
        now, labels, light_on = self._turret_reading()
        wait = calibrate_wait(
            connected=True,
            running=None,
            live=False,
            dry_run=self._dry_run,
            objective=now,
            plate_objective=offer.plate_objective,
            light_on=light_on,
        )
        if wait is not None:
            return wait
        if now is None:  # unreachable: ``calibrate_wait`` says an objective not known
            return CALIBRATE_NAMES_NONE
        label = _calibrate_label_refusal(expected, now)
        if label is not None:
            return label
        return self._calibrate_position_target(now, labels)

    def _calibrate_position_target(self, now: str, labels: Sequence[str]) -> Path | str:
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
        if self._halted():
            return SCAN_HALTED
        return self.calibrations_folder / calibration_file(position)

    def calibrate_camera(self, expected: str, pairs: Sequence[str] = ()) -> None:
        """The Stand screen's *Calibrate the camera*: into the objective's own document when the plate was registered under another objective, into the run document otherwise (m5 §18.6 D19).

        ``expected`` is the label the button showed (``_stand_calibrate_for``, the tick's
        objective, ``""`` for none) and ``pairs`` what the click sends: the page's pairs and the
        form's typed fields. The destination is decided here, from the turret **read again at the
        click**, by the pure function the button's note, command and disabled state read too
        (``calibration_goes_to_a_document``, FM-169): into ``calibrations/position-<n>.json``
        (``calibrate_objective``'s run: the folder, ``_prepare(..., doc_path=...)``, the
        activity ``camera-calibration``, the check after the run) when the block is offered and
        the objective in place is known and is not the plate's; into ``run.json`` otherwise, as
        before, since at the plate's own objective the run document's calibration is the one
        ``plate-walls`` reads, and a plate registered by eye has none to protect.

        **With no offer** (no plate registered from its walls, an unreadable run document
        included: those refusals are ``run``'s and write nothing) it is ``run("camera-calibration",
        pairs)`` and nothing else. **With one** the refusals are the outcome ``Camera calibration:
        <text>``, with nothing written and nothing started, in this order: the stand is closed,
        the objective in place is not known (the destination cannot be chosen, and ``run.json``
        is not a safe default), the button named none or another objective than the turret reads
        now (the destination was chosen for the label shown: a turn at the handset since would
        send the 40X's calibration into ``run.json`` and put the plate out of date, the converse
        of FM-177), and then, for a document only: a dry run and the light (``calibrate_wait``),
        a typed ``from_run_doc`` (``CALIBRATE_REUSE_ROUTED``), the position not known and the halt.
        For a document only ``CALIBRATE_FIELDS`` are sent; for ``run.json`` every pair typed is.
        **Nothing here turns the turret** (FM-14).

        Raises:
            RuntimeError: An activity is going (``<name> is running``), or the page is closed.
        """
        self._refuse_if_busy()
        doc, unreadable = self._document()
        offer = (
            None
            if unreadable is not None
            else self._offsets_offer(self._slot(doc, "plate", PlateResult, []))
        )
        if offer is None:
            self.run("camera-calibration", pairs)
            return
        found = self._stand_calibration_target(expected, offer.plate_objective, pairs)
        if isinstance(found, str):
            self._set_outcome(f"{tool_title('camera-calibration')}: {found}")
            return
        if found is None:
            self.run("camera-calibration", pairs)
            return
        self._calibrate_into(
            found,
            expected,
            [pair for pair in pairs if pair.partition("=")[0] in CALIBRATE_FIELDS],
        )

    def _stand_calibration_target(
        self, expected: str, plate_objective: str, pairs: Sequence[str]
    ) -> Path | str | None:
        """Where the Stand screen's click goes: the position's document, ``None`` for the run document, or the text that refuses it (m5 §18.6 D19).

        D19's order, in one read of the turret (label, labels and light together, inside a read a
        Disconnect waits for). The label checks are the block's (``_calibrate_label_refusal``), and
        a document ends with the block's position and halt (``_calibrate_position_target``).
        """
        if self._microscope is None:
            return NOT_CONNECTED
        now, labels, light_on = self._turret_reading()
        if now is None or not now.strip():
            return CALIBRATE_NOT_KNOWN
        label = _calibrate_label_refusal(expected, now)
        if label is not None:
            return label
        if not calibration_goes_to_a_document(plate_objective, now):
            return None
        wait = calibrate_wait(
            connected=True,
            running=None,
            live=False,
            dry_run=self._dry_run,
            objective=now,
            plate_objective=plate_objective,
            light_on=light_on,
        )
        if wait is not None:
            return wait
        if any(
            pair.partition("=")[0] == "from_run_doc" and pair.partition("=")[2].strip()
            for pair in pairs
        ):
            return CALIBRATE_REUSE_ROUTED
        return self._calibrate_position_target(now, labels)

    def _turret_reading(self) -> tuple[str | None, tuple[str, ...], bool | None]:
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
        with self._reading() as microscope:
            if microscope is None:
                return None, (), None
            return (
                self._objective_in_place(microscope),
                self._labels_of(microscope),
                self._light_in_place(microscope),
            )

    def _plan_reading(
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
        with self._reading() as microscope:
            if microscope is None:
                return None, (), None
            return (
                self._objective_in_place(microscope),
                self._labels_of(microscope),
                self._frame_in_place(microscope),
            )

    def _plan_calibration_for(
        self, doc: RunDocument, parsed: ScanPlanParams
    ) -> PlanCalibration:
        """What ``_prepare`` gives a ``scan-plan`` run as its calibration, from what the turret, the documents and the camera say **now** (m5 §18.6 D24, D25, FM-177, FM-151, FM-216).

        ``doc`` is the page's own run document, read by ``_prepare`` for this click. The cheap
        conditions are asked first so that a plan at the plate's own objective, a plate registered
        by eye and a typed ``calibration`` or ``pixel_size_um`` read neither the turret nor a
        file: no offer, or the operator chose, is ``PlanCalibration()``, nothing. Then one
        ``_plan_reading`` (the turret's label, every label and the frame), the plan's objective
        (``parsed.objective`` when set, as the tool reads it, else the label in place) and, only
        for an objective other than the plate's, the documents (``_held_calibrations``: twelve
        ``stat`` and at most three reads) and ``plan_calibration``, which the Wells screen's note
        and the command also read (FM-169). ``run`` has refused a busy page before this
        (FM-238), and a chain's second tool is prepared on the worker: nothing here assumes the
        UI thread.
        """
        offer = self._offsets_offer(self._slot(doc, "plate", PlateResult, []))
        given = parsed.calibration is not None or parsed.pixel_size_um is not None
        if offer is None or given:
            return PlanCalibration()
        now, labels, frame = self._plan_reading()
        objective = parsed.objective if parsed.objective is not None else now
        if not calibration_goes_to_a_document(offer.plate_objective, objective):
            return PlanCalibration()
        if frame is None:
            # Unknown beats guessed (D25): the page cannot say whether the document fits this
            # camera, so it gives nothing and refuses nothing, and the tool decides as it did
            # before this page gave it anything. (The tool reads the same frame: a camera that
            # cannot answer here fails its own run, loudly.) Only the tick compares no frame.
            return PlanCalibration()
        found = self._held_calibrations()
        return plan_calibration(
            plate_objective=offer.plate_objective,
            objective=objective,
            given=False,
            labels=labels,
            documents=found.documents,
            denied=found.denied,
            frame_px=frame,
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
            on, PlatePage._auto_shutter_of(microscope) if on is False else None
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

    def _offsets_offer(self, registered: PlateResult | None) -> OffsetsOffer | None:
        """The block's offer for the usable ``plate`` result ``registered``: it is the page's plate and was registered from its walls (m5 §18.2 D2).

        The one place ``view()`` and the calibration's click decide it, so that the button
        shown and the click it sends agree (FM-169).
        """
        if registered is None or registered.plate != self._plate:
            return None
        return _offsets_offer_of(registered)

    def _held_calibrations(self) -> _Held:
        """The calibration documents the page holds, for the turret positions 1 to ``MAX_POSITIONS`` in order, and one line when the folder cannot be looked into (m5 §18.6 D11, D15, D22).

        A file that exists is read as the tool reads it (``_read_calibration``); one that
        cannot be read, a folder named like a document, a document of another stand or
        a record that ended ``failed`` is a ``problem`` on its line and never an exception
        (FM-98, FM-113, FM-125), each position in a ``try`` of its own so that one broken file
        leaves the others. A record that **failed** says the tool's own words (the reason is what
        the operator acts on, and the strip's outcome is gone at the next activity). Only the
        twelve names the page writes are looked at, so a folder with 10 000 files costs nothing
        (D11). Called by ``view()`` and ``offsets_step``, never by the tick (FM-145).

        **A ``PermissionError`` of the look (``stat``) is the folder's**, said once as
        ``denied`` (``calibration_denied``: the folder and the error's class and ``strerror``,
        never a file name) and no position is listed for it: a file's ``stat`` asks only to
        search its folder (POSIX), so twelve denials are one fact, and one line is read
        where twelve were not (D22, FM-139). The positions the look did reach are listed as
        before. Any other failure of the look stays its position's line.
        """
        folder = self.calibrations_folder
        profile = self._profile.microscope.name
        held: list[HeldCalibration] = []
        denied: str | None = None
        for position in range(1, MAX_POSITIONS + 1):
            path = folder / calibration_file(position)
            try:
                try:
                    path.stat()
                except (FileNotFoundError, NotADirectoryError):
                    # Nothing held at this position (or a file where the folder should be:
                    # ``calibrate_objective`` says that one). Any other failure of the look is a
                    # line, but a denial: ``Path.exists`` raised it up to Python 3.13 and hid it
                    # from 3.14, and the list must not depend on that.
                    continue
                except PermissionError as exc:
                    if denied is None:
                        reason = (
                            f"{type(exc).__name__}: {exc.strerror or 'no reason given'}"
                        )
                        denied = calibration_denied(str(folder), reason)
                    continue
                read = _read_calibration(
                    str(path), profile=profile, dry_run=self._dry_run
                )
                if read.problem is not None:
                    failed = _failed_calibration_words(path)
                    if failed is not None:
                        read = replace(read, problem=calibration_failed(failed))
            except Exception as exc:
                # A path is data, and so is the file: text for the line, never the error.
                read = CalibrationRead(
                    str(path),
                    None,
                    "",
                    _flat(f"{path}: {type(exc).__name__}: {_one_line(exc)}"),
                )
            held.append(HeldCalibration(position, read))
        return _Held(tuple(held), denied)

    def _default_calibrations(
        self,
    ) -> tuple[tuple[CalibrationRead, ...], str | None]:
        """The held documents that an empty field measures with, and the line for a folder that could not be looked into: usable, not the plate's objective, and its position's own now, in position order (m5 §18.6 D16, D21).

        As if their paths were typed: ``offsets_step`` reads them, waits for them and
        refuses them as it does a typed line. A document is kept only when its objective is the
        label of **its own position** now (``calibration_at_its_position``): one that is on the
        turret but in another objective's file is left out, as is one naming an objective that is
        no label (D21: the file names a position and the document an objective, and a turn at the
        handset during a run or a relabelled turret makes them differ). Each document left out
        has its reason in the block's list (D15), so nothing is dropped silently. The turret's
        labels are read once for the filter; labels that cannot be read filter nothing out, and
        the step's own wait says so (``OFFSETS_TURRET_UNREAD``) rather than a list that looks
        empty. Nothing is read for a page with no offer: the step's wait is the reason.

        The second item is ``calibration_denied``'s line when the look met a ``PermissionError``
        (D22): the documents it did reach are used, and with none the step's wait is that line.
        """
        doc, unreadable = self._document()
        if unreadable is not None:
            return (), None
        offer = self._offsets_offer(self._slot(doc, "plate", PlateResult, []))
        if offer is None:
            return (), None
        labels = self.objective_labels()
        found = self._held_calibrations()
        reads = tuple(
            held.read
            for held in found.documents
            if held.read.problem is None
            and held.read.objective is not None
            and held.read.objective != offer.plate_objective
            and (
                not labels
                or calibration_at_its_position(
                    labels, held.position, held.read.objective
                )
                is True
            )
        )
        return reads, found.denied

    # --- the offsets block (m5 §18) -----------------------------------------------------

    def offsets_step(self, calibrations_text: str) -> OffsetsStep:
        """Read the typed calibration documents and say what *Measure the offsets* would run, or what it waits for (m5 §18.2 D3, D8).

        The objectives to measure are **the documents'**: each line is a run document holding a
        ``camera-calibration``, read with the tool's own ``calibration_from``, and the objective
        it was done with is the one to turn to, so a document with no target and a target with
        no document cannot be typed. A line the tool refuses is that line's ``problem``, its
        words; a path is data (FM-125, FM-98): any other error of reading it (a folder, a
        permission, a name the OS refuses) is a text for the line and never an exception in a
        Panel callback. A relative path is read from where ``smc ui`` was started, as the tool
        reads it, and is shown as typed.

        ``wait`` is the first of: the stand is closed, ``_offsets_refusal``, a run document that
        cannot be read (FM-229: not an empty one), a plate the tool cannot read, an activity
        going, no document typed, the first line with a problem, then the page's own three
        refusals in line order (the plate's own objective, an objective not on the turret, one
        in two documents: foresight, FM-206; the tool checks every one again) and last the
        sixth line, which is not read. Never called from the tick or from ``refresh()``: it
        reads files (FM-145), and none while an activity goes (``reads`` is then empty and the
        wait is the activity's).

        **An empty field is not an empty list** (m5 §18.6 D16): with no path typed it takes the
        documents the page holds that are usable, not the plate's objective and on the turret
        now, in position order, as if their paths were typed (``_default_calibrations``): the
        same reads, waits, refusals, ``MAX_TARGETS`` and pairs. ``measure_offsets`` asks this
        again with the same text, so D4's comparison of the armed objectives with what would run
        now is as it was. A typed field wins and is never merged with them. With none usable and
        a folder the page could not look into, the wait is that folder's line and not
        ``OFFSETS_NO_DOCUMENT`` (D22).
        """
        paths = calibration_paths(calibrations_text)
        profile = self._profile.microscope.name
        # Nothing is opened while an activity goes: a typed path on a share that does not answer
        # would hold the loop that handles STOP, with the stage moving (FM-62, FM-148); the wait
        # is the activity's, and the lines under the field come back with the next edit or click.
        busy = self._current_run is not None
        reads: tuple[CalibrationRead, ...]
        denied: str | None = None
        if busy:
            reads = ()
        elif paths:
            reads = tuple(
                _read_calibration(path, profile=profile, dry_run=self._dry_run)
                for path in paths[:MAX_TARGETS]
            )
        else:
            held, denied = self._default_calibrations()
            paths = tuple(read.path for read in held)
            reads = held[:MAX_TARGETS]
        targets = tuple(
            read.objective
            for read in reads
            if read.objective is not None and read.problem is None
        )
        wait = self._offsets_wait(paths, reads, denied)
        pairs: tuple[str, ...] = ()
        if wait is None:
            pairs = (
                f"targets={json.dumps(list(targets))}",
                f"calibrations={json.dumps([read.path for read in reads])}",
            )
        return OffsetsStep(pairs, targets, reads, wait)

    def _offsets_wait(
        self,
        paths: Sequence[str],
        reads: Sequence[CalibrationRead],
        denied: str | None = None,
    ) -> str | None:
        """The first reason ``offsets_step`` has nothing to run, in the order its docstring gives, or ``None``.

        ``denied`` is the line for a calibrations folder the page could not look into: with no
        document to use it is the wait, where ``OFFSETS_NO_DOCUMENT`` would send the operator to a
        button that cannot work (m5 §18.6 D22).
        """
        if self._microscope is None:
            return NOT_CONNECTED
        doc, unreadable = self._document()
        refusal = self._offsets_refusal(doc)
        if refusal is not None:
            return refusal
        if unreadable is not None:
            return f"run document: {_flat(unreadable)}"
        unusable = self._unusable(doc, "plate", "objective-offsets")
        if unusable is not None:
            return unusable
        current = self._current_run
        if current is not None:
            return busy_note(current[0], live=current[0] == "live")
        if not paths:
            return denied or OFFSETS_NO_DOCUMENT
        for read in reads:
            if read.problem is not None:
                return read.problem
        plate = self._slot(doc, "plate", PlateResult, [])
        labels = self.objective_labels()
        if not labels:
            return OFFSETS_TURRET_UNREAD
        first_path: dict[str, str] = {}
        for read in reads:
            objective = read.objective
            if objective is None:
                continue  # unreachable: a document with no objective is a problem above
            if plate is not None and objective == plate.objective:
                return offsets_is_the_plates(objective)
            if objective not in labels:
                return offsets_not_on_turret(objective, labels)
            if objective in first_path:
                return offsets_in_two_documents(
                    objective, first_path[objective], read.path
                )
            first_path[objective] = read.path
        if len(paths) > MAX_TARGETS:
            return OFFSETS_TOO_MANY
        return None

    def measure_offsets(self, armed: Sequence[str], calibrations_text: str) -> None:
        """Turn the turret to each objective of the documents and measure the offsets, if they are still the objectives the operator confirmed (m5 §18.2 D4, FM-14).

        The block's *Turn and measure*, the second of two clicks, and **the only place in the
        page that writes ``confirm_turns=true``**: the first click armed the objectives the
        documents named and asked the question (``offsets_confirm_text``). Here the documents
        are read again, and nothing turns unless every one is usable and their objectives are
        the armed ones: a path edited, a file replaced or an activity started since the
        question was asked changes what the turret would be driven to, and the operator
        confirmed a different turn (FM-169: the controller refuses on its own, whatever the
        button says, and a stale tab or a script sends the click all the same). The refusal is
        the outcome, ``Objective offsets: <why>``, and nothing is written or started. The run
        that follows is ``run``'s, with its checks; the tool checks everything again before it
        turns.

        Raises:
            RuntimeError: An activity is going (``<name> is running``), or the page is closed.
        """
        self._refuse_if_busy()
        why = self._offsets_confirm_refusal(armed, calibrations_text)
        if isinstance(why, str):
            self._set_outcome(f"{tool_title('objective-offsets')}: {why}")
            return
        self.run("objective-offsets", [*why.pairs, "confirm_turns=true"])

    def _offsets_confirm_refusal(
        self, armed: Sequence[str], calibrations_text: str
    ) -> OffsetsStep | str:
        """The step to run when the armed objectives are the documents' now, else the text that says why not."""
        if not armed:
            return OFFSETS_NOTHING_ARMED
        step = self.offsets_step(calibrations_text)
        if step.wait is not None:
            return step.wait
        if step.targets != tuple(armed):
            return offsets_changed(armed, step.targets)
        return step

    def offsets_plan(self, session: str) -> OffsetsPlanView:
        """What writing the usable ``objective-offsets`` result would put into the profile, from a fresh load of its file (m5 §18.2 D7).

        The command's own reading (``Profile.load(source)``), never the page's in-memory profile:
        the preview names what the file holds now, and a stand already connected goes on with the
        offsets it opened with. Only a usable result has a preview; the library's refusals
        (a result of another profile, a reference changed since the run, one that does not
        validate, a session of more than one line) are ``problem``, the preview's place, and so
        are a profile with no file and a file or a document that cannot be read. Nothing is
        written. Called at ``refresh()`` and at a change of the session text, never by the tick
        (FM-145): it reads two files.
        """
        return self._offsets_plan(session)[1]

    def _offsets_plan(
        self, session: str
    ) -> tuple[OffsetsPlan | None, OffsetsPlanView, datetime | None]:
        """``offsets_plan`` with the library's plan, which ``write_offsets`` writes, and when the result it is made from finished."""
        source = self._profile.source
        if source is None:
            return None, OffsetsPlanView("", (), OFFSETS_NO_FILE, False), None
        file = source.name
        doc, unreadable = self._document()
        if unreadable is not None:
            return (
                None,
                OffsetsPlanView(file, (), f"run document: {_flat(unreadable)}", False),
                None,
            )
        record = doc.provider("objective-offsets")
        if record is None or self._unusable(doc, "objective-offsets") is not None:
            return None, OffsetsPlanView(file, (), None, False), None
        with self._lock:
            kept = self._offsets_written
        written = (
            kept is not None
            and record.finished_utc is not None
            and kept == (record.finished_utc, source)
        )
        problem = ""
        plan: OffsetsPlan | None = None
        try:
            # The profile as the file holds it now, by its path (a name would be searched for).
            plan = plan_offsets(
                Profile.load(source),
                doc,
                self._run_doc,
                session=session.strip() or None,
            )
        except (OffsetsWriteError, ProfileError) as exc:
            # Text, never the error (FM-98).
            problem = _flat(str(exc))
            if kept is not None and kept[1] == source and not written:
                # This page wrote into the file earlier: the stand it holds still has the old
                # reference, so running the tool again cannot help until it is restarted.
                problem = f"{problem}; {OFFSETS_RESTART_FIRST}"
        if plan is None:
            return (
                None,
                OffsetsPlanView(file, (), problem, written),
                record.finished_utc,
            )
        return (
            plan,
            OffsetsPlanView(file, plan.lines, None, written),
            record.finished_utc,
        )

    def write_offsets(self, session: str, shown: Sequence[str]) -> None:
        """Write the offsets into the profile's file, if they are the lines the operator was shown (m5 §18.2 D7, FM-172).

        The plan is computed again, from a fresh load of the file, and written only when its
        ``lines`` are the ``shown`` ones: the offsets, the profile or the session may have
        changed since the preview was drawn (another tab, an editor, a tool run again), and the
        operator confirmed what replaces what, not whatever replaces something. Otherwise
        nothing is written and the outcome says to look again. The refusals are outcomes,
        ``Objective offsets: <why>``; a write is ``Offsets written into <file name>``. The page
        does not reload its profile: a stand already connected goes on with the offsets it
        opened with.

        Raises:
            RuntimeError: An activity is going (``<name> is running``), or the page is closed.
        """
        self._refuse_if_busy()
        plan, view, finished = self._offsets_plan(session)
        title = tool_title("objective-offsets")
        if plan is None:
            self._set_outcome(f"{title}: {view.problem or OFFSETS_NO_DOCUMENT}")
            return
        if tuple(shown) != plan.lines:
            self._set_outcome(f"{title}: {OFFSETS_PLAN_CHANGED}")
            return
        failure = ""
        try:
            write_offsets_block(plan)
        except OffsetsWriteError as exc:
            failure = _flat(str(exc))
        if failure:
            self._set_outcome(f"{title}: {failure}")
            return
        with self._lock:
            if finished is not None:
                self._offsets_written = (finished, plan.source)
        self._set_outcome(f"Offsets written into {plan.source.name}")

    def _registration_step(self, why: list[str]) -> tuple[list[str], str | None]:
        """The pairs of ``plate-registration`` and what it waits for, with a line of ``why`` for them.

        While the plate is the placeholder nothing is offered, whatever the captures
        are (m5 §11.3): the plugin's own default (``plate=96-well``) must never be
        what a click runs. Then the captures made on this page win: they are
        measured. With none, a stand whose profile has a ``[sample]`` of this plate
        registers it from the sample's own geometry, which is known and not
        measured, and the line says so. With neither, the plate is found by
        centring wells, which only the operator can do.
        """
        if not self._plate_chosen:
            return [], PLATE_NOT_CHOSEN
        if self.refs or self.walls:
            why.append(
                f"plate, refs, walls: the {len(self.refs)} centres and "
                f"{len(self.walls)} walls captured on this page"
            )
            return self._registration_pairs(self.refs, self.walls), None
        sample = self._profile.sample
        if sample is None:
            return [], CAPTURE_WELLS
        if sample.plate != self._plate:
            return [], (
                f"the profile's sample is a {sample.plate} plate: "
                f"choose {sample.plate} under plate-registration"
            )
        # Imported here: `smc.testing` is a stand-in for a stand, reached only by a
        # profile that names a sample (m5 §8.2).
        from smc.testing.sample_stand import sample_refs

        refs = sample_refs(sample)
        why.append(_sample_refs_text(refs))
        return self._registration_pairs(refs, ()), None

    def _with_sample_source(
        self, doc: RunDocument, cards: dict[str, ResultCard]
    ) -> dict[str, ResultCard]:
        """``cards``, with the plate card's last ``assumed`` line saying the references are the sample's (m5 §8.8.4).

        Afterwards the card read ``method: references``, ``residual_um: 0`` and
        nothing about where the references came from. The line is added when the
        profile has a ``[sample]`` and the record ended ``done`` on this stand with
        the sample's own references (``_are_the_refs``): captures an operator made
        are measured, read differently, and never match. ``smc.testing`` is reached
        only for a profile that names a sample, as in the step (FM-176).
        """
        sample = self._profile.sample
        card = cards.get("plate-registration")
        record = doc.stages.get("plate-registration")
        if sample is None or card is None or record is None:
            return cards
        if (
            record.status is not StageStatus.done
            or record.profile != self._profile.microscope.name
        ):
            return cards
        from smc.testing.sample_stand import sample_refs

        refs = sample_refs(sample)
        if not _are_the_refs(record.params.get("refs"), refs):
            return cards
        said = replace(card, assumed=(*card.assumed, _sample_refs_text(refs)))
        return {**cards, "plate-registration": said}

    # --- internals of the view -----------------------------------------------------

    def _registry(self) -> Registry:
        """The plugins, found once: a registration changes only with an install (FM-112)."""
        if self._registry_found is None:
            self._registry_found = discover(self._entry_points)
        return self._registry_found

    def _plugin_problems(self) -> tuple[str, ...]:
        """A line for each plugin that did not load, and for each whose parameters could not be described."""
        failed = tuple(
            f"plugin {failure.name}: {' '.join(failure.reason.split())}"
            for failure in self._registry().failures
        )
        return (*failed, *self._tools_and_problems()[1])

    def _document(self) -> tuple[RunDocument, str | None]:
        """The run document as it is now, or a new one and why the file could not be read."""
        try:
            return RunDocument.load_or_new(self._run_doc), None
        except RunDocumentError as exc:
            # The text, never the error: a kept error keeps its traceback (FM-98).
            return RunDocument.new(), str(exc)

    def _unusable(
        self, doc: RunDocument, slot: str, reader: str | None = None
    ) -> str | None:
        # `reader` only for a tool's own reads: the page's map and checklist judge
        # the latest provider of all, as every consumer reads it (m3 §24 D8).
        return doc.unusable(
            slot,
            profile=self._profile.microscope.name,
            dry_run=self._dry_run,
            reader=reader,
        )

    def _slot(
        self, doc: RunDocument, slot: str, model: type[Any], problems: list[str]
    ) -> Any | None:
        """The result of a usable ``slot`` as ``model``; ``None`` and a problem when it refuses."""
        if self._unusable(doc, slot) is not None:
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

    def _checklist(self, doc: RunDocument) -> tuple[CheckItem, ...]:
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
            reason = self._unusable(doc, slot)
            if reason is None:
                items.append(CheckItem(slot, optional, "ok", None))
            else:
                items.append(CheckItem(slot, optional, "unusable", reason))
        return tuple(items)

    def _blocked(self, doc: RunDocument) -> dict[str, str]:
        """Why each registered tool cannot run now; a tool that can is absent.

        Every tool needs the stand, as ``smc run`` opens it for every plugin, so
        with the stand closed ``NOT_CONNECTED`` is every tool's reason, ahead of
        any other. Otherwise the reasons, in the order the first that applies
        wins: the placeholder plate, for a tool that takes the plate (m5 §11.3);
        what the tool reads, what it requires of the stand, and last a
        checkpoint that ``smc run --resume`` could continue (#252), which ``run()``
        refuses to drop. A tool that cannot run at all says so before it offers a
        way to continue.

        ``plate-walls`` has its own words in this order (m5 §12.3): a dry run and then
        square wells after the plate (``_walls_refusal``: the tool images round
        wells, which a dry run does not and a 384- or 1536-well plate does not
        have), the page's own sentence when the document has no calibration at all,
        and the count of centres after what the stand requires.
        """
        microscope = self._microscope
        if microscope is None:
            return {name: NOT_CONNECTED for name in self._registry().plugins}
        blocked: dict[str, str] = {}
        profile = self._profile.microscope.name
        dry_run = self._dry_run
        for name, entry in self._registry().plugins.items():
            reason = (
                PLATE_NOT_CHOSEN
                if _needs_plate(name) and not self._plate_chosen
                else None
            )
            if reason is None and name == "plate-walls":
                reason = self._walls_refusal()
            if reason is None and name == "timing":
                reason = self._timing_refusal()
            if reason is None and name == "objective-offsets":
                reason = self._offsets_refusal(doc)
            if reason is None:
                reason = next(
                    (
                        r
                        for r in (
                            self._unusable(doc, s, name) for s in entry.plugin.reads
                        )
                        if r
                    ),
                    None,
                )
                if (
                    reason is not None
                    and name == "plate-walls"
                    and doc.provider("camera-calibration") is None
                ):
                    # The document's own sentence is for a terminal, and the tool is
                    # one region up: a calibration that exists keeps the document's
                    # words (another stand, a dry run, stale).
                    reason = WALLS_NEED_CALIBRATION
            if reason is None:
                reason = next(
                    (
                        lack
                        for lack in (
                            self._lacks(microscope, cap)
                            for cap in entry.plugin.requires
                        )
                        if lack
                    ),
                    None,
                )
            if reason is None and name == "plate-walls":
                reason = walls_centres_problem(len(self.refs))
            if reason is None:
                kept = reachable_checkpoint(name, doc, profile=profile, dry_run=dry_run)
                if kept is not None:
                    reason = _checkpoint_reason(name, kept)
            if reason is not None:
                blocked[name] = reason
        return blocked

    def _geometries(self, doc: RunDocument) -> tuple[tuple[WellGeometry, ...], MapPose]:
        """The wells the map draws for ``doc`` and how they were placed: what ``view`` and ``click`` both use."""
        registered = self._slot(doc, "plate", PlateResult, [])
        return self._registered_geometries(registered)

    def _registered_geometries(
        self, registered: PlateResult | None
    ) -> tuple[tuple[WellGeometry, ...], MapPose]:
        """The wells of the page's plate and the pose that placed them (m5 §15 D3, §16 D7).

        The first of these that holds wins: the registered plate when it is the page's
        plate (a ``seed`` is drawn as one, its rotation taken from its declared
        orientation); else the plate *estimated* from the profile's ``[holder]``, turned
        by the declared orientation about the holder's centre (``holder_estimate``, the
        one ``goto-well`` drives to, m3 §5.5 D2), so the grid's centre stays on the
        holder and a switch renames the wells in place; else the plate *unplaced*, A1 at
        the stage's origin, not turned. An estimate is never a registration: the run
        document is not read for it, it fills no slot, and only a deliberate drive
        (``goto``) acts on it.

        Built once per ``(plate, a1_center_xy_um, rotation_deg)`` and kept: 1536
        wells cost 339 ms, which a click or a refresh must not pay again. The estimate's
        A1 is a pure function of the plate, the profile and the orientation, and a
        turned estimate has another A1 and rotation: another key, never a stale one.
        """
        holder = self._profile.holder
        # Whether the map is drawn as the operator faces the plate (m5 §26 D5): each pose
        # says so, since the estimate's title words A1's corner by it.
        facing = operator_flips(holder.back, holder.right) is not None
        if registered is not None and registered.plate == self._plate:
            a1, rotation = registered.a1_center_xy_um, registered.rotation_deg
            orientation: PlateOrientation = registered.orientation
            corner = a1_corner(orientation, holder.back, holder.right)
            if registered.method == "seed":
                pose = MapPose(
                    "seed",
                    seed_well=registered.refs[0].well if registered.refs else "",
                    orientation=orientation,
                    a1_corner=corner,
                    facing=facing,
                )
            else:
                pose = MapPose(
                    "registered",
                    orientation=orientation,
                    a1_corner=corner,
                    facing=facing,
                )
        else:
            orientation = self._orientation
            centre = holder.plate_centre_xy_um
            if centre is None:
                a1, rotation = (0.0, 0.0), 0.0
                pose = MapPose("unplaced", orientation=orientation, facing=facing)
            else:
                # The one estimate the drive goes to as well (m3 §5.5 D2).
                estimate = holder_estimate(self._plate, centre, orientation)
                a1 = estimate.a1_center_xy
                rotation = ORIENTATION_DEG[orientation]
                pose = MapPose(
                    "estimated",
                    holder_centre_um=centre,
                    orientation=orientation,
                    a1_corner=a1_corner(orientation, holder.back, holder.right),
                    facing=facing,
                )
        key = (self._plate, a1, rotation)
        found = self._geometry.get(key)
        if found is None:
            plan = (
                registered.to_plan()
                if pose.kind in ("registered", "seed") and registered is not None
                else useq.WellPlatePlan(
                    plate=useq.WellPlate.from_str(self._plate),
                    a1_center_xy=a1,
                    rotation=rotation,
                )
            )
            found = tuple(
                well_geometry(plan, str(name))
                for name in np.asarray(plan.all_well_names).ravel()
            )
            if len(self._geometry) >= _GEOMETRY_KEPT:
                self._geometry.clear()
            self._geometry[key] = found
        return found, pose

    def _plate_names(self) -> frozenset[str]:
        found = self._names.get(self._plate)
        if found is None:
            plan = useq.WellPlatePlan(
                plate=useq.WellPlate.from_str(self._plate), a1_center_xy=(0.0, 0.0)
            )
            found = frozenset(str(n) for n in np.asarray(plan.all_well_names).ravel())
            self._names[self._plate] = found
        return found

    def _on_plate(self, well: str) -> str:
        """``well`` as ``useq`` names it, or a ``ValueError`` when the plate has no such well."""
        name = normalise_well(well)
        if name not in self._plate_names():
            raise ValueError(f"{name} is not a well of the {self._plate} plate")
        return name

    def _refuse_another_registered_plate(self, doc: RunDocument) -> None:
        """Refuse a usable ``plate`` slot that names another plate than the page's.

        A slot whose result its model refuses is no case for this check: the plugin
        that reads it says so.
        """
        registered = self._slot(doc, "plate", PlateResult, [])
        if registered is not None and registered.plate != self._plate:
            raise ValueError(
                f"the registered plate is a {registered.plate}; calibrate the "
                f"{self._plate} plate again, or choose {registered.plate}"
            )

    def _initial_plate(self, doc: RunDocument) -> tuple[str, bool]:
        """The plate the page starts with, and whether anything named it (m5 §11.3).

        In order: the plate of the latest provider of ``plate`` (what the operator was
        working on, whatever its status), the profile's ``[sample]``, which is what
        the stand's camera images, and last the ``96-well`` placeholder, which
        nothing named: the page then asks.
        """
        named = self._plate_named_by(doc)
        if named is not None:
            return named, True
        sample = self._profile.sample
        if sample is not None and sample.plate in useq.registered_well_plate_keys():
            return sample.plate, True
        return "96-well", False

    def _plate_named_by(self, doc: RunDocument) -> str | None:
        """The plate the latest provider of ``plate`` holds, read as data (FM-125), or ``None``.

        A usable result is what the record found: its ``plate`` is the truth. Without
        one (the run failed or was stopped) the record's ``plate`` parameter is what
        it was asked for, which is the plate on the stage for ``plate-registration``
        and ``plate-walls`` only: ``plate-finding``'s is the plate its survey was
        *sized* for (a default of 96-well), and a failed survey found no plate. Read
        as the plate on the stage, it opened the page on the wrong plate and said it
        had been chosen (adversarial review of #332).
        """
        record = doc.provider("plate")
        if record is None:
            return None
        found = self._slot(doc, "plate", PlateResult, [])
        if found is not None and found.plate in useq.registered_well_plate_keys():
            return str(found.plate)
        if record.plugin in _PLATE_PARAM_PLUGINS:
            return self._plate_of(record)
        if record.plugin == "plate-orientation":
            # A turn has no `plate` parameter: the plate is the fit's it read. One that
            # failed opened the page on the placeholder and dropped the fit's captures
            # (adversarial review of #422).
            read = record.reads.get("plate")
            fit = None if read is None else doc.stages.get(read.plugin)
            if (
                fit is not None
                and read is not None
                and fit.attempt == read.attempt
                and fit.plugin in _PLATE_PARAM_PLUGINS
            ):
                return self._plate_of(fit)
        return None

    @staticmethod
    def _plate_of(record: StageRecord | None) -> str | None:
        """The plate ``record`` was run for, read as data (FM-125): a name ``useq`` knows, else ``None``."""
        if record is None:
            return None
        plate = record.params.get("plate")
        if isinstance(plate, str) and plate in useq.registered_well_plate_keys():
            return plate
        return None

    def _restore(self, doc: RunDocument) -> None:
        """The selection and the captures the document already holds; what does not parse is dropped."""
        scan_plan = doc.stages.get("scan-plan")
        if scan_plan is not None:
            wells = scan_plan.params.get("wells")
            try:
                if isinstance(wells, str):
                    self.selection = parse_wells(self._plate, wells)
            except ValueError as exc:
                log.info(
                    "the scan-plan record's wells %r are not read: %s",
                    wells,
                    _one_line(exc),
                )
        # The captures come from the record the plate does: the latest provider of
        # ``plate`` (m5 §11.3), not the last registration by name, so that a newer
        # wall registration's centres are the ones the page holds. A record whose
        # plate the page did not take is no source: its wells are named for a plate
        # this page cannot build.
        provider = doc.provider("plate")
        if provider is not None and provider.plugin == "plate-orientation":
            self._restore_through_a_turn(doc, provider)
            return
        if provider is None or self._plate_of(provider) != self._plate:
            return
        self._restore_captures(provider)

    def _restore_captures(self, provider: StageRecord) -> None:
        """The captures a fit's record was run with: centres, and the walls of a registration."""
        if provider.plugin == "plate-registration":
            self.refs = self._captured(provider, "refs", WellRef)
            self.walls = self._captured(provider, "walls", WallTouch)
        elif provider.plugin == "plate-walls":
            # It takes centres and measures the walls itself: it has no walls to give.
            self.refs = self._captured(provider, "refs", WellRef)

    def _restore_through_a_turn(self, doc: RunDocument, turn: StageRecord) -> None:
        """The captures of the fit a ``plate-orientation`` record read, renamed when it turned the plate (m5 §16 D6).

        The rename has no captures of its own: they are the fit's, which the record
        names in ``reads["plate"]``. That fit is the source only while it is the attempt
        the turn read and is of the page's plate; one run again since (a newer fit, or
        one that failed) is no source, and the page holds no captures, as it would for
        any provider without them. They are renamed when the turn ended ``done`` with
        another orientation than the fit's: its names are then the turned plate's.
        """
        read = turn.reads.get("plate")
        fit = None if read is None else doc.stages.get(read.plugin)
        if (
            read is None
            or fit is None
            or fit.attempt != read.attempt
            or self._plate_of(fit) != self._plate
        ):
            return
        self._restore_captures(fit)
        if turn.status is not StageStatus.done:
            return
        try:
            fitted = PlateResult.model_validate(fit.result)
            turned = PlateResult.model_validate(turn.result)
        except ValidationError as exc:
            # Which names the captures carry is unknown: none is better than a guess.
            log.info(
                "the captures are not restored: a plate result does not validate: %s",
                _first_problem(exc),
            )
            self.refs = ()
            self.walls = ()
            return
        if fitted.orientation != turned.orientation:
            self._rename_captures()

    def _rename_captures(self) -> None:
        """Rename every capture for the plate turned 180°: the positions stay, the names follow (m5 §16 D6)."""
        plate = self._plate
        self.refs = tuple(
            ref.model_copy(update={"well": _turned_name(plate, ref.well)})
            for ref in self.refs
        )
        self.walls = tuple(
            touch.model_copy(update={"well": _turned_name(plate, touch.well)})
            for touch in self.walls
        )
        # The objective stays with the position, which a turn of the plate does not move:
        # only the name it is held under follows (a third piece of state beside ``refs``).
        self._capture_objectives = {
            _turned_name(plate, well): objective
            for well, objective in self._capture_objectives.items()
        }

    @staticmethod
    def _captured(
        record: StageRecord, key: str, model: type[_Capture]
    ) -> tuple[_Capture, ...]:
        raw = record.params.get(key)
        try:
            return tuple(model.model_validate(item) for item in raw or ())
        except (ValueError, TypeError) as exc:
            log.info(
                "the %s record's %s are not read: %s",
                record.plugin,
                key,
                _one_line(exc),
            )
            return ()
