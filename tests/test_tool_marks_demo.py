"""The marks of the operator's tool on the demo-sample stand: placed on two wells' mosaics, kept across a restart, and driven to (timelapse §3.3, #990).

The recipe is a toy one, set as the page's (D34a): ``PLATE_TO_NIS``'s steps through ``map``, the
map's real 10x scan of two wells included, then one step that asks ``MARKS_ASK``. So the mosaics,
the scan's Z under each frame and the stage are the demo's own, and what this proves that the unit
tests cannot is that a mark takes the Z the scan read with its frame, that the document a new page
reads holds it, and that ``goto-point`` ends with the stage at the mark's X, Y and Z.
"""

from __future__ import annotations

import dataclasses
import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from test_tool_demo import (
    DEMO_SAMPLE,
    WAIT_S,
    _data_point,
    _keep_calibrations,
    _open,
    _press,
    _to_b3s_plane,
    _to_the_lock_at_the_ten,
)

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

from smc.hardware import Microscope
from smc.hardware.profile import Profile
from smc.plugins.slots import ScanResult
from smc.recipes import PLATE_TO_NIS, Ask, Recipe, Step
from smc.recipes.shape import MARKS_ASK
from smc.run import Mark, RunDocument, StageStatus
from smc.ui.controller import PlatePage
from smc.ui.marks import FIRST_STEP_AFTER
from smc.ui.plate_page import plate_drawing
from smc.ui.tool import LABEL_CONNECT, LABEL_MARKED
from smc.ui.tool_page import ToolView

pytestmark = [
    pytest.mark.demo,
    # No verdict here rests on the machine's disk: 1 TB free (#1199).
    pytest.mark.usefixtures("a_disk_with_1_tb_free"),
]


def _marks_recipe() -> Recipe:
    steps = PLATE_TO_NIS.steps
    at = next(k for k, step in enumerate(steps) if step.key == "map") + 1
    marks = Step(
        "marks",
        lambda f: "The marks",
        (Ask(MARKS_ASK, lambda f: "Mark each embryo."),),
        lambda f: None,
    )
    return dataclasses.replace(
        PLATE_TO_NIS, name="toy-marks", steps=(*steps[:at], marks)
    )


RECIPE = _marks_recipe()


@pytest.fixture
def make_page(mm_available: bool, tmp_path: Path) -> Iterator[Callable[..., PlatePage]]:
    """A page over a new run document, or over ``over`` (a restarted process's), whose recipe is the toy one; the calibrations kept first."""
    if not mm_available:
        pytest.skip("Micro-Manager demo adapters not installed")
    _keep_calibrations(tmp_path / "scratch.json")
    pages: list[PlatePage] = []
    opened: list[Microscope] = []

    def make(*, over: Path | None = None) -> PlatePage:
        run_doc = tmp_path / "run" / "run.json" if over is None else over
        if over is None:
            run_doc.parent.mkdir()

        def opener() -> Microscope:
            stand = _open()
            opened.append(stand)
            return stand

        page = PlatePage.closed(Profile.load(DEMO_SAMPLE), run_doc, opener=opener)
        page._recipe = RECIPE
        pages.append(page)
        return page

    try:
        yield make
    finally:
        for page in pages:
            page.close()
        for stand in opened:
            stand.close()


def _to_the_marks(view: ToolView) -> None:
    """The tool's presses to the marks question: the plate, the wells B2 and B3, the lock, B3's plane (#926), then the map's scan."""
    _to_the_lock_at_the_ten(view)
    _to_b3s_plane(view)
    assert _press(view) == ["going", "marks"]
    view.tick()
    assert view.state is not None
    assert (view.state.screen, view.state.ask) == ("marks", MARKS_ASK)
    assert view._right == "well"


def _show_well(view: ToolView, well: str) -> None:
    """The operator chooses ``well`` in the select over the mosaic."""
    view.mosaic_well.value = well
    assert view._mosaic_well == well


