"""The cell classes over the editor's 40x frame: what is drawn, what a click does, what the line says (m5 §41, #1075).

Pure: no Panel and no device call. The session writes what a click means from here and the page
draws from here, so that a box, the click on it and the line under the frame cannot disagree.

**The classes are a proposal the user corrects** (D4, D9). A click on a cell gives it the next
class in the model's order, then *not a cell*, then the first again; a click off every cell adds
one of the first class, which the same clicks change and take away past the last class. A box's
cell is the *smallest* one under the click, so a small cell inside a large box can be reached. An
added cell has no box, since the user gave a point: it is drawn and clicked as a square with the
median side of the frame's proposed boxes.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from smc.run import CellChange
from smc.ui.frames import Box

if TYPE_CHECKING:
    from datetime import datetime

    from smc.plugins.cells.propose import FrameProposal
    from smc.run import CellsCheck

__all__ = [
    "ADDED_CELL_PX",
    "ADDED_CELL_UM",
    "CELLS_REASON_CHARS",
    "CELL_COLOURS",
    "CHECKED",
    "CHECKED_BEFORE",
    "CHOSEN_AGAIN",
    "CLICK_HINT",
    "FRAME_OFF_FIELD",
    "LOOKING",
    "NOT_A_CELL",
    "NOT_A_CELL_COLOUR",
    "NOT_CHECKED",
    "NOT_YET",
    "NO_CLASSES",
    "NO_LIVE_CELLS",
    "OFF_FRAME",
    "FieldCells",
    "ShownCell",
    "cell_at",
    "cell_boxes",
    "cells_line",
    "click_change",
    "next_label",
    "shown_cells",
]

#: The reason of a model that did not answer is cut to this (D3, D10).
CELLS_REASON_CHARS: Final = 200
#: The side of an added cell when the frame has no proposed box: in um, and in pixels when
#: the pixel size is unknown (D9).
ADDED_CELL_UM: Final = 25.0
ADDED_CELL_PX: Final = 100.0

#: The colour of a class, by its place in the model's order: chosen to read on the light grey of
#: a bright-field frame, as outline and as 11 px text, and apart from the editor's red, orange
#: and lime (D9). ``smc.data.draw``'s are for a mosaic on black and do not.
CELL_COLOURS: Final = (
    "#0057b8",
    "#8e24aa",
    "#6d4c41",
    "#00695c",
    "#283593",
    "#2e7d32",
)
NOT_A_CELL_COLOUR: Final = "#616161"

# --- the words, ASCII (FM-20) ----------------------------------------------------------------

LOOKING: Final = "Looking for the cells"
NO_CLASSES: Final = "No classes: {reason}"
NOT_A_CELL: Final = "not a cell"
CHECKED: Final = "checked"
NOT_CHECKED: Final = "not checked"
CHECKED_BEFORE: Final = "checked before on another frame"
CLICK_HINT: Final = "A click on a cell changes its class; off every cell it adds one"
#: A click or a ``V`` before the classes of the frame are there (D4).
NOT_YET: Final = "The classes of this frame are not there yet"
#: A click or a ``V`` while Live goes: the newest frame is not the one judged (D4).
NO_LIVE_CELLS: Final = (
    "No cell is judged under Live: L ends it, then T takes the field's frame"
)
OFF_FRAME: Final = "That point is outside the frame: nothing was changed"
#: A click or a ``V`` on a frame that was not taken at the field it is named for (m5 §43 D1):
#: the stage had moved without the editor, or a move stopped short of the field.
FRAME_OFF_FIELD: Final = (
    "This frame was not taken at {name}, nothing was changed: press N or P, or click it on "
    "the well's picture, to go there again"
)
#: A click or a ``V`` on a frame of a list the run document no longer holds (m5 §43 D2).
CHOSEN_AGAIN: Final = (
    "The fields were chosen again since this frame was taken, nothing was changed: press N "
    "or P to go to one"
)


@dataclass(frozen=True, slots=True)
class FieldCells:
    """The frame's cells as the session knows them: the model's proposal and the user's check.

    ``check`` is ``None`` until something was judged on this frame, and ``before`` says that
    another frame of this field was judged.
    """

    proposal: FrameProposal
    check: CellsCheck | None
    before: bool


@dataclass(frozen=True, slots=True)
class ShownCell:
    """A cell as drawn and clicked; ``label`` ``None`` is *not a cell*, ``score`` ``None`` an added cell."""

    cell: int
    label: str | None
    score: float | None
    by_user: bool
    box_px: tuple[float, float, float, float]


def shown_cells(cells: FieldCells, *, pixel_size_um: float) -> tuple[ShownCell, ...]:
    """The frame's cells: the model's proposal with the user's changes; ``()`` while there is none.

    ``pixel_size_um`` is the frame's, ``0`` when unknown; it sizes an added cell only when the
    frame has no proposed box to take the side from.
    """
    check = cells.check
    if check is None:
        if cells.proposal.state != "done":
            return ()
        return tuple(
            ShownCell(
                index,
                found.label,
                found.score,
                False,
                (found.row0_px, found.col0_px, found.row1_px, found.col1_px),
            )
            for index, found in enumerate(cells.proposal.cells)
        )
    return _judged(check, pixel_size_um)


def _judged(check: CellsCheck, pixel_size_um: float) -> tuple[ShownCell, ...]:
    """The cells of a check as they read now, an added one as its square."""
    side = _added_side([c.box_px for c in check.proposed], pixel_size_um)
    shown: list[ShownCell] = []
    for label in check.labels():
        box = label.box_px
        if box is None:
            box = _square(label.at_px, side, check.image_shape_px)
            score = None
        else:
            score = check.proposed[label.cell].score
        shown.append(ShownCell(label.cell, label.label, score, label.by_user, box))
    return tuple(shown)


def _square(
    at_px: tuple[float, float], side: float, shape_px: tuple[int, int]
) -> tuple[float, float, float, float]:
    """An added cell's box: ``side`` around its point, cut at the frame's edges.

    A box past the edge would widen the picture's range in the browser, and the frame would
    shrink when the cell is added.
    """
    row, col = at_px
    height, width = shape_px
    half = side / 2.0
    return (
        max(row - half, 0.0),
        max(col - half, 0.0),
        min(row + half, float(height)),
        min(col + half, float(width)),
    )


def _added_side(
    boxes: Sequence[tuple[float, float, float, float]], pixel_size_um: float
) -> float:
    """The side of an added cell, in pixels: the median of the proposed boxes' sides (D9)."""
    if boxes:
        return float(
            statistics.median(
                ((row1 - row0) + (col1 - col0)) / 2.0
                for row0, col0, row1, col1 in boxes
            )
        )
    if pixel_size_um > 0.0:
        return ADDED_CELL_UM / pixel_size_um
    return ADDED_CELL_PX


