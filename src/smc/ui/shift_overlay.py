"""The shift's two frames overlaid, as a picture and its words: the part of the choice screen's second view that needs no page (m5 §37, #1056).

``objective-shift`` images each edge of a well's wall at the objective the cells were found
with (the **origin**) and at the one they are imaged with (the **target**) and measures what
moves the texture inside the well between the two (m3 §34.8). The operator sees it before the
list is saved: the two frames of an edge on the measure's own grid (``edge_overlay``, m3
§34.9 D22), the target moved by the edge's own shift, the origin in magenta and the target in
green, so that what the two objectives see alike is white or black and what they do not is
coloured. Where a drop or a speck coincides, the shift is right; where each is a magenta and a
green one side by side, it is not.

This module turns the record into that picture and its sentences and never raises for a record
or a file: every failure is the picture's words (D4, D6). Nothing here imports Panel or the stand:
the page draws what it returns (``ImageView.show_colour``). Of ``smc`` it reads the slot models,
``edge_overlay``, ``smc.run.files`` (a record's file name is data, FM-125) and the map's flips.

Two rules the module keeps, each from a failure of the project:

* **The picture is faced as the well is** (``drawn_grey``'s rule): the grid's rows run along
  +Y, so it is turned +Y up, then reversed in rows when the map draws Y backwards and in
  columns when it draws X backwards. A side is a stage direction, never a place on the screen
  (FM-189): ``wall_on_screen`` says where the wall lies once the flips are applied.
* **Each grid is stretched on its own.** The two contrast modes (phase at the 10x, DIC at the
  40x) have unrelated ranges, so each is mapped from its own 2nd to 98th percentile; a pixel
  that either grid does not hold is neutral grey, never a colour of the other.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

import numpy as np
import numpy.typing as npt
import tifffile

from smc.plugins.objective_shift.texture import (
    MIN_TEXTURE_RATIO,
    EdgeOverlay,
    edge_overlay,
)
from smc.plugins.slots import (
    ObjectiveShiftResult,
    ShiftEdge,
    WallFrame,
    WallSide,
)
from smc.run.files import resolve_in_run, retry_on_permission_error
from smc.ui.plate_drawing import MapFlips
from smc.ui.well_mosaic import words_of

__all__ = [
    "NEUTRAL_GREY",
    "SHIFT_APPLIED",
    "SHIFT_APPLIED_NAME",
    "SHIFT_EDGE_NAME",
    "SHIFT_EDGE_OPTION",
    "SHIFT_LEGEND",
    "SHIFT_NONE",
    "SHIFT_NOT_KEPT",
    "SHIFT_NOT_MEASURED",
    "SHIFT_NO_COMMON",
    "SHIFT_NO_FRAMES",
    "SHIFT_PLATE",
    "SHIFT_SWITCH",
    "SHIFT_SWITCH_NAME",
    "SHIFT_TITLE",
    "SHIFT_UNREADABLE",
    "SHIFT_WALKED",
    "SHIFT_WORDS",
    "SHIFT_ZOOM_HINT",
    "STRETCH_PERCENTILES",
    "EdgeChoice",
    "EdgePicture",
    "colour_overlay",
    "default_edge",
    "draw_edge",
    "edge_choices",
    "legend_of",
    "read_edge_frame",
    "wall_on_screen",
]

#: What a pixel that either grid does not hold is, in the three channels: the middle of 0..255,
#: the picture's "nothing to say" that is neither the origin's colour nor the target's.
NEUTRAL_GREY: Final = 128
#: Each grid is stretched from these two percentiles of its finite pixels to 0..255, clipped.
STRETCH_PERCENTILES: Final = (2.0, 98.0)
#: Two frames of an edge taken this far apart (``ShiftEdge.moved_um``) say that the second
#: objective walked: the stage's repeatability is in this edge's shift.
SHIFT_WALKED_UM: Final = 1.0

#: The names a browser script (``/ui-check``) finds the page's three controls by.
SHIFT_SWITCH_NAME: Final = "smc-tool-shift-switch"
SHIFT_APPLIED_NAME: Final = "smc-tool-shift-applied"
SHIFT_EDGE_NAME: Final = "smc-tool-shift-edge"

# The texts (m5 §37.2 D1 to D5), ASCII (FM-20): ``um`` for the micrometre as §33's and §34's lines.
SHIFT_SWITCH: Final = ("The fields", "The shift")
SHIFT_APPLIED: Final = ("With the shift", "Without the shift")
SHIFT_EDGE_OPTION: Final = "{well} {side} (wall at the {where}): {what}"
SHIFT_EDGE_WHAT: Final = "{dx:+.1f}, {dy:+.1f} um"
SHIFT_EDGE_NO_SHIFT: Final = "no shift"
SHIFT_EDGE_NOT_MEASURED: Final = "not measured"
SHIFT_TITLE: Final = (
    "{well}, {side} wall: {origin} (magenta) and {target} (green), {state}"
)
SHIFT_STATE_APPLIED: Final = "shift ({dx:+.1f}, {dy:+.1f}) um applied"
SHIFT_STATE_UNMOVED: Final = "as the stage read them, no shift applied"
#: The title of a picture that is not drawn (D4): the sentence under it says why.
SHIFT_TITLE_NOTHING: Final = "{well}, {side} wall: nothing to overlay"
SHIFT_LEGEND: Final = (
    "Magenta: what {origin} sees. Green: what {target} sees. Drops and dirt that coincide "
    "are white or black; where they do not, they are magenta or green. The wall looks "
    "different at the two objectives, so read the picture inside the well, away from the "
    "wall. Shown: the texture the shift was measured on."
)
SHIFT_WORDS: Final = (
    "{target} sees this edge ({dx:+.1f}, {dy:+.1f}) um from {origin}: the best match is "
    "{ratio:.1f} times the next ({asked:g} asked), correlation {peak:.2f}."
)
#: When a record holds a shift and not the match it came from (it always does today).
SHIFT_WORDS_BARE: Final = (
    "{target} sees this edge ({dx:+.1f}, {dy:+.1f}) um from {origin}."
)
SHIFT_WALKED: Final = " The stage moved {moved:.1f} um between the two frames."
SHIFT_PLATE: Final = (
    " The list adds ({px:+.1f}, {py:+.1f}) um, {apart:.1f} um from this edge's."
)
SHIFT_NONE: Final = "This edge gave no shift: {problem}. Its two frames are shown as the stage read them."
SHIFT_NOT_MEASURED: Final = "This edge was not measured: {problem}."
SHIFT_NO_FRAMES: Final = (
    "This run did not keep the frames of this edge: there is nothing to overlay."
)
SHIFT_UNREADABLE: Final = "The frames of this edge could not be read: {words}."
SHIFT_NOT_KEPT: Final = (
    "This record did not keep the two objectives' calibrations (an older smc measured it): "
    "run objective-shift again to see its frames overlaid."
)
SHIFT_NO_COMMON: Final = "With this shift the two frames hold no region in common."
SHIFT_NO_EDGE: Final = "The record holds no {side} edge of {well}."
SHIFT_ZOOM_HINT: Final = (
    "Wheel: zoom in ({um:.2f} um a pixel); Enlarge: the whole window"
)

#: Said in place of a reason the record does not give (a record gone wrong is data, FM-125).
_NO_REASON: Final = "the record gives no reason"

_Where = Literal["top", "bottom", "left", "right"]


@dataclass(frozen=True, slots=True)
class EdgeChoice:
    """One edge of the record as the select offers it: ``label`` is ``SHIFT_EDGE_OPTION``'s text, ``has_shift`` whether its texture gave a shift."""

    well: str
    side: WallSide
    label: str
    has_shift: bool


