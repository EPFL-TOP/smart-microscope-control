"""The rail's words and parts, the editor's card and the lacks card's way out (m5 §38 D2, D3.4, D3.5, #1072).

Pure: the view draws what these functions say (``test_tool_page.py``), so a rule is tested here on
numbers written by hand.
"""

from __future__ import annotations

import pytest

from smc.ui import field_editor
from smc.ui.tool import (
    EDIT_CARD,
    EDIT_CARD_CELLS,
    LABEL_SAVE_LIST,
    LACKS_WHY_CHOOSE,
    LACKS_WHY_STARTED,
    RECIPE_LABEL,
    TIME_NOT_KNOWN,
    TimeLeft,
    lacks_card,
    rail_parts,
    rail_time,
    rail_words,
    time_left,
)

TITLE = "From the plate to the NIS list"


def test_rail_before_the_first_stamp_names_the_recipe_and_its_steps() -> None:
    words = rail_words(TITLE, 17, None, "", done=False)

    assert words == "From the plate to the NIS list: 17 steps"
    assert rail_parts(17, None, done=False) == ("left",) * 17


def test_rail_while_the_recipe_goes_says_step_k_of_n_and_its_title() -> None:
    words = rail_words(TITLE, 17, 9, "The focus map at Nikon 10X S Fluor", done=False)
    parts = rail_parts(17, 9, done=False)

    assert words == "Step 9 of 17: The focus map at Nikon 10X S Fluor"
    assert parts == ("done",) * 8 + ("now",) + ("left",) * 8
    assert len(parts) == 17


def test_rail_with_no_step_title_says_the_step_alone() -> None:
    # A recipe line with no title (a third party's recipe) is `Step 3 of 14`, never `Step 3 of 14: `.
    assert rail_words(TITLE, 14, 3, "", done=False) == "Step 3 of 14"


def test_rail_on_the_first_and_the_last_step_has_no_empty_side() -> None:
    assert rail_parts(4, 1, done=False) == ("now", "left", "left", "left")
    assert rail_parts(4, 4, done=False) == ("done", "done", "done", "now")


def test_rail_on_the_done_screen_marks_every_step_done() -> None:
    words = rail_words(TITLE, 17, 17, "The list for NIS", done=True)

    assert words == "Done: 17 of 17 steps"
    assert rail_parts(17, 17, done=True) == ("done",) * 17


STEPS = ["stand", "focus", "scan", "export"]
#: The last finished run's seconds per step.
KEPT = {"stand": 10.0, "focus": 20.0, "scan": 100.0, "export": 5.0}


def test_time_left_is_the_rest_of_this_step_and_the_later_ones() -> None:
    # 30 s of the scan's 100 are done: 70 of it, then the export's 5.
    assert time_left(STEPS, KEPT, 3, 30.0) == TimeLeft(75.0, False)
    assert time_left(STEPS, KEPT, 1, 0.0) == TimeLeft(135.0, False)
    # The last step has no later one.
    assert time_left(STEPS, KEPT, 4, 1.0) == TimeLeft(4.0, False)
    # The current step has taken longer than it did: nothing of it is left, never below 0,
    # and it is said over.
    assert time_left(STEPS, KEPT, 3, 130.0) == TimeLeft(5.0, True)
    # Exactly as long as last time is not over.
    assert time_left(STEPS, KEPT, 3, 100.0) == TimeLeft(5.0, False)


def test_time_left_before_the_first_stamp_is_the_whole_recipe() -> None:
    assert time_left(STEPS, KEPT, None, 0.0) == TimeLeft(135.0, False)
    # A step the kept times do not name counts 0.
    assert time_left([*STEPS, "new"], KEPT, None, 0.0) == TimeLeft(135.0, False)