def cell_at(shown: Sequence[ShownCell], row: float, col: float) -> int | None:
    """The ``cell`` of the smallest box holding the point, edges included; of equals the later, on top."""
    best: int | None = None
    best_area = 0.0
    for cell in shown:
        row0, col0, row1, col1 = cell.box_px
        if row0 <= row <= row1 and col0 <= col <= col1:
            area = (row1 - row0) * (col1 - col0)
            if best is None or area <= best_area:
                best, best_area = cell.cell, area
    return best


def next_label(label: str | None, classes: Sequence[str], *, added: bool) -> str | None:
    """The class a click gives a cell that reads ``label``: the next one, ``None`` past the last (D4).

    ``None`` is *not a cell* for a proposed cell, which the next click makes the first class
    again, and the end of an added one, which stays taken away.
    """
    if label is None:
        if added or not classes:
            return None
        return classes[0]
    if label not in classes:
        return classes[0] if classes else None
    place = classes.index(label) + 1
    return classes[place] if place < len(classes) else None


def click_change(
    check: CellsCheck, row: float, col: float, *, utc: datetime
) -> CellChange | None:
    """What a click at the frame's pixel ``(row, col)`` changes (D4); ``None`` when the model names no class.

    The cell there takes its next class; off every cell one is added, of the first class,
    with the next index after the proposed cells and the added ones, never given again.
    """
    shown = _judged(check, check.pixel_size_um)
    index = cell_at(shown, row, col)
    if index is None:
        if not check.classes:
            return None
        added = sum(change.at_px is not None for change in check.changes)
        return CellChange(
            cell=len(check.proposed) + added,
            to=check.classes[0],
            at_px=(row, col),
            utc=utc,
        )
    label = next(cell.label for cell in shown if cell.cell == index)
    to = next_label(label, check.classes, added=index >= len(check.proposed))
    return CellChange(cell=index, to=to, utc=utc)


def cell_boxes(shown: Sequence[ShownCell], classes: Sequence[str]) -> tuple[Box, ...]:
    """The boxes to draw: each in its class's colour, with the class and the score, or who said it."""
    return tuple(_box(cell, classes) for cell in shown)


def _box(cell: ShownCell, classes: Sequence[str]) -> Box:
    colour = NOT_A_CELL_COLOUR
    if cell.label is None:
        text = NOT_A_CELL
    else:
        if cell.label in classes:
            colour = CELL_COLOURS[classes.index(cell.label) % len(CELL_COLOURS)]
        if cell.by_user or cell.score is None:
            text = f"{cell.label} (you)"
        else:
            text = f"{cell.label} {cell.score:.2f}"
    row0, col0, row1, col1 = cell.box_px
    return Box(row0, col0, row1, col1, colour, text)


def cells_line(cells: FieldCells | None, *, mode: bool) -> str:
    """The line under the frame (D10); ``""`` when the frame has no classes to speak of.

    The counts are the model's, of its proposal; what the user changed is said apart.
    """
    if cells is None:
        return ""
    before = [CHECKED_BEFORE] if cells.before else []
    proposal = cells.proposal
    if cells.check is None:
        if proposal.state == "looking":
            return "; ".join([LOOKING, *before])
        if proposal.state == "failed":
            reason = " ".join(proposal.problem.split())[:CELLS_REASON_CHARS]
            return "; ".join([NO_CLASSES.format(reason=reason), *before])
    parts = [_counts(cells)]
    check = cells.check
    if check is not None:
        changed = sum(label.by_user for label in check.labels())
        if changed:
            parts.append(f"{changed} changed by you")
    accepted = check is not None and check.accepted_utc is not None
    parts.append(CHECKED if accepted else NOT_CHECKED)
    parts += before
    if mode:
        parts.append(CLICK_HINT)
    return "; ".join(parts)


def _counts(cells: FieldCells) -> str:
    """``7 cells: 5 single, 1 doublet, 1 debris (the model's, 0.84 s after the image)``."""
    check = cells.check
    if check is None:
        found = [detection.label for detection in cells.proposal.cells]
        classes = cells.proposal.classes
    else:
        found = [cell.label for cell in check.proposed]
        classes = check.classes
    total = len(found)
    head = f"{total} {'cell' if total == 1 else 'cells'}"
    of_each = [f"{found.count(name)} {name}" for name in classes if found.count(name)]
    if of_each:
        head = f"{head}: {', '.join(of_each)}"
    if cells.proposal.state != "done":
        return head
    return f"{head} (the model's, {cells.proposal.after_s:.2f} s after the image)"
