"""The field editor's pure part: its keys, its geometry, its layers and its words (m5 §36, #1074).

The operator looks at each 40x field of the list at the 40x, in the tool, and edits it: next
and previous, a recentre by a click in the frame, a nudge by an arrow, a delete, an add, an
undo. This module holds what that needs and is not a widget or a device call: the keys and
what each does, the stage offsets of a click and of an arrow, the layers drawn over the 40x
frame and over the well's picture, and every sentence the editor says. The session moves the
stage and the tool draws; both read their numbers from here, so a field's outline, its
overlaps and a click cannot disagree.

**One matrix for all of the editor's geometry** (D8): the proposal's ``matrix_um_per_px`` and
``image_shape_px``, the ones the selector placed and checked the fields with. Not the 40x's
kept calibration.

**An arrow moves toward that side of the image** (D9): the frame after the move shows what lay
on that side, whatever the camera's turn or mirror.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal

from smc.data.draw import Canvas
from smc.plugins.fields_edit.algorithm import FieldProblem
from smc.plugins.geometry import Matrix2, footprint, pixel_of_stage, stage_of_pixel
from smc.plugins.slots import RouteResult, WellGeometry
from smc.ui.plate_drawing import MapFlips
from smc.ui.well_choice import BAND_COLOUR, FIELD_COLOUR, band_rings
from smc.ui.well_mosaic import drawn_point

if TYPE_CHECKING:
    # Only the type: the session imports this module, and it never imports Panel
    # (m5 §29.2 D1); the two functions that build overlays import it where they run.
    from smc.ui.image_view import Overlay

__all__ = [
    "ACCEPT_LABEL",
    "ACTIONS",
    "ADD_LABEL",
    "BACK_LABEL",
    "BUSY",
    "CELLS_LABEL",
    "CELLS_MODE_ON",
    "CHANNEL_UNNAMED",
    "CHOOSE_AGAIN_DROPS",
    "CONFIRM_S",
    "CURRENT_COLOUR",
    "DEFAULT_NUDGE_UM",
    "DELETE_LABEL",
    "DRY_RUN_NO_WALK",
    "EDITS_WOULD_BE_LOST",
    "EDIT_KEYS",
    "EDIT_MAP_BELOW_PX",
    "EDIT_MAP_MIN_PX",
    "EDIT_MAP_PX",
    "END_LIVE_FIRST",
    "FIELD_ACTIVITY",
    "FIELD_CHANGED",
    "FIELD_LINE",
    "FIELD_TITLE",
    "FOCUS_LINE",
    "FRAME_CHANGED",
    "LIGHT_LEFT",
    "LIGHT_LINE",
    "LIGHT_LIVE",
    "LIGHT_UNKNOWN",
    "LIVE_ENDED_TITLE",
    "LIVE_FRAME_CLICK",
    "LIVE_LABEL",
    "LIVE_TITLE",
    "NEXT_LABEL",
    "NOTHING_TO_REDO",
    "NOTHING_TO_UNDO",
    "NOT_AT_THE_FIELDS",
    "NOT_IN_THE_LIST",
    "NOT_IN_THE_WELL",
    "NOT_REACHED",
    "NOT_THERE",
    "NO_FIELDS_EDIT",
    "NO_FIELD_LEFT",
    "NO_PROBLEM",
    "NO_SHIFT_LINE",
    "NUDGE_STEPS_UM",
    "OFF_FIELD",
    "OVERLAP_COLOUR",
    "PREVIOUS_LABEL",
    "PROBLEMS_LEFT",
    "REACHED_TOLERANCE_UM",
    "REDO_LABEL",
    "RETAKE_LABEL",
    "SAVE_LABEL",
    "SHAPE_DIFFERS",
    "STATE_ADDED",
    "STATE_MOVED",
    "STATE_NOT_A_FIELD",
    "STATE_PROPOSED",
    "STEP_LABEL",
    "TIME_LINE",
    "TIME_TARGET",
    "UNDO_LABEL",
    "WALK_LABEL",
    "FieldVisit",
    "Side",
    "click_delta",
    "field_at",
    "frame_layers",
    "light_line",
    "map_layers",
    "nudge_delta",
    "problems_line",
    "time_line",
]

#: The session's activity of a visit, an edit or a frame taken again (D5).
FIELD_ACTIVITY: Final = "field"
#: The steps an arrow moves a field by, um (D9); the default is the middle one.
NUDGE_STEPS_UM: Final = (2.0, 10.0, 50.0)
DEFAULT_NUDGE_UM: Final = 10.0
#: ``Shift`` + arrow moves by this many steps.
SHIFT_STEPS: Final = 5
#: The well's picture in the editor's column (D1, m5 §39 D2): it follows the window's height,
#: ``calc(100vh - EDIT_MAP_BELOW_PX)``, between these two, so that the column's buttons and
#: problems' line lie in the stand's 620 px window (160 px of picture) and from 800 px up the
#: picture is as large as it was. ``EDIT_MAP_PX`` is the largest.
EDIT_MAP_PX: Final = 340
EDIT_MAP_MIN_PX: Final = 150
EDIT_MAP_BELOW_PX: Final = 460
#: A move whose readback lies farther than this from its target did not reach it: its edit
#: is not written (D6). The demo's readbacks lie within 0.01 um (§36.1).
REACHED_TOLERANCE_UM: Final = 1.0
#: *Choose again*'s second press must come within this many seconds of the first (D14).
CONFIRM_S: Final = 10.0

#: The colours of the two images (D10): the field visited, and a field of an overlap.
OVERLAP_COLOUR: Final = "#ff1744"
CURRENT_COLOUR: Final = "#ffffff"

#: What each key does (D9's table). A letter is read without its case; no ``Space`` and no
#: ``Enter``: a focused button takes both, so a ``Space`` after a click on *Delete* would delete
#: again.
EDIT_KEYS: Final[Mapping[str, str]] = {
    "n": "next",
    "PageDown": "next",
    "p": "previous",
    "PageUp": "previous",
    "d": "delete",
    "Delete": "delete",
    "a": "add",
    "ArrowRight": "right",
    "ArrowLeft": "left",
    "ArrowUp": "up",
    "ArrowDown": "down",
    "z": "undo",
    "y": "redo",
    "t": "retake",
    "l": "live",
    "c": "cells",
    "v": "accept",
    "Escape": "back",
}
#: Every action of the table, once, in the table's order.
ACTIONS: Final = tuple(dict.fromkeys(EDIT_KEYS.values()))

Side = Literal["left", "right", "up", "down"]

# --- the words, ASCII (FM-20) ----------------------------------------------------------------

WALK_LABEL: Final = "Look at the fields at the 40x"
BACK_LABEL: Final = "Back to the band"
NEXT_LABEL: Final = "Next (N)"
PREVIOUS_LABEL: Final = "Previous (P)"
DELETE_LABEL: Final = "Delete (D)"
ADD_LABEL: Final = "Add here (A)"
UNDO_LABEL: Final = "Undo (Z)"
REDO_LABEL: Final = "Redo (Y)"
RETAKE_LABEL: Final = "Take again (T)"
LIVE_LABEL: Final = "Live (L)"
STEP_LABEL: Final = "Arrows move the field by (um)"
CELLS_LABEL: Final = "Cells (C)"
ACCEPT_LABEL: Final = "All right (V)"
#: A field's edit while the clicks are the cells' (m5 §41 D4): these keys edit the field, and
#: would be read as the cell's.
CELLS_MODE_ON: Final = "Cells is on: D, A, the arrows, Z and Y edit the field, press C to turn it off first"
SAVE_LABEL: Final = "Save the list for NIS-Elements"

FIELD_LINE: Final = "{name}: field {k} of {n}, {well}"
OFF_FIELD: Final = "Not a field: A adds one here"
NOT_IN_THE_WELL: Final = "That point is outside the well: nothing moved"
FRAME_CHANGED: Final = "That frame is not the field's any more: click on the new one"
FIELD_CHANGED: Final = (
    "The field shown here changed on another tab: this tab shows it again"
)
SHAPE_DIFFERS: Final = "This frame is {h} x {w} pixels, the fields were placed for {H} x {W}: clicks are off"
NO_FIELD_LEFT: Final = "No field is left in the list: undo (Z), or choose again"
EDITS_WOULD_BE_LOST: Final = "Choose again would throw away {n} edits of the fields"
END_LIVE_FIRST: Final = "End Live first (L): the stage does not move under Live"
NOT_AT_THE_FIELDS: Final = (
    "The fields are looked at only at the recipe's question of the fields"
)
DRY_RUN_NO_WALK: Final = "The fields are not looked at in a dry run: nothing moves"
#: Said when the walk is pressed, not at *Save*: an operator who edits for an hour and learns
#: there that the list cannot be written has lost the hour (FM-112).
NO_FIELDS_EDIT: Final = (
    "The fields cannot be saved: the plugin fields-edit is not loaded (smc run --list "
    "says why). If smc was updated without reinstalling, run pip install -e . in the "
    "smc folder, then start the tool again"
)
NOTHING_TO_UNDO: Final = "No edit of the fields to undo"
NOTHING_TO_REDO: Final = "No edit of the fields to redo"
#: A name the list no longer holds (another tab deleted it, an undo removed it).
NOT_IN_THE_LIST: Final = "{name} is not in the list of the fields any more"
#: A recentre or a nudge while the stage is not at the field shown (its visit did not
#: reach, or the stage was moved since): an edit there would not be the field the user saw.
NOT_THERE: Final = (
    "The stage is not at {name}: press N or P, or click it on the well's picture, to go "
    "there again"
)
#: A visit that ended at another place than its target, with the distance.
NOT_REACHED: Final = (
    "the stage stopped {miss:.1f} um from the field: no edit was written"
)
BUSY: Final = "Still going to {name}"
#: ``{overlaps}`` and ``{outside}`` come with their word, in the number's form.
PROBLEMS_LEFT: Final = (
    "{overlaps} and {outside} outside the allowed area are left: {names}"
)
NO_PROBLEM: Final = "No overlap; every field inside the allowed area"
FIELD_TITLE: Final = "{name}, field {k} of {n} in {well}: {state}"
STATE_PROPOSED: Final = "as proposed"
STATE_MOVED: Final = "moved by ({dx:+.1f}, {dy:+.1f}) um"
STATE_ADDED: Final = "added"
STATE_NOT_A_FIELD: Final = "not a field"
FOCUS_LINE: Final = "Not sharp? Turn the stand's focus knob, then T takes the frame again, or L for Live"
#: The 40x frame's title while Live goes: the newest frame is drawn, not the visit's (D11).
LIVE_TITLE: Final = "{title}; Live: L ends it, then T takes the field's frame"
#: Live's last frame once Live has ended: still not the field's.
LIVE_ENDED_TITLE: Final = "{title}; Live ended: T takes the field's frame"
#: A click in a Live frame, once Live has ended: the edit is made on the visit's frame only.
LIVE_FRAME_CLICK: Final = (
    "That frame is Live's: press T to take the field's frame, then click in it"
)
LIGHT_LINE: Final = "Light: the shutter opens for each frame only; channel {channel}, as set at the stand"
LIGHT_LEFT: Final = (
    "Light: the auto shutter is off, so the light stays as the stand has it; channel "
    "{channel}"
)
#: Live is a loop of snaps: with the auto shutter on, the shutter opens and closes around each
#: exposure, one after another until Live ends. Nothing holds it open.
LIGHT_LIVE: Final = (
    "Light: Live takes one frame after another until L ends it, the shutter opening for each; "
    "channel {channel}, as set at the stand"
)
#: No shutter role, or its auto shutter could not be read: neither of the two lines above.
LIGHT_UNKNOWN: Final = (
    "Light: smc cannot tell whether the shutter opens for each frame only; channel "
    "{channel}, as set at the stand"
)
CHANNEL_UNNAMED: Final = "(not named by the stand)"
NO_SHIFT_LINE: Final = (
    "No measured shift between the objectives: the stage goes to each field as chosen, "
    "and the list adds none"
)
TIME_LINE: Final = (
    "Key to image: {last:.2f} s (move {move:.2f} s, frame {frame:.2f} s); {n} fields: the "
    "first {first:.2f} s, then a median of {median:.2f} s. Target: 2 s, 1 s when all goes well"
)
#: The line before the first frame of a walk.
TIME_TARGET: Final = "Key to image: target 2 s a field, 1 s when all goes well"
CHOOSE_AGAIN_DROPS: Final = (
    "Choose again throws away your {n} edits of the fields: press it again within 10 s "
    "to go on"
)
#: How many names the problems' line spells before ``and {more} more``.
_NAMES_SHOWN: Final = 6

Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class FieldVisit:
    """Where the stage went for a field, and the frame it took there (D5).

    ``name`` is ``None`` for a point of the well's picture off every field. ``target_um`` is
    the stage's target (the stop plus the shift), ``reached_um`` the move's readback, ``None``
    when it did not return one. ``asked_s`` is ``time.monotonic()`` when the key or the click
    was received, so that the view takes key to image from the visit's own stamps (FM-326).
    ``problem`` is what went wrong, in words; ``""`` for nothing. ``auto_shutter`` is whether
    the core opens the shutter around each exposure, read beside the frame whatever the lamp
    reads; ``None`` when there is no shutter or the read raised (D12).
    """

    name: str | None
    well: str
    target_um: tuple[float, float]
    reached_um: tuple[float, float] | None
    frame_number: int | None
    asked_s: float
    move_s: float
    frame_s: float
    channel: str | None
    problem: str = ""
    auto_shutter: bool | None = None


def nudge_delta(side: Side, step_um: float, *, matrix: Matrix2) -> tuple[float, float]:
    """The stage offset that moves the field ``step_um`` toward ``side`` of the image (D9).

    The unit vector of ``M (1, 0)`` (right), ``M (-1, 0)``, ``M (0, -1)`` (up: row 0 is on top)
    or ``M (0, 1)``, times the step: the frame after the move shows what lay on that side,
    whatever the camera's turn or mirror.

    Raises:
        ValueError: ``step_um`` is not finite and positive, or the matrix's column for that
            side has no length.
    """
    if not (math.isfinite(step_um) and step_um > 0.0):
        raise ValueError(f"a step is a finite number above 0 um, got {step_um!r}")
    col, row = {"right": (1.0, 0.0), "left": (-1.0, 0.0), "up": (0.0, -1.0)}.get(
        side, (0.0, 1.0)
    )
    dx = matrix[0][0] * col + matrix[0][1] * row
    dy = matrix[1][0] * col + matrix[1][1] * row
    length = math.hypot(dx, dy)
    if not (math.isfinite(length) and length > 0.0):
        raise ValueError(f"the matrix {matrix!r} moves nothing toward {side}")
    return (dx / length * step_um, dy / length * step_um)


def click_delta(
    col_px: float, row_px: float, *, matrix: Matrix2, image_shape_px: tuple[int, int]
) -> tuple[float, float]:
    """The stage offset that brings the pixel ``(col_px, row_px)`` of the frame to its centre (D8)."""
    return stage_of_pixel(
        0.0, 0.0, col_px, row_px, matrix=matrix, image_shape_px=image_shape_px
    )


def field_at(route: RouteResult, well: str, x_um: float, y_um: float) -> str | None:
    """The field of ``well`` whose footprint holds the stage point, in the stops' frame; the first in the list's order, ``None`` for none."""
    height, width = route.image_shape_px
    for stop in route.positions:
        if stop.well != well:
            continue
        col, row = pixel_of_stage(
            stop.x_um,
            stop.y_um,
            x_um,
            y_um,
            matrix=route.matrix_um_per_px,
            image_shape_px=route.image_shape_px,
        )
        if -0.5 <= col <= width - 0.5 and -0.5 <= row <= height - 0.5:
            return stop.name
    return None


def frame_layers(
    route: RouteResult,
    visit: FieldVisit,
    shift_um: tuple[float, float] | None,
    allowed_edge_um: Sequence[Point],
    *,
    pixel_size_um: float,
) -> tuple[Overlay, ...]:
    """The 40x frame's layers, in its pixels: *Others*, every other field that reaches into it, named, and *Allowed*, the allowed area's edge where it crosses it (D10).

    The frame is centred on the visit's readback (its target when there is none); the other
    fields are the list's stops plus the shift, in the stops' frame plus the same shift as the
    stage, and ``allowed_edge_um`` is in the stops' frame too. A field's outline is held to
    the frame's edge, so that a record never grows the figure's range (FM-74); the camera is
    the fields' own, so an outline held to the frame is the part of it the frame shows.

    ``pixel_size_um`` is the shown frame's: the layers are in its pixels whether it is known
    or not (the view scales them), and an unknown size (0) draws them as well.
    """
    from smc.ui.image_view import Overlay

    del pixel_size_um  # the layers are in pixels either way; the view scales them
    dx, dy = shift_um if shift_um is not None else (0.0, 0.0)
    centre = visit.reached_um if visit.reached_um is not None else visit.target_um
    height, width = route.image_shape_px
    box = (-0.5, -0.5, width - 0.5, height - 0.5)
    rings: list[tuple[Point, ...]] = []
    names: list[str] = []
    for stop in route.positions:
        if stop.name == visit.name:
            continue
        corners = [
            _frame_pixel(route, centre, x + dx, y + dy)
            for x, y in footprint(
                stop.x_um,
                stop.y_um,
                matrix=route.matrix_um_per_px,
                image_shape_px=route.image_shape_px,
            )
        ]
        if not all(math.isfinite(c) and math.isfinite(r) for c, r in corners):
            continue
        cols = [c for c, _ in corners]
        rows = [r for _, r in corners]
        if max(cols) <= box[0] or min(cols) >= box[2]:
            continue
        if max(rows) <= box[1] or min(rows) >= box[3]:
            continue
        rings.append(tuple(_held(box, corner) for corner in corners))
        names.append(stop.name)
    edge = [_frame_pixel(route, centre, x + dx, y + dy) for x, y in allowed_edge_um]
    path = _longest_run_inside(edge, box)
    return (
        Overlay(
            "Others",
            "outlines",
            OVERLAP_COLOUR,
            tuple(rings),
            texts=tuple(names),
        ),
        Overlay("Allowed", "path", BAND_COLOUR, (tuple(path),)),
    )


def map_layers(
    canvas: Canvas,
    flips: MapFlips,
    geometry: WellGeometry,
    route: RouteResult,
    problems: Sequence[FieldProblem],
    *,
    well: str,
    band_um: float,
    current: str | None,
    stage_um: tuple[float, float] | None,
) -> tuple[Overlay, ...]:
    """The well's picture's layers, in its pixels: *Band*, *Fields* one colour a field with its order, and *Stage* (D10).

    A field is ``CURRENT_COLOUR`` when it is the one visited, ``OVERLAP_COLOUR`` when it is
    in an overlap, ``BAND_COLOUR`` when it reaches outside the allowed area, else
    ``FIELD_COLOUR``, in that order of precedence. ``stage_um`` is where the stage is, in the
    stops' frame (the readback less the shift); ``None`` draws no point. A stop or a point
    that is not a number is left out, and a corner past the picture is held to its edge
    (FM-74, FM-75).

    Raises:
        ValueError: ``band_um`` is negative or not finite (``outline_of``'s refusal).
    """
    from smc.ui.image_view import Overlay

    overlapping = {p.name for p in problems if p.kind == "overlap"} | {
        p.other for p in problems if p.kind == "overlap" and p.other is not None
    }
    outside = {p.name for p in problems if p.kind == "outside"}
    rings: list[tuple[Point, ...]] = []
    texts: list[str] = []
    colours: list[str] = []
    for stop in route.positions:
        if stop.well != well:
            continue
        corners = [
            _picture_pixel(canvas, flips, x, y)
            for x, y in footprint(
                stop.x_um,
                stop.y_um,
                matrix=route.matrix_um_per_px,
                image_shape_px=route.image_shape_px,
            )
        ]
        if any(corner is None for corner in corners):
            continue
        rings.append(tuple(_held_on(canvas, c) for c in corners if c is not None))
        texts.append(str(stop.order + 1))
        if stop.name == current:
            colours.append(CURRENT_COLOUR)
        elif stop.name in overlapping:
            colours.append(OVERLAP_COLOUR)
        elif stop.name in outside:
            colours.append(BAND_COLOUR)
        else:
            colours.append(FIELD_COLOUR)
    outer, inner = band_rings(canvas, flips, geometry, band_um=band_um)
    stage: tuple[tuple[Point, ...], ...] = ()
    if stage_um is not None:
        pixel = _picture_pixel(canvas, flips, *stage_um)
        if pixel is not None:
            stage = ((_held_on(canvas, pixel),),)
    return (
        Overlay("Band", "ring", BAND_COLOUR, (outer, inner)),
        Overlay(
            "Fields",
            "outlines",
            FIELD_COLOUR,
            tuple(rings),
            texts=tuple(texts),
            text_colour=CURRENT_COLOUR,
            colours=tuple(colours),
        ),
        Overlay("Stage", "points", CURRENT_COLOUR, stage),
    )


def problems_line(problems: Sequence[FieldProblem]) -> str:
    """D7's line over *Save*: how many overlaps and fields outside are left, named, or that there is none; never empty."""
    overlaps = [p for p in problems if p.kind == "overlap"]
    outside = [p for p in problems if p.kind == "outside"]
    if not problems:
        return NO_PROBLEM
    named = [f"{p.name} and {p.other}" for p in overlaps] + [p.name for p in outside]
    shown = ", ".join(named[:_NAMES_SHOWN])
    if len(named) > _NAMES_SHOWN:
        shown += f" and {len(named) - _NAMES_SHOWN} more"
    return PROBLEMS_LEFT.format(
        overlaps=_counted(len(overlaps), "overlap"),
        outside=_counted(len(outside), "field"),
        names=shown,
    )


def _counted(n: int, word: str) -> str:
    """``1 overlap``, ``0 overlaps``: the word follows the count."""
    return f"{n} {word}{'' if n == 1 else 's'}"


def light_line(
    channel: str | None, auto_shutter: bool | None, *, live: bool = False
) -> str:
    """D12's line: what the light does, and the channel the frames are taken in.

    Read while focusing, so it says what the sample is lit by: under Live, one exposure after
    another; with the auto shutter off, as the stand has it; an auto shutter nobody could read
    is said as such.
    """
    named = channel if channel else CHANNEL_UNNAMED
    if auto_shutter is False:
        return LIGHT_LEFT.format(channel=named)
    if auto_shutter is None:
        return LIGHT_UNKNOWN.format(channel=named)
    return (LIGHT_LIVE if live else LIGHT_LINE).format(channel=named)


def time_line(times: Sequence[tuple[float, float, float]]) -> str:
    """D13's line from a walk's times, each ``(key to image, move, frame)`` in seconds, the first the cold one."""
    if not times:
        return TIME_TARGET
    last, move, frame = times[-1]
    warm = sorted(t for t, _, _ in times[1:])
    median = (
        times[0][0]
        if not warm
        else (
            warm[len(warm) // 2]
            if len(warm) % 2
            else (warm[len(warm) // 2 - 1] + warm[len(warm) // 2]) / 2.0
        )
    )
    return TIME_LINE.format(
        last=last,
        move=move,
        frame=frame,
        n=len(times),
        first=times[0][0],
        median=median,
    )


def _frame_pixel(
    route: RouteResult, centre: tuple[float, float], x_um: float, y_um: float
) -> Point:
    return pixel_of_stage(
        centre[0],
        centre[1],
        x_um,
        y_um,
        matrix=route.matrix_um_per_px,
        image_shape_px=route.image_shape_px,
    )


def _held(box: tuple[float, float, float, float], point: Point) -> Point:
    col, row = point
    return (min(max(col, box[0]), box[2]), min(max(row, box[1]), box[3]))


def _picture_pixel(
    canvas: Canvas, flips: MapFlips, x_um: float, y_um: float
) -> Point | None:
    row, col = drawn_point(canvas, flips, x_um, y_um)
    if not (math.isfinite(row) and math.isfinite(col)):
        return None
    return (col, row)


def _held_on(canvas: Canvas, pixel: Point) -> Point:
    col, row = pixel
    return (
        max(0.0, min(float(canvas.width_px), col)),
        max(0.0, min(float(canvas.height_px), row)),
    )


def _clip(
    a: Point, b: Point, box: tuple[float, float, float, float]
) -> tuple[Point, Point] | None:
    """The part of the segment ``a``-``b`` inside ``box`` (Liang-Barsky), or ``None``."""
    x0, y0 = a
    dx, dy = b[0] - x0, b[1] - y0
    low, high = 0.0, 1.0
    for p, q in (
        (-dx, x0 - box[0]),
        (dx, box[2] - x0),
        (-dy, y0 - box[1]),
        (dy, box[3] - y0),
    ):
        if p == 0.0:
            if q < 0.0:
                return None
            continue
        t = q / p
        if p < 0.0:
            low = max(low, t)
        else:
            high = min(high, t)
        if low > high:
            return None
    return ((x0 + low * dx, y0 + low * dy), (x0 + high * dx, y0 + high * dy))


def _longest_run_inside(
    ring: Sequence[Point], box: tuple[float, float, float, float]
) -> list[Point]:
    """The longest connected piece of the closed polyline ``ring`` inside ``box``; ``[]`` for none.

    A wall's edge is 128 segments of a disc, each longer than a 40x frame, so its points alone
    rarely fall in the frame: each segment is clipped to it, and the pieces that join end to end
    make one run. The view draws one open line, so only the longest run is drawn.
    """
    finite = [p for p in ring if math.isfinite(p[0]) and math.isfinite(p[1])]
    if len(finite) < 2:
        return []
    runs: list[list[Point]] = []
    current: list[Point] = []
    closed = [*finite, finite[0]]
    for a, b in itertools.pairwise(closed):
        piece = _clip(a, b, box)
        if piece is None:
            if current:
                runs.append(current)
                current = []
            continue
        start, end = piece
        if current and current[-1] == start:
            current.append(end)
        else:
            if current:
                runs.append(current)
            current = [start, end]
    if current:
        runs.append(current)
    if len(runs) > 1 and runs[0][0] == runs[-1][-1]:
        # The ring is closed: a run that ends where the first began is one run.
        runs[0] = [*runs.pop(), *runs[0][1:]]
    return max(runs, key=_length) if runs else []


def _length(run: Sequence[Point]) -> float:
    return sum(math.dist(a, b) for a, b in itertools.pairwise(run))
