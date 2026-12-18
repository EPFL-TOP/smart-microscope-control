"""What a recipe needs of a stand and what a stand lacks of it: pure values, no stand, no page (m5 §35, #868).

The judge reads five facts (``StandSide``) and gives the words of every need the stand does
not meet; the words are the page's, the worker's and the command's, so they are pinned here
once, ASCII (FM-20), and each names where it is set (FM-98).
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from smc.recipes.needs import (
    AUTOFOCUS_HOLDS,
    HOLDER_CENTRE,
    LACK_AUTOFOCUS_HOLDS,
    LACK_HOLDER_CENTRE,
    LACK_MAP_OBJECTIVE,
    LACK_SCAN_OBJECTIVE,
    LACKS_HEADLINE,
    MAP_OBJECTIVE,
    SCAN_OBJECTIVE,
    Need,
    StandSide,
    lacks,
    lacks_line,
)

#: A stand that meets every need: the held stand of a profile that names everything.
HELD = StandSide(
    connected=True,
    map_objective="10x",
    scan_objective="40x",
    holder_centre_um=(0.0, 0.0),
    autofocus_can_engage=True,
)
ALL = (MAP_OBJECTIVE, SCAN_OBJECTIVE, HOLDER_CENTRE, AUTOFOCUS_HOLDS)


def test_a_stand_that_meets_every_need_lacks_nothing() -> None:
    assert lacks(ALL, HELD) == ()
    # A recipe that declares none (a third party's) is judged as before: nothing lacks.
    assert (
        lacks((), replace(HELD, map_objective=None, autofocus_can_engage=False)) == ()
    )


@pytest.mark.parametrize(
    ("need", "changed", "words", "where"),
    [
        (
            MAP_OBJECTIVE,
            {"map_objective": None},
            LACK_MAP_OBJECTIVE,
            "[recipe] map_objective",
        ),
        (
            SCAN_OBJECTIVE,
            {"scan_objective": None},
            LACK_SCAN_OBJECTIVE,
            "[recipe] scan_objective",
        ),
        (
            HOLDER_CENTRE,
            {"holder_centre_um": None},
            LACK_HOLDER_CENTRE,
            "[holder] plate_centre_xy_um",
        ),
    ],
)
def test_a_profile_need_is_lacking_on_a_closed_stand_and_its_words_name_where_it_is_set(
    need: Need, changed: dict[str, object], words: str, where: str
) -> None:
    # A need the profile says is judged on a closed stand, before any connect (D3): a
    # profile that lacks it is refused before the stand is opened. Each alone, so that one
    # need's missing fact never reads as another's.
    closed = replace(HELD, connected=False, **changed)  # type: ignore[arg-type]

    assert lacks((need,), closed) == (words,)
    assert need.lacking == words
    assert where in words
    # And the same on a held stand, where every need is judged.
    assert lacks((need,), replace(HELD, **changed)) == (words,)  # type: ignore[arg-type]
    # The others, with their facts present, say nothing of it.
    others = tuple(n for n in ALL if n is not need)
    assert words not in lacks(others, closed)


def test_a_stand_need_is_not_judged_on_a_closed_stand() -> None:
    # What a closed stand's autofocus can do is not known, and unknown is not lacking (D3).
    closed = replace(HELD, connected=False, autofocus_can_engage=False)

    assert AUTOFOCUS_HOLDS.on_the_stand
    assert lacks((AUTOFOCUS_HOLDS,), closed) == ()
    # The three that the profile says are not on the stand.
    assert not any(
        n.on_the_stand for n in (MAP_OBJECTIVE, SCAN_OBJECTIVE, HOLDER_CENTRE)
    )


def test_the_autofocus_need_is_lacking_on_a_held_stand_whose_autofocus_cannot_engage() -> (
    None
):
    one_shot = replace(HELD, autofocus_can_engage=False)

    assert lacks((AUTOFOCUS_HOLDS,), one_shot) == (LACK_AUTOFOCUS_HOLDS,)
    assert lacks((AUTOFOCUS_HOLDS,), HELD) == ()
    # The words say what the recipe does with it and that the stand's autofocus is the cause.
    assert "holds focus" in LACK_AUTOFOCUS_HOLDS
    assert "one shot at a time" in LACK_AUTOFOCUS_HOLDS


def test_the_lacks_keep_the_order_the_recipe_declares() -> None:
    nothing = StandSide(
        connected=True,
        map_objective=None,
        scan_objective=None,
        holder_centre_um=None,
        autofocus_can_engage=False,
    )

    assert lacks(ALL, nothing) == (
        LACK_MAP_OBJECTIVE,
        LACK_SCAN_OBJECTIVE,
        LACK_HOLDER_CENTRE,
        LACK_AUTOFOCUS_HOLDS,
    )
    assert lacks(tuple(reversed(ALL)), nothing) == (
        LACK_AUTOFOCUS_HOLDS,
        LACK_HOLDER_CENTRE,
        LACK_SCAN_OBJECTIVE,
        LACK_MAP_OBJECTIVE,
    )
    # A closed stand drops the stand's need and keeps the rest in the same order.
    assert lacks(ALL, replace(nothing, connected=False)) == (
        LACK_MAP_OBJECTIVE,
        LACK_SCAN_OBJECTIVE,
        LACK_HOLDER_CENTRE,
    )


def test_lacks_line_is_the_headline_then_the_lacks_joined() -> None:
    assert LACKS_HEADLINE == "{title} cannot run on this stand"
    assert lacks_line("A recipe", ("no x", "no y")) == (
        "A recipe cannot run on this stand: no x; no y"
    )
    assert (
        lacks_line("A recipe", ("no x",)) == "A recipe cannot run on this stand: no x"
    )


def test_the_words_are_the_designs_own_and_say_what_is_missing_and_where_it_is_set() -> (
    None
):
    # A typed copy of m5 §35 D1's table, not the constants: a card that no longer says what
    # is missing or who acts must fail here (FM-98).
    assert LACK_MAP_OBJECTIVE == (
        "no map objective: an expert names it in the profile, [recipe] map_objective"
    )
    assert LACK_SCAN_OBJECTIVE == (
        "no scan objective: an expert names it in the profile, [recipe] scan_objective"
    )
    assert LACK_HOLDER_CENTRE == (
        "no position of the plate holder: an expert measures it and writes it in the "
        "profile, [holder] plate_centre_xy_um"
    )
    assert LACK_AUTOFOCUS_HOLDS == (
        "no autofocus that holds focus: this recipe keeps the autofocus locked while it "
        "maps the wells, and this stand's autofocus focuses one shot at a time or is "
        "missing (the stand's autofocus device)"
    )


def test_a_need_no_rule_judges_is_an_error_and_not_the_autofocus() -> None:
    # A new ``NeedKey`` without its line in ``_has`` must fail loudly: read as the autofocus
    # it would be met on every stand whose autofocus holds focus.
    unjudged = Need("light-source", True, "no light source")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="light-source"):
        lacks((unjudged,), HELD)


def test_every_word_is_ascii() -> None:
    # FM-20: the words reach a Windows console, a log and a run document.
    words = [need.lacking for need in ALL] + [LACKS_HEADLINE]
    for word in words:
        assert word.isascii(), word
        assert "\n" not in word, word


def test_the_four_needs_are_distinct_and_keyed() -> None:
    assert [need.key for need in ALL] == [
        "map-objective",
        "scan-objective",
        "holder-centre",
        "autofocus-holds",
    ]
    assert len({need.lacking for need in ALL}) == 4
