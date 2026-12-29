"""The fields walked and edited at the 40x through the operator's tool on demo-sample (m5 §36, #1074).

What these walks prove, which the unit tests over a fake stand cannot: on the simulated stand with
the 40x shifted, the editor's visit lands on the stop plus the measured shift, a click in the frame
moves the field by the offset ``click_delta`` gives, the keys walk and edit the list, and the list
NIS-Elements reads is ``edited_route`` of the proposal plus the shift, with the ``route`` record
untouched and a ``fields-edit`` record ``done``.
"""

from __future__ import annotations

import os
import statistics
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from test_recipe_ten_x_end_demo import (
    WAIT_S,
    _profile,
    _save_the_list,
    _to_the_choice,
    _to_the_lock,
)
from test_tool_choice_demo import _a_sample_the_survey_reads, make_view

if os.environ.get("SMC_REQUIRE_UI"):
    import panel  # noqa: F401  # CI must fail, not skip, when the extra is missing
else:
    pytest.importorskip("panel")

from smc.plugins.cells import propose
from smc.plugins.errors import PluginRunError
from smc.plugins.fields_edit.algorithm import edited_route
from smc.plugins.nis_export.format import decode
from smc.plugins.nis_export.plugin import offset_for
from smc.plugins.slots import (
    CellsResult,
    NisExportResult,
    ObjectiveShiftResult,
    RouteResult,
    ScanResult,
    load_cells,
)
from smc.run import RunDocument, StageStatus
from smc.ui.field_editor import (
    END_LIVE_FIRST,
    LIVE_ENDED_TITLE,
    LIVE_FRAME_CLICK,
    LIVE_TITLE,
    SAVE_LABEL,
    STATE_MOVED,
    click_delta,
)
from smc.ui.tool import EDIT_CARD
from smc.ui.tool_page import ToolView

pytestmark = [
    pytest.mark.demo,
    # No verdict here rests on the machine's disk: 1 TB free (#1199).
    pytest.mark.usefixtures("a_disk_with_1_tb_free"),
    # The detector's repeated detections are read from the process's memo (#1206).
    pytest.mark.usefixtures("contrast_memo"),
]

__all__ = ["_a_sample_the_survey_reads", "make_view"]

#: The frame's title of a field moved by a click (``STATE_MOVED``'s words before its numbers).
TOOL_MOVED = ": " + STATE_MOVED.partition("{")[0]


@pytest.fixture(autouse=True)
def no_cell_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """These walks read no class (m5 §41); without this, a PC that has the weights would load torch (FM-40)."""

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise PluginRunError("cells", "no model in this test")

    monkeypatch.setattr(propose, "resolve_model", refuse)


def _editor(make_view: Callable[[Path], ToolView], tmp_path: Path) -> ToolView:
    view = make_view(_profile(tmp_path, shifted=True))
    _to_the_lock(view)
    _to_the_choice(view)
    return view


def _settle(view: ToolView) -> None:
    """The field's activity ended, then the two ticks a browser session runs."""
    assert view.page.join(WAIT_S), "the field's activity did not end"
    view.tick()
    view.frame_tick()
    view.tick()


def _key(view: ToolView, key: str, *, shift: bool = False) -> None:
    view.keys._handle_msg({"key": key, "shift": shift})
    _settle(view)


def _shift(view: ToolView) -> tuple[float, float]:
    """The shift the list adds, by the list's own rule: the 40x is shifted, so it is measured."""
    doc = RunDocument.load(view.page.run_doc)
    measured, line = offset_for(
        _proposal(view),
        ScanResult.model_validate(doc.stages["scan"].result),
        ObjectiveShiftResult.model_validate(doc.stages["objective-shift"].result),
    )
    assert measured is not None, line
    return measured


def _proposal(view: ToolView) -> RouteResult:
    return RouteResult.model_validate(
        RunDocument.load(view.page.run_doc).stages["route"].result
    )


def _visited(view: ToolView) -> str | None:
    visit = view.page.field_visit()
    assert visit is not None
    assert visit.problem == "", visit.problem
    return visit.name


