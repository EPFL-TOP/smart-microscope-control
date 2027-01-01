"""What the plate page shows and does, with no Panel in sight (m3 §15, ADR-0006).

The page is a view over plugins and capabilities, so everything it decides is
here and testable on the demo devices: which well a click lands on, what a stage
of the workflow can run now and why not, what a stop did. ``plate_page.py`` only
turns these values into widgets.

The stand is not the page's (m5 §29, ADR-0012): ``smc.ui.session.StandSession`` holds
it between Connect and Disconnect, runs one activity at a time and owns STOP, Live, the
run document and the plugin runs, chains and recipe. ``PlatePage`` keeps its view (the
plate, the orientation, the selection, the captures, the preset and its caches), delegates
the rest to its session with its own refusals and follow-ups (``_BenchHooks``), and keeps
every public member it had. Its rules are the session's:

* **The stop path takes no lock** (FM-70). ``stop()`` reads one attribute, sets
  an event and calls ``Microscope.stop()``; the session's lock is never held across
  a device call, and the page's own lock never across a call into the session.
* **No exception is kept** (FM-98). A run's failure becomes one line of text in
  ``outcome`` before the worker ends, so no traceback keeps the facade, and so
  the core, alive after the page is closed.
* **A view's life is not the work's.** The page and its session belong to the
  server: a closed or reloaded browser tab never stops a scan; only STOP, the end
  of the server (``close()``) and the plugin's own end do.
"""

from __future__ import annotations

import json
import logging
import os
import struct
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from importlib.metadata import EntryPoint
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, Literal, NamedTuple, TypeVar, cast

import numpy as np
import numpy.typing as npt
import tifffile
import useq
from pydantic import BaseModel, ValidationError

from smc.hardware.capabilities import (
    XYStage,
)
from smc.hardware.errors import (
    ProfileError,
)
from smc.hardware.profile import Profile
from smc.plugins import (
    ParamsError,
    PluginParams,
    describe_params,
    parse_params,
)
from smc.plugins.camera_calibration.plugin import (
    measured_of_a_reuse,
)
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
from smc.plugins.plate_walls import loop as plate_walls_loop
from smc.plugins.presets import (
    NOT_IN_PARAMS,
    Preset,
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
    plate_definition,
    turned_well,
)
from smc.recipes import (
    RECIPES,
    Recipe,
    recipe_named,
)
from smc.recipes.plate_to_timelapse import timelapse_companion
from smc.run import (
    Mark,
    RecipeTimeline,
    RunDocument,
    StageRecord,
    StageStatus,
)
from smc.run.next_plate import next_run_doc
from smc.selection import SelectionError, registry
from smc.ui.frames import Box, Frame
from smc.ui.guide import (
    CALIBRATE_NAMES_NONE,
    CALIBRATE_NO_OFFER,
    CALIBRATE_NOT_KNOWN,
    CALIBRATE_REUSE_ROUTED,
    CAPTURE_WELLS,
    DRY_RUN_NO_FRAME,
    GOTO_ESTIMATED,
    GOTO_ESTIMATED_SHOWN,
    GOTO_REFUSED_DURING_LIVE,
    GOTO_UNPLACED,
    GOTO_UNPLACED_RESTARTS,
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
    RECIPE_CHOICE_FOLLOWS,
    RECIPE_CHOICE_UNKNOWN,
    RECIPE_DEFAULT_UNKNOWN,
    RUN_ALL_LABEL,
    SELECT_WELLS,
    SELECTION_KEPT_ITS_NAMES,
    WALLS_DRY_RUN,
    WALLS_NEED_CALIBRATION,
    CalibrationNote,
    GotoAnswer,
    KeptMap,
    NextStep,
    a1_corner,
    busy_note,
    calibrate_changed,
    calibrate_position_unknown,
    calibrate_wait,
    calibration_at_its_position,
    calibration_denied,
    calibration_failed,
    calibration_file,
    calibration_goes_to_a_document,
    calibration_paths,
    captured_before,
    centres_reach_note,
    checkpoint_note,
    command_line,
    local_time,
    next_slot,
    offsets_card_lines,
    offsets_changed,
    offsets_in_two_documents,
    offsets_is_the_plates,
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
    suggested_centres,
    tool_title,
    turret_position,
    usual_orientation,
    walls_card_lines,
    walls_centres_problem,
    walls_square_wells,
)
from smc.ui.journal import (
    BUSY_WORDS,
    SessionJournal,
    journalled,
    not_a_refusal,
    noted,
    refusal,
)
from smc.ui.marks import GOTO_MARK_DURING_LIVE, mark_near
from smc.ui.plate_drawing import (
    MAP_CELLS_UP_TO,
    FieldShape,
    MapCell,
    MapFlips,
    field_shape,
    operator_flips,
    thin_cells,
)
from smc.ui.plate_folder import (
    FOLDER_FIXED,
    FOLDER_REFUSALS,
    RUN_DOCUMENT_NAME,
    Estimate,
    PlateFolder,
    check_open_folder,
    check_plate_folder,
    estimate_bytes,
    typed_folder,
)
from smc.ui.scan_drawing import cell_boxes
from smc.ui.selection import AlgorithmChoice
from smc.ui.session import (
    _CARD_LINES,
    _CARD_TEXT_CHARS,
    PAGE_PARAMS,
    CalibrationRead,
    ChainEnd,
    ChainStatus,
    CheckItem,
    EngageAnswer,
    LiveCount,
    LoadedPreset,
    PlanCalibration,
    RecipeLine,
    RecipeView,
    RunClock,
    ScanEnd,
    StandSession,
    StandStatus,
    _assumed_tail_of,
    _calibration_notes,
    _checkpoint_reason,
    _cut,
    _failed_calibration_words,
    _failed_words,
    _file_path,
    _first_problem,
    _flat,
    _numbers_of,
    _objective_in_place,
    _one_line,
    _read_calibration,
    _scan_plan_of,
    assumed_lines,
    jog_crossing,
)
from smc.ui.tool import folder_is_open
from smc.ui.well_mosaic import WellMosaics

if TYPE_CHECKING:
    from smc.hardware.microscope import Microscope
    from smc.hardware.profile import HolderSection
    from smc.run import FieldEdits
    from smc.ui.field_cells import FieldCells
    from smc.ui.field_editor import FieldVisit

