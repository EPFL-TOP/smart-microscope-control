"""Which recipe a page runs: the profile's default, the operator's choice, and the run document's timeline (timelapse D34, #861).

On a page over a closed stand, with no hardware and no plugin: the rule is about the page's
state and the run document's, not about what a recipe does.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from smc.hardware.profile import Profile, RecipeSection
from smc.recipes import PLATE_TO_NIS, PLATE_TO_TIMELAPSE, RECIPES, recipe_named
from smc.run import RecipeEvent, RunDocument
from smc.run.document import append_recipe_event
from smc.ui.controller import PlatePage
from smc.ui.guide import RECIPE_CHOICE_UNKNOWN

NOW = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)


def _page(tmp_path: Path, *, default: str | None = None) -> PlatePage:
    profile = Profile.demo().model_copy(
        update={"recipe": RecipeSection(default=default)}
    )
    return PlatePage.closed(profile, tmp_path / "run.json", dry_run=True)


def _stamp(path: Path, recipe: str = "plate-to-nis", version: int = 1) -> None:
    """The first stamp of a recipe's timeline, as a click on *Run the recipe* writes it."""
    append_recipe_event(
        path,
        recipe=recipe,
        version=version,
        event=RecipeEvent(utc=NOW, kind="started", step="stand"),
    )


def test_the_recipes_are_the_two_this_smc_runs_in_the_order_it_offers_them() -> None:
    assert [recipe.name for recipe in RECIPES] == ["plate-to-nis", "plate-to-timelapse"]
    assert recipe_named("plate-to-nis") is PLATE_TO_NIS
    assert recipe_named("plate-to-timelapse") is PLATE_TO_TIMELAPSE
    assert recipe_named("plate-to-nothing") is None


def test_the_first_recipe_is_offered_when_the_profile_names_no_default(
    tmp_path: Path,
) -> None:
    page = _page(tmp_path)
    try:
        assert page.recipe() is RECIPES[0]
        assert page.recipe_problem == ""
    finally:
        page.close()


def test_the_profiles_default_is_the_first_choice(tmp_path: Path) -> None:
    page = _page(tmp_path, default="plate-to-timelapse")
    try:
        assert page.recipe() is PLATE_TO_TIMELAPSE
        assert page.recipe_problem == ""
        assert page.view().problems == ()
    finally:
        page.close()


@pytest.mark.parametrize("name", ["demo-zeiss-rough", "zeiss-observer7"])
def test_the_page_opens_on_the_one_recipe_the_stand_can_run(
    tmp_path: Path, name: str
) -> None:
    # #1204 D1, F1: the Zeiss's first screen was a yellow card saying that the first recipe
    # cannot run on the stand, which the owner read as the tool failing there.
    page = PlatePage.closed(Profile.load(name), tmp_path / "run.json", dry_run=True)
    try:
        assert page.recipe() is PLATE_TO_TIMELAPSE
        assert page.recipe_problem == ""
    finally:
        page.close()


@pytest.mark.parametrize("name", ["demo-sample", "demo"])
def test_two_recipes_that_can_run_or_none_open_on_the_first(
    tmp_path: Path, name: str
) -> None:
    # demo-sample can run both, the plain demo neither: as before D1.
    page = PlatePage.closed(Profile.load(name), tmp_path / "run.json", dry_run=True)
    try:
        assert page.recipe() is RECIPES[0]
        assert page.recipe_problem == ""
    finally:
        page.close()


def test_a_profiles_default_wins_over_what_the_stand_lacks(tmp_path: Path) -> None:
    # An expert wrote it: also on a stand where the recipe cannot run, which the card then
    # says. A default that names no recipe offers the first and says so, as before.
    rough = Profile.load("demo-zeiss-rough")
    for default, offered in (
        ("plate-to-nis", PLATE_TO_NIS),
        ("plate-to-everything", RECIPES[0]),
    ):
        profile = rough.model_copy(
            update={"recipe": rough.recipe.model_copy(update={"default": default})}
        )
        page = PlatePage.closed(profile, tmp_path / f"{default}.json", dry_run=True)
        try:
            assert page.recipe() is offered
            assert bool(page.recipe_problem) == (default == "plate-to-everything")
        finally:
            page.close()


def test_an_unknown_default_offers_the_first_recipe_and_says_so(tmp_path: Path) -> None:
    # The hardware layer checks no recipe name (an older smc refuses the key, a newer
    # profile may name a recipe this one lacks): the page offers the first and says why.
    page = _page(tmp_path, default="plate-to-everything")
    try:
        assert page.recipe() is RECIPES[0]
        assert "plate-to-everything" in page.recipe_problem
        assert RECIPES[0].name in page.recipe_problem
        assert page.recipe_problem in page.view().problems
    finally:
        page.close()


def test_the_choice_is_the_pages_until_the_document_has_a_timeline(
    tmp_path: Path,
) -> None:
    page = _page(tmp_path)
    try:
        assert page.choose_recipe("plate-to-timelapse") == ""

        assert page.recipe() is PLATE_TO_TIMELAPSE
        assert page.choose_recipe("plate-to-nis") == ""
        assert page.recipe() is PLATE_TO_NIS
    finally:
        page.close()


def test_a_name_no_recipe_has_is_refused_and_changes_nothing(tmp_path: Path) -> None:
    page = _page(tmp_path)
    try:
        refused = page.choose_recipe("plate-to-nothing")

        assert refused == RECIPE_CHOICE_UNKNOWN.format(name="plate-to-nothing")
        assert page.recipe() is RECIPES[0]
    finally:
        page.close()