def test_the_fields_walked_edited_and_saved_at_the_40x(
    make_view: Callable[[Path], ToolView], tmp_path: Path
) -> None:
    view = _editor(make_view, tmp_path)
    proposal = _proposal(view)
    attempt = RunDocument.load(view.page.run_doc).stages["route"].attempt
    shift = _shift(view)
    assert len(proposal.positions) >= 2, proposal.positions

    view.walk_button.clicks += 1
    _settle(view)
    first = view.page.field_visit()
    assert first is not None
    assert first.reached_um is not None
    stop = next(p for p in proposal.positions if p.name == first.name)
    assert first.reached_um == pytest.approx(
        (stop.x_um + shift[0], stop.y_um + shift[1]), abs=0.1
    )
    assert view._edit_frame is not None
    assert view._edit_frame.number == first.frame_number
    # The choice picture's legend and zoom hint are not the 40x frame's (/ui-check's `tool-edit`).
    assert not str(view.legend_line.object)
    assert not str(view.zoom_hint.object)

    # N and P walk the list's order.
    names = [p.name for p in proposal.positions]
    k = names.index(stop.name)
    _key(view, "n")
    assert _visited(view) == (names[k + 1] if k + 1 < len(names) else stop.name)
    _key(view, "p")
    assert _visited(view) == stop.name

    # A click 60 px right of the frame's centre moves the field by click_delta's offset.
    frame = view._edit_frame
    assert frame is not None
    height, width = frame.image.shape
    scale = frame.pixel_size_um or 1.0
    col, row = (width - 1) / 2.0 + 60.0, (height - 1) / 2.0
    view._on_image_tap((col + 0.5) * scale, (row + 0.5) * scale)
    # The frame tick (every 100 ms) draws the moved field's frame before the 1 s tick reads the
    # list the move changed, as in a browser: the tick then draws its title and layers again
    # (found by /ui-check's `tool-edit-moved`, which waited 30 s on `as proposed`).
    assert view.page.join(WAIT_S), "the field's activity did not end"
    view.frame_tick()
    view.tick()
    assert TOOL_MOVED in view.image_view.figure.title.text
    dx, dy = click_delta(
        col,
        row,
        matrix=proposal.matrix_um_per_px,
        image_shape_px=proposal.image_shape_px,
    )
    edits, _ = view.page.field_edits()
    assert edits is not None
    moved = edits.done[-1]
    assert moved.kind == "move"
    assert moved.name == stop.name
    assert moved.to_um == pytest.approx((stop.x_um + dx, stop.y_um + dy))

    # D deletes the next field and goes on; A adds one where the stage is; Z undoes the add.
    _key(view, "n")
    _key(view, "d")
    _key(view, "a")
    _key(view, "z")
    edits, _ = view.page.field_edits()
    assert edits is not None
    assert [e.kind for e in edits.done] == ["move", "delete"]
    assert [e.kind for e in edits.undone] == ["add"]

    view.on_back()
    _save_the_list(view)

    doc = RunDocument.load(view.page.run_doc)
    assert doc.stages["route"].attempt == attempt
    assert doc.stages["fields-edit"].status is StageStatus.done
    cells = load_cells(
        view.page.run_doc.parent,
        CellsResult.model_validate(doc.stages["cells"].result),
    )
    expected = edited_route(proposal, edits.done, cells=cells)
    written = NisExportResult.model_validate(doc.stages["nis-export"].result)
    listed = decode((view.page.run_doc.parent / written.file).read_bytes())
    assert [c for p in listed for c in (p.x_um, p.y_um)] == pytest.approx(
        [c for s in expected.positions for c in (s.x_um + shift[0], s.y_um + shift[1])],
        abs=0.01,
    )


def test_the_editor_column_opens_with_its_card_and_save(
    make_view: Callable[[Path], ToolView], tmp_path: Path
) -> None:
    # m5 §38 D3.4 (#1072, F6), on the demo stand with the 40x shifted: the editor opens on the
    # card that says what to do, then *Save the list for NIS-Elements* in the blue and *Back to
    # the band*, and the well's picture comes after them (they lay at y 813 and 871 of 800).
    view = _editor(make_view, tmp_path)

    view.walk_button.clicks += 1
    _settle(view)

    assert view.edit_column.visible
    assert list(view.edit_column.objects)[:4] == [
        view.edit_panel.panel,
        view.edit_save_button,
        view.back_button,
        view.edit_map.panel(),
    ]
    assert view.edit_panel.panel.visible
    assert view.edit_panel.headline.object == EDIT_CARD.headline
    assert view.edit_panel.press.object == f"3. {EDIT_CARD.press}"
    assert view.edit_save_button.visible
    assert not view.edit_save_button.disabled
    assert view.edit_save_button.label == SAVE_LABEL


def test_the_edit_map_has_no_toolbar_and_keeps_its_wheel_zoom(
    make_view: Callable[[Path], ToolView], tmp_path: Path
) -> None:
    # A property of the figure, built with the page: no need to walk the recipe to the choice.
    view = make_view(_profile(tmp_path, shifted=True))

    figure = view.edit_map.figure
    assert figure.toolbar_location is None
    assert type(figure.toolbar.active_scroll).__name__ == "WheelZoomTool"


def _live_frame_after(view: ToolView, number: int) -> int:
    """Wait for a Live frame newer than ``number``; return its number."""
    deadline = time.monotonic() + WAIT_S
    latest = view.page.frame()
    while time.monotonic() < deadline and (latest is None or latest.number <= number):
        time.sleep(0.05)
        latest = view.page.frame()
    assert latest is not None
    assert latest.number > number, "Live took no frame"
    return latest.number


def _title(view: ToolView) -> str:
    return str(view.image_view.figure.title.text)