@dataclass(frozen=True, slots=True)
class EdgePicture:
    """What the view shows for one edge: ``image`` is ``(h, w, 3)`` ``uint8`` or ``None`` (nothing to draw), ``words`` the edge's line (D5) or the case's sentence (D4)."""

    image: npt.NDArray[np.uint8] | None
    pixel_size_um: float
    title: str
    words: str


def wall_on_screen(side: WallSide, flips: MapFlips) -> _Where:
    """Where the wall of ``side`` lies on the picture, once the map's flips are applied (FM-189).

    The picture is faced +Y up and +X right, then reversed in rows when ``flips.y`` and in
    columns when ``flips.x``: the wall at ``+Y`` is at the top unless Y is drawn backwards.
    """
    if side in ("+Y", "-Y"):
        up = (side == "+Y") != flips.y
        return "top" if up else "bottom"
    right = (side == "+X") != flips.x
    return "right" if right else "left"


def _shift_of(edge: ShiftEdge) -> tuple[float, float] | None:
    """The edge's own texture shift, ``None`` when its texture gave none or the edge has no texture."""
    if edge.texture is None:
        return None
    return edge.texture.shift_xy_um


def _not_measured_reason(edge: ShiftEdge) -> str | None:
    """Why the edge has nothing to overlay (D4's third row), ``None`` when it was measured: a ``problem``, one frame or the texture missing."""
    if edge.problem is not None:
        return edge.problem
    if edge.origin is None or edge.target is None:
        return "one of the two objectives found no wall to image"
    if edge.texture is None:
        return "the edge holds no texture measure"
    return None


