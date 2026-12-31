"""The two views and the journal of the actions: the press, the place and what they say (m5 §44)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest

from smc.hardware import Microscope
from smc.hardware.profile import HolderSection, Profile, RecipeSection
from smc.run.journal import (
    ActionMade,
    JournalLine,
    ScreenShown,
    journal_path,
    read_journal,
)
from smc.testing import FakeCore
from smc.ui.controller import PlatePage
from smc.ui.journal import JOURNAL_NOT_SAVED, JOURNAL_TOLD

pytest.importorskip("panel")

from smc.ui.plate_page import PlatePageView, TextPane
from smc.ui.tool_page import NO_WELLS_YET, PLATE_NOT_NAMED, ToolView

#: A bounded wait (FM-44).
WAIT_S = 10.0


@pytest.fixture
def page(tmp_path: Path) -> Iterator[PlatePage]:
    """A closed page over a fake stand whose profile has what the recipe needs (m5 §35)."""
    profile = Profile.demo().model_copy(
        update={
            "recipe": RecipeSection(
                register_objective="Nikon 10X S Fluor",
                scan_objective="Nikon 40X Plan Fluor ELWD",
            ),
            "holder": HolderSection(
                plate_centre_xy_um=(0.0, 0.0), measured="by construction, a test"
            ),
        }
    )
    opened: list[Microscope] = []

    def opener() -> Microscope:
        opened.append(Microscope.from_core(cast("Any", FakeCore.demo_like()), profile))
        return opened[-1]

    held = PlatePage.closed(profile, tmp_path / "run.json", opener=opener)
    try:
        yield held
    finally:
        held.close()
        held.release()
        for stand in opened:
            stand.close()


def _lines(page: PlatePage) -> list[JournalLine]:
    assert page.journal._flush(WAIT_S)
    read = read_journal(journal_path(page.run_doc))
    assert read.problems == ()
    return list(read.lines)


def _texts(obj: Any) -> list[str]:
    """Every text a layout holds, wherever it is."""
    found = [obj.object] if isinstance(obj, TextPane) else []
    for child in getattr(obj, "objects", []) or []:
        found += _texts(child)
    return found


def test_the_screen_is_a_line_when_it_changes_and_not_at_each_tick(
    page: PlatePage,
) -> None:
    page.record_actions()
    view = ToolView(page)
    for _ in range(3):
        view.tick()

    (screen,) = [line for line in _lines(page) if isinstance(line, ScreenShown)]
    assert (screen.page, screen.screen) == ("tool", "plate")


def test_a_press_the_page_refuses_is_a_line_with_the_words_shown(
    page: PlatePage,
) -> None:
    page.record_actions()
    view = ToolView(page)
    view.tick()
    # The first press opens the stand and asks for the plate; the second finds none named.
    view.button.clicks += 1
    assert page.join(WAIT_S), "the recipe did not reach its question"
    view.tick()

    view.button.clicks += 1

    begun, press = [line for line in _lines(page) if isinstance(line, ActionMade)]
    assert view.message.object in (PLATE_NOT_NAMED, NO_WELLS_YET)
    assert (begun.action, begun.how) == ("recipe", "started")
    assert (press.action, press.how, press.why) == (
        "press",
        "refused",
        view.message.object,
    )
    assert (press.page, press.screen, press.ask) == ("tool", "plate", "plate-on")


def test_the_tool_says_the_actions_are_recorded_only_where_they_are(
    page: PlatePage,
) -> None:
    quiet = ToolView(page)
    quiet.tick()
    assert not quiet.journal_told.visible

    page.record_actions()
    told = ToolView(page)
    told.tick()

    assert told.journal_told.visible
    assert told.journal_told.object == JOURNAL_TOLD


def test_the_bench_says_it_too_and_a_press_of_its_own_is_a_line(
    page: PlatePage,
) -> None:
    assert JOURNAL_TOLD not in _texts(PlatePageView(page).layout)

    page.record_actions()
    bench = PlatePageView(page)
    assert JOURNAL_TOLD in _texts(bench.layout)
    # Beside the steps' buttons, not in the first step's column: there it pushed the
    # camera's calibration out of a 620 px window. Shown with the first step only.
    bench.show_step("stand")
    assert bench.journal_told.visible
    assert bench.journal_told not in bench.screens["stand"]
    bench.show_step("plate")
    assert not bench.journal_told.visible
    bench.expert_toggle.value = True
    assert not bench.journal_told.visible
    bench.show_step("stand")
    assert bench.journal_told.visible

    bench.preset_name.value = ""
    bench.preset_save_button.clicks += 1

    presses = [line for line in _lines(page) if isinstance(line, ActionMade)]
    assert [(p.action, p.page, p.why) for p in presses] == [
        ("press", "bench", "type a name to save the preset under")
    ]
    screens = [line for line in _lines(page) if isinstance(line, ScreenShown)]
    assert ("bench", "stand") in [(s.page, s.screen) for s in screens]


def test_a_line_that_cannot_be_written_is_said_once_on_the_tool(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(path: Path, lines: list[str]) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("smc.ui.journal.append_lines", refuse)
    page.record_actions()
    view = ToolView(page)
    view.tick()
    assert page.journal._flush(WAIT_S)

    view.tick()

    assert view.message.object == JOURNAL_NOT_SAVED.format(why="Permission denied")
    view.message.object = ""
    view.tick()
    assert view.message.object == ""