@pytest.mark.parametrize(
    ("seconds", "words"),
    [
        (0.0, "less than 1 min left"),
        (59.0, "less than 1 min left"),
        (60.0, "about 1 min left"),
        (61.0, "about 2 min left"),
        (3599.0, "about 60 min left"),
        (3600.0, "about 1 h 00 min left"),
        (3900.0, "about 1 h 05 min left"),
        (3901.0, "about 1 h 06 min left"),
    ],
)
def test_rail_time_words(seconds: float, words: str) -> None:
    left = TimeLeft(seconds, False)

    assert rail_time(left, done=False, wells=2, kept_wells=2) == words


def test_rail_time_past_the_last_runs_time_never_counts_to_zero() -> None:
    over = TimeLeft(200.0, True)
    assert rail_time(over, done=False, wells=2, kept_wells=2) == "more than 4 min left"
    assert rail_time(TimeLeft(4000.0, True), done=False, wells=2, kept_wells=2) == (
        "more than 1 h 07 min left"
    )
    # Less than a minute of it left: no number at all.
    for seconds in (0.0, 59.0):
        assert rail_time(
            TimeLeft(seconds, True), done=False, wells=2, kept_wells=2
        ) == ("longer than the last run")


def test_rail_time_names_the_last_runs_wells_when_they_differ() -> None:
    left = TimeLeft(300.0, False)

    assert rail_time(left, done=False, wells=3, kept_wells=1) == (
        "about 5 min left (last run: 1 well)"
    )
    assert rail_time(left, done=False, wells=1, kept_wells=3) == (
        "about 5 min left (last run: 3 wells)"
    )
    # None answered yet: the time cannot be for this plate's wells.
    assert rail_time(left, done=False, wells=0, kept_wells=3) == (
        "about 5 min left (last run: 3 wells)"
    )
    # As many as last time: nothing is added.
    assert rail_time(left, done=False, wells=3, kept_wells=3) == "about 5 min left"
    # The note is on the words that have no number too.
    assert rail_time(TimeLeft(1.0, True), done=False, wells=1, kept_wells=2) == (
        "longer than the last run (last run: 2 wells)"
    )


def test_rail_time_is_not_known_without_a_kept_run() -> None:
    words = rail_time(None, done=False, wells=2, kept_wells=0)

    assert words == TIME_NOT_KNOWN == "time left not known yet"
    assert not any(character.isdigit() for character in words)


def test_rail_time_says_nothing_on_the_done_screen() -> None:
    assert rail_time(TimeLeft(100.0, False), done=True, wells=2, kept_wells=2) == ""
    assert rail_time(None, done=True, wells=0, kept_wells=0) == ""


def test_rail_after_a_dry_run_says_ended_after_its_step() -> None:
    # A dry run ends at the focus map: the bar stops where the run did, and the words never
    # say `Done` for a recipe that did not reach its end.
    words = rail_words(TITLE, 17, 9, "The focus map", done=True)
    parts = rail_parts(17, 9, done=True)

    assert words == "Ended after step 9 of 17"
    assert parts == ("done",) * 9 + ("left",) * 8
    # One step short of the end is still not the end.
    assert rail_words(TITLE, 17, 16, "x", done=True) == "Ended after step 16 of 17"


@pytest.mark.parametrize(
    ("steps", "step"),
    [(17, 0), (17, 18), (17, -1), (0, None), (0, 1), (-3, None)],
)
def test_rail_refuses_a_step_out_of_range(steps: int, step: int | None) -> None:
    with pytest.raises(ValueError, match=r"at least one step|outside 1"):
        rail_words(TITLE, steps, step, "x", done=False)
    with pytest.raises(ValueError, match=r"at least one step|outside 1"):
        rail_parts(steps, step, done=False)


def test_rail_refuses_the_done_screen_before_any_step() -> None:
    # `done` with no step is a state the tool cannot be in: its screen is `done` only when a
    # step ended, so the rail would be inventing a place in the recipe.
    with pytest.raises(ValueError, match="not done before its first step"):
        rail_words(TITLE, 17, None, "", done=True)
    with pytest.raises(ValueError, match="not done before its first step"):
        rail_parts(17, None, done=True)


