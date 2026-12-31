"""The two views and the journal of the actions: the press, the place and what they say (m5 §44)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest

from smc.hardware import Microscope
from smc.hardware.profile import HolderSection, Profile, RecipeSection
from smc.plugins.presets import PresetError
from smc.run.journal import (
    ActionMade,
    JournalLine,
    ScreenShown,
    journal_path,
    read_journal,
)
from smc.testing import FakeCore
from smc.ui.controller import PlatePage
from smc.ui.journal import JOURNAL_NOT_SAVED, JOURNAL_TOLD, WORDS_NOT_KEPT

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


def _actions(page: PlatePage) -> list[ActionMade]:
    return [line for line in _lines(page) if isinstance(line, ActionMade)]


def test_a_folder_typed_and_a_presets_name_are_not_in_the_journal(
    page: PlatePage, tmp_path: Path
) -> None:
    page.record_actions()
    view = ToolView(page)
    view.tick()

    for typed in ("Marie Curie/plate", str(tmp_path / "Marie Curie" / "plate")):
        view.folder_input.value_input = typed
        view.folder_button.clicks += 1
    with pytest.raises(PresetError):
        page.load_preset("marie-curie")
    assert page.choose_recipe("no-such-recipe") != ""

    first, second, preset, recipe = _actions(page)
    assert (first.action, first.how, first.why) == (
        "choose-folder",
        "refused",
        # The example of the sentence goes through the same scrubbing as any text.
        "... is not a full path: type it from the drive, for example plate-1.",
    )
    assert (second.how, second.why) == (
        "refused",
        "... does not exist. The tool makes one folder, inside a folder that "
        "exists: check the name....",
    )
    assert (preset.action, preset.how, preset.why) == (
        "load-preset",
        "refused",
        WORDS_NOT_KEPT,
    )
    assert (recipe.action, recipe.how) == ("choose-recipe", "refused")
    written = journal_path(page.run_doc).read_text(encoding="utf-8").lower()
    assert "marie" not in written


def test_the_question_smc_posts_after_a_folder_is_chosen_is_no_press(
    page: PlatePage, tmp_path: Path
) -> None:
    page.record_actions()
    view = ToolView(page)
    view.tick()
    view.button.clicks += 1
    assert page.join(WAIT_S), "the recipe did not reach its question"
    view.tick()
    before = page.run_doc

    view.folder_input.value_input = str(tmp_path / "other")
    view.folder_button.clicks += 1
    assert page.join(WAIT_S), "the new plate's question was not posted"

    assert page.run_doc != before
    # The press is in the old plate's journal, and the new one holds no action.
    assert _actions(page) == []
    old = read_journal(journal_path(before)).lines
    assert [line.action for line in old if isinstance(line, ActionMade)] == [
        "recipe",
        "choose-folder",
    ]


@pytest.mark.parametrize(
    ("raised", "said"),
    [
        (ValueError("no such well"), "no such well"),
        (KeyError("B2"), "that action failed on the page: KeyError: 'B2'"),
    ],
)
def test_a_handler_that_raises_is_a_refused_press(
    page: PlatePage,
    monkeypatch: pytest.MonkeyPatch,
    raised: Exception,
    said: str,
) -> None:
    def fail(self: ToolView) -> None:
        raise raised

    monkeypatch.setattr(ToolView, "on_button", fail)
    page.record_actions()
    view = ToolView(page)
    view.tick()

    view.button.clicks += 1

    (press,) = _actions(page)
    assert (press.action, press.how) == ("press", "refused")
    assert press.why.startswith(said)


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
