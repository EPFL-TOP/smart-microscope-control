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
from smc.ui.field_editor import END_LIVE_FIRST, LIVE_FRAME_CLICK, click_delta
from smc.ui.tool_page import ToolView

pytestmark = pytest.mark.demo

__all__ = ["_a_sample_the_survey_reads", "make_view"]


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
    _settle(view)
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


def test_live_in_the_editor_draws_the_newest_frame_and_t_takes_the_fields_again(
    make_view: Callable[[Path], ToolView], tmp_path: Path
) -> None:
    # The focus line offers L to focus with the stand's knob under Live: a pane held on the
    # visit's frame would show a stale picture that nothing names (#1135's review).
    view = _editor(make_view, tmp_path)
    view.walk_button.clicks += 1
    _settle(view)
    visit = view.page.field_visit()
    assert visit is not None
    assert visit.frame_number is not None
    times = list(view._edit_times)

    view.keys._handle_msg({"key": "l", "shift": False})
    try:
        assert view.page.is_live
        deadline = time.monotonic() + WAIT_S
        latest = view.page.frame()
        while time.monotonic() < deadline and (
            latest is None or latest.number <= visit.frame_number
        ):
            time.sleep(0.05)
            latest = view.page.frame()
        assert latest is not None
        assert latest.number > visit.frame_number, "Live took no frame"
        view.frame_tick()

        drawn = view._edit_frame
        assert drawn is not None
        assert drawn.number == latest.number
        assert "Live" in view.image_view.figure.title.text
        assert view.image_view.figure.title.text.startswith(visit.name or "")
        # The field's layers are drawn over Live's frames too, and no key-to-image time is
        # counted for a frame no key asked for.
        assert view.image_view.overlay_names == {"Others", "Allowed"}, (
            "Live's frame lost the field's layers"
        )
        assert view._edit_times == times

        # A click in Live's frame edits nothing: the editor says so in its words.
        view._on_image_tap(1.0, 1.0)
        assert view.message.object == END_LIVE_FIRST
    finally:
        view.keys._handle_msg({"key": "l", "shift": False})
    assert view.page.join(WAIT_S), "Live did not end"
    assert not view.page.is_live
    view.frame_tick()
    view._on_image_tap(1.0, 1.0)
    assert view.message.object == LIVE_FRAME_CLICK
    edits, _ = view.page.field_edits()
    assert edits is None or not edits.done

    # T takes the field's frame again, and that frame is the one drawn, without Live.
    _key(view, "t")
    again = view.page.field_visit()
    assert again is not None
    assert again.frame_number is not None
    assert again.frame_number > visit.frame_number
    assert view._edit_frame is not None
    assert view._edit_frame.number == again.frame_number
    assert "Live" not in view.image_view.figure.title.text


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
