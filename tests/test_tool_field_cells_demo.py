"""The cells' classes on the editor's 40x frame, corrected and accepted on demo-sample (m5 §41, #1075).

The model is behind a fake model server, so that the real client, thread, session and page are
walked with no torch: the detector gives the inverted frame to the blob detector
(``DarkCellsDetector``), since the stand's cells are drawn dark. What these walks prove, which the
unit tests over a fake stand cannot: the stand's own frames go to the model, a click on a box the
page drew changes that cell, what is written matches the frame the user saw, and nothing of the
editor waits for the model.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
import tifffile

from test_recipe_ten_x_end_demo import WAIT_S
from test_tool_choice_demo import _a_sample_the_survey_reads, make_view
from test_tool_field_editor_demo import _editor, _key, _settle

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

from smc.inference.cards import model_card
from smc.plugins.cells.store import frame_digest
from smc.run import RunDocument
from smc.testing import DarkCellsDetector, FakeModelServer, ServedCall, stub_model
from smc.ui.field_cells import NO_CLASSES, FieldCells
from smc.ui.tool_page import ToolView

pytestmark = [
    pytest.mark.demo,
    # No verdict here rests on the machine's disk: 1 TB free (#1199).
    pytest.mark.usefixtures("a_disk_with_1_tb_free"),
    # The detector's repeated detections are read from the process's memo (#1206).
    pytest.mark.usefixtures("contrast_memo"),
]

__all__ = ["_a_sample_the_survey_reads", "make_view"]


def _server(monkeypatch: pytest.MonkeyPatch) -> FakeModelServer:
    """A model server that serves the card ``cells`` asks for, with the dark cells' detector."""
    card = model_card("cell-classes-v2")
    server = FakeModelServer(
        {
            card.name: stub_model(
                DarkCellsDetector(),
                name=card.name,
                weights_sha256=card.weights_sha256,
                preprocessing=card.preprocessing,
            )
        }
    )
    server.install(monkeypatch)
    return server


def _classes(view: ToolView) -> FieldCells:
    """Wait for the model's answer to the frame shown, then draw it as the frame tick does."""
    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline:
        cells = view.page.field_cells()
        if cells is not None and cells.proposal.state != "looking":
            view.frame_tick()
            return cells
        time.sleep(0.01)
    raise AssertionError(f"the classes never came: {view.page.field_cells()}")


def _boxes(view: ToolView) -> list[tuple[float, float, float, float, str]]:
    """Each box drawn: left, right, top, bottom in the figure's units, and its text."""
    data = view.image_view.boxes_source.data
    return list(
        zip(
            data["left"],
            data["right"],
            data["top"],
            data["bottom"],
            data["text"],
            strict=True,
        )
    )


def _off_every_box(view: ToolView) -> tuple[float, float]:
    """A point of the frame, in the figure's units, that no box holds."""
    frame = view._edit_frame
    assert frame is not None
    scale = frame.pixel_size_um or 1.0
    height, width = frame.image.shape
    for row in range(5, height, 25):
        for col in range(5, width, 25):
            x, y = col * scale, row * scale
            if not any(
                left <= x <= right and top <= y <= bottom
                for left, right, top, bottom, _text in _boxes(view)
            ):
                return x, y
    raise AssertionError("every point of the frame is in a box")


def _walk_to_a_field_with_cells(view: ToolView) -> FieldCells:
    view.walk_button.clicks += 1
    _settle(view)
    for _ in range(6):
        cells = _classes(view)
        if _boxes(view):
            return cells
        _key(view, "n")
    raise AssertionError("no field of the list shows a cell")


def test_a_field_corrected_and_accepted_at_the_40x(
    make_view: Callable[[Path], ToolView],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _server(monkeypatch)
    view = _editor(make_view, tmp_path)
    cells = _walk_to_a_field_with_cells(view)
    assert cells.proposal.state == "done", cells.proposal.problem
    assert cells.proposal.runs_on == "served"
    assert server.calls, "the frame went to the model server"
    visit = view.page.field_visit()
    assert visit is not None
    assert visit.name is not None
    frame = view._edit_frame
    assert frame is not None
    run_dir = view.page.run_doc.parent
    assert RunDocument.load(view.page.run_doc).cells_checks == ()
    proposed = len(cells.proposal.cells)
    first_class = cells.proposal.cells[0].label
    title = view.image_view.figure.title.text
    moves = view.page.field_edits()

    # C, a click on the first box (its class goes on), a click off every box, V.
    _key(view, "c")
    left, right, top, bottom, _text = _boxes(view)[0]
    view._on_image_tap((left + right) / 2.0, (top + bottom) / 2.0)
    view.frame_tick()
    view._on_image_tap(*_off_every_box(view))
    view.frame_tick()
    _key(view, "v")

    assert view.message.object == ""
    assert view.image_view.figure.title.text == title, "no click moved the field"
    assert view.page.field_edits() == moves
    (check,) = RunDocument.load(view.page.run_doc).cells_checks
    assert check.field == visit.name
    assert check.well == visit.well
    assert len(check.proposed) == proposed
    assert len(check.changes) == 2
    assert check.changes[0].cell == 0
    assert check.changes[0].to != first_class
    assert check.changes[1].cell == proposed
    assert check.accepted_utc is not None
    assert check.frame.startswith("cells/checked/")
    assert (tifffile.imread(run_dir / check.frame) == frame.image).all()
    assert check.frame_sha256 == frame_digest(frame.image)
    texts = [text for *_rest, text in _boxes(view)]
    assert len(texts) == proposed + 1
    assert texts[-1].endswith("(you)")
    line = str(view.cells_line.object)
    assert "checked" in line
    assert "not checked" not in line
    assert "2 changed by you" in line


def test_the_editor_works_with_no_model_server(
    make_view: Callable[[Path], ToolView],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _server(monkeypatch)
    server.absent = True
    view = _editor(make_view, tmp_path)

    view.walk_button.clicks += 1
    _settle(view)
    first = view.page.field_visit()
    assert first is not None
    cells = _classes(view)

    assert cells.proposal.state == "failed"
    said = str(view.cells_line.object)
    assert said.startswith(NO_CLASSES.format(reason="")), said
    _key(view, "n")
    second = view.page.field_visit()
    assert second is not None
    assert second.name != first.name
    assert view._edit_frame is not None
    assert view._edit_frame.number == second.frame_number
    _classes(view)
    _key(view, "v")
    assert str(view.message.object).startswith("No classes: ")
    assert RunDocument.load(view.page.run_doc).cells_checks == ()


def test_the_next_field_does_not_wait_for_the_model(
    make_view: Callable[[Path], ToolView],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _server(monkeypatch)
    release = threading.Event()

    def hold(call: ServedCall) -> None:
        if call.path.startswith("/detect"):
            assert release.wait(WAIT_S), "nobody released the model"

    server.on_call = hold
    view = _editor(make_view, tmp_path)
    try:
        view.walk_button.clicks += 1
        _settle(view)
        first = view.page.field_visit()
        assert first is not None
        _key(view, "n")
        second = view.page.field_visit()
        assert second is not None
        assert second.name != first.name
        assert view._edit_frame is not None
        assert view._edit_frame.number == second.frame_number
        assert str(view.cells_line.object) == "Looking for the cells"
    finally:
        release.set()
    cells = _classes(view)
    assert cells.proposal.number == second.frame_number
