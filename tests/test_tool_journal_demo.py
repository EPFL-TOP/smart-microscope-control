"""The journal of a whole walk of the operator's tool on the demo stand (m5 §44, ADR-0016, #1077).

The walk is the field editor's (``test_tool_field_editor_demo``), pressed through the widgets
a browser would press, so that each handler's guard says where the press was made: a direct
call of the view's method would leave the line with no page.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from smc.run.journal import ActionEnded, ActionMade, ScreenShown, read_journal
from smc.ui.controller import PlatePage
from smc.ui.plate_page import plate_drawing
from smc.ui.tool_page import ToolView
from test_recipe_ten_x_end_demo import WAIT_S, _profile
from test_tool_choice_demo import _a_sample_the_survey_reads, make_view
from test_tool_field_editor_demo import no_cell_model

pytestmark = [
    pytest.mark.demo,
    # No verdict here rests on the machine's disk: 1 TB free (#1199).
    pytest.mark.usefixtures("a_disk_with_1_tb_free"),
    # The detector's repeated detections are read from the process's memo (#1206).
    pytest.mark.usefixtures("contrast_memo"),
]

__all__ = ["_a_sample_the_survey_reads", "make_view", "no_cell_model"]


def _until_idle(view: ToolView) -> None:
    """Tick as a browser does until the worker ends."""
    deadline = time.monotonic() + WAIT_S
    while not view.page.join(0.05):
        view.tick()
        view.frame_tick()
        assert time.monotonic() < deadline, "the activity did not end"
    view.tick()
    view.frame_tick()
    view.tick()


def _click(view: ToolView, button: Any) -> None:
    button.clicks += 1
    _until_idle(view)


def _key(view: ToolView, key: str) -> None:
    view.keys._handle_msg({"key": key, "shift": False})
    _until_idle(view)


def _tap_well(view: ToolView, well: str) -> None:
    drawing = plate_drawing(view.page.view(), label=None, frame_wells=())
    x_um, y_um = next(w for w in drawing.wells if w.name == well).center_um
    view.big_map.tap(SimpleNamespace(x=x_um, y=y_um))


def _to_the_choice(view: ToolView) -> None:
    _click(view, view.button)
    _tap_well(view, "B2")
    _tap_well(view, "B3")
    _click(view, view.button)
    _click(view, view.lock_button)
    for _ in range(3):
        _click(view, view.button)
    assert view.state is not None
    assert view.state.screen == "choice", view.ended_outcome.object


def _save(view: ToolView) -> None:
    _click(view, view.button)
    assert view.state is not None
    assert view.state.screen == "done", view.ended_outcome.object


def _lines(page: PlatePage) -> list[Any]:
    assert page.journal._flush(10.0), "the journal's thread did not write"
    journal = read_journal(page.run_doc.parent / f"{page.run_doc.stem}.journal.jsonl")
    assert journal.problems == ()
    return list(journal.lines)


def test_the_walk_to_the_list_is_told_by_its_journal(
    make_view: Callable[[Path], ToolView], tmp_path: Path
) -> None:
    view = make_view(_profile(tmp_path, shifted=True))
    view.page.record_actions()
    view.tick()

    _to_the_choice(view)
    _click(view, view.walk_button)
    _key(view, "n")
    _key(view, "p")
    frame = view._edit_frame
    assert frame is not None
    height, width = frame.image.shape
    scale = frame.pixel_size_um or 1.0
    # A click 60 camera pixels right of the frame's centre moves the field.
    view.image_view._tapped(
        SimpleNamespace(
            x=((width - 1) / 2.0 + 60.5) * scale,
            y=((height - 1) / 2.0 + 0.5) * scale,
        )
    )
    _until_idle(view)
    for key in ("n", "d", "a", "z"):
        _key(view, key)
    _click(view, view.back_button)
    _save(view)

    lines = _lines(view.page)
    made = [line for line in lines if isinstance(line, ActionMade)]
    assert [(line.action, line.screen, line.ask) for line in made] == [
        ("recipe", "plate", None),
        ("wells", "plate", "plate-on"),
        ("wells", "plate", "plate-on"),
        ("recipe", "plate", "plate-on"),
        ("autofocus", "focus", "focus-map"),
        ("recipe", "focus", "focus-map"),
        ("recipe", "focus", "well-plane B3"),
        ("recipe", "focus", "focus-scan"),
        ("visit-field", "choice", "choice"),
        ("visit-field", "fields", "choice"),
        ("visit-field", "fields", "choice"),
        ("move-field", "fields", "choice"),
        ("visit-field", "fields", "choice"),
        ("delete-field", "fields", "choice"),
        ("add-field", "fields", "choice"),
        ("undo-field", "fields", "choice"),
        ("recipe", "choice", "choice"),
    ]
    assert {line.page for line in made} == {"tool"}
    assert {line.how for line in made} <= {"done", "started"}
    # Each action that went on the worker says how it ended, once.
    started = [line.id for line in made if line.how == "started"]
    ended = [line.of for line in lines if isinstance(line, ActionEnded)]
    assert sorted(ended) == sorted(started)
    # The screens shown, in the order the operator went through them.
    shown: list[str] = []
    for line in lines:
        if isinstance(line, ScreenShown) and line.screen != (shown or [None])[-1]:
            assert line.screen is not None
            shown.append(line.screen)
    assert shown[0] == "plate"
    assert [s for s in shown if s != "going"][-3:] == ["fields", "choice", "done"]


# The one measured value an event's text holds: how long its run took (``Go to done in 0.1 s``).
_TOOK = re.compile(r"(?<=\bdone in )\d+\.\d(?= s\b)")


def _plain(value: Any) -> Any:
    """A run document without what two identical runs write differently: times, attempts, tokens, durations."""
    if isinstance(value, str):
        return _TOOK.sub("<measured>", value)
    if isinstance(value, dict):
        return {
            key: _plain(item)
            for key, item in value.items()
            if not key.endswith(("_utc", "_s", "_ms"))
            and key not in ("utc", "attempt", "timing", "well_timing", "token")
        }
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


def _walked(view: ToolView) -> dict[str, Any]:
    """The plate question answered and the recipe run to its focus question: the run document."""
    _click(view, view.button)
    _tap_well(view, "B2")
    _tap_well(view, "B3")
    _click(view, view.button)
    assert view.state is not None
    assert view.state.screen == "focus", view.ended_outcome.object
    document: dict[str, Any] = json.loads(view.page.run_doc.read_text(encoding="utf-8"))
    return document


def test_the_run_document_is_the_same_with_and_without_a_journal(
    make_view: Callable[[Path], ToolView], tmp_path: Path
) -> None:
    profile = _profile(tmp_path, shifted=False)
    view = make_view(profile)
    plain = _walked(view)
    view.page.close()
    # The same folder for both walks: the fixture writes its run document in ``run``.
    view.page.run_doc.parent.rename(tmp_path / "run-plain")
    view = make_view(profile)
    view.page.record_actions()
    view.tick()
    recorded = _walked(view)

    assert list(view.page.run_doc.parent.glob("*.journal.jsonl"))
    assert _plain(recorded) == _plain(plain)


def test_the_first_screen_says_that_actions_are_recorded_only_where_they_are(
    make_view: Callable[[Path], ToolView], tmp_path: Path
) -> None:
    view = make_view(_profile(tmp_path, shifted=False))
    assert not view.journal_told.visible

    view.page.record_actions()
    view.tick()
    assert view.journal_told.visible
    assert "without your name" in view.journal_told.object

    _click(view, view.button)
    assert view.state is not None
    assert view.state.screen == "plate"
    assert view.journal_told.visible
    _tap_well(view, "B2")
    _click(view, view.button)
    assert view.state.screen == "focus"
    assert not view.journal_told.visible