def test_the_choice_is_refused_once_the_document_has_a_timeline(
    tmp_path: Path,
) -> None:
    page = _page(tmp_path)
    try:
        _stamp(tmp_path / "run.json")

        refused = page.choose_recipe("plate-to-timelapse")

        assert refused != ""
        assert PLATE_TO_NIS.title in refused
        assert "new plate" in refused
        assert page.recipe() is PLATE_TO_NIS
    finally:
        page.close()


def test_the_timelines_recipe_wins_over_the_pages_choice(tmp_path: Path) -> None:
    # A restarted process, another tab, a document the bench wrote: the first stamp fixed
    # the recipe, whatever this page's choice or the profile's default says now.
    page = _page(tmp_path, default="plate-to-timelapse")
    try:
        _stamp(tmp_path / "run.json", "plate-to-nis", PLATE_TO_NIS.version)

        assert page.recipe() is PLATE_TO_NIS
        timeline = RunDocument.load(tmp_path / "run.json").recipe
        assert page.recipe_for(timeline) is PLATE_TO_NIS
    finally:
        page.close()


def test_a_new_plate_keeps_the_choice(tmp_path: Path) -> None:
    page = _page(tmp_path)
    try:
        assert page.choose_recipe("plate-to-timelapse") == ""
        _stamp(tmp_path / "run.json", "plate-to-timelapse", PLATE_TO_TIMELAPSE.version)
        assert page.recipe() is PLATE_TO_TIMELAPSE

        page.new_plate()

        # The new document has no timeline: the page's choice is the one it had.
        assert page.recipe() is PLATE_TO_TIMELAPSE
        assert page.choose_recipe("plate-to-nis") == ""
        assert page.recipe() is PLATE_TO_NIS
    finally:
        page.close()


def test_a_timeline_of_an_unknown_recipe_ends_with_no_button(tmp_path: Path) -> None:
    page = _page(tmp_path)
    try:
        _stamp(tmp_path / "run.json", "plate-to-the-moon", 3)
        timeline = RunDocument.load(tmp_path / "run.json").recipe

        # No recipe of this smc follows it: the page has nothing to run, and the folder of
        # such a document is fixed, since a timeline has begun.
        assert page.recipe_for(timeline) is None
        assert page.plate_folder_open is False
        refused = page.choose_recipe("plate-to-timelapse")
        assert "plate-to-the-moon v3" in refused
    finally:
        page.close()


def test_a_timeline_of_the_pages_recipe_is_that_recipe_whatever_its_version(
    tmp_path: Path,
) -> None:
    # The session refuses a version it does not run, in its own words; the page does not
    # decide it, and keeps drawing the recipe it follows.
    page = _page(tmp_path)
    try:
        _stamp(tmp_path / "run.json", "plate-to-nis", PLATE_TO_NIS.version + 5)
        timeline = RunDocument.load(tmp_path / "run.json").recipe

        assert page.recipe_for(timeline) is PLATE_TO_NIS
    finally:
        page.close()


def test_recipe_for_reads_no_file(tmp_path: Path) -> None:
    # The tool's tick holds the timeline it read already (FM-145): asking for the recipe of
    # it must not read the document a second time.
    page = _page(tmp_path)
    try:
        _stamp(tmp_path / "run.json", "plate-to-timelapse", PLATE_TO_TIMELAPSE.version)
        timeline = RunDocument.load(tmp_path / "run.json").recipe
        (tmp_path / "run.json").unlink()

        assert page.recipe_for(timeline) is recipe_named("plate-to-timelapse")
        assert page.recipe_for(None) is RECIPES[0]
    finally:
        page.close()


def test_the_choice_is_refused_while_an_activity_goes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The recipe's first stamp may not be written yet: an activity that goes may be the
    # recipe itself, so the choice waits for it to end (the busy check is the session's own,
    # tested where it lives; here its refusal is what the choice returns).
    page = _page(tmp_path)

    def busy() -> None:
        raise RuntimeError("the recipe is running")

    try:
        monkeypatch.setattr(page.session, "refuse_if_busy", busy)

        refused = page.choose_recipe("plate-to-timelapse")

        assert refused == "the recipe is running"
        assert page.recipe() is RECIPES[0]
    finally:
        page.close()


def test_the_choice_is_refused_when_the_document_cannot_be_read(
    tmp_path: Path,
) -> None:
    # Whether it holds a timeline is not known: the answer is not a guess (FM-169).
    page = _page(tmp_path)
    try:
        (tmp_path / "run.json").write_text("{not json", encoding="utf-8")

        refused = page.choose_recipe("plate-to-timelapse")

        assert refused.startswith("run document: ")
        assert page.recipe() is RECIPES[0]
    finally:
        page.close()


def test_the_profile_default_key_is_checked_by_name_not_by_the_hardware_layer() -> None:
    # The layer accepts any string: a name this smc lacks is the page's finding, not an
    # exception that ends the profile's loading (failures are findings).
    section = RecipeSection(default="a-recipe-from-the-future")

    assert section.default == "a-recipe-from-the-future"
    assert recipe_named(section.default) is None
    assert RecipeSection().default is None


@pytest.mark.parametrize("name", [RECIPES[0].name, RECIPES[1].name])
def test_a_recipes_title_is_what_the_operator_reads_in_the_choice(name: str) -> None:
    found = recipe_named(name)

    assert found is not None
    assert found.title
    assert found.title not in {other.title for other in RECIPES if other is not found}