def _tap_field(
    view: ToolView, well: str, *, dx_um: float = 0.0, dy_um: float = 0.0
) -> tuple[str, float, float]:
    """A tap on ``well``'s mosaic near its first recorded field: the field and the stage point tapped."""
    page = view.page
    doc = RunDocument.load(page.run_doc)
    record = next(r for r in doc.mosaics if r.well == well)
    mosaics = page.mosaics()
    assert mosaics is not None
    picture = mosaics.picture(well)
    assert picture is not None
    # A field of the well's inside: the mosaic's middle field, not one at its rim.
    field = record.fields[len(record.fields) // 2]
    x_um, y_um = field.x_um + dx_um, field.y_um + dy_um
    x, y = _data_point(picture.canvas, view._flips(), x_um, y_um)
    view.on_mosaic_tap(x, y)
    return field.name, x_um, y_um


def _frame_z(page: PlatePage, field: str) -> float:
    """The Z the map's scan read with ``field``'s frame (the last one, a resumed scan's)."""
    record = RunDocument.load(page.run_doc).stages["scan"]
    assert record.result is not None
    frames = [
        f for f in ScanResult.model_validate(record.result).frames if f.name == field
    ]
    assert frames, field
    z = frames[-1].z_um
    assert z is not None
    return z


def test_marks_in_two_wells_survive_a_restart_of_the_page(
    make_page: Callable[..., PlatePage],
) -> None:
    page = make_page()
    view = ToolView(page)
    view.tick()
    _to_the_marks(view)
    assert view.button.disabled

    _show_well(view, "B2")
    b2_field, b2_x, b2_y = _tap_field(view, "B2", dx_um=25.0, dy_um=-10.0)
    _show_well(view, "B3")
    b3_field, _b3_x, _b3_y = _tap_field(view, "B3")

    marks = page.marks()
    assert [(m.name, m.well, m.field) for m in marks] == [
        ("B2_1", "B2", b2_field),
        ("B3_1", "B3", b3_field),
    ]
    assert (marks[0].x_um, marks[0].y_um) == pytest.approx((b2_x, b2_y))
    # Each mark keeps the Z the map's scan read with its frame (D24).
    assert marks[0].z_um == _frame_z(page, b2_field)
    assert marks[1].z_um == _frame_z(page, b3_field)
    view.tick()
    assert _cards(view) == ["B2_1", "B3_1"]
    assert view.image_view.spots_source.data["text"] == ["B3_1"]
    assert not view.button.disabled
    assert view.button.label == LABEL_MARKED
    # Every well's marks on the maps of both pages (D28).
    names = [
        m.name for m in plate_drawing(page.view(), label=None, frame_wells=()).marks
    ]
    assert names == ["B2_1", "B3_1"]
    assert list(view.plate_map.marks_source.data["name"]) == ["B2_1", "B3_1"]

    # The service restarts: a new page over the same document, its stand closed.
    run_doc = page.run_doc
    page.close()
    again = make_page(over=run_doc)
    view = ToolView(again)
    view.tick()

    assert again.marks() == marks
    assert view.state is not None
    assert (view.state.screen, view.state.label) == ("marks", LABEL_CONNECT)
    assert list(view.plate_map.marks_source.data["name"]) == ["B2_1", "B3_1"]
    # The mosaics come back from the document's records, with the marks on them.
    _show_well(view, "B2")
    view.tick()
    assert view.image_view.spots_source.data["text"] == ["B2_1"]
    assert _cards(view) == ["B2_1", "B3_1"]
    # The stand is closed after the restart, so ``N`` would be refused (timelapse §4.8 D81).
    assert view.mark_note.object == FIRST_STEP_AFTER.format(press=LABEL_CONNECT)
    # A new mark in B2 is the next number, and the document holds all three.
    _tap_field(view, "B2", dx_um=-200.0, dy_um=150.0)
    assert [m.name for m in RunDocument.load(run_doc).marks] == ["B2_1", "B3_1", "B2_2"]


def test_a_drive_to_a_mark_ends_with_the_stage_at_its_x_y_z(
    make_page: Callable[..., PlatePage],
) -> None:
    page = make_page()
    view = ToolView(page)
    view.tick()
    _to_the_marks(view)
    _show_well(view, "B2")
    _tap_field(view, "B2", dx_um=30.0, dy_um=-20.0)
    (mark,) = page.marks()
    # The scan ended on another field than this one: the drive is a move of X, Y and Z.
    view.drive_toggle.value = True

    tapped = _tap_at(view, mark)
    assert tapped
    assert page.join(WAIT_S), "goto-point did not end"
    view.tick()

    assert view.drive_toggle.value is False
    assert view.message.object == ""
    record = RunDocument.load(page.run_doc).stages["goto-point"]
    assert record.status is StageStatus.done, record.error
    result = record.result
    assert result is not None
    # The readback after the moves: the demo rounds a command to its step (M1 §8).
    assert result["x_um"] == pytest.approx(mark.x_um, abs=1.0)
    assert result["y_um"] == pytest.approx(mark.y_um, abs=1.0)
    assert result["z_um"] == pytest.approx(mark.z_um, abs=0.5)
    # The drive moved nothing of the marks.
    assert page.marks() == (mark,)


def test_the_keys_walk_the_marks_and_a_done_drive_says_no_assumed_words(
    make_page: Callable[..., PlatePage],
) -> None:
    # The stand's outcome of a drive with the autofocus engaged ends with what was assumed
    # ("assumed: ..."); the marks screen says where the stage is instead (timelapse §4.6 D69).
    page = make_page()
    view = ToolView(page)
    view.tick()
    _to_the_marks(view)
    _show_well(view, "B2")
    _tap_field(view, "B2", dx_um=30.0, dy_um=-20.0)
    _show_well(view, "B3")
    _tap_field(view, "B3")
    view.tick()
    b2, _b3 = page.marks()

    _key(view, "n")
    assert "assumed:" in (page.status().outcome or "")
    assert view.mark_note.object == "B2_1: 1 of 2, to image"
    _key(view, "n")
    assert view._mosaic_well == "B3"
    assert view.mark_note.object == "B3_1: 2 of 2, to image"
    _key(view, "d")
    assert [(m.name, m.ticked) for m in page.marks()] == [
        ("B2_1", True),
        ("B3_1", False),
    ]
    _key(view, "p")
    assert view.message.object == ""
    record = RunDocument.load(page.run_doc).stages["goto-point"]
    assert record.status is StageStatus.done, record.error
    assert record.result is not None
    assert record.result["x_um"] == pytest.approx(b2.x_um, abs=1.0)
    assert record.result["y_um"] == pytest.approx(b2.y_um, abs=1.0)
    assert record.result["z_um"] == pytest.approx(b2.z_um, abs=0.5)


def _key(view: ToolView, key: str) -> None:
    """The browser's message for one key, then the drive it may start waited out and drawn."""
    view.keys._handle_msg({"key": key, "shift": False})
    assert view.page.join(WAIT_S), "goto-point did not end"
    view.tick()


def _cards(view: ToolView) -> list[str]:
    """The marks' names in the sheet's order, read from each card's checkbox label."""
    return [card[1].label.removesuffix(": image it") for card in view.sheet.objects]


def _tap_at(view: ToolView, mark: Mark) -> bool:
    """A tap on the mark's own point of its well's mosaic; whether the well was drawn."""
    mosaics = view.page.mosaics()
    picture = None if mosaics is None else mosaics.picture(mark.well)
    if picture is None:
        return False
    x, y = _data_point(picture.canvas, view._flips(), mark.x_um, mark.y_um)
    view.on_mosaic_tap(x, y)
    return True