def edge_choices(
    result: ObjectiveShiftResult, flips: MapFlips
) -> tuple[EdgeChoice, ...]:
    """Every edge of the record, in its own order (the wells as measured, the edges as taken), as the select lists them (D7).

    Each says its well, its side, where the wall lies on the screen and the edge's shift, or
    ``no shift`` (the texture did not tell) or ``not measured``.
    """
    choices: list[EdgeChoice] = []
    for well in result.wells:
        for edge in well.edges:
            shift = _shift_of(edge)
            if _not_measured_reason(edge) is not None:
                what = SHIFT_EDGE_NOT_MEASURED
            elif shift is None:
                what = SHIFT_EDGE_NO_SHIFT
            else:
                what = SHIFT_EDGE_WHAT.format(dx=shift[0] + 0.0, dy=shift[1] + 0.0)
            choices.append(
                EdgeChoice(
                    well=well.well,
                    side=edge.side,
                    label=SHIFT_EDGE_OPTION.format(
                        well=well.well,
                        side=edge.side,
                        where=wall_on_screen(edge.side, flips),
                        what=what,
                    ),
                    has_shift=shift is not None and _not_measured_reason(edge) is None,
                )
            )
    return tuple(choices)


def default_edge(choices: tuple[EdgeChoice, ...]) -> EdgeChoice | None:
    """The edge the view opens on: the first with a shift, else the first (D7); ``None`` for a record with no edge."""
    for choice in choices:
        if choice.has_shift:
            return choice
    return choices[0] if choices else None


def legend_of(result: ObjectiveShiftResult) -> str:
    """The legend under the picture (D5): the two colours, what coincidence looks like, where to read."""
    return SHIFT_LEGEND.format(origin=result.origin, target=result.target)


def _stretched(grid: npt.NDArray[np.float64]) -> npt.NDArray[np.uint8]:
    """The grid from its own 2nd to 98th percentile of its finite pixels to 0..255, clipped; a grid that is flat or holds nothing is mid grey.

    Not a comparison of a ``NaN`` (FM-131): the finite pixels are selected first.
    """
    finite = np.isfinite(grid)
    flat = np.full(grid.shape, NEUTRAL_GREY, dtype=np.uint8)
    if not bool(finite.any()):
        return flat
    bounds = np.percentile(grid[finite], STRETCH_PERCENTILES)
    low, high = float(bounds[0]), float(bounds[1])
    if not high > low:
        return flat
    scaled: npt.NDArray[np.float64] = (np.where(finite, grid, low) - low) * (
        255.0 / (high - low)
    )
    stretched: npt.NDArray[np.uint8] = np.rint(np.clip(scaled, 0.0, 255.0)).astype(
        np.uint8
    )
    return stretched