def test_live_in_the_editor_draws_the_newest_frame_and_t_takes_the_fields_again(
    make_view: Callable[[Path], ToolView],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The focus line offers L to focus with the stand's knob under Live: a pane held on the
    # visit's frame would show a stale picture that nothing names (#1135's review).
    view = _editor(make_view, tmp_path)
    view.walk_button.clicks += 1
    _settle(view)
    visit = view.page.field_visit()
    assert visit is not None
    assert visit.frame_number is not None
    assert visit.name is not None
    times = list(view._edit_times)
    titles: list[str] = []
    made = view._field_title

    def counted(*args: Any) -> str:
        titles.append("made")
        return made(*args)

    monkeypatch.setattr(view, "_field_title", counted)

    view.keys._handle_msg({"key": "l", "shift": False})
    try:
        assert view.page.is_live
        first = _live_frame_after(view, visit.frame_number)
        view.frame_tick()
        drawn = view._edit_frame
        assert drawn is not None
        # Live's thread may have taken one more frame between the two reads.
        assert drawn.number >= first
        assert _title(view).startswith(visit.name)
        assert LIVE_TITLE.format(title="") in _title(view)
        # The field's layers are drawn over Live's frames too, and no key-to-image time is
        # counted for a frame no key asked for.
        assert view.image_view.overlay_names == {"Others", "Allowed"}, (
            "Live's frame lost the field's layers"
        )
        assert view._edit_times == times
        # A second Live frame of the same visit reads no document for its title (FM-145).
        _live_frame_after(view, drawn.number)
        view.frame_tick()
        assert view._edit_frame is not None
        assert view._edit_frame.number > drawn.number
        assert titles == ["made"]

        # A click in Live's frame edits nothing: the editor says so in its words.
        view._on_image_tap(1.0, 1.0)
        assert view.message.object == END_LIVE_FIRST
        # Live's thread takes a frame after the last tick and before L ends it, as it does on a
        # stand whose Live is faster than the tick: the race that Windows' CI met by chance.
        _live_frame_after(view, view._edit_frame.number)
    finally:
        view.keys._handle_msg({"key": "l", "shift": False})
    assert view.page.join(WAIT_S), "Live did not end"
    assert not view.page.is_live
    # Live's last frame stays, and its title says that Live ended: L would start it again.
    # That last frame is the newest one, even when no tick drew it while Live went.
    view.frame_tick()
    assert LIVE_ENDED_TITLE.format(title="") in _title(view)
    assert LIVE_TITLE.format(title="") not in _title(view)
    newest = view.page.frame()
    assert newest is not None
    assert view._edit_frame is not None
    assert view._edit_frame.number == newest.number
    view._on_image_tap(1.0, 1.0)
    assert view.message.object == LIVE_FRAME_CLICK
    edits, _ = view.page.field_edits()
    assert edits is None or not edits.done

    # T takes the field's frame again, and that frame is the one drawn, without Live; a click
    # in it is the field's edit again.
    _key(view, "t")
    again = view.page.field_visit()
    assert again is not None
    assert again.frame_number is not None
    assert again.frame_number > visit.frame_number
    assert view._edit_frame is not None
    assert view._edit_frame.number == again.frame_number
    assert "Live" not in _title(view)
    frame = view._edit_frame
    scale = frame.pixel_size_um or 1.0
    height, width = frame.image.shape
    view._on_image_tap((width / 2.0 + 20.0) * scale, (height / 2.0) * scale)
    _settle(view)
    assert view.message.object != LIVE_FRAME_CLICK
    edits, _ = view.page.field_edits()
    assert edits is not None
    assert [e.kind for e in edits.done] == ["move"]

    # Live under the next field names that field, with its own layers, not the first one's.
    _key(view, "n")
    second = view.page.field_visit()
    assert second is not None
    assert second.name not in (None, visit.name)
    assert second.frame_number is not None
    view.keys._handle_msg({"key": "l", "shift": False})
    try:
        _live_frame_after(view, second.frame_number)
        view.frame_tick()
        assert _title(view).startswith(f"{second.name},")
        assert LIVE_TITLE.format(title="") in _title(view)
    finally:
        view.keys._handle_msg({"key": "l", "shift": False})
    assert view.page.join(WAIT_S), "Live did not end"


@pytest.mark.wallclock
def test_a_warm_field_takes_under_two_seconds_from_the_ask_to_the_image(
    make_view: Callable[[Path], ToolView], tmp_path: Path
) -> None:
    view = _editor(make_view, tmp_path)
    names = [p.name for p in _proposal(view).positions]
    view.walk_button.clicks += 1
    _settle(view)

    took: list[float] = []
    for k in range(10):
        name = names[(k + 1) % len(names)]
        asked = time.monotonic()
        view.page.visit_field(name)
        _settle(view)
        took.append(time.monotonic() - asked)
        assert view._edit_frame is not None
        visit = view.page.field_visit()
        assert visit is not None
        assert visit.name == name
        assert view._edit_frame.number == visit.frame_number
    assert statistics.median(took) < 2.0, took
