"""The corrections read back from ``run.labels.jsonl`` after a walk on demo-sample (m5 §42, #1076).

What these walks prove, which the unit tests over a fake stand cannot: on the stand's own frames
and the page's own clicks, the labels give the same edits, classes and ticks as the run document,
and every frame a label names is in the folder with the pixels its digest says.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import pytest
import tifffile

from test_tool_choice_demo import _a_sample_the_survey_reads, make_view
from test_tool_field_cells_demo import (
    _boxes,
    _server,
    _walk_to_a_field_with_cells,
)
from test_tool_field_editor_demo import _editor, _key
from test_tool_marks_demo import (
    _show_well,
    _tap_field,
    _to_the_marks,
    make_page,
)

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

from smc.plugins.cells.store import frame_digest
from smc.run import RunDocument
from smc.run.labels import Label, RunLabels, Shown, read_labels
from smc.ui.controller import PlatePage
from smc.ui.tool_page import ToolView

pytestmark = [
    pytest.mark.demo,
    # No verdict here rests on the machine's disk: 1 TB free (#1199).
    pytest.mark.usefixtures("a_disk_with_1_tb_free"),
]

__all__ = ["_a_sample_the_survey_reads", "make_page", "make_view"]

#: A field's verdict for each kind of edit.
VERDICT_OF = {"move": "moved", "delete": "deleted", "add": "added"}


def _read(run_doc: Path) -> RunLabels:
    found = read_labels(run_doc.with_name("run.labels.jsonl"))
    assert found.problems == ()
    return found


def _the_frames_are_there(run_doc: Path, labels: tuple[Label, ...]) -> None:
    """Every frame a label names is a file of the run folder with the pixels its digest says."""
    named = {label.frame for label in labels if label.frame is not None}
    assert named
    for frame in named:
        assert frame.digest is not None
        pixels = tifffile.imread(run_doc.parent / frame.file)
        assert frame.digest == frame_digest(pixels), frame.file


def test_the_labels_read_back_give_the_edits_and_the_classes_of_the_document(
    make_view: Callable[[Path], ToolView],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _server(monkeypatch)
    view = _editor(make_view, tmp_path)
    _walk_to_a_field_with_cells(view)

    # A class corrected and the frame accepted; then a move, a delete, an add and its undo.
    _key(view, "c")
    left, right, top, bottom, _text = _boxes(view)[0]
    view._on_image_tap((left + right) / 2.0, (top + bottom) / 2.0)
    view.frame_tick()
    _key(view, "v")
    _key(view, "c")
    frame = view._edit_frame
    assert frame is not None
    scale = frame.pixel_size_um or 1.0
    height, width = frame.image.shape
    view._on_image_tap((width / 2.0 + 40.0) * scale, (height / 2.0) * scale)
    assert view.page.join(60.0), "the field's activity did not end"
    view.frame_tick()
    view.tick()
    _key(view, "n")
    _key(view, "d")
    _key(view, "a")
    _key(view, "z")

    run_doc = view.page.run_doc
    doc = RunDocument.load(run_doc)
    assert doc.field_edits is not None
    assert [e.kind for e in doc.field_edits.done] == ["move", "delete"]
    assert doc.field_edits.undone
    found = _read(run_doc)
    labels = found.labels()

    fields = {label.item: label for label in labels if label.of == "field"}
    assert sorted((name, label.verdict) for name, label in fields.items()) == sorted(
        (e.name, VERDICT_OF[e.kind]) for e in doc.field_edits.done
    )
    for edit in doc.field_edits.done:
        at_um = edit.from_um if edit.to_um is None else edit.to_um
        assert fields[edit.name].at_um == pytest.approx(at_um)
        assert fields[edit.name].frame is not None

    (check,) = doc.cells_checks
    cells = {label.item: label.label for label in labels if label.of == "cell"}
    assert cells == {str(c.cell): c.label for c in check.labels()}
    assert [f.file for f in found.checked_frames()] == [check.frame]
    assert any(isinstance(line, Shown) for line in found.lines)
    _the_frames_are_there(run_doc, labels)


def test_the_labels_read_back_give_the_ticks_of_the_document(
    make_page: Callable[..., PlatePage],
) -> None:
    page = make_page()
    view = ToolView(page)
    view.tick()
    _to_the_marks(view)
    _show_well(view, "B2")
    _tap_field(view, "B2", dx_um=25.0, dy_um=-10.0)
    _tap_field(view, "B2", dx_um=-200.0, dy_um=150.0)
    _show_well(view, "B3")
    _tap_field(view, "B3")
    first, second, third = page.marks()

    page.tick_mark(first.name, False)
    page.tick_mark(first.name, True)
    page.tick_mark(third.name, False)
    page.visit_mark(second.name)
    assert page.join(60.0), "goto-point did not end"
    page.click_mark(second.well, second.x_um, second.y_um, radius_um=1.0)

    run_doc = page.run_doc
    marks = {m.name: m for m in RunDocument.load(run_doc).marks}
    assert sorted(marks) == sorted([first.name, third.name])
    found = _read(run_doc)
    labels = {label.item: label for label in found.labels() if label.of == "object"}
    assert sorted(labels) == sorted(marks), "a mark added and removed is no label"
    for name, mark in marks.items():
        assert labels[name].verdict == ("ticked" if mark.ticked else "unticked")
        assert labels[name].at_um == pytest.approx((mark.x_um, mark.y_um))
    shown = [line for line in found.lines if isinstance(line, Shown)]
    assert [(line.item, line.proposal) for line in shown] == [(second.name, None)]
    _the_frames_are_there(run_doc, found.labels())