def colour_overlay(overlay: EdgeOverlay, flips: MapFlips) -> npt.NDArray[np.uint8]:
    """The overlay as ``(h, w, 3)`` ``uint8``: ``(R, G, B) = (origin, target, origin)``, faced as the well is (D2).

    Each grid is stretched on its own; where both are bright the three channels are, so the
    pixel is white, and where both are dark it is black; where only the origin is bright it is
    magenta, and where only the target is it is green. A pixel that is ``NaN`` in either grid is
    ``NEUTRAL_GREY`` in all three: what one frame did not see is no colour of the other.
    """
    origin = _stretched(overlay.origin)
    target = _stretched(overlay.target)
    holds = np.isfinite(overlay.origin) & np.isfinite(overlay.target)
    picture = np.stack((origin, target, origin), axis=-1)
    picture[~holds] = NEUTRAL_GREY
    # Rows run along +Y: turned +Y up first, then as ``drawn_grey`` flips the well's picture.
    picture = picture[::-1, :, :]
    if flips.y:
        picture = picture[::-1, :, :]
    if flips.x:
        picture = picture[:, ::-1, :]
    return np.ascontiguousarray(picture)


def read_edge_frame(
    run_dir: Path, folder: str, role: Literal["origin", "target"], frame: WallFrame
) -> npt.NDArray[Any]:
    """One frame of an edge from the run folder, by the record's own names: ``<folder>/<role>/<file>``.

    A record's file name is data (FM-125): a path that leaves the run folder is refused by
    ``resolve_in_run``, and the path is POSIX text whatever the OS (FM-24). A permission
    error (an antivirus holding the file) is tried five times, any other error at once.

    Raises:
        ValueError: The frame names no file, the path leaves the run folder, or the file is
            not a 2-D picture (its shape is in the message).
        OSError: The file is missing or cannot be read.
        Exception: Whatever ``tifffile`` says of a file that is not a readable TIFF.
    """
    if not frame.file:
        raise ValueError("the record names no file for this frame")
    path = resolve_in_run(run_dir, f"{folder}/{role}/{frame.file}")
    pixels = np.asarray(retry_on_permission_error(lambda: tifffile.imread(path)))
    if pixels.ndim != 2:
        raise ValueError(f"the frame is not a 2-D picture: its shape is {pixels.shape}")
    return pixels


def _nothing(well: str, side: WallSide, words: str) -> EdgePicture:
    return EdgePicture(
        image=None,
        pixel_size_um=0.0,
        title=SHIFT_TITLE_NOTHING.format(well=well, side=side),
        words=words,
    )


def _edge_of(
    result: ObjectiveShiftResult, well: str, side: WallSide
) -> ShiftEdge | None:
    for shift_well in result.wells:
        if shift_well.well != well:
            continue
        for edge in shift_well.edges:
            if edge.side == side:
                return edge
    return None


