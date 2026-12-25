"""The classes drawn over the editor's 40x frame: what is shown, what a click does, what the line says (m5 §41, #1075)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest

from smc.inference.detector import Detection
from smc.plugins.cells.propose import FrameProposal
from smc.run import CellChange, CellsCheck, CheckedCell, ReadRecord
from smc.ui.field_cells import (
    ADDED_CELL_PX,
    ADDED_CELL_UM,
    CELL_COLOURS,
    CELLS_REASON_CHARS,
    NOT_A_CELL_COLOUR,
    FieldCells,
    ShownCell,
    cell_at,
    cell_boxes,
    cells_line,
    click_change,
    next_label,
    shown_cells,
)
from smc.ui.field_editor import OVERLAP_COLOUR

CLASSES = ("single", "doublet", "debris")
T0 = datetime(2026, 12, 25, 9, 0, tzinfo=timezone.utc)
CELLS = (
    Detection(10.0, 10.0, 30.0, 30.0, "single", 0.93),
    Detection(100.0, 100.0, 140.0, 120.0, "doublet", 0.81),
)


def _proposal(**fields: Any) -> FrameProposal:
    values: dict[str, Any] = {
        "number": 3,
        "state": "done",
        "classes": CLASSES,
        "cells": CELLS,
        "after_s": 0.84,
    }
    values.update(fields)
    return FrameProposal(**values)


def _check(*changes: CellChange, accepted: bool = False, **fields: Any) -> CellsCheck:
    values: dict[str, Any] = {
        "field": "B2_r000",
        "well": "B2",
        "proposal": ReadRecord(plugin="route", attempt="r1"),
        "taken_utc": T0,
        "stage_um": (0.0, 0.0),
        "pixel_size_um": 0.25,
        "image_shape_px": (512, 512),
        "channel": None,
        "frame": "cells/checked/a.tif",
        "frame_sha256": "0" * 64,
        "model": "cell-classes-v2",
        "identity": "abc",
        "runs_on": "local:cpu",
        "device": "cpu",
        "score_threshold": 0.5,
        "max_overlap": 0.7,
        "seconds": 0.3,
        "classes": CLASSES,
        "proposed": tuple(
            CheckedCell(
                box_px=(d.row0_px, d.col0_px, d.row1_px, d.col1_px),
                label=d.label,
                score=d.score,
            )
            for d in CELLS
        ),
        "changes": changes,
        "accepted_utc": T0 if accepted else None,
    }
    values.update(fields)
    return CellsCheck(**values)


def _change(
    cell: int, to: str | None, at_px: tuple[float, float] | None = None
) -> CellChange:
    return CellChange(cell=cell, to=to, at_px=at_px, utc=T0)


def _found(check: CellsCheck | None = None, **proposal: Any) -> FieldCells:
    return FieldCells(proposal=_proposal(**proposal), check=check, before=False)


def test_the_round_of_classes() -> None:
    # A proposed cell goes round: the classes in the model's order, not a cell, the first again.
    label: str | None = "single"
    seen = []
    for _ in range(5):
        label = next_label(label, CLASSES, added=False)
        seen.append(label)
    assert seen == ["doublet", "debris", None, "single", "doublet"]
    # An added cell is taken away past the last class, and is then not shown.
    assert next_label("single", CLASSES, added=True) == "doublet"
    assert next_label("debris", CLASSES, added=True) is None
    assert next_label(None, CLASSES, added=True) is None
    assert next_label("blob", CLASSES, added=False) == "single"
    assert next_label(None, (), added=False) is None


def test_the_smallest_box_under_the_click() -> None:
    shown = (
        ShownCell(0, "single", 0.9, False, (0.0, 0.0, 100.0, 100.0)),
        ShownCell(1, "doublet", 0.8, False, (10.0, 10.0, 40.0, 40.0)),
        ShownCell(2, "debris", 0.7, False, (10.0, 10.0, 40.0, 40.0)),
    )

    assert cell_at(shown, 50.0, 50.0) == 0
    assert cell_at(shown, 20.0, 20.0) == 2, "of equal boxes the later one, on top"
    assert cell_at(shown, 40.0, 40.0) == 2, "the edge is inside"
    assert cell_at(shown, 100.0, 100.0) == 0
    assert cell_at(shown, 100.5, 50.0) is None
    assert cell_at((), 0.0, 0.0) is None


def test_the_proposed_cells_are_shown_with_their_scores_and_the_user_s_classes() -> (
    None
):
    assert shown_cells(_found(), pixel_size_um=0.25) == (
        ShownCell(0, "single", 0.93, False, (10.0, 10.0, 30.0, 30.0)),
        ShownCell(1, "doublet", 0.81, False, (100.0, 100.0, 140.0, 120.0)),
    )
    check = _check(_change(0, "debris"), _change(1, None))
    assert shown_cells(_found(check), pixel_size_um=0.25) == (
        ShownCell(0, "debris", 0.93, True, (10.0, 10.0, 30.0, 30.0)),
        ShownCell(1, None, 0.81, True, (100.0, 100.0, 140.0, 120.0)),
    )


def test_nothing_is_shown_before_the_classes_are_there() -> None:
    assert shown_cells(_found(state="looking", cells=()), pixel_size_um=0.25) == ()
    assert shown_cells(_found(state="failed", cells=()), pixel_size_um=0.25) == ()


def test_an_added_cell_is_drawn_at_the_median_side() -> None:
    added = _change(2, "debris", (200.0, 300.0))
    # The sides of the proposed boxes are 20 and 30 px: the median of the two is 25.
    shown = shown_cells(_found(_check(added)), pixel_size_um=0.25)
    assert shown[-1] == ShownCell(2, "debris", None, True, (187.5, 287.5, 212.5, 312.5))
    # Without a box: ADDED_CELL_UM, in pixels of the frame, and ADDED_CELL_PX when unknown.
    check = _check(_change(0, "single", (200.0, 300.0)), proposed=())
    empty = FieldCells(proposal=_proposal(cells=()), check=check, before=False)
    half = ADDED_CELL_UM / 0.25 / 2
    assert shown_cells(empty, pixel_size_um=0.25)[0].box_px == (
        200.0 - half,
        300.0 - half,
        200.0 + half,
        300.0 + half,
    )
    half = ADDED_CELL_PX / 2
    assert shown_cells(empty, pixel_size_um=0.0)[0].box_px == (
        200.0 - half,
        300.0 - half,
        200.0 + half,
        300.0 + half,
    )


def test_an_added_cell_at_the_edge_is_cut_to_the_frame() -> None:
    # A box past the frame's edge would widen the picture's range in the browser.
    check = _check(
        _change(2, "single", (5.0, 508.0)),
    )

    box = shown_cells(_found(check), pixel_size_um=0.25)[-1].box_px

    assert box == (0.0, 495.5, 17.5, 512.0)


def test_an_added_cell_taken_away_is_not_shown() -> None:
    check = _check(_change(2, "single", (200.0, 300.0)), _change(2, None))

    assert [c.cell for c in shown_cells(_found(check), pixel_size_um=0.25)] == [0, 1]


def _clicked(
    check: CellsCheck, row: float, col: float
) -> tuple[CellsCheck, CellChange]:
    change = click_change(check, row, col, utc=T0)
    assert change is not None
    taken = CellsCheck.model_validate(
        dict(check) | {"changes": (*check.changes, change)}
    )
    return taken, change


def test_added_cells_are_clicked_round_and_their_index_is_never_given_again() -> None:
    check = _check()
    check, first = _clicked(check, 300.0, 300.0)
    check, second = _clicked(check, 400.0, 400.0)

    said = [(first.cell, first.to), (second.cell, second.to)]
    for _ in range(3):  # the first added one, clicked round until it is taken away
        check, change = _clicked(check, 300.0, 300.0)
        said.append((change.cell, change.to))
    check, after = _clicked(check, 300.0, 300.0)
    said.append((after.cell, after.to))

    assert said == [
        (2, "single"),
        (3, "single"),
        (2, "doublet"),
        (2, "debris"),
        (2, None),
        (4, "single"),
    ]


def test_each_box_says_its_class_and_who_gave_it() -> None:
    shown = (
        ShownCell(0, "single", 0.93, False, (1.0, 2.0, 3.0, 4.0)),
        ShownCell(1, "debris", 0.5, True, (1.0, 2.0, 3.0, 4.0)),
        ShownCell(2, None, 0.5, True, (1.0, 2.0, 3.0, 4.0)),
        ShownCell(3, "doublet", None, True, (1.0, 2.0, 3.0, 4.0)),
    )

    boxes = cell_boxes(shown, CLASSES)

    assert [b.text for b in boxes] == [
        "single 0.93",
        "debris (you)",
        "not a cell",
        "doublet (you)",
    ]
    assert [b.colour for b in boxes] == [
        CELL_COLOURS[0],
        CELL_COLOURS[2],
        NOT_A_CELL_COLOUR,
        CELL_COLOURS[1],
    ]
    assert (boxes[0].row0, boxes[0].col0, boxes[0].row1, boxes[0].col1) == (
        1.0,
        2.0,
        3.0,
        4.0,
    )
    assert len(set(CELL_COLOURS)) == len(CELL_COLOURS)
    assert OVERLAP_COLOUR not in CELL_COLOURS


def test_the_line_of_each_state() -> None:
    assert cells_line(None, mode=True) == ""
    looking = _found(state="looking", cells=())
    assert cells_line(looking, mode=True) == "Looking for the cells"
    failed = _found(state="failed", cells=(), problem="no model at x\nput it there")
    assert cells_line(failed, mode=True) == "No classes: no model at x put it there"
    long = _found(state="failed", cells=(), problem="x" * 500)
    assert cells_line(long, mode=False) == "No classes: " + "x" * CELLS_REASON_CHARS
    two = "2 cells: 1 single, 1 doublet (the model's, 0.84 s after the image)"
    assert cells_line(_found(), mode=False) == f"{two}; not checked"
    hint = "A click on a cell changes its class; off every cell it adds one"
    assert cells_line(_found(), mode=True) == f"{two}; not checked; {hint}"
    one = _found(cells=CELLS[:1])
    assert cells_line(one, mode=False).startswith("1 cell: 1 single (")
    none = _found(cells=())
    assert cells_line(none, mode=False) == (
        "0 cells (the model's, 0.84 s after the image); not checked"
    )
    changed = _check(_change(0, "debris"), _change(2, "single", (200.0, 300.0)))
    assert cells_line(_found(changed), mode=False) == (
        f"{two}; 2 changed by you; not checked"
    )
    assert cells_line(_found(_check(accepted=True)), mode=False) == f"{two}; checked"
    before = FieldCells(proposal=_proposal(), check=None, before=True)
    assert cells_line(before, mode=False) == (
        f"{two}; not checked; checked before on another frame"
    )


@pytest.mark.parametrize("state", ["looking", "failed"])
def test_a_frame_judged_before_is_said_while_there_are_no_classes(state: str) -> None:
    cells = FieldCells(
        proposal=_proposal(state=state, cells=(), problem="gone"),
        check=None,
        before=True,
    )

    assert cells_line(cells, mode=False).endswith("; checked before on another frame")
