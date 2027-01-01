"""The tool's state, its request card and its working words: pure, no stand, no browser (m5 §30.15 D98 to D103, #1042).

``tool_mode`` and ``request_card`` are the functions the view only draws (FM-155: what the
chip says and what the card holds are decided from the state and the question's parts, never
from the words of a line).
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from smc.plugins.api import Progress
from smc.recipes.plate_to_nis import ASK_FOCUS_MAP, ASK_PLATE_ON, CONFIRM_PLANE
from smc.run import RecipeEvent, RecipeTimeline
from smc.run.document import AskText
from smc.ui.tool import (
    CHOOSE_AND_CLICK,
    CONNECT_FIRST,
    LABEL_BEGIN,
    LABEL_CONNECT,
    LABEL_FOCUSED,
    LABEL_PLATE_ON,
    LABEL_SAVE_LIST,
    LABEL_TRY_AGAIN,
    MODE_WORDS,
    STILL_LINE,
    TAB_TITLES,
    ToolScreen,
    ToolState,
    halted_card,
    progress_words,
    request_card,
    still_line,
    tool_mode,
    turn_id,
)

SCREENS: tuple[ToolScreen, ...] = (
    "plate",
    "focus",
    "marks",
    "choice",
    "going",
    "ended",
    "done",
)


def _state(screen: ToolScreen, label: str | None = LABEL_FOCUSED) -> ToolState:
    return ToolState(screen, "focus-map", None, label)


@pytest.mark.parametrize("halted", [False, True])
def test_tool_mode_waits_on_the_four_questions_works_on_going_and_stops_on_ended_or_halted(
    halted: bool,
) -> None:
    modes = {screen: tool_mode(_state(screen), halted=halted) for screen in SCREENS}

    # The four screens where smc asks and nothing runs: the operator is waited for, unless the
    # stand was stopped (STOP is pressed and nothing runs until Resume).
    for screen in ("plate", "focus", "marks", "choice"):
        assert modes[screen] == ("stopped" if halted else "waiting"), screen
    assert modes["going"] == ("stopped" if halted else "working")
    # A step that did not finish is stopped whether or not the stand is halted.
    assert modes["ended"] == "stopped"


@pytest.mark.parametrize("halted", [False, True])
def test_done_is_never_stopped(halted: bool) -> None:
    assert tool_mode(_state("done", None), halted=halted) == "done"


def test_the_chips_words_are_ascii_and_one_per_mode() -> None:
    assert MODE_WORDS == {
        "working": "smc is working",
        "waiting": "smc is waiting for you",
        "stopped": "smc stopped",
        "done": "smc is done",
    }
    assert all(words.isascii() for words in MODE_WORDS.values())


def test_request_card_closes_with_the_button_label_never_typed_in_the_recipe() -> None:
    parts = CONFIRM_PLANE.format(well="B3", map="the 10x", dz="+4.0", first="B2")

    card = request_card(parts, parts.sentence(), _state("focus"), connected=True)

    assert card.headline == "Check the focus in B3 at the 10x"
    # The steps are the recipe's, the first letter made a capital by the card; the view
    # numbers them, and the press is numbered last.
    assert card.steps == (
        "Look at the cells with Live",
        "If they are not sharp, lock the autofocus and turn the focus knob until they are",
    )
    assert card.press == f'Press "{LABEL_FOCUSED}"'
    assert card.why == "Why: smc focused B3 at the 10x, +4.0 µm from B2's plane."
    # Another screen, another button: the label is the state's own.
    saved = request_card(
        None, "Check them", _state("choice", LABEL_SAVE_LIST), connected=True
    )
    assert saved.press == f'Press "{LABEL_SAVE_LIST}"'
    # No recipe text names a button: the closing step is always the state's.
    for template in (ASK_PLATE_ON, ASK_FOCUS_MAP):
        words = template.format(turns="turns to the 10x", well="B3", map="the 10x")
        assert "Press" not in words.sentence()
        assert "go on" not in words.sentence()


def test_request_card_has_no_press_when_the_state_has_no_button() -> None:
    parts = AskText(headline="Mark the objects", steps=("click each one",))

    card = request_card(parts, "x", _state("marks", None), connected=True)

    assert card.press == ""
    assert card.steps == ("Click each one",)
    assert card.why == ""


def test_request_card_of_a_document_with_no_parts_keeps_the_text_as_headline() -> None:
    # D102: an older document, or a recipe of a third party, wrote the sentence only.
    card = request_card(None, "Put it on, then go on.", _state("focus"), connected=True)

    assert card.headline == "Put it on, then go on."
    assert card.steps == ()
    assert card.why == ""
    assert card.press == f'Press "{LABEL_FOCUSED}"'


def test_request_card_says_what_to_do_when_no_question_waits() -> None:
    # A closed stand: connect first, whatever a document left (a restart's question the stand
    # cannot answer until it is open again).
    closed = request_card(
        AskText(headline="Old question"),
        "Old question.",
        _state("plate", LABEL_CONNECT),
        connected=False,
    )
    assert closed.headline == CONNECT_FIRST
    assert closed.press == f'Press "{LABEL_CONNECT}"'
    assert closed.steps == ()
    assert closed.why == ""

    # A held stand with no stamp: Begin posts the plate's question and answers nothing.
    begin = request_card(None, "", _state("plate", LABEL_BEGIN), connected=True)
    assert begin.headline == "Begin"
    assert begin.why == (
        "Why: The recipe asks for the plate and the wells first, "
        "and names every turn it will make."
    )
    assert begin.press == f'Press "{LABEL_BEGIN}"'

    # Otherwise the plate screen's own instruction.
    plain = request_card(None, "", _state("plate", LABEL_PLATE_ON), connected=True)
    assert plain.headline == CHOOSE_AND_CLICK
    assert plain.press == f'Press "{LABEL_PLATE_ON}"'


def test_request_card_of_the_ended_screens_button_says_try_again() -> None:
    # The ended screen has no card of its own, but the function answers for any state.
    card = request_card(None, "", _state("ended", LABEL_TRY_AGAIN), connected=True)

    assert card.press == f'Press "{LABEL_TRY_AGAIN}"'


def test_the_halted_card_says_resume_then_the_states_own_button() -> None:
    # #1204 D4: the way on after a STOP is *Resume*, then the button the screen has (FM-155:
    # its words, never a name the card types).
    card = halted_card(_state("ended", LABEL_TRY_AGAIN))

    assert card.headline == "STOP was pressed"
    assert card.steps == ("Press Resume (top right)",)
    assert card.press == f'Press "{LABEL_TRY_AGAIN}"'
    assert card.why == (
        "Why: Try again does this step again. A scan keeps the wells it finished, and "
        "takes again the one it was in."
    )
    closed = halted_card(_state("ended", LABEL_CONNECT))
    assert closed.press == f'Press "{LABEL_CONNECT}"'


@pytest.mark.parametrize("name", ["cells", "route", "nis-export", "density", "report"])
def test_still_line_only_for_an_offline_activity(name: str) -> None:
    offline = frozenset({"cells", "route", "nis-export", "density", "report"})

    assert still_line(name, offline) == STILL_LINE


def test_still_line_claims_nothing_for_a_step_that_may_move_the_stand() -> None:
    offline = frozenset({"cells", "route", "nis-export"})

    # The map's scan moves the stand; the recipe's own activity name and no activity at all
    # carry no claim; a plugin that does not declare itself offline never gets one (FM-155).
    for running in (
        "scan",
        "Run the recipe",
        "goto-well",
        "some-third-party-tool",
        None,
    ):
        assert still_line(running, offline) == ""
    assert still_line("cells", frozenset()) == ""
    assert STILL_LINE == (
        "The stand does not move: smc is working on what it already measured."
    )
    assert STILL_LINE.isascii()


def test_progress_words_with_and_without_a_total() -> None:
    with_total = Progress(plugin="cells", done=32, total=109, message="B3 B3_0037")
    without_total = Progress(plugin="route", done=5, total=None, message="B3")

    assert progress_words(with_total, 101.4) == "32 of 109: B3 B3_0037 (1:41 so far)"
    assert progress_words(without_total, 9.0) == "5: B3 (0:09 so far)"
    # No message: no dangling colon.
    bare = Progress(plugin="cells", done=1, total=2, message="")
    assert progress_words(bare, 61.0) == "1 of 2 (1:01 so far)"


def test_progress_words_without_a_report_say_the_time_alone() -> None:
    assert progress_words(None, 142.1) == "2:22 so far"
    # An hour and more stays minutes, the way a stand's clock shows a step's length.
    assert progress_words(None, 3725.0) == "62:05 so far"
    # No time known (no stamp read yet) and no report: nothing to say.
    assert progress_words(None, None) == ""
    done_only = Progress(plugin="cells", done=3, total=9, message="B2")
    assert progress_words(done_only, None) == "3 of 9: B2"


def test_progress_words_say_the_time_left_at_this_pace() -> None:
    # m5 §40 D5: beside the time so far, in the same minutes and seconds.
    cells = Progress(plugin="cells", done=32, total=109, message="B3 B3_0037")

    assert progress_words(cells, 101.0, 243.6) == (
        "32 of 109: B3 B3_0037 (1:41 so far, about 4:03 left at this pace)"
    )
    # No stamp read yet: the pace alone, with no stray comma.
    assert progress_words(cells, None, 61.0) == (
        "32 of 109: B3 B3_0037 (about 1:01 left at this pace)"
    )
    # A pace with no report cannot be: the caller has one only from reports.
    assert progress_words(None, 5.0) == "0:05 so far"


def test_turn_id_is_none_without_a_stamp() -> None:
    empty = RecipeTimeline(recipe="plate-to-nis", version=10, events=())

    assert turn_id("waiting", None) is None
    assert turn_id("waiting", empty) is None


def test_turn_id_changes_with_the_stamp_and_with_the_mode() -> None:
    def timeline(minute: int) -> RecipeTimeline:
        return RecipeTimeline(
            recipe="plate-to-nis",
            version=10,
            events=(
                RecipeEvent(
                    utc=datetime(2026, 12, 24, 9, minute, tzinfo=timezone.utc),
                    kind="asked",
                    step="focus",
                ),
            ),
        )

    first = turn_id("waiting", timeline(1))

    assert first is not None
    # The same stamp and mode are the same turn, in every tab.
    assert turn_id("waiting", timeline(1)) == first
    assert turn_id("waiting", timeline(2)) != first
    assert turn_id("stopped", timeline(1)) != first


def test_the_tabs_titles_are_ascii_and_one_per_mode() -> None:
    assert TAB_TITLES == {
        "working": "smc: working",
        "waiting": "smc: waiting for you",
        "stopped": "smc: stopped",
        "done": "smc: done",
    }
    assert set(TAB_TITLES) == set(MODE_WORDS)


def test_progress_words_never_show_a_negative_time() -> None:
    # The page's clock is the server's, the stamp the worker's: a clock that jumped back gives
    # a small negative age for one refresh, which reads as 0:00 and not as -1:-1.
    assert progress_words(None, -2.5) == "0:00 so far"