def draw_edge(
    result: ObjectiveShiftResult,
    run_dir: Path,
    well: str,
    side: WallSide,
    *,
    applied: bool,
    flips: MapFlips,
    list_adds_xy_um: tuple[float, float] | None,
) -> EdgePicture:
    """The picture and the words of one edge: its two frames overlaid with its own shift (``applied``) or as the stage read them (D2 to D5).

    ``list_adds_xy_um`` is the shift the list adds (``offset_for``, the list's own rule),
    ``None`` when it adds none: the words then say how far the edge's lies from it.

    Never raises for a record or a file (D6): the five cases of D4 are the picture's title
    and words, an edge that gave no shift is drawn unmoved with the record's reason, and a
    failure of the files is the system's words with no path of this PC (FM-50).
    """
    edge = _edge_of(result, well, side)
    if edge is None:
        return _nothing(well, side, SHIFT_NO_EDGE.format(side=side, well=well))
    origin_matrix = result.origin_matrix_um_per_px
    target_matrix = result.target_matrix_um_per_px
    if origin_matrix is None or target_matrix is None:
        return _nothing(well, side, SHIFT_NOT_KEPT)
    reason = _not_measured_reason(edge)
    if reason is not None:
        return _nothing(well, side, SHIFT_NOT_MEASURED.format(problem=reason))
    origin, target, texture = edge.origin, edge.target, edge.texture
    assert origin is not None
    assert target is not None
    assert texture is not None
    if result.folder is None or origin.file is None or target.file is None:
        return _nothing(well, side, SHIFT_NO_FRAMES)
    try:
        origin_frame = read_edge_frame(run_dir, result.folder, "origin", origin)
        target_frame = read_edge_frame(run_dir, result.folder, "target", target)
    except Exception as exc:
        return _nothing(
            well, side, SHIFT_UNREADABLE.format(words=words_of(exc, run_dir))
        )
    shift = texture.shift_xy_um
    moved = shift if applied and shift is not None else (0.0, 0.0)
    try:
        overlay = edge_overlay(
            origin_frame,
            origin_matrix,
            (origin.x_um, origin.y_um),
            target_frame,
            target_matrix,
            (target.x_um, target.y_um),
            shift_xy_um=moved,
        )
    except ValueError as exc:
        return _nothing(
            well, side, SHIFT_UNREADABLE.format(words=words_of(exc, run_dir))
        )
    state = (
        SHIFT_STATE_APPLIED.format(dx=moved[0] + 0.0, dy=moved[1] + 0.0)
        if shift is not None and applied
        else SHIFT_STATE_UNMOVED
    )
    title = SHIFT_TITLE.format(
        well=well,
        side=side,
        origin=result.origin,
        target=result.target,
        state=state,
    )
    if shift is None:
        words = SHIFT_NONE.format(problem=texture.problem or _NO_REASON)
    else:
        words = _words_of_the_shift(result, edge, shift, list_adds_xy_um)
    nothing_in_common = not bool(
        (np.isfinite(overlay.origin) & np.isfinite(overlay.target)).any()
    )
    if nothing_in_common:
        words = f"{SHIFT_NO_COMMON} {words}"
    return EdgePicture(
        image=colour_overlay(overlay, flips),
        pixel_size_um=overlay.step_um,
        title=title,
        words=words,
    )


def _words_of_the_shift(
    result: ObjectiveShiftResult,
    edge: ShiftEdge,
    shift: tuple[float, float],
    list_adds_xy_um: tuple[float, float] | None,
) -> str:
    """The edge's line (D5): the shift, the match it came from, the walk between its frames, and how far it lies from the shift the list adds."""
    texture = edge.texture
    assert texture is not None
    dx, dy = shift[0] + 0.0, shift[1] + 0.0
    if texture.ratio is None or texture.peak is None:
        words = SHIFT_WORDS_BARE.format(
            target=result.target, origin=result.origin, dx=dx, dy=dy
        )
    else:
        words = SHIFT_WORDS.format(
            target=result.target,
            origin=result.origin,
            dx=dx,
            dy=dy,
            ratio=texture.ratio,
            asked=MIN_TEXTURE_RATIO,
            peak=texture.peak,
        )
    if edge.moved_um is not None and edge.moved_um >= SHIFT_WALKED_UM:
        words += SHIFT_WALKED.format(moved=edge.moved_um)
    if list_adds_xy_um is not None:
        words += SHIFT_PLATE.format(
            px=list_adds_xy_um[0] + 0.0,
            py=list_adds_xy_um[1] + 0.0,
            apart=math.dist(shift, list_adds_xy_um),
        )
    return words