__all__ = [
    "CALIBRATE_FIELDS",
    "FIELD_SCAN_CHANGED",
    "KEY_PARAMS",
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


#: ``objective-offsets``' refusal of spreads names every well of every target (about 230
#: characters a target: five targets and six wells come to about 1 400), and its end says
#: which target to measure again: a cut at ``_CARD_TEXT_CHARS`` would clip it (m5 §18.2 D6).
_OFFSETS_ERROR_CHARS = 2000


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


#: Wells built for a plate are kept (339 ms for 1536 of them); a registration
#: changes the key rarely, so a handful is plenty.
_GEOMETRY_KEPT = 4


_Capture = TypeVar("_Capture", WellRef, WallTouch)


def _capture_key(capture: WellRef | WallTouch) -> tuple[str, str, float, float]:
    """What a capture is told by, on the page and in a run's pairs: its well, its wall's side (``""`` for a centre) and its position."""
    side = capture.side if isinstance(capture, WallTouch) else ""
    return (normalise_well(capture.well), side, capture.x_um, capture.y_um)


#: "No ``view()`` has read the run document yet": not an attempt, and not ``None`` (no provider).
_UNSEEN = object()


def _today() -> date:
    """The PC's local date, the day a plate's folder is named for (``new_plate``); a function so that a test fixes it."""
    return date.today()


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


#: A field a recipe fills from the run document when it runs the tool, so that a preset may
#: leave it out: the check of ``save_preset`` gives it a stand-in that is never kept (the
#: time-lapse's positions are the marks of the plate in hand, timelapse D31). Without it, a
#: profile that suggests the time-lapse's channels could not save any preset on the bench.
RECIPE_FILLED: Final[dict[str, dict[str, str]]] = {
    "timelapse": {"positions": '[{"name": "A1_1", "x_um": 0, "y_um": 0, "z_um": 0}]'}
}


def _first_recipe(
    default: str | None, can_run: Sequence[Recipe] = ()
) -> tuple[Recipe, str]:
    """The recipe a page offers first, and the problem to say when the profile's ``default`` names none (timelapse D34).

    ``None`` is the one recipe of ``can_run`` (the ones the stand lacks nothing for) when
    there is exactly one, so that a stand that cannot run the first of the list does not open
    on a card saying so (m5 §45 D1); else the first of ``RECIPES``. A name no recipe has (a typo, a profile written for a
    newer smc) offers the first too, and the second item says so: the hardware layer checks no
    recipe name, so this is where it is found, and a stand that lists a recipe this smc lacks
    still has a tool.
    """
    if default is None:
        return can_run[0] if len(can_run) == 1 else RECIPES[0], ""
    found = recipe_named(default)
    if found is not None:
        return found, ""
    return RECIPES[0], RECIPE_DEFAULT_UNKNOWN.format(
        name=default,
        known=", ".join(recipe.name for recipe in RECIPES),
        first=RECIPES[0].name,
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
    stand's words and not the map's own (m5 §26 D5). ``mirrored`` is the plate's layout:
    a registered plate's or a seed's own, the stand's for an estimate (m3 §35 D9), which
    the title reads to name A1's corner of the map.

    ``shown`` is true for an estimate made from the well the operator showed, and not from the
    holder; ``from_before`` for a registration made before the held connection of a stand whose
    XY restarts, and ``restarts`` for an *unplaced* map of such a stand (timelapse §4.5.5 D78).
    """

    kind: PoseKind
    holder_centre_um: tuple[float, float] | None = None
    seed_well: str = ""
    orientation: PlateOrientation = "not-turned"
    a1_corner: str = ""
    facing: bool = False
    mirrored: bool = False
    shown: bool = False
    from_before: bool = False
    restarts: bool = False

    @property
    def hides_the_stage(self) -> bool:
        """Whether the stage is drawn nowhere on this map: on a stand whose XY restarts, one nothing placed, or placed before the connection (D78)."""
        return self.from_before or self.restarts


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
    ``unreadable`` is why the run document could not be read at this read, ``None`` when it
    was (m5 §30.10 D35): the bench's tick reads the document, and not the view, while it is
    set, and redraws when the document reads again (FM-145, FM-229).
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
    unreadable: str | None = None
    #: The run document's marks, every well's (timelapse D28): both pages' maps draw them.
    marks: tuple[Mark, ...] = ()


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


class _Held(NamedTuple):
    """What a look into the calibrations folder found: the documents it read, and the one line for a folder it could not look into (m5 §18.6 D22).

    ``denied`` is ``calibration_denied``'s line when the look met a ``PermissionError`` at any
    position, and ``None`` otherwise; the documents are the positions the look reached.
    """

    documents: tuple[HeldCalibration, ...]
    denied: str | None


@dataclass(frozen=True, slots=True)
class MapCells:
    """The cells file's cells for the map, thinned (m5 §27.2 D7)."""

    cells: tuple[MapCell, ...]
    every: int
    total: int
    ended_utc: datetime  # the cells record's end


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
        assumed = assumed_lines(record)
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


def _refs_pair(params: Sequence[str], name: str = "refs") -> object | None:
    """The ``refs=`` pair of ``params`` (or the pair ``name``) read as JSON, as ``parse_params`` would read it; ``None`` when there is none or it is not JSON.

    The last pair wins, as it does for the parser. A value that is not JSON is the
    parser's refusal to make, not this reader's: it says nothing.
    """
    found: object | None = None
    for item in params:
        key, separator, value = item.partition("=")
        if separator and key == name:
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


#: The status a page shows is its session's (m5 §29.2 D6): the name the page's modules and
#: tests import, for ``smc.ui.session.StandStatus``, field for field.
PageStatus = StandStatus


class _BenchHooks:
    """What the bench lends each activity of its session: the plate page's own refusals and follow-ups (m5 §29.2 D3, §29.3).

    Each hook calls the page's private method **at call time**, never one bound when the
    page was built, so that a test that patches one of them on the page still reaches the
    run. It holds the page and never the facade (FM-92); the session keeps it for one
    activity at most, and the page makes one for each call and keeps none (``_hooks``).
    """

    __slots__ = ("_page",)

    def __init__(self, page: PlatePage) -> None:
        self._page = page

    def refusal(self, plugin: str, params: Sequence[str]) -> str | None:
        """The page's refusals of ``plugin``, in the order ``_prepare`` asked them, as the whole outcome line; ``None`` for none."""
        page = self._page
        if _needs_plate(plugin) and not page._plate_chosen:
            # The controller's own refusal (FM-169): a click on a disabled button
            # still arrives here, and so does a call that spells `plate=` itself. The
            # stand's being closed is the reason that holds longer, so it came first.
            return f"{plugin}: {PLATE_NOT_CHOSEN}"
        if plugin == "plate-walls" and (refusal := page._walls_refusal()) is not None:
            # The plugin refuses a dry run and square wells too, but its refusal is a
            # `failed` record, and the latest attempt decides the `plate` slot (m5
            # §11.4): a usable plate would be replaced by a failure. The page refuses
            # first, nothing written, before the parameters are read (FM-169, m5 §12.3).
            return f"{plugin}: {refusal}"
        if "refs" in PAGE_PARAMS.get(plugin, ()) and (
            refusal := page._captured_before_refusal(params)
        ):
            # Places of another frame would register with no residual that says so, or be driven
            # to (timelapse §4.5 D60, FM-361). Judged on the pairs of the click: a tab may still
            # draw captures another one has replaced (FM-169).
            return f"{tool_title(plugin)}: {refusal}"
        if plugin == "timing" and (refusal := page._timing_refusal()) is not None:
            # `timing` refuses a dry run too, and its refusal is a `failed` record that
            # replaces any usable `timings` (§11.4): *Measure the time*'s view waits for it,
            # but a click that arrives anyway (FM-169) or a tab on another page's state would
            # write one. Refused here first, nothing written, before the parameters are read
            # (m5 §17.12.11 D33). It says the tool by its title, as the outcome line does (D20).
            return f"{tool_title(plugin)}: {refusal}"
        if plugin == "objective-offsets" and (
            refusal := page._offsets_refusal(page.session.document()[0])
        ):
            # The tool refuses a dry run and a plate it cannot measure from too, but its refusal
            # is a `failed` record that replaces a usable result (§11.4): the page refuses first,
            # nothing written, before the parameters are read (FM-169, FM-206, m5 §18.2 D8). A
            # document that cannot be read is read again by `_prepare`, and refused with its error.
            return f"{tool_title(plugin)}: {refusal}"
        if plugin == "plate-registration" and (
            refusal := page._registration_objective_refusal(params)
        ):
            # The centres were captured with another objective than the one in place, or
            # with two (m5 §17.12 D13, #373): the same refusal the view shows before the
            # click, here before anything starts or is written (FM-169). It says the tool
            # by its title, as the outcome line does (D20).
            return f"{tool_title(plugin)}: {refusal}"
        return None

    def plan_calibration(
        self, doc: RunDocument, parsed: ScanPlanParams
    ) -> PlanCalibration:
        """``PlatePage._plan_calibration_for``: the document of the plan's objective, read at the click (m5 §18.6 D24)."""
        return self._page._plan_calibration_for(doc, parsed)

    def follow(self, plugin: str) -> Callable[[StageRecord], str]:
        """After a ``done`` provider of ``plate``: ``PlatePage._follow_plate``, with the orientation read before a ``plate-orientation`` run (m5 §16 D6)."""
        page = self._page
        # The orientation the page names the captures for, read before a rename runs:
        # what its end compares with (m5 §16 D6). Any provider of `plate` refreshes the
        # orientation kept for the tick, so only the rename needs the one before.
        turned_from = (
            page._read_orientation(page.session.document()[0])
            if plugin == "plate-orientation"
            else None
        )

        def after(record: StageRecord) -> str:
            if record.provides != "plate":
                return ""
            return page._follow_plate(turned_from)

        return after

    def registered_plate(self, doc: RunDocument) -> PlateResult | None:
        """``PlatePage._registered_plate``: the usable ``plate`` slot when it names the page's plate (m2 §15.7)."""
        return self._page._registered_plate(doc)

    def recipe_view(self, doc: RunDocument) -> RecipeView | None:
        """The page's plate once chosen, its orientation, its selection and the corners its Plate screen suggests (m5 §28.3)."""
        page = self._page
        # The orientation as ``_orientation_pair`` reads it: a registration made since the
        # last view counts.
        page._registered_plate(doc)
        plate = page._plate if page._plate_chosen else None
        corners: tuple[str, ...] = ()
        if plate is not None:
            try:
                corners = page.suggested_centres()
            except ValueError:
                corners = ()
        return RecipeView(
            plate=plate,
            orientation=page.orientation,
            wells=page.selection,
            reachable_corners=corners,
        )

    def goto_params(self, well: str, side: str) -> tuple[str, list[str], str, bool]:
        """``PlatePage._goto_params``: a click on the map's checks and pairs (m3 §5.5 D6).

        Raises:
            ValueError: What ``_goto_params`` refuses.
            RuntimeError: As ``_goto_params``.
        """
        return self._page._goto_params(well, side)


class PlatePage:
    """The plate page's logic over one stand session and its run document (m5 §29).

    The stand's lifetime is the operator's (m5 §7): ``connect()`` opens the
    profile's stand and ``disconnect()`` releases it, each an activity, so a stand
    held by smc can be handed to NIS-Elements or ZEN without stopping the server.
    ``PlatePage(microscope, ...)`` starts connected to that facade;
    ``PlatePage.closed(profile, ...)``, what ``smc ui`` builds, starts with none.
    The profile is the page's from the start, so the map, the checklist and the
    cards work with the stand closed. Everything an operator does here is a
    plugin run with the strings ``smc run`` takes, or a read of a capability.

    The stand, the activity and the run document are the page's ``session``
    (``smc.ui.session.StandSession``, m5 §29): the page keeps its view and delegates
    the rest, lending each activity its own refusals and follow-ups (``_BenchHooks``).
    ``PlatePage.over(session)`` builds a page over a session made elsewhere.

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
        """What both constructors do: the stand session (on ``microscope``, or closed), then the page over it (m5 §29.2 D5)."""
        if microscope is None:
            session = StandSession.closed(
                profile,
                run_doc,
                dry_run=dry_run,
                opener=opener,
                entry_points=entry_points,
            )
        else:
            session = StandSession(
                microscope, run_doc, opener=opener, entry_points=entry_points
            )
        self._attach(session)

    def _attach(self, session: StandSession) -> None:
        """The page's own state over ``session``, from its run document: the plate, the wells chosen and the references taken.

        The view's state only (m5 §29.2 D2): the plate and whether it was chosen, the
        orientation, the selection and ``current``, the captures, the preset, the caches and
        the offsets block's state. The stand, the activity and the run document are the
        session's.
        """
        self._session = session
        # The page's own lock (m5 §29.2 D4): the preset, the map's cells and the offsets
        # block's state, never held across a call into the session, which has its own.
        self._lock = threading.Lock()
        self._tools_found: tuple[tuple[ToolView, ...], tuple[str, ...]] | None = None
        # The selectors and the orderers `route` can be given by name, read with the
        # tools and never again: entry points change only with an install (FM-112).
        self._algorithms_found: (
            tuple[dict[str, tuple[AlgorithmChoice, ...]], tuple[str, ...]] | None
        ) = None
        # The preset loaded on this page, shared by every tab and kept under
        # ``_lock``, as the plate and the selection are (m5 §10.5).
        self._preset: LoadedPreset | None = None
        self._geometry: dict[
            tuple[str, tuple[float, float], float, bool], tuple[WellGeometry, ...]
        ] = {}
        self._names: dict[str, frozenset[str]] = {}
        # The page's choice of recipe (timelapse D34): the profile's ``[recipe] default``, else
        # the first of ``RECIPES``, until ``choose_recipe``; a new plate keeps it. A test sets
        # another here. Read through ``recipe()``, never by name.
        self._recipe, self._recipe_problem = _first_recipe(
            session.profile.recipe.default,
            [recipe for recipe in RECIPES if not session.recipe_lacks(recipe)],
        )
        # When each capture was made, by what it is (``_capture_key``) and not by its well, so
        # that pairs drawn before a recapture, or before a new plate, are still judged as the
        # captures they hold. One restored from a run document has its run's start. Made once
        # and never emptied, entries added and never taken out: one assignment each, which two
        # tabs cannot lose (FM-151).
        self._captures_made: dict[tuple[str, str, float, float], datetime] = {}
        self._read_document(keep_plate=False)

    def _read_document(self, *, keep_plate: bool) -> None:
        """The state that comes from the run document, read from the session's now: a page's first read and a new plate's (m5 §30 D10, #858).

        ``_attach`` reads it with ``keep_plate=False``: the plate and whether it was chosen
        come from the document or the profile's sample, and the orientation from the
        registered plate or the stand's usual pose. A new plate (``keep_plate=True``) keeps
        the plate, whether it was chosen and the orientation **shown** (a registered plate's
        included, as ``choose_plate`` keeps it): the next plate is likely the same kind, put
        down the way the last one was (m5 §16 D4), and the document is a new, empty one that
        holds nothing to read them from. Everything else is read again whole and never edited
        in place, so that a tab reading between two assignments sees one state or the other
        (FM-151).
        """
        session = self._session
        # What the last *Use this folder* found, for the line that says it: it is of the press
        # that made it, so a new document forgets it (``choose_plate_folder`` sets it after).
        self._folder_checked: PlateFolder | None = None
        # What this page wrote into a profile's file, under ``_lock``: the ``finished_utc`` of the
        # ``objective-offsets`` result and the file (m5 §18.2 D7). The block says *Written* while
        # the usable result is that one, and no longer once the tool has run again.
        self._offsets_written: tuple[datetime, Path] | None = None
        # The latest provider of ``plate`` as the last ``view()`` found it, to see a registration
        # that another process made (``_note_plate_attempt``).
        self._plate_attempt: tuple[str, str] | object | None = _UNSEEN
        # The cells file's cells for the map, under ``_lock``, keyed by the cells record's end and
        # read once for every tab (m5 §27.2 D7, FM-151).
        self._map_cells: MapCells | None = None
        # The orientation of the last plate, read before the registration it came from goes.
        kept = self.orientation if keep_plate else None
        self.current = None
        # The marks screen's last visit (timelapse D52, D79): its mark, the mark current before
        # it, and the drive's answer to whether the stage moved. The page's, not the
        # document's, so a new plate starts with none and two tabs share it; replaced whole
        # (FM-151).
        self._last_visit: tuple[str, str | None, threading.Event | None] | None = None
        self.selection = ()
        self.refs = ()
        self.walls = ()
        # The turret label read at each centre this page captured (m5 §17.4.2): a third
        # piece of capture state beside ``refs``, replaced whole and never edited in
        # place, so that a tab reading it between two writes sees one or the other
        # (FM-151). A capture restored from a run document has no entry: unknown.
        self._capture_objectives: dict[str, str | None] = {}
        doc, _unreadable = session.document()
        if not keep_plate:
            self._plate, self._plate_chosen = self._initial_plate(doc)
        # The orientation the operator declared, for an estimate and the next fit (m5
        # §16 D4), and the registered plate's as last read: ``(plate, orientation)``,
        # so that the tick compares it without reading the document (FM-145).
        self._registered: tuple[str, PlateOrientation] | None = None
        self._orientation: PlateOrientation = (
            self._read_orientation(doc) if kept is None else kept
        )
        self._restore(doc)

    # --- the stand session (m5 §29) -------------------------------------------------------

    @classmethod
    def over(cls, session: StandSession) -> PlatePage:
        """A page over a session made elsewhere (m5 §29.2 D5): the server of two pages, and a test of them.

        The page reads the session's run document as a constructor does, and keeps its own
        plate, selection and captures; the stand, the activity and STOP are the session's, and
        every page over it sees one state (FM-151).
        """
        page = cls.__new__(cls)
        page._attach(session)
        return page

    @property
    def session(self) -> StandSession:
        """The stand session the page is built on (m5 §29): the stand, the activity and the run document."""
        return self._session

    @property
    def _hooks(self) -> _BenchHooks:
        """What this page lends a call into its session: its refusals and follow-ups (m5 §29.2 D3).

        Made for each call and never kept by the page: hooks the page kept would point back at
        it, and a page dropped with its stand (a notebook, an exception before ``release()``)
        would keep the facade and its core until the cyclic collector (FM-92). The session keeps
        them, and so the page, for the activity they were lent to and no longer.
        """
        return _BenchHooks(self)

    @property
    def close_lines(self) -> tuple[str, ...]:
        """What ``close()`` has to tell the operator about the run it stopped: the session's (``StandSession.close_lines``)."""
        return self._session.close_lines

    @close_lines.setter
    def close_lines(self, lines: tuple[str, ...]) -> None:
        """Replace the session's closing lines: ``smc ui``'s own release may add to them."""
        self._session.close_lines = lines

    @property
    def close_ended(self) -> bool:
        """``False`` when the run ``close()`` stopped was still alive after the wait: the session's."""
        return self._session.close_ended

    @close_ended.setter
    def close_ended(self, ended: bool) -> None:
        """Replace the session's ``close_ended``."""
        self._session.close_ended = ended

    @property
    def activities_ended(self) -> int:
        """How many activities have ended since the session began (``StandSession.activities_ended``, FM-151)."""
        return self._session.activities_ended

    @property
    def run_doc(self) -> Path:
        """The run document's path, made absolute where the server runs (``StandSession.run_doc``, m5 §8.4)."""
        return self._session.run_doc

    @property
    def journal(self) -> SessionJournal:
        """The journal of the actions made on this page (``StandSession.journal``, m5 §44)."""
        return self._session.journal

    def record_actions(self) -> None:
        """Keep the actions in the run's journal from now on (``StandSession.record_actions``)."""
        self._session.record_actions()

    @property
    def connected(self) -> bool:
        """Whether the session holds a stand: what *Connect* and *Disconnect* read."""
        return self._session.connected

    def lacks(self, capability: type) -> str | None:
        """Why the stand cannot offer ``capability``, or ``None`` (``StandSession.lacks``)."""
        return self._session.lacks(capability)

    def connect(self) -> None:
        """Open the profile's stand on the worker, as the activity ``connect`` (``StandSession.connect``)."""
        self._session.connect()

    def disconnect(self) -> None:
        """Release the stand on the worker, as the activity ``disconnect`` (``StandSession.disconnect``)."""
        self._session.disconnect()

    def release(self, unwinding: BaseException | None = None) -> None:
        """Release the stand the session holds, after ``close()`` (``StandSession.release``)."""
        self._session.release(unwinding)

    def join(self, timeout_s: float | None = None) -> bool:
        """Wait for the session's worker; whether none is left alive (``StandSession.join``)."""
        return self._session.join(timeout_s)

    def close(self) -> None:
        """Stop the activity that goes and wait for it; afterwards everything is refused (``StandSession.close``).

        It closes the session, for every page over it: one page per server today (m5 §29.2).
        """
        self._session.close()

    def snap(self) -> None:
        """Snap one frame on the worker (``StandSession.snap``)."""
        self._session.snap()

    def live(self, on: bool) -> None:
        """Start a live view, or end the one the session started (``StandSession.live``)."""
        self._session.live(on)

    @property
    def is_live(self) -> bool:
        """Whether the activity going is the live view (``StandSession.is_live``): what the button reads."""
        return self._session.is_live

    @property
    def running(self) -> str | None:
        """The activity that goes (``StandSession.running``), read with no device call: what a key or a click asks before it asks the session for a move."""
        return self._session.running

    def frame(self) -> Frame | None:
        """The latest frame, ``None`` before the first; the same for every tab (``StandSession.frame``).

        The session's own frame, handed on as it is: no transform and no mean is made here
        (FM-281). Called through the class, so that the text walk that counts the frame's
        readers by their calls still finds the page's view alone.
        """
        return StandSession.frame(self._session)

    def mosaics(self) -> WellMosaics | None:
        """The wells' mosaics of the map scan, for the tool to draw; ``None`` when there are none (``StandSession.mosaics``, m5 §30.11).

        One ``stat`` while the run document is as it was, so a view may ask at every tick.
        """
        return self._session.mosaics()

    def jog_xy(self, dx_um: float, dy_um: float) -> None:
        """``smc stage jog dx dy``: one activity per click, or between two frames of live.

        With the autofocus on, a jog that may leave a well switches it off first
        (m5 §6.6): a lock carried over a wall drives Z to the next well's plane. The
        wells and whether the map places the plate are read here, at the click, as
        ``goto`` reads them; the stage's position is read on the worker, just before
        the move (``StandSession.jog_xy``). An unreadable run document counts as a map
        that does not place the plate (FM-19).

        Raises:
            RuntimeError: Another activity is going (``<name> is running``), the
                page is closed, or live is ending or holds a waiting action.
        """
        doc, unreadable = self._session.document()
        geometries, pose = self._geometries(doc)
        placed = unreadable is None and (
            # A plate registered in the stage's frame of before places no wall: a jog judged
            # to stay in a well would keep the lock over one (FM-223, FM-361).
            (pose.kind in ("registered", "seed") and not pose.from_before)
            or (pose.kind == "estimated" and self._plate_chosen)
        )
        self._session.jog_xy(dx_um, dy_um, wells=geometries, placed=placed)

    def jog_z(self, dz_um: float) -> None:
        """``smc z jog dz`` (``StandSession.jog_z``)."""
        self._session.jog_z(dz_um)

    def objective(self, label: str, *, confirm: bool) -> None:
        """``smc objective set label``, capped by this page's registered plate (``StandSession.objective``, FM-14)."""
        self._session.objective(label, confirm=confirm, page=self._hooks)

    def autofocus(self, on: bool) -> None:
        """``smc autofocus engage`` or ``disengage`` (``StandSession.autofocus``)."""
        self._session.autofocus(on)

    def light(self, on: bool) -> None:
        """``smc light on`` or ``off`` (``StandSession.light``)."""
        self._session.light(on)

    def condenser(self, label: str) -> None:
        """``smc condenser set label``: no confirmation, refused while a run goes (``StandSession.condenser``, m5 §31)."""
        self._session.condenser(label)

    def objective_labels(self) -> tuple[str, ...]:
        """The turret's labels in position order (``StandSession.objective_labels``)."""
        return self._session.objective_labels()

    def condenser_labels(self) -> tuple[str, ...]:
        """The condenser's labels in position order, ``()`` without one (``StandSession.condenser_labels``, m5 §31 D4)."""
        return self._session.condenser_labels()

    def condenser_for_objective(self, label: str) -> str | None:
        """The profile's condenser position for objective ``label``, or ``None`` (``StandSession.condenser_for_objective``, m5 §31 D9)."""
        return self._session.condenser_for_objective(label)

    def light_lacks(self) -> str | None:
        """Why the light cannot be switched on from the page, or ``None`` (``StandSession.light_lacks``)."""
        return self._session.light_lacks()

    def autofocus_engage_lacks(self) -> str | None:
        """Why the autofocus cannot be switched on from the page, or ``None`` (``StandSession.autofocus_engage_lacks``, m4 §11.9)."""
        return self._session.autofocus_engage_lacks()

    def jog_limits_um(self) -> tuple[float, float]:
        """The profile's XY and Z jog limits, in µm (``StandSession.jog_limits_um``)."""
        return self._session.jog_limits_um()

    def stop(self) -> None:
        """Ask the activity to stop, then stop the stand (``StandSession.stop``, FM-70, FM-117)."""
        self._session.stop()

    def resume(self) -> None:
        """Clear the halt; refused while an activity goes (``StandSession.resume``)."""
        self._session.resume()

    def status(self) -> PageStatus:
        """The activity now, and the stand (``StandSession.status``, m3 §15.4)."""
        return self._session.status()

    def live_cells_since(
        self, generation: int, index: int
    ) -> tuple[tuple[Cell, ...], int]:
        """The cells the counting worker of ``generation`` found since ``index`` (``StandSession.live_cells_since``)."""
        return self._session.live_cells_since(generation, index)

    def clear_outcome(self) -> None:
        """Forget the last activity's outcome, when no activity goes (``StandSession.clear_outcome``)."""
        self._session.clear_outcome()

    def run(
        self,
        plugin: str,
        params: Sequence[str],
        *,
        resume: bool = False,
        afresh: bool = False,
        count_cells: Sequence[str] | None = None,
    ) -> None:
        """Run ``plugin`` as ``smc run`` would, with this page's preset and refusals (``StandSession.run``).

        Raises:
            ValueError: As ``StandSession.run``.
            RuntimeError: As ``StandSession.run``.
        """
        self._session.run(
            plugin,
            params,
            resume=resume,
            afresh=afresh,
            count_cells=count_cells,
            preset=self.preset,
            page=self._hooks,
        )

    def run_chain(
        self,
        plugins: Sequence[str],
        params: Mapping[str, Sequence[str]],
        *,
        label: str = RUN_ALL_LABEL,
    ) -> None:
        """Run the tools of ``plugins`` that are not done, in order, as one activity (``StandSession.run_chain``).

        Raises:
            RuntimeError: As ``StandSession.run_chain``.
        """
        self._session.run_chain(
            plugins, params, label=label, preset=self.preset, page=self._hooks
        )

    def recipe(self) -> Recipe:
        """The recipe this page's tool runs and reads: the run document's timeline's, else the page's choice (timelapse D34, D34a).

        The document is read here, so a caller that holds a timeline already asks
        ``recipe_for`` instead. A timeline of a recipe this smc does not know has no recipe
        (``recipe_for`` says ``None``): the page's choice is returned, and the session refuses
        to run it on that document in words (``this run document holds the timeline of ...``).
        """
        doc, _unreadable = self._session.document()
        return self.recipe_for(doc.recipe) or self._recipe

    def recipe_for(self, timeline: RecipeTimeline | None) -> Recipe | None:
        """The recipe a run document with ``timeline`` follows (D34), without reading the document: ``None`` when it is of a recipe this smc does not know.

        No timeline yet: the page's choice (the profile's default, else the first recipe, until
        ``choose_recipe``). A timeline of the page's recipe, whatever its version, is that
        recipe: a version the session refuses in its own words. A timeline of another recipe
        is that recipe, found by name: the first stamp fixed it (a restarted process, another
        tab, a document written by the bench), and the choice made since does not change it.
        """
        if timeline is None or timeline.recipe == self._recipe.name:
            return self._recipe
        return recipe_named(timeline.recipe)

    @journalled("choose-recipe", "name")
    def choose_recipe(self, name: str) -> str:
        """Make ``name`` the recipe this page's tool runs from now on; ``""`` when chosen, else the reason it was refused (timelapse D34).

        Refused: a name no recipe has; an activity that goes (the recipe included: its first
        stamp may not be written yet); a run document that cannot be read, since whether it
        holds a timeline is not known; and a run document that already holds one, which follows
        its recipe to the end (a new plate starts another). Read again here, on the server, and
        never from what a tab drew (FM-169). The choice is the page's, shared by every tab, and
        a new plate keeps it, as it keeps the plate (D10).
        """
        found = recipe_named(name)
        if found is None:
            return refusal(RECIPE_CHOICE_UNKNOWN.format(name=name))
        try:
            self._session.refuse_if_busy()
        except RuntimeError as exc:
            return refusal(str(exc))
        doc, unreadable = self._session.document()
        if unreadable is not None:
            return refusal(f"run document: {unreadable}")
        if doc.recipe is not None:
            followed = recipe_named(doc.recipe.recipe)
            title = (
                f"{doc.recipe.recipe} v{doc.recipe.version}"
                if followed is None
                else followed.title
            )
            return refusal(RECIPE_CHOICE_FOLLOWS.format(title=title))
        self._recipe = found
        return ""

    @property
    def recipe_problem(self) -> str:
        """The profile's ``[recipe] default`` that names no recipe, said as a problem; ``""`` when it names one or none (D34)."""
        return self._recipe_problem

    def run_recipe(self, recipe: Recipe | None = None) -> None:
        """*Run the recipe* with this page's plate and wells (``StandSession.run_recipe``, m5 §28.3).

        ``recipe`` is ``recipe()`` when not given: the tool's button runs the page's recipe
        (D34a); a test or a notebook may name another.

        Raises:
            RuntimeError: As ``StandSession.run_recipe``.
        """
        self._session.run_recipe(
            self.recipe() if recipe is None else recipe,
            preset=self.preset,
            page=self._hooks,
        )

    def choose_again(self, wall_margin_um: float, *, drop_edits: bool = False) -> None:
        """*Choose again* with the band the operator typed: ``route`` again, alone, at the recipe's question of the fields (``StandSession.choose_again``, m5 §34 D4).

        ``drop_edits`` is the second press that throws the edits of the fields away (m5
        §36.2 D14).

        Raises:
            RuntimeError: As ``StandSession.choose_again``: an activity goes, or the page is
                closed. Every other refusal is the strip's outcome.
        """
        self._session.choose_again(
            wall_margin_um, page=self._hooks, drop_edits=drop_edits
        )

    # The field editor at the 40x (m5 §36): each forwards to the session with this page's
    # hooks; every refusal but busy, Live and closed is the strip's outcome.

    def field_edits(self) -> tuple[FieldEdits | None, str | None]:
        """``StandSession.field_edits``: the document's edits of the fields, read now."""
        return self._session.field_edits()

    def field_visit(self) -> FieldVisit | None:
        """``StandSession.field_visit``: the editor's latest visit."""
        return self._session.field_visit()

    def visit_field(self, name: str, *, asked_s: float | None = None) -> None:
        """``StandSession.visit_field``: go to the field ``name`` and take its frame."""
        self._session.visit_field(name, page=self._hooks, asked_s=asked_s)

    def visit_point(self, well: str, x_um: float, y_um: float) -> None:
        """``StandSession.visit_point``: go to a point of ``well`` off every field."""
        self._session.visit_point(well, x_um, y_um, page=self._hooks)

    def recentre_field(
        self, name: str, dx_um: float, dy_um: float, *, frame_number: int | None
    ) -> None:
        """``StandSession.recentre_field``: move the field by a click or an arrow."""
        self._session.recentre_field(
            name, dx_um, dy_um, frame_number=frame_number, page=self._hooks
        )

    def delete_field(self, name: str) -> None:
        """``StandSession.delete_field``: delete the field and visit the next."""
        self._session.delete_field(name, page=self._hooks)

    def add_field_here(self) -> None:
        """``StandSession.add_field_here``: add a field where the stage is."""
        self._session.add_field_here(page=self._hooks)

    def undo_field_edit(self) -> None:
        """``StandSession.undo_field_edit``: undo the last edit of the fields."""
        self._session.undo_field_edit(page=self._hooks)

    def redo_field_edit(self) -> None:
        """``StandSession.redo_field_edit``: redo the last edit undone."""
        self._session.redo_field_edit(page=self._hooks)

    def retake_field(self) -> None:
        """``StandSession.retake_field``: the frame taken again where the stage is."""
        self._session.retake_field(page=self._hooks)

    # The classes of the cells on the editor's frame (m5 §41): none of them moves anything.

    def start_cells(self) -> None:
        """``StandSession.start_cells``: the model beside the editor, started again if it ended."""
        self._session.start_cells()

    def field_cells(self) -> FieldCells | None:
        """``StandSession.field_cells``: the classes of the visit's frame, from memory."""
        return self._session.field_cells()

    def click_cell(self, row: float, col: float, *, frame_number: int) -> str:
        """``StandSession.click_cell``: a click on the frame in the cells mode; ``""`` or why not."""
        return self._session.click_cell(row, col, frame_number=frame_number)

    def accept_cells(self, *, frame_number: int) -> str:
        """``StandSession.accept_cells``: every class of the frame is right; ``""`` or why not."""
        return self._session.accept_cells(frame_number=frame_number)

    def focus_first_again(self) -> None:
        """*Focus {first} again* at another well's plane question: the recipe from the question, its questions started again (``StandSession.focus_first_again``, m5 §30.13.8 D90).

        Raises:
            RuntimeError: As ``StandSession.focus_first_again``: an activity goes, or the page
                is closed. Every other refusal is the strip's outcome.
        """
        self._session.focus_first_again(page=self._hooks, preset=self.preset)

    # --- the marks (timelapse §3.3, #990) --------------------------------------------------

    def marks(self) -> tuple[Mark, ...]:
        """The run document's marks, every well's, in the order they were placed: one ``stat`` a tick (``StandSession.marks``)."""
        return self._session.marks()

    def click_mark(
        self, well: str, x_um: float, y_um: float, *, radius_um: float
    ) -> str:
        """A click on ``well``'s mosaic at the stage point, Drive off: remove the mark it is on, else place one (D3, D27); the line.

        ``radius_um`` is ``MARK_RADIUS_PX`` in the drawn picture's micrometres, which the view
        converts with the picture's scale. The marks are read again here, at the click, and not
        taken from what a tab drew (FM-169): a mark another tab removed is not removed twice.
        """
        near = mark_near(self._session.marks(), well, x_um, y_um, radius_um)
        if near is not None:
            return self._session.remove_mark(near.name)
        return self._session.place_mark(well, x_um, y_um)

    def tick_mark(self, name: str, ticked: bool) -> str:
        """Tick or untick the mark ``name``: the time-lapse images the ticked ones; the line (timelapse D48, D53).

        The session reads the marks again at the call and refuses a name that is gone (FM-169):
        a card of a mark another tab removed says so and changes nothing.
        """
        return self._session.tick_mark(name, ticked)

    def goto_mark(self, name: str) -> threading.Event:
        """Drive the stage to the mark ``name``, its X, Y and Z, with ``goto-point`` (D3, D25).

        The mark is read again at the click (FM-169). Live is refused with what to press, as a
        click on the map's well is (m5 §23.2 D6): the stand is the operator's until they end it.
        A run the session refuses before it starts (a closed stand, ``goto-point`` not
        installed, a halted stand) is said by the session as its outcome and nothing else; on
        the tool's marks screen, which draws no outcome, the drive would look started. It is
        raised here with the session's words, so that the click says it and Drive stays armed.

        Returns:
            The session's answer to whether the stage moved (``StandSession.goto_point``).

        Raises:
            ValueError: No mark of that name (another tab removed it).
            RuntimeError: Live goes (``GOTO_MARK_DURING_LIVE``), another activity goes
                (``<name> is running``), the page is closed, or the run was refused before
                it started (the session's outcome).
        """
        if not self._session.is_closed and self.is_live:
            raise RuntimeError(GOTO_MARK_DURING_LIVE)
        self._session.refuse_if_busy()
        mark = next((m for m in self._session.marks() if m.name == name), None)
        if mark is None:
            raise ValueError(f"{name} is not a mark of this plate any more")
        ended = self._session.activities_ended
        unmoved = self._session.goto_point(mark.x_um, mark.y_um, mark.z_um)
        # An activity holds its name from before its thread starts (``_start_activity``): no
        # name and no activity ended since the click is a refusal (a quick run that ended has
        # counted its end).
        status = self._session.status()
        if status.running is None and self._session.activities_ended == ended:
            raise RuntimeError(status.outcome or "goto-point did not start")
        return unmoved

    def current_mark(self) -> str | None:
        """The name of the mark the stage was last taken to, ``None`` before any on this plate (timelapse D52, D79).

        The page's own state, shared by its tabs and forgotten by a new plate: the document does
        not say which mark the operator is at, and a second tab that pressed Next continues from
        the first's. The mark of a visit that started but moved no XY is not taken (a guard
        refused it, or STOP came before the move): the one before it stands, so that *Next*
        does not pass over a mark never reached. It is read from the drive's answer, with no
        device call. The name may be of a mark another tab removed since; the reader finds it
        absent from ``marks()`` and starts again at the first (``smc.ui.marks.neighbour``).
        """
        last = self._last_visit
        if last is None:
            return None
        name, before, unmoved = last
        if unmoved is not None and unmoved.is_set():
            return before
        return name

    def clear_current_mark(self) -> None:
        """Leave the review: no mark is current any more, and nothing moves (timelapse §4.6 D66)."""
        self._last_visit = None

    @journalled("visit-mark", "name")
    def visit_mark(self, name: str) -> None:
        """Take the stage to the mark ``name`` and make it the current one: what Next, Previous, a card's *Go to* and Drive's tap do (timelapse D52, D53).

        ``goto_mark`` first, with all its refusals (Live, another activity, a mark another tab
        removed, a run the session refused): they raise before this sets anything, so a visit
        that did not start leaves the current mark where it was. A visit that started and ended
        without moving XY gives it back when it ends (``current_mark``, D79).

        Raises:
            ValueError: As ``goto_mark``: no mark of that name.
            RuntimeError: As ``goto_mark``: Live goes, another activity goes, the page is
                closed, or the run was refused before it started.
        """
        # Before the drive starts: with no activity going ``status()`` reads the stand, and
        # during the drive it serves the read kept before a STOP or before a Resume.
        halted = self._session.status().halted
        unmoved = self.goto_mark(name)
        # The mark before is read after the drive started: the drive before it has ended, so
        # its answer is in.
        self._last_visit = (name, self.current_mark(), unmoved)
        # A card or a circle among others is not "shown": the stage sent to it is (m5 §42.1 D6).
        # A halted stand takes the press and refuses the move, and a drive that has already
        # ended where it began showed nothing: neither object may later read as judged.
        refused = unmoved is not None and unmoved.is_set()
        if not refused and not halted:
            self._session.mark_shown(name)

    def labels_problem(self) -> str:
        """``StandSession.labels_problem``: why the corrections are not saved as labels, or ``""``."""
        return self._session.labels_problem()

    @journalled("new-plate", words=BUSY_WORDS)
    def new_plate(self) -> Path:
        """Start the next plate: a new run document in a dated folder beside the last one, the stand held (m5 §30 D10, #858).

        The session switches to ``<runs>/plate-<date>-<n>/run.json`` (``next_run_doc``,
        ``StandSession.new_run``) and the page reads its state again from that empty document:
        the wells, the captures, the registration, the map's cells and the offsets block's state
        go; the plate, whether it was chosen and the orientation stay (``_read_document``). The
        busy check is the first thing: ``next_run_doc`` stats folders, and a press while a scan
        goes must stat nothing (FM-238). Every tab draws the new document at its next tick,
        because ``run_doc`` is part of what they compare (FM-151).

        Returns:
            The new run document's path, absolute.

        Raises:
            RuntimeError: As ``StandSession.new_run`` (an activity goes, the page is closed, the
                folder could not be made), or the runs folder could not be looked into
                (``next_run_doc``): each with the folder and the system's reason.
            ValueError: The path ``next_run_doc`` named exists, or its folder holds files (a
                press that raced another).
        """
        self._session.refuse_if_busy()
        path = next_run_doc(
            self._session.run_doc_as_given,
            _today(),
            plates_folder=self._session.plates_folder,
        )
        # The recipe of the plate left behind, as D10 keeps the plate: a process restarted on
        # its document follows it by its timeline alone, and the new document has none, so the
        # profile's default would run instead (#1153: after a power-on of the Zeiss, the NIS
        # recipe it cannot run).
        followed = self.recipe()
        self._session.new_run(path)
        self._recipe = followed
        self._read_document(keep_plate=True)
        return path

    # --- the plate's folder (m5 §33, #950) ------------------------------------------------

    @property
    def plate_folder(self) -> Path:
        """The folder the plate in hand is written to: the run document's, with every file of the plate under it (m5 §33 D1)."""
        return self._session.run_doc.parent

    @property
    def plate_folder_open(self) -> bool:
        """Whether the folder can still be changed: the recipe has not been answered at the plate (m5 §33 D3).

        Read from the session's document. One that cannot be read (held by a sync client for a
        moment) reads as open: nothing was answered on a document nobody could read, and a
        press is checked again against the document it finds (``choose_plate_folder``).
        """
        doc, unreadable = self._session.document()
        if unreadable is not None:
            return True
        # A timeline of a recipe this smc does not know has begun: the folder is fixed.
        recipe = self.recipe_for(doc.recipe)
        return recipe is not None and folder_is_open(recipe, doc.recipe)

    @property
    def last_folder_check(self) -> PlateFolder | None:
        """What the last successful ``choose_plate_folder`` found (the free space and the note), for the line that says it; ``None`` before one, and after a use of the folder already in use."""
        return self._folder_checked

    def check_plate_folder(self, text: str) -> PlateFolder:
        """D6 for ``text`` without a switch: what ``/ui-check`` and a notebook ask (m5 §33.3).

        Raises:
            RuntimeError: An activity goes (nothing is looked at, FM-238) or the page is closed.
            PlateFolderError: The folder is refused, in one sentence.
        """
        self._session.refuse_if_busy()
        return self._check_typed(text)

    @journalled("choose-folder", words=(*FOLDER_REFUSALS, *BUSY_WORDS))
    def choose_plate_folder(self, text: str) -> Path:
        """*Use this folder*: the plate in hand is written to ``text``, the wells tapped kept (m5 §33 D5).

        The order is the point (FM-238, FM-169). The busy check comes first: the checks stat and
        write a probe, and a press while a scan goes must look at nothing. Then whether the
        recipe has already been answered (a stale tab: the folder is fixed from the plate's
        answer on), then whether the text is the folder in use (its own question is in it, which
        the check would call another plate's), then the check (D6), then the switch:
        ``StandSession.new_run``, the one switch of the session's document, so that whatever
        #920 decides about a pointer to the plate in hand is written in one place. The page's
        state is read again whole from the new, empty document and the wells are given back in
        one assignment: unlike *Start a new plate*'s, they were chosen for this plate. The plates
        folder becomes the parent of the folder, so that the next plate is made beside it and
        never inside it. The folder left is left as it is: the tool deletes nothing.

        Returns:
            The run document the session holds now: the new one, or the same one when ``text``
            is the folder in use (nothing changed).

        Raises:
            RuntimeError: An activity goes, the page is closed, the recipe has begun
                (``FOLDER_FIXED``), or the switch was refused (``StandSession.new_run``).
            ValueError: The switch was refused: the folder gained a file between the check and it.
            PlateFolderError: The folder is refused by the check, in one sentence.
        """
        self._session.refuse_if_busy()
        if not self.plate_folder_open:
            raise RuntimeError(FOLDER_FIXED.format(folder=self.plate_folder))
        folder = typed_folder(text)
        if self._is_the_folder_in_use(folder):
            self._folder_checked = None
            return self._session.run_doc
        found = self._check_typed(text)
        run_doc = found.path / RUN_DOCUMENT_NAME
        kept = self.selection
        self._session.new_run(run_doc)
        self._read_document(keep_plate=True)
        self.selection = kept
        self._session.set_plates_folder(found.path.parent)
        self._folder_checked = found
        return self._session.run_doc

    def check_folder_for_the_wells(self) -> None:
        """D8: the folder in use is checked again with the wells now chosen, before the answer is stamped (m5 §33 D8).

        The folder may have dropped (a share), filled or become read-only since it was chosen,
        and the wells are known only now: the estimate is made for them, and a disk with less
        room than it is refused with the numbers. ``_check_disk`` of the scan stays the
        authority at the scan's start.

        Raises:
            PlateFolderError: The folder cannot be used for the wells, in one sentence.
        """
        check_open_folder(
            self.plate_folder, max_path=self._max_path(), estimate=self._estimate()
        )

    def _check_typed(self, text: str) -> PlateFolder:
        """D6 for ``text`` with the estimate for the wells tapped, the platform's limit and the folder to suggest."""
        folder = typed_folder(text)
        today = _today()
        try:
            suggestion = next_run_doc(folder / RUN_DOCUMENT_NAME, today).parent
        except RuntimeError:
            # The folder cannot be looked into: the check says so with its own words, and the
            # suggestion is only the name a plate would take there.
            suggestion = folder / f"plate-{today.isoformat()}-1"
        return check_plate_folder(
            text,
            max_path=self._max_path(),
            estimate=self._estimate(),
            suggestion=suggestion,
        )

    def _max_path(self) -> int | None:
        """Windows' ``MAX_PATH``, or ``None`` where there is none: read from the plate-walls loop at each call, as #922's check does (m3 §17.11 D4)."""
        loop = plate_walls_loop
        return loop.MAX_PATH if loop.ON_WINDOWS else None

    def _estimate(self) -> Estimate | None:
        """D7's number for the wells tapped, or one well when none is, from the map objective's kept calibration; ``None`` when there is no basis for one."""
        basis = self._session.map_frame_basis()
        if basis is None:
            return None
        try:
            return estimate_bytes(self._plate, self.selection or ("A1",), basis)
        except ValueError:
            # A plate ``useq`` does not know: no number is better than a guessed one, and the
            # scan's own check still runs.
            return None

    def _is_the_folder_in_use(self, folder: Path) -> bool:
        """Whether ``folder`` is the plate's folder: the same file system object when both exist, else the same normalised text."""
        in_use = self.plate_folder
        try:
            return os.path.samefile(folder, in_use)
        except OSError:
            return os.path.normcase(os.path.normpath(folder)) == os.path.normcase(
                os.path.normpath(in_use)
            )

    @property
    def focus_map_path(self) -> Path:
        """Where the session keeps the 10x scan as the focus map (``StandSession.focus_map_path``, m5 §25 D1)."""
        return self._session.focus_map_path

    def kept_focus_map(self) -> KeptMap | None:
        """What the session kept as the focus map (``StandSession.kept_focus_map``, m5 §25 D3)."""
        return self._session.kept_focus_map()

    @property
    def calibrations_folder(self) -> Path:
        """The folder beside the run document that holds one calibration document per turret position (``StandSession.calibrations_folder``, m5 §18.6 D11)."""
        return self._session.calibrations_folder

    # --- plate and selection -------------------------------------------------

    @property
    def profile_argument(self) -> str:
        """What ``-p`` takes in a command typed for this page: the profile's file when it has one, its name otherwise.

        The one spelling of the page's commands (``command_for``, the next step, the offsets
        block's how-to), so that none of them names the stand another way (m5 §18.2 D9).
        """
        source = self._session.profile.source
        return self._session.profile.microscope.name if source is None else str(source)

    @property
    def stand_name(self) -> str:
        """The stand's name, the profile's ``microscope.name`` (m5 §17.6).

        Read from the profile and never from the stand: the step bar names it on every
        ``refresh()``, which must not call ``status()`` (its cost during Live on the
        Ti2-E, #333), and a stand that is not connected still has a name.
        """
        return self._session.profile.microscope.name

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

    @journalled("choose-plate", "name")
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
        self._session.say_goto("", None)

    @property
    def sample_plate(self) -> str | None:
        """The plate of the profile's ``[sample]``, or ``None``: what the Plate screen's *from …* line reads (m5 §17.2 D7).

        A read of the profile, which is the page's for its whole life, as ``holder``
        and ``stand_name`` are: it asks nothing of the stand.
        """
        sample = self._session.profile.sample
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
        reshuffle the rows then. The profile's fixed centre too, and never a place found on
        this connection, for the same reason (timelapse §4.5 D57).
        """
        if self.sample_plate == self._plate:
            return None, None
        profile = self._session.profile
        return profile.holder.fixed_centre_um, profile.safety.xy_soft_limits_um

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
            mirrored=self.holder.stage_mirrored is True,
        )

    def centres_reach_note(self) -> str:
        """Why the rows are not the plate's far corners, or ``""`` when they are (m5 §19.2 D5)."""
        centre, limits = self._reach_inputs()
        return centres_reach_note(
            self._plate,
            holder_centre_um=centre,
            orientation=self.orientation,
            xy_limits_um=limits,
            mirrored=self.holder.stage_mirrored is True,
        )

    @property
    def holder(self) -> HolderSection:
        """The profile's ``[holder]``: what the view words the *Plate lies* choices with (m5 §16 D3).

        Read-only, as the profile is the page's for its whole life.
        """
        return self._session.profile.holder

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

    @journalled("choose-orientation", "orientation")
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
        doc = self._session.document()[0]
        registered = self._registered_plate(doc)
        if registered is None:
            self._orientation = orientation
            return
        if registered.orientation == orientation:
            return
        if self._session.is_closed:
            raise RuntimeError("the page is closed")
        running = self._session.running
        if running is not None:
            self._session.say(f"plate-orientation: {running} is running")
            return
        self.run("plate-orientation", [f"orientation={orientation}"])

    def _registered_plate(self, doc: RunDocument) -> PlateResult | None:
        """The usable ``plate`` slot when it names the page's plate, kept as the one ``orientation`` reads."""
        registered = self._session.slot(doc, "plate", PlateResult, [])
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
            self._session.say_goto("", None)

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
            holder = self._session.profile.holder
            return usual_orientation(holder.back, holder.right)
        return registered.orientation

    @journalled("wells")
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
        noted(chosen=len(self.selection))

    @journalled("wells", "well")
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
        noted(chosen=len(self.selection))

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
        geometries, _pose = self._geometries(self._session.document()[0])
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

    @journalled("wells")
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
        noted(chosen=len(self.selection))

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
        doc, unreadable = self._session.document()
        if unreadable is not None:
            return _field_problem(f"run document: {unreadable}", title)
        problems: list[str] = []
        scan: ScanResult | None = self._session.slot(doc, "scan", ScanResult, problems)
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
        reason = self._session.unusable(doc, "cells")
        if reason is not None:
            return (), f"cells not read: {page_words(reason)}"
        problems: list[str] = []
        result: CellsResult | None = self._session.slot(
            doc, "cells", CellsResult, problems
        )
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

    @journalled("go-to", "well", "side")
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
        if not self._session.is_closed and self.is_live:
            raise RuntimeError(GOTO_REFUSED_DURING_LIVE)
        # A click refused because an activity runs leaves the page's drive text as it was
        # (the running drive's own, #444's Report): it is not an answer to this click.
        self._session.refuse_if_busy()
        try:
            name, params, going, estimated = self._goto_params(well, side)
        except (ValueError, RuntimeError) as exc:
            self._answer_goto(_well_or_as_given(well), "refused", False, _one_line(exc))
            raise
        self.current = name
        shown = estimated and self._session.plate_was_shown
        ended = self._session.say_goto(
            going, GotoAnswer(name, "going", estimated, "", shown)
        )
        try:
            self.run("goto-well", params)
        except RuntimeError as exc:
            # An activity another tab started since the checks above, or the page
            # closed: "going to" must not stay on a drive that never started.
            self._answer_goto(name, "refused", estimated, _one_line(exc))
            raise
        # ``run`` refused without starting anything (no stand, a parameter, a
        # checkpoint): its outcome is the answer. An activity that started, or has
        # already ended and said its own outcome, is left alone.
        self._session.settle_goto(ended, name, estimated, going)

    def _answer_goto(
        self,
        well: str,
        phase: Literal["refused", "failed"],
        estimated: bool,
        text: str,
    ) -> None:
        """What a refused click says: the drive bar's line and the row's answer, one value each, together."""
        self._session.say_goto(text, GotoAnswer(well, phase, estimated, text))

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
        doc, unreadable = self._session.document()
        if unreadable is not None:
            # The text `_document` took where it caught the error (FM-98).
            raise ValueError(f"run document: {unreadable}")
        self._refuse_another_registered_plate(doc)
        problems: list[str] = []
        self._session.slot(doc, "plate", PlateResult, problems)
        if problems:
            raise ValueError(problems[0])
        _geometries, pose = self._geometries(doc)
        if pose.kind == "unplaced":
            restarts = self._session.profile.holder.xy_restarts_at_power_on
            raise ValueError(GOTO_UNPLACED_RESTARTS if restarts else GOTO_UNPLACED)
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
            (GOTO_ESTIMATED_SHOWN if pose.shown else GOTO_ESTIMATED).format(well=name),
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
        doc, unreadable = self._session.document()
        if unreadable is not None:
            # `unreadable` is the text `_document` took where it caught the error
            # (FM-98): raised here, outside any handler, it keeps no traceback.
            raise ValueError(f"run document: {unreadable}")
        calibration = self._session.slot(
            doc, "camera-calibration", CameraCalibration, []
        )
        if calibration is None:
            raise ValueError(NO_CALIBRATION_FOR_SIDES)
        try:
            return stage_side_of_image_side(side, calibration.matrix_um_per_px)
        except ValueError as exc:
            problem = str(exc)
        raise ValueError(problem)

    # --- captures --------------------------------------------------------------

    @journalled("capture-centre", "well")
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
        self._session.refuse_if_moving()
        with self._session.reading() as microscope:
            if microscope is None:
                raise RuntimeError(NOT_CONNECTED)
            position = microscope.require(XYStage).position_um()
            # After the XY read, in the same block: the label is the turret's at this
            # capture, so that a turn between two captures shows on the Plate screen.
            objective = _objective_in_place(microscope)
            made = datetime.now(timezone.utc)
        ref = WellRef(well=name, x_um=position.x_um, y_um=position.y_um)
        self._captures_made[_capture_key(ref)] = made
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
    def engage_answer(self) -> EngageAnswer | None:
        """How the latest autofocus engage ended (``StandSession.engage_answer``, #1134)."""
        return self._session.engage_answer

    @property
    def handed_to_live(self) -> str | None:
        """The drive action Live's worker holds, waiting or running (``StandSession.handed_to_live``, m5 §30.2 D6)."""
        return self._session.handed_to_live

    @property
    def goto_answer(self) -> GotoAnswer | None:
        """What the last *Go to* said for the row of its well, as it is now (m5 §17.12.3).

        The same value ``status().goto_answer`` carries, without reading the stand: a redraw
        that follows a capture or a registration shows the row's new answer at once and not at
        the next tick.
        """
        return self._session.goto_answer

    def _drop_goto_answer(self) -> None:
        """The row's answer to the last *Go to* is about the centres as they were: a capture or a forgotten centre ends it (m5 §17.12.3).

        For every tab at once, and not a marker each tab keeps (FM-225): ``At A1.`` is true
        until the operator captures A1 or forgets it, and a refusal for an unplaced map is not
        the word of a map whose centres changed. The drive bar's own line, ``goto``, stays
        until the next drive, a plate change, a registration or *Refresh*.
        """
        self._session.drop_goto_answer()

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

    @journalled("capture-wall", "well", "side")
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
        self._session.refuse_if_moving()
        # After the checks above and before the stage is read: a wall that cannot be
        # mapped is refused before it is touched (FM-169: this is the guard, the
        # button's state a courtesy).
        stage_side = self._stage_side(image_side)
        # The mapping read the run document, so the guard above is out of date by a
        # disk read: a jog another tab started meanwhile must be seen before the
        # stage is read, or the wall is recorded where the stage was (FM-181). The
        # first call stays where it is: a busy stage is answered before a missing
        # calibration.
        self._session.refuse_if_moving()
        with self._session.reading() as microscope:
            if microscope is None:
                raise RuntimeError(NOT_CONNECTED)
            position = microscope.require(XYStage).position_um()
            made = datetime.now(timezone.utc)
        touch = WallTouch(
            well=name, side=stage_side, x_um=position.x_um, y_um=position.y_um
        )
        self._captures_made[_capture_key(touch)] = made
        kept = tuple(
            w
            for w in self.walls
            if not (normalise_well(w.well) == name and w.side == stage_side)
        )
        self.walls = (*kept, touch)
        return touch

    @journalled("forget", "well")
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

    def _made_before(self, captures: Iterable[WellRef | WallTouch]) -> tuple[str, ...]:
        """Those of ``captures`` made before the held connection, on a stand whose XY restarts, as the page names them (timelapse §4.5 D60).

        ``()`` on every other stand, in a dry run and on a closed stand. A place this page did
        not capture (a reference typed) is not judged, nor is one of the profile's sample, which
        a run document gives back with its run's time: it is known, not measured (§4.5.5 D75). A
        wall is named by its well alone: its side is the stage's, and the operator's is the
        image's (FM-189).
        """
        since = self._session.places_count_from
        if since is None:
            return ()
        old = [
            capture
            for capture in captures
            if (made := self._captures_made.get(_capture_key(capture))) is not None
            and made < since
        ]
        if not old:
            return ()
        known = self._sample_keys()
        return tuple(
            dict.fromkeys(
                f"{'a wall' if isinstance(capture, WallTouch) else 'the centre'} of "
                f"{capture.well}"
                for capture in old
                if _capture_key(capture) not in known
            )
        )

    def _sample_keys(self) -> frozenset[tuple[str, str, float, float]]:
        """The keys of the profile's ``[sample]``'s own references, on its own plate; none without a sample."""
        sample = self._session.profile.sample
        if sample is None or sample.plate != self._plate:
            return frozenset()
        # Imported here, as in ``_registration_step``.
        from smc.testing.sample_stand import sample_refs

        refs = sample_refs(sample, mirrored=self.holder.stage_mirrored is True)
        return frozenset(_capture_key(ref) for ref in refs)

    @property
    def captures_from_before(self) -> tuple[str, ...]:
        """The page's captures that a registration refuses as made before the held connection (``_made_before``); no device is read."""
        return self._made_before((*self.refs, *self.walls))

    def _captured_before_refusal(self, params: Sequence[str]) -> str | None:
        """Why a registration from the ``refs`` and ``walls`` of ``params`` is refused for when they were captured, or ``None`` (timelapse §4.5 D60).

        A pair that is not a list of captures is the parser's to refuse, as in ``_refs_pair``.
        """
        captures: list[WellRef | WallTouch] = []
        models: tuple[tuple[str, type[WellRef] | type[WallTouch]], ...] = (
            ("refs", WellRef),
            ("walls", WallTouch),
        )
        for name, model in models:
            found = _refs_pair(params, name)
            for item in found if isinstance(found, list) else ():
                try:
                    captures.append(model.model_validate(item))
                except ValidationError:
                    continue
        old = self._made_before(captures)
        return captured_before(old) if old else None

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
            self._refuse_another_registered_plate(self._session.document()[0])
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
        self._registered_plate(self._session.document()[0])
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
        return list_presets(self._session.profile)

    @journalled("load-preset", words=())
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
        file = read_preset(source, self._session.profile)
        models: dict[str, type[BaseModel]] = {
            name: entry.plugin.Params
            for name, entry in self._session.registry().plugins.items()
        }
        check = check_preset(
            file,
            models,
            stand=self._session.profile.microscope.name,
            registered=registered_plate(self._session.document()[0]),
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

    @journalled("forget-preset")
    def forget_preset(self) -> None:
        """No preset is loaded: a run records none, and the next step suggests none."""
        with self._lock:
            self._preset = None

    @journalled("save-preset", words=())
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
        plugins = self._session.registry().plugins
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
            kept = {pair.partition("=")[0] for pair in pairs}
            stood_in = [
                f"{key}={value}"
                for key, value in RECIPE_FILLED.get(plugin, {}).items()
                if key not in kept
            ]
            try:
                parse_params(
                    entry.plugin.Params,
                    [*pairs, *self._pairs_the_page_adds(plugin), *stood_in],
                )
            except ParamsError as exc:
                raise PresetError(
                    f"{plugin}: {'; '.join(exc.problems)}; nothing saved"
                ) from None
            params[plugin] = tuple(pairs)
        preset = Preset(
            stand=self._session.profile.microscope.name,
            # The placeholder is not a plate anyone named: written down, it would be
            # read back as a deliberate choice, and the load that follows (and any
            # later load) would confirm it and open the gate (m5 §11.3).
            plate=self._plate if self._plate_chosen else None,
            wells=self._wells_to_save(wells),
            saved_utc=datetime.now(timezone.utc).replace(microsecond=0),
            params=params,
        )
        path = write_preset(name, preset, self._session.profile, overwrite=overwrite)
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
        return register_objective_refusal(
            self.capture_objectives, self._session.turret_label()
        )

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
        registered = self._registered_plate(self._session.document()[0])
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

    # --- drive (m5 §6.3) ---------------------------------------------------------

    def map_cells(self) -> MapCells | None:
        """D7: ``None`` when ``cells`` is not usable; read once per record, for a redraw.

        The run document is read and its usable ``cells`` record taken; the cells file is read
        only when that record's end is not the one kept, and the cells are thinned to every
        k-th over ``MAP_CELLS_UP_TO``. The result is kept under the page's lock and shared by
        every session (FM-151); the file is never read on a tick (FM-145). A file that cannot
        be read is no cells for the map, never an exception: it is data (FM-125), and the
        Results screen says what is wrong with it.
        """
        doc, unreadable = self._session.document()
        if unreadable is not None:
            return None
        record = doc.provider("cells")
        if record is None or self._session.unusable(doc, "cells") is not None:
            return None
        ended = record.finished_utc
        if ended is None:
            return None
        with self._lock:
            kept = self._map_cells
        if kept is not None and kept.ended_utc == ended:
            return kept
        problems: list[str] = []
        result: CellsResult | None = self._session.slot(
            doc, "cells", CellsResult, problems
        )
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

    # --- the recipe (m5 §28) -------------------------------------------------------------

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
            plugins = self._session.registry().plugins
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
                suggestion = self._session.suggested.get(name)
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
        route = self._session.registry().plugins.get("route")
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

    def view(self) -> PlateView:
        """A snapshot built from a fresh read of the run document; it raises nothing for it.

        An unreadable document, or a result its model refuses, is a line in
        ``problems`` and is drawn as absent (FM-125); the file is never written.

        The counts of the last counting scan go when the scan record they counted is no longer
        the document's (``_drop_another_scans_worker``): this is the redraw that reads it.
        """
        doc, unreadable = self._session.document()
        if unreadable is None:
            self._session.drop_another_scans_worker(doc)
        run_dir = self.run_doc.parent
        problems: list[str] = []
        if unreadable is not None:
            problems.append(f"run document: {unreadable}")
        registered = self._session.slot(doc, "plate", PlateResult, problems)
        self._note_registered(registered)
        density = self._session.slot(doc, "density", DensityResult, problems)
        route = self._session.slot(doc, "route", RouteResult, problems)
        calibration = self._session.slot(
            doc, "camera-calibration", CameraCalibration, problems
        )
        # The scan beside the plan: its frames mark the plan's fields on the map and its
        # counts are the Scan screen's result line. Usable by the same rule as the plan, so
        # a scan of an earlier plan (the plan was laid out again) is neither (m5 §17.10.2).
        scan = self._session.slot(doc, "scan", ScanResult, problems)
        plan = _plan_layer(
            self._session.slot(doc, "scan-plan", ScanPlanResult, problems),
            scan,
            problems,
        )
        scan_record = None if scan is None else doc.provider("scan")
        geometries, pose = self._registered_geometries(
            registered, from_before=self._plate_from_before(doc)
        )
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
        checklist = self._session.checklist(doc)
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
                *self._session.suggest_problems,
                *((self._recipe_problem,) if self._recipe_problem else ()),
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
                    calibration, calibration_record, str(self._session.run_doc_as_given)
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
            scan_end=self._session.scan_end(doc),
            offsets=offer,
            checkpoint_notes={
                tool: checkpoint_note(stage, self._session.end_word(stage, status, doc))
                for tool, (stage, status) in self._session.checkpoint_feeders(
                    doc
                ).items()
            },
            calibrations=held.documents,
            calibrations_denied=held.denied,
            # The latest record of the document the click writes to: a ``done`` one, or
            # none, gives nothing, so a calibration that ends well takes the line away (D4).
            calibration_failed=_failed_words(doc.provider("camera-calibration")),
            facing=operator_flips(
                self._session.profile.holder.back, self._session.profile.holder.right
            ),
            unreadable=unreadable,
            marks=doc.marks,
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
            self.capture_objectives, self._session.turret_label(log_failure=False)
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
            doc, unreadable = self._session.document()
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
        """The ``files`` entries of every card ``view()`` would draw, built the same way, and the time-lapse's root companion.

        The companion is a file the ``timelapse`` result does not name (its ``folder`` is
        one): the done screen links it (D33), so the route may serve it, and only it: the
        run-relative path the recipe's own reader gives for a record that ended ``done``.
        """
        entries: list[str] = []
        for tool in self.tools():
            record = doc.stages.get(tool.name)
            if record is not None:
                entries.extend(_card(record, run_dir=run_dir).files)
        companion = timelapse_companion(doc)
        if companion is not None:
            entries.append(f"file: {run_dir.joinpath(*PurePosixPath(companion).parts)}")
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
        holder = self._session.profile.holder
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
        result = self._session.slot(doc, "plate", PlateResult, [])
        record = doc.provider("plate")
        if result is None or record is None:
            return {}
        plugins = self._session.registry().plugins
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
            params = self._session.with_kept_focus_map(plugin, params)
        return command_line(
            plugin,
            params,
            profile=self.profile_argument,
            run_doc=self.run_doc if run_doc is None else run_doc.absolute(),
            dry_run=self._session.dry_run,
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
        plugins = self._session.registry().plugins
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
            and self._session.dry_run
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
        suggestion = self._session.suggested.get(tool.name)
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
                    f"{self._session.profile.microscope.name}: {suggestion.why}"
                )
        if loaded is not None and from_preset:
            named = [f"{key}={value}" for key, value in from_preset]
            pairs += named
            why.append(f"{' '.join(named)}: from the preset {loaded.file.name}")
        why += [f"or {other.name}: {_flat(other.summary)}" for other in others]
        kept = reachable_checkpoint(
            tool.name,
            doc,
            profile=self._session.profile.microscope.name,
            dry_run=self._session.dry_run,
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
        return MEASURE_NOT_IN_A_DRY_RUN if self._session.dry_run else None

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
        if self._session.dry_run:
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
        if self._session.dry_run:
            return OFFSETS_DRY_RUN
        plate = self._session.slot(doc, "plate", PlateResult, [])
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
        if self.connected:
            # What the tool requires of the stand, from the plugin itself: the page
            # does not offer a path whose own refusal is the stand's lack.
            requires = self._session.registry().plugins["plate-walls"].plugin.requires
            if any(self.lacks(capability) for capability in requires):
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
        if old := self._made_before(refs):
            return [], captured_before(old)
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

    @journalled("calibrate", "expected")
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
        self._session.refuse_if_busy()
        found = self._calibrate_target(expected)
        if isinstance(found, str):
            self._session.say(f"{tool_title('camera-calibration')}: {found}")
            return
        self._session.calibrate_into(
            found, expected, pairs, preset=self.preset, page=self._hooks
        )

    def _calibrate_target(self, expected: str) -> Path | str:
        """The document a calibration at the objective in place is run into, or the text that refuses it (m5 §18.6 D13).

        One place for every refusal the page foresees, in D13's order, so that the block's
        button and a click that arrives anyway (a stale tab, a script) agree (FM-169). The
        turret's label and labels are read together, in one read a Disconnect waits for; the
        halt is read last and only here, after ``calibrate_objective`` has refused a busy page:
        it reads every device (``_halted``), which a drawer must never do (FM-145).
        """
        if not self.connected:
            return NOT_CONNECTED
        doc, unreadable = self._session.document()
        if unreadable is not None:
            return f"run document: {_flat(unreadable)}"
        offer = self._offsets_offer(self._session.slot(doc, "plate", PlateResult, []))
        if offer is None:
            return CALIBRATE_NO_OFFER
        now, labels, light_on = self._session.turret_reading()
        wait = calibrate_wait(
            connected=True,
            running=None,
            live=False,
            dry_run=self._session.dry_run,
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
        return self._session.calibrate_position_target(now, labels)

    @journalled("calibrate", "expected")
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
        self._session.refuse_if_busy()
        doc, unreadable = self._session.document()
        offer = (
            None
            if unreadable is not None
            else self._offsets_offer(self._session.slot(doc, "plate", PlateResult, []))
        )
        if offer is None:
            self.run("camera-calibration", pairs)
            return
        found = self._stand_calibration_target(expected, offer.plate_objective, pairs)
        if isinstance(found, str):
            self._session.say(f"{tool_title('camera-calibration')}: {found}")
            return
        if found is None:
            self.run("camera-calibration", pairs)
            return
        self._session.calibrate_into(
            found,
            expected,
            [pair for pair in pairs if pair.partition("=")[0] in CALIBRATE_FIELDS],
            preset=self.preset,
            page=self._hooks,
        )

    def _stand_calibration_target(
        self, expected: str, plate_objective: str, pairs: Sequence[str]
    ) -> Path | str | None:
        """Where the Stand screen's click goes: the position's document, ``None`` for the run document, or the text that refuses it (m5 §18.6 D19).

        D19's order, in one read of the turret (label, labels and light together, inside a read a
        Disconnect waits for). The label checks are the block's (``_calibrate_label_refusal``), and
        a document ends with the block's position and halt (``_calibrate_position_target``).
        """
        if not self.connected:
            return NOT_CONNECTED
        now, labels, light_on = self._session.turret_reading()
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
            dry_run=self._session.dry_run,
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
        return self._session.calibrate_position_target(now, labels)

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
        offer = self._offsets_offer(self._session.slot(doc, "plate", PlateResult, []))
        given = parsed.calibration is not None or parsed.pixel_size_um is not None
        if offer is None or given:
            return PlanCalibration()
        now, labels, frame = self._session.plan_reading()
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
        profile = self._session.profile.microscope.name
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
                    str(path), profile=profile, dry_run=self._session.dry_run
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
        doc, unreadable = self._session.document()
        if unreadable is not None:
            return (), None
        offer = self._offsets_offer(self._session.slot(doc, "plate", PlateResult, []))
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
        profile = self._session.profile.microscope.name
        # Nothing is opened while an activity goes: a typed path on a share that does not answer
        # would hold the loop that handles STOP, with the stage moving (FM-62, FM-148); the wait
        # is the activity's, and the lines under the field come back with the next edit or click.
        busy = self._session.running is not None
        reads: tuple[CalibrationRead, ...]
        denied: str | None = None
        if busy:
            reads = ()
        elif paths:
            reads = tuple(
                _read_calibration(path, profile=profile, dry_run=self._session.dry_run)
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
        if not self.connected:
            return NOT_CONNECTED
        doc, unreadable = self._session.document()
        refusal = self._offsets_refusal(doc)
        if refusal is not None:
            return refusal
        if unreadable is not None:
            return f"run document: {_flat(unreadable)}"
        unusable = self._session.unusable(doc, "plate", "objective-offsets")
        if unusable is not None:
            return unusable
        running = self._session.running
        if running is not None:
            return busy_note(running, live=running == "live")
        if not paths:
            return denied or OFFSETS_NO_DOCUMENT
        for read in reads:
            if read.problem is not None:
                return read.problem
        plate = self._session.slot(doc, "plate", PlateResult, [])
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

    @journalled("measure-offsets", "armed", words=(OFFSETS_NOTHING_ARMED, *BUSY_WORDS))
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
        self._session.refuse_if_busy()
        why = self._offsets_confirm_refusal(armed, calibrations_text)
        if isinstance(why, str):
            self._session.say(f"{tool_title('objective-offsets')}: {why}")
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
        source = self._session.profile.source
        if source is None:
            return None, OffsetsPlanView("", (), OFFSETS_NO_FILE, False), None
        file = source.name
        doc, unreadable = self._session.document()
        if unreadable is not None:
            return (
                None,
                OffsetsPlanView(file, (), f"run document: {_flat(unreadable)}", False),
                None,
            )
        record = doc.provider("objective-offsets")
        if (
            record is None
            or self._session.unusable(doc, "objective-offsets") is not None
        ):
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
                self._session.run_doc_as_given,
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

    @journalled(
        "write-offsets",
        words=(OFFSETS_PLAN_CHANGED, OFFSETS_NO_DOCUMENT, *BUSY_WORDS),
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
        self._session.refuse_if_busy()
        plan, view, finished = self._offsets_plan(session)
        title = tool_title("objective-offsets")
        if plan is None:
            self._session.say(f"{title}: {view.problem or OFFSETS_NO_DOCUMENT}")
            return
        if tuple(shown) != plan.lines:
            self._session.say(f"{title}: {OFFSETS_PLAN_CHANGED}")
            return
        failure = ""
        try:
            write_offsets_block(plan)
        except OffsetsWriteError as exc:
            failure = _flat(str(exc))
        if failure:
            self._session.say(f"{title}: {failure}")
            return
        with self._lock:
            if finished is not None:
                self._offsets_written = (finished, plan.source)
        self._session.say(f"Offsets written into {plan.source.name}")
        # The journal reads a line said as a refusal; this one is the news it was done.
        not_a_refusal()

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
            if old := self.captures_from_before:
                return [], captured_before(old)
            why.append(
                f"plate, refs, walls: the {len(self.refs)} centres and "
                f"{len(self.walls)} walls captured on this page"
            )
            return self._registration_pairs(self.refs, self.walls), None
        sample = self._session.profile.sample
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

        # The sample is drawn with the stand's layout (m3 §35 D10).
        refs = sample_refs(sample, mirrored=self.holder.stage_mirrored is True)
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
        sample = self._session.profile.sample
        card = cards.get("plate-registration")
        record = doc.stages.get("plate-registration")
        if sample is None or card is None or record is None:
            return cards
        if (
            record.status is not StageStatus.done
            or record.profile != self._session.profile.microscope.name
        ):
            return cards
        from smc.testing.sample_stand import sample_refs

        refs = sample_refs(sample, mirrored=self.holder.stage_mirrored is True)
        if not _are_the_refs(record.params.get("refs"), refs):
            return cards
        said = replace(card, assumed=(*card.assumed, _sample_refs_text(refs)))
        return {**cards, "plate-registration": said}

    # --- internals of the view -----------------------------------------------------

    def _plugin_problems(self) -> tuple[str, ...]:
        """A line for each plugin that did not load, and for each whose parameters could not be described."""
        failed = tuple(
            f"plugin {failure.name}: {' '.join(failure.reason.split())}"
            for failure in self._session.registry().failures
        )
        return (*failed, *self._tools_and_problems()[1])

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
        if not self.connected:
            return {name: NOT_CONNECTED for name in self._session.registry().plugins}
        blocked: dict[str, str] = {}
        profile = self._session.profile.microscope.name
        dry_run = self._session.dry_run
        for name, entry in self._session.registry().plugins.items():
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
                            self._session.unusable(doc, s, name)
                            for s in entry.plugin.reads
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
                        for lack in (self.lacks(cap) for cap in entry.plugin.requires)
                        if lack
                    ),
                    None,
                )
            if reason is None and name == "plate-walls":
                reason = walls_centres_problem(len(self.refs))
                if reason is None and (old := self._made_before(self.refs)):
                    reason = captured_before(old)
            if reason is None:
                kept = reachable_checkpoint(name, doc, profile=profile, dry_run=dry_run)
                if kept is not None:
                    reason = _checkpoint_reason(name, kept)
            if reason is not None:
                blocked[name] = reason
        return blocked

    def _geometries(self, doc: RunDocument) -> tuple[tuple[WellGeometry, ...], MapPose]:
        """The wells the map draws for ``doc`` and how they were placed: what ``view`` and ``click`` both use."""
        registered = self._session.slot(doc, "plate", PlateResult, [])
        return self._registered_geometries(
            registered, from_before=self._plate_from_before(doc)
        )

    def _plate_from_before(self, doc: RunDocument) -> bool:
        """Whether ``doc``'s plate was registered before the held connection of a stand whose XY restarts: where it lies now is not known (timelapse §4.5.5 D78)."""
        since = self._session.places_count_from
        record = doc.provider("plate")
        return (
            since is not None
            and record is not None
            and record.finished_utc is not None
            and record.finished_utc < since
        )

    def _registered_geometries(
        self, registered: PlateResult | None, *, from_before: bool = False
    ) -> tuple[tuple[WellGeometry, ...], MapPose]:
        """The wells of the page's plate and the pose that placed them (m5 §15 D3, §16 D7).

        The first of these that holds wins: the registered plate when it is the page's
        plate (a ``seed`` is drawn as one, its rotation taken from its declared
        orientation); else the plate *estimated* from where the stand's holder puts it (the
        place found on this connection, else the profile's ``[holder]``), turned
        by the declared orientation about the holder's centre (``holder_estimate``, the
        one ``goto-well`` drives to, m3 §5.5 D2), so the grid's centre stays on the
        holder and a switch renames the wells in place; else the plate *unplaced*, A1 at
        the stage's origin, not turned. An estimate is never a registration: the run
        document is not read for it, it fills no slot, and only a deliberate drive
        (``goto``) acts on it.

        Built once per ``(plate, a1_center_xy_um, rotation_deg, mirrored)`` and kept: 1536
        wells cost 339 ms, which a click or a refresh must not pay again. The estimate's
        A1 is a pure function of the plate, the profile and the orientation, and a
        turned estimate has another A1 and rotation: another key, never a stale one. The
        layout is in the key: a registered mirrored plate whose A1 and rotation equal an
        estimate's lays its rows the other way (m3 §35 D9).

        The layout is the registered plate's own (``PlateResult.mirrored``), never the
        profile's, so a saved plate is drawn as it was fitted; an estimate and an
        unplaced plate take the stand's.

        ``from_before`` (``_plate_from_before``) is of the registered plate, and changes only
        what is said and whether the stage is drawn on the map.
        """
        holder = self._session.profile.holder
        stand_mirrored = holder.stage_mirrored is True
        # Whether the map is drawn as the operator faces the plate (m5 §26 D5): each pose
        # says so, since the estimate's title words A1's corner by it.
        facing = operator_flips(holder.back, holder.right) is not None
        if registered is not None and registered.plate == self._plate:
            a1, rotation = registered.a1_center_xy_um, registered.rotation_deg
            orientation: PlateOrientation = registered.orientation
            mirrored = registered.mirrored
            corner = a1_corner(
                orientation, holder.back, holder.right, mirrored=mirrored
            )
            if registered.method == "seed":
                pose = MapPose(
                    "seed",
                    seed_well=registered.refs[0].well if registered.refs else "",
                    orientation=orientation,
                    a1_corner=corner,
                    facing=facing,
                    mirrored=mirrored,
                    from_before=from_before,
                )
            else:
                pose = MapPose(
                    "registered",
                    orientation=orientation,
                    a1_corner=corner,
                    facing=facing,
                    mirrored=mirrored,
                    from_before=from_before,
                )
        else:
            orientation = self._orientation
            mirrored = stand_mirrored
            centre = self._session.plate_centre_um
            if centre is None:
                a1, rotation = (0.0, 0.0), 0.0
                pose = MapPose(
                    "unplaced",
                    orientation=orientation,
                    facing=facing,
                    mirrored=mirrored,
                    restarts=holder.xy_restarts_at_power_on,
                )
            else:
                # The one estimate the drive goes to as well (m3 §5.5 D2).
                estimate = holder_estimate(
                    self._plate, centre, orientation, mirrored=mirrored
                )
                a1 = estimate.a1_center_xy
                rotation = ORIENTATION_DEG[orientation]
                pose = MapPose(
                    "estimated",
                    holder_centre_um=centre,
                    orientation=orientation,
                    a1_corner=a1_corner(
                        orientation, holder.back, holder.right, mirrored=mirrored
                    ),
                    facing=facing,
                    mirrored=mirrored,
                    shown=self._session.plate_was_shown,
                )
        key = (self._plate, a1, rotation, mirrored)
        found = self._geometry.get(key)
        if found is None:
            plan = (
                registered.to_plan()
                if pose.kind in ("registered", "seed") and registered is not None
                else useq.WellPlatePlan(
                    plate=plate_definition(self._plate, mirrored=mirrored),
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
        registered = self._session.slot(doc, "plate", PlateResult, [])
        if registered is not None and registered.plate != self._plate:
            raise ValueError(
                f"the registered plate is a {registered.plate}; calibrate the "
                f"{self._plate} plate again, or choose {registered.plate}"
            )

    def _initial_plate(self, doc: RunDocument) -> tuple[str, bool]:
        """The plate the page starts with, and whether anything named it (m5 §11.3).

        In order: the plate of the latest provider of ``plate`` (what the operator was
        working on, whatever its status), the plate the operator had chosen when the
        recipe's latest question was answered (m5 §30.10 D34: a restart before any
        registration), the profile's ``[sample]``, which is what the stand's camera
        images, and last the ``96-well`` placeholder, which nothing named: the page then
        asks.
        """
        named = self._plate_named_by(doc)
        if named is not None:
            return named, True
        answered = self._answered_choice(doc)
        if answered is not None:
            return answered[0], True
        sample = self._session.profile.sample
        if sample is not None and sample.plate in useq.registered_well_plate_keys():
            return sample.plate, True
        return "96-well", False

    @staticmethod
    def _answered_choice(doc: RunDocument) -> tuple[str, tuple[str, ...]] | None:
        """The plate and the wells of the recipe's latest answer that holds a plate, or ``None`` (m5 §30.10 D34).

        The worker stamps them on the ``answered`` event (``RecipeEvent.plate``), which a
        restart reads back: the document holds neither before ``scan-plan`` ran. Read as
        data (FM-125): a plate ``useq`` does not know (a hand-edited file) is no plate, and
        the answer before it is the latest that holds one. A document written before the
        fields has none.
        """
        timeline = doc.recipe
        if timeline is None:
            return None
        known = useq.registered_well_plate_keys()
        for event in reversed(timeline.events):
            plate = event.plate
            if event.kind == "answered" and plate is not None and plate in known:
                return plate, event.wells
        return None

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
        found = self._session.slot(doc, "plate", PlateResult, [])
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
        if not self.selection:
            self._restore_answered_wells(doc)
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

    def _restore_answered_wells(self, doc: RunDocument) -> None:
        """The wells the recipe's latest answer held, when ``scan-plan`` gave none and they are wells of the page's plate (m5 §30.10 D34).

        A plate that is not the page's (a registration of another one won) names wells this
        page cannot build; a name off the plate is dropped with the rest and one log line,
        as ``scan-plan``'s wells are.
        """
        answered = self._answered_choice(doc)
        if answered is None or answered[0] != self._plate or not answered[1]:
            return
        try:
            self.selection = parse_wells(self._plate, ",".join(answered[1]))
        except ValueError as exc:
            log.info(
                "the answered wells %r are not read: %s", answered[1], _one_line(exc)
            )

    def _restore_captures(self, provider: StageRecord) -> None:
        """The captures a fit's record was run with: centres, and the walls of a registration."""
        if provider.plugin == "plate-registration":
            self.refs = self._captured(provider, "refs", WellRef)
            self.walls = self._captured(provider, "walls", WallTouch)
        elif provider.plugin == "plate-walls":
            # It takes centres and measures the walls itself: it has no walls to give.
            self.refs = self._captured(provider, "refs", WellRef)
        # The document does not say when they were captured, only that a run used them: one
        # started on the held connection was refused any older (``_captured_before_refusal``).
        restored: tuple[WellRef | WallTouch, ...] = (*self.refs, *self.walls)
        for capture in restored:
            self._captures_made[_capture_key(capture)] = provider.started_utc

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
        # Each read once: a *Forget* in another tab between two reads would leave the names and
        # the times of two different lists (FM-151).
        held_refs, held_walls = self.refs, self.walls
        refs = tuple(
            ref.model_copy(update={"well": _turned_name(plate, ref.well)})
            for ref in held_refs
        )
        walls = tuple(
            touch.model_copy(update={"well": _turned_name(plate, touch.well)})
            for touch in held_walls
        )
        # A turn of the plate makes no capture newer; before the names are shown, so that no
        # tab reads a capture with no time.
        before: tuple[WellRef | WallTouch, ...] = (*held_refs, *held_walls)
        after: tuple[WellRef | WallTouch, ...] = (*refs, *walls)
        for old, new in zip(before, after, strict=True):
            made = self._captures_made.get(_capture_key(old))
            if made is not None:
                self._captures_made[_capture_key(new)] = made
        self.refs = refs
        self.walls = walls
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
