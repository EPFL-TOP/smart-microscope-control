"""The rail's words and parts, the editor's card and the lacks card's way out (m5 §38 D2, D3.4, D3.5, #1072).

Pure: the view draws what these functions say (``test_tool_page.py``), so a rule is tested here on
numbers written by hand.
"""

from __future__ import annotations

import pytest

from smc.ui.tool import rail_parts, rail_words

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