def test_rail_has_one_part_for_each_step_whatever_the_position() -> None:
    for steps in (1, 2, 17):
        for step in (None, *range(1, steps + 1)):
            for done in (False, True) if step is not None else (False,):
                assert len(rail_parts(steps, step, done=done)) == steps


LACKS = ["no autofocus that holds focus: this recipe keeps the autofocus locked"]


def test_lacks_card_names_the_recipe_to_choose_instead() -> None:
    # m5 §38 D3.5 (#1072, F5): the card of a stand that lacks something says which recipe this
    # stand can run, as the closing step, where the other cards have their button. It still has
    # no button: the step is a thing the operator does in the list.
    card = lacks_card(TITLE, LACKS, stamped=False, instead="Time-lapse scan")

    assert card.press == 'Choose "Time-lapse scan" in the Recipe list'
    assert RECIPE_LABEL in card.press
    assert card.steps == (
        "No autofocus that holds focus: this recipe keeps the autofocus locked",
    )
    assert card.why == f"Why: {LACKS_WHY_CHOOSE}"


def test_lacks_card_without_another_recipe_keeps_its_closing_step() -> None:
    # No other recipe runs on this stand: there is nothing to choose, so the card keeps what it
    # had (no closing step, the why that sends to an expert).
    card = lacks_card(TITLE, LACKS, stamped=False)

    assert card.press == ""
    assert card.why == f"Why: {LACKS_WHY_CHOOSE}"


def test_lacks_card_after_a_stamp_does_not_offer_a_choice_that_is_no_longer_there() -> (
    None
):
    # Once the document holds a stamp the recipe is this plate's: the select is hidden, and a
    # step that sends the operator to it would send them to nothing.
    card = lacks_card(TITLE, LACKS, stamped=True, instead="Time-lapse scan")

    assert card.press == ""
    assert card.why == f"Why: {LACKS_WHY_STARTED}"


def test_edit_card_closes_on_the_editors_own_save_label() -> None:
    # m5 §38 D3.4 (#1072, F6): the editor asks as every other screen asks: a headline, the keys as
    # two steps and the press of its one button. The closing step is built from the tool's label
    # of the choice's button, while the editor draws its own button from ``field_editor``'s: the
    # two strings are the same words and this holds them equal (the plan: do not merge them).
    assert field_editor.SAVE_LABEL == LABEL_SAVE_LIST
    assert EDIT_CARD.press == f'Press "{field_editor.SAVE_LABEL}"'
    assert EDIT_CARD.headline == "Look at each field at the 40x"
    assert EDIT_CARD.why == ""


def test_edit_card_names_the_keys_the_editor_listens_to() -> None:
    # The steps say what a key does, and each key they name is a key of the table (D9).
    first, second = EDIT_CARD.steps
    assert first == (
        "N and P go from field to field; a click on the frame moves the field there"
    )
    assert second == (
        "D deletes the field, A adds one where the stage is, Z undoes; "
        "C corrects the cells, V accepts them"
    )
    for key in "npdazcv":
        assert key in field_editor.EDIT_KEYS


def test_the_cells_card_says_what_a_click_does_in_the_mode() -> None:
    # m5 §43 D4 (#1194): in the Cells mode a click does not move the field, so the card says
    # what it does there; the headline and the one action stay the editor's.
    assert EDIT_CARD_CELLS.steps == (
        "N and P go from field to field; a click on a cell changes its class, off every cell "
        "it adds one",
        "V says every class shown is right, C goes back to the fields",
    )
    assert EDIT_CARD_CELLS.headline == EDIT_CARD.headline
    assert EDIT_CARD_CELLS.press == EDIT_CARD.press
    assert EDIT_CARD_CELLS.why == ""
    for key in "npcv":
        assert key in field_editor.EDIT_KEYS
