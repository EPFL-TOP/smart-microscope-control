"""The operator's tool and the folder of its plate: the row, the lines and the list's path, without a browser (m5 §33 D3, D5, D8, D9, #950).

The page is a real ``PlatePage`` over a fake stand, as ``test_tool_page.py``'s, and the recipe's
timeline is stamped by hand. What the browser draws (the row's look, the red line, *Copy* on a
clipboard, the maps not moving) is ``/ui-check``'s (FM-161): the tests here pin what the view holds
and does, with the press made as a browser makes it (``clicks += 1``, which reaches a disabled
button's handler too, FM-169).
"""

from __future__ import annotations

import dataclasses
import os
import threading
from collections.abc import Iterator
from datetime import date, datetime, timezone
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest
from panel.links import Callback

if os.environ.get("SMC_REQUIRE_UI"):
    import panel as pn  # CI must fail, not skip, when the extra is missing
else:
    pn = pytest.importorskip("panel")

from smc.hardware import Microscope
from smc.hardware.profile import HolderSection, Profile, RecipeSection
from smc.plugins.api import PluginParams, PluginResult, RunContext
from smc.plugins.registry import GROUP
from smc.plugins.slots import NisExportResult
from smc.recipes import PLATE_TO_NIS
from smc.recipes.shape import action_name
from smc.run import StageRecord, StageStatus, write_stage
from smc.run.document import RecipeEvent, RunDocument, append_recipe_event
from smc.testing import FakeCore
from smc.ui import controller
from smc.ui.controller import PlatePage
from smc.ui.guide import RUN_THE_RECIPE
from smc.ui.plate_folder import (
    FOLDER_FIXED,
    FOLDER_HOLDS_FILES,
    FOLDER_SAME,
    FOLDER_USED,
    PlateFolderError,
    human_bytes,
)
from smc.ui.tool import LABEL_PLATE_ON, short_folder
from smc.ui.tool_page import (
    COPY_CODE,
    FILES_LINE,
    FOLDER_LABEL,
    LABEL_COPY,
    LABEL_USE_FOLDER,
    SUGGESTION_NAME,
    WRITTEN_TO,
    ToolView,
)

pytestmark = [
    pytest.mark.filterwarnings(
        "error::DeprecationWarning", "error::PendingDeprecationWarning"
    ),
    # A failure a handler swallowed fails the test that did not expect it (#277).
    pytest.mark.usefixtures("handler_failures"),
    # No verdict here rests on the machine's disk: 1 TB free (#1199).
    pytest.mark.usefixtures("a_disk_with_1_tb_free"),
]

WAIT_S = 10.0
DAY = date(2026, 12, 11)
KEYS = [step.key for step in PLATE_TO_NIS.steps]


class NoParams(PluginParams):
    pass


class NoResult(PluginResult):
    pass


class Slow:
    """Runs until released or stopped: an activity of the bench that holds the page."""

    name = provides = "slow"
    summary = "A test plugin that waits."
    Params = NoParams
    Result = NoResult
    requires: tuple[type, ...] = ()
    reads: tuple[str, ...] = ()
    reads_optional: tuple[str, ...] = ()
    started: ClassVar[threading.Event] = threading.Event()
    release: ClassVar[threading.Event] = threading.Event()

    def run(self, microscope: Any, params: NoParams, ctx: RunContext) -> NoResult:
        Slow.started.set()
        while not Slow.release.is_set():
            ctx.wait_s(0.05)
        return NoResult()


@pytest.fixture(autouse=True)
def _fresh_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(controller, "_today", lambda: DAY)
    Slow.started = threading.Event()
    Slow.release = threading.Event()
    try:
        yield
    finally:
        Slow.release.set()


@pytest.fixture
def runs(tmp_path: Path) -> Path:
    folder = tmp_path / "runs"
    folder.mkdir()
    return folder


@pytest.fixture
def page(runs: Path) -> Iterator[PlatePage]:
    """A closed page over a fake stand, its run document in ``runs``."""
    opened: list[Microscope] = []

    def opener() -> Microscope:
        microscope = Microscope.from_core(
            cast("Any", FakeCore.demo_like()), Profile.demo(), dry_run=False
        )
        opened.append(microscope)
        return microscope

    controller_page = PlatePage.closed(
        Profile.demo(),
        runs / "run.json",
        opener=opener,
        entry_points=[EntryPoint(name="slow", value=f"{__name__}:Slow", group=GROUP)],
    )
    try:
        yield controller_page
    finally:
        controller_page.close()
        controller_page.release()
        for microscope in opened:
            microscope.close()


@pytest.fixture
def recipe_page(runs: Path) -> Iterator[PlatePage]:
    """``page`` with the two objectives of the recipe and a holder: the recipe runs to its first question."""
    opened: list[Microscope] = []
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

    def opener() -> Microscope:
        microscope = Microscope.from_core(
            cast("Any", FakeCore.demo_like()), profile, dry_run=False
        )
        opened.append(microscope)
        return microscope

    controller_page = PlatePage.closed(profile, runs / "run.json", opener=opener)
    try:
        yield controller_page
    finally:
        controller_page.close()
        controller_page.release()
        for microscope in opened:
            microscope.close()


def connect(page: PlatePage) -> None:
    page.connect()
    assert page.join(WAIT_S), "the stand did not open"
    assert page.connected


def stamp(
    page: PlatePage, kind: str, step: str, action: str | None = None, **fields: Any
) -> None:
    append_recipe_event(
        page.run_doc,
        recipe=PLATE_TO_NIS.name,
        version=PLATE_TO_NIS.version,
        event=RecipeEvent(
            utc=datetime.now(timezone.utc),
            kind=kind,  # type: ignore[arg-type]
            step=step,
            action=action,
            **fields,
        ),
    )


def reach(page: PlatePage, step: str) -> None:
    """Every step before ``step`` started and ended done."""
    for key in KEYS[: KEYS.index(step)]:
        stamp(page, "started", key)
        stamp(page, "ended", key, how="done")


def finish(page: PlatePage) -> None:
    reach(page, KEYS[-1])
    stamp(page, "started", KEYS[-1])
    stamp(page, "ended", KEYS[-1], how="done")


def ask(page: PlatePage, step: str, key: str, text: str = "Do it.") -> None:
    """``step`` is reached, its actions before the question done, and the question asked (what ``Ask`` writes)."""
    reach(page, step)
    stamp(page, "started", step)
    (recipe_step,) = [s for s in PLATE_TO_NIS.steps if s.key == step]
    for action in recipe_step.actions:
        name = action_name(action)
        if name.startswith("ask "):
            break
        stamp(page, "started", step, name)
        stamp(page, "ended", step, name, how="done")
    stamp(page, "asked", step, f"ask {key}", text=text)


def shown(page: PlatePage) -> ToolView:
    view = ToolView(page)
    view.tick()
    return view


def update(view: ToolView) -> None:
    view.refresh()
    view.tick()


def press(view: ToolView, typed: str) -> None:
    """Type ``typed`` in the row and press *Use this folder* as a browser does: ``value_input`` first, then the click."""
    view.folder_input.value_input = typed
    view.folder_button.clicks += 1


def _export(page: PlatePage, *, file: str, dry_run: bool = False) -> None:
    then = datetime.now(timezone.utc)
    write_stage(
        page.run_doc,
        StageRecord(
            plugin="nis-export",
            provides="nis-export",
            attempt="e1",
            status=StageStatus.done,
            started_utc=then,
            finished_utc=then,
            profile=Profile.demo().microscope.name,
            dry_run=dry_run,
            smc_version="0",
            params={},
            result=NisExportResult(
                assumed=(), file=file, positions=3, z_mode="none"
            ).model_dump(mode="json"),
        ),
    )


# ---------------------------------------------------------------- the row


def test_the_row_is_on_the_plate_screen_only_and_files_lines_on_the_others(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    view = shown(page)
    folder = page.plate_folder
    assert view.state is not None
    assert view.state.screen == "plate"
    assert view.plate_screen.visible
    assert view.folder_input.value == str(folder)
    assert view.folder_input.label == FOLDER_LABEL
    assert view.folder_button.label == LABEL_USE_FOLDER
    # The row says the folder; the files line is for the screens that have none.
    assert not view.files_line.visible

    # Focus: one short line, the last two components of the folder.
    ask(page, "focus-map", "focus-map")
    update(view)
    assert view.state.screen == "focus"
    assert not view.plate_screen.visible
    assert view.files_line.visible
    assert view.files_line.object == FILES_LINE.format(folder=short_folder(folder))

    # Going: the same line.
    real_status = page.status
    # A context, not ``monkeypatch.undo()``: that would undo the conftest's autouse patches too.
    with monkeypatch.context() as during:
        during.setattr(
            page,
            "status",
            lambda: dataclasses.replace(real_status(), running=RUN_THE_RECIPE),
        )
        view.tick()
        assert view.state.screen == "going"
        assert view.files_line.visible
        assert view.files_line.object == FILES_LINE.format(folder=short_folder(folder))

    # Ended: the whole path.
    stamp(page, "ended", "focus-map", how="stopped", text="Stopped.")
    update(view)
    assert view.state.screen == "ended"
    assert view.files_line.visible
    assert view.files_line.object == FILES_LINE.format(folder=folder)

    # Done: its own line, "Written to", with the whole path; the top line is not drawn twice.
    stamp(page, "ended", "focus-map", how="done")
    for key in KEYS[KEYS.index("focus-map") + 1 :]:
        stamp(page, "started", key)
        stamp(page, "ended", key, how="done")
    update(view)
    assert view.state.screen == "done"
    assert not view.files_line.visible
    assert view.written_line.visible
    assert view.written_line.object == WRITTEN_TO.format(folder=folder)


def test_the_files_line_is_short_on_the_focus_and_going_screens_for_a_long_folder(
    page: PlatePage, runs: Path
) -> None:
    deep = runs / "lab" / "2026" / "plate-2026-12-11-2"
    deep.mkdir(parents=True)
    page.session.new_run(deep / "run.json")
    connect(page)
    ask(page, "focus-map", "focus-map")
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "focus"
    text = view.files_line.object
    assert text == FILES_LINE.format(folder=short_folder(deep))
    assert text.endswith("2026" + os.sep + "plate-2026-12-11-2")
    assert text.startswith("Files: ...")
    assert str(runs) not in text


def test_the_button_is_disabled_when_the_text_is_the_folder_in_use(
    page: PlatePage, tmp_path: Path
) -> None:
    view = shown(page)
    assert view.folder_button.disabled
    assert view.folder_button.description == FOLDER_SAME

    view.folder_input.value_input = str(tmp_path / "other")
    assert not view.folder_button.disabled  # at the keystroke, not at the next tick
    assert view.folder_button.description is None

    view.folder_input.value_input = str(page.plate_folder)
    assert view.folder_button.disabled

    Slow.release.clear()
    connect(page)
    page.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    view.folder_input.value_input = str(tmp_path / "other")
    view.tick()
    assert view.folder_button.disabled
    assert view.folder_button.description == "slow is running"
    Slow.release.set()
    assert page.join(WAIT_S)


def test_a_press_reaches_the_page_with_the_text_as_typed_and_a_success_says_where_and_how_much_room(
    page: PlatePage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The layer test of the typed text: ``value_input`` (what the browser sends at each key)
    # reaches ``choose_plate_folder`` unchanged, quotes and spaces included.
    typed: list[str] = []
    real = page.choose_plate_folder

    def spy(text: str) -> Path:
        typed.append(text)
        return real(text)

    monkeypatch.setattr(page, "choose_plate_folder", spy)
    data = tmp_path / "data"
    data.mkdir()
    chosen = data / "plate A"
    view = shown(page)

    press(view, f'  "{chosen}"  ')

    assert typed == [f'  "{chosen}"  ']
    assert page.plate_folder == chosen
    found = page.last_folder_check
    assert found is not None
    assert found.free_bytes is not None
    assert view.folder_line.visible
    # The profile names no recipe objectives, so no estimate could be made: the free space is
    # said and the note that it is checked against the scan only at the answer follows it.
    assert found.note
    assert view.folder_line.object == (
        FOLDER_USED.format(folder=chosen, free=human_bytes(found.free_bytes))
        + " "
        + found.note
    )
    # A success is not red: its colour is *set* to the page's own, not left out (a browser keeps
    # an inline colour whose key is dropped from ``styles``, which /ui-check showed, FM-161).
    assert view.folder_line.styles["color"] == "inherit"
    # The row shows the new folder and the button waits: the text is the folder in use.
    update(view)
    assert view.folder_input.value == str(chosen)
    assert view.folder_button.disabled
    # The page's warning line is not the row's.
    assert not view.message.visible


def test_the_view_relays_the_pages_refusal_to_its_line(
    page: PlatePage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    typed: list[str] = []
    real = page.choose_plate_folder

    def spy(text: str) -> Path:
        typed.append(text)
        return real(text)

    monkeypatch.setattr(page, "choose_plate_folder", spy)
    full = tmp_path / "data"
    full.mkdir()
    (full / "notes.txt").write_text("a lab's own file", encoding="utf-8")
    view = shown(page)
    before = page.run_doc

    press(view, str(full))

    # The text as typed reached the page, the sentence is the row's red line and not the page's
    # warning line, and nothing moved: the folder in use is the same and no folder was made.
    assert typed == [str(full)]
    suggestion = full / "plate-2026-12-11-1"
    assert view.folder_line.visible
    assert view.folder_line.object == FOLDER_HOLDS_FILES.format(
        folder=full, suggestion=suggestion
    )
    assert view.folder_line.styles["color"] == "#b71c1c"
    assert not view.message.visible
    assert page.run_doc == before
    assert not suggestion.exists()

    # The next success takes the red away by setting the colour back, not by dropping the key:
    # the browser applies ``styles`` key by key and keeps what the new dict no longer names.
    press(view, str(tmp_path / "fresh"))
    assert view.folder_line.styles["color"] == "inherit"
    assert "fresh" in view.folder_line.object
    # And a refusal after a success is red again, whatever the line held before.
    press(view, str(full))
    assert view.folder_line.styles["color"] == "#b71c1c"


def _a_full_folder(tmp_path: Path) -> Path:
    full = tmp_path / "data"
    full.mkdir()
    (full / "notes.txt").write_text("a lab's own file", encoding="utf-8")
    return full


def test_the_suggestion_button_uses_the_suggested_folder(
    page: PlatePage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # m5 §38 D3.3 (#1072, F4): the red line proposes a folder and the operator used to type it.
    # One press types it and runs *Use this folder*'s own check again, so nothing is made without it.
    typed: list[str] = []
    real = page.choose_plate_folder

    def spy(text: str) -> Path:
        typed.append(text)
        return real(text)

    monkeypatch.setattr(page, "choose_plate_folder", spy)
    full = _a_full_folder(tmp_path)
    suggestion = full / "plate-2026-12-11-1"
    view = shown(page)
    assert not view.suggestion_button.visible
    assert view.suggestion_button.css_classes == [SUGGESTION_NAME]

    press(view, str(full))

    assert view.suggestion_button.visible
    assert view.suggestion_button.label == "Use plate-2026-12-11-1"
    # A light button: the one blue button of the screen is the card's, not this one (D1.4).
    assert view.suggestion_button.button_type == "default"
    assert not suggestion.exists()

    view.suggestion_button.clicks += 1

    # The press went through the same check as a typed one, with the suggestion's full path.
    assert typed == [str(full), str(suggestion)]
    assert page.plate_folder == suggestion
    assert page.run_doc.parent == suggestion
    assert suggestion.is_dir()
    # Both of the input's texts say it (FM-341: Panel 1.9 does not carry the server's `value`).
    assert view.folder_input.value == str(suggestion)
    assert view.folder_input.value_input == str(suggestion)
    assert view.folder_line.styles["color"] == "inherit"
    assert str(suggestion) in view.folder_line.object
    assert not view.suggestion_button.visible


def test_the_suggestion_button_makes_the_plates_document_in_the_folder_on_a_held_stand(
    recipe_page: PlatePage, tmp_path: Path
) -> None:
    # The plan's contract: on a held stand the press leaves the plate's question stamped in the
    # suggested folder, as a typed folder does (the closed stand of the test above makes none).
    page = recipe_page
    full = _a_full_folder(tmp_path)
    connect(page)
    view = shown(page)
    press(view, str(full))
    assert view.suggestion_button.visible
    suggestion = full / str(view.suggestion_button.label).removeprefix("Use ")

    view.suggestion_button.clicks += 1
    assert page.join(WAIT_S)
    update(view)

    assert page.run_doc == suggestion / "run.json"
    assert page.run_doc.is_file()
    stamps = RunDocument.load(page.run_doc).recipe
    assert stamps is not None
    assert [event.kind for event in stamps.events][-1] == "asked"


def test_the_suggestion_button_hides_after_a_folder_is_used(
    page: PlatePage, tmp_path: Path
) -> None:
    full = _a_full_folder(tmp_path)
    view = shown(page)
    press(view, str(full))
    assert view.suggestion_button.visible

    press(view, str(tmp_path / "fresh"))

    assert not view.suggestion_button.visible
    assert view._folder_suggestion is None


def test_the_suggestion_button_hides_after_a_refusal_that_suggests_nothing(
    page: PlatePage, tmp_path: Path
) -> None:
    full = _a_full_folder(tmp_path)
    view = shown(page)
    press(view, str(full))
    assert view.suggestion_button.visible

    press(view, "a/relative/folder")

    assert view.folder_line.styles["color"] == "#b71c1c"
    assert not view.suggestion_button.visible


def test_the_suggestion_button_is_taken_away_with_a_new_plate_and_a_stale_press_does_nothing(
    page: PlatePage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    full = _a_full_folder(tmp_path)
    view = shown(page)
    press(view, str(full))
    assert view.suggestion_button.visible
    chosen: list[str] = []
    monkeypatch.setattr(
        page, "choose_plate_folder", lambda text: chosen.append(text) or Path(text)
    )

    view._forget_the_document()

    assert not view.suggestion_button.visible
    # A tab that still shows the button (another tab's refusal came and went) presses on nothing.
    view.suggestion_button.clicks += 1
    assert chosen == []


def test_a_text_that_looks_like_markup_is_said_as_the_characters_it_holds(
    page: PlatePage, tmp_path: Path, browser_text: Any
) -> None:
    # FM-139: the line holds a typed path, which may hold ``<`` and ``&``. The refusal of a
    # relative path says the text as typed and makes no folder, so this holds on a PC whose file
    # system keeps ``<`` out of a name (Windows); the success takes an ``&`` that every one keeps.
    view = shown(page)
    press(view, "<b>&amp; plate")
    assert view.folder_line.visible
    assert "<b>&amp; plate" in view.folder_line.object
    assert "<b>&amp; plate" in browser_text(view.folder_line)

    press(view, f"{tmp_path}/a &amp; plate")
    assert "a &amp; plate" in view.folder_line.object
    assert "a &amp; plate" in browser_text(view.folder_line)


def test_pressing_the_folder_in_use_says_so_and_changes_nothing(
    page: PlatePage,
) -> None:
    view = shown(page)
    before = page.run_doc

    press(view, str(page.plate_folder))

    assert view.folder_line.visible
    assert view.folder_line.object == FOLDER_SAME
    assert view.folder_line.styles["color"] == "inherit"
    assert page.run_doc == before
    assert page.last_folder_check is None


def test_a_press_while_an_activity_goes_is_the_pages_line_and_looks_at_nothing(
    page: PlatePage, tmp_path: Path
) -> None:
    connect(page)
    view = shown(page)
    page.run("slow", [])
    assert Slow.started.wait(WAIT_S)
    typed = tmp_path / "while-it-goes"

    press(view, str(typed))

    assert view.message.visible
    assert view.message.object == "slow is running"
    assert not view.folder_line.visible
    assert not typed.exists()
    Slow.release.set()
    assert page.join(WAIT_S)


def test_a_press_does_nothing_on_a_screen_that_is_not_the_plate_screen(
    page: PlatePage, tmp_path: Path
) -> None:
    # FM-169: the button is drawn for the plate screen; a stale tab presses it on another and
    # the handler reads the state on the server.
    connect(page)
    view = shown(page)
    ask(page, "focus-map", "focus-map")
    update(view)
    assert view.state is not None
    assert view.state.screen == "focus"
    typed = tmp_path / "too-late"
    before = page.run_doc

    press(view, str(typed))

    assert page.run_doc == before
    assert not typed.exists()
    assert not view.folder_line.visible
    assert not view.message.visible
    # And at the plate screen of an answered recipe nothing is offered either: the page refuses.
    with pytest.raises(RuntimeError, match=r"^The recipe has begun"):
        page.choose_plate_folder(str(typed))
    assert FOLDER_FIXED.startswith("The recipe has begun")


def test_a_tick_never_overwrites_what_is_typed_and_a_new_document_resets_it(
    page: PlatePage, tmp_path: Path
) -> None:
    view = shown(page)
    other = ToolView(page)  # a second tab (FM-151)
    other.tick()
    shown_before = view.folder_input.value

    view.folder_input.value_input = "D:/being/typed"
    view.tick()
    view.tick()
    assert view.folder_input.value_input == "D:/being/typed"
    assert view.folder_input.value == shown_before

    # The field loses focus (or Enter is pressed): ``value`` follows the text, and a tick still
    # draws the folder in use only when that changed, not on every pass (FM-145).
    view.folder_input.value = "D:/being/typed"
    view.tick()
    assert view.folder_input.value == "D:/being/typed"
    assert view.folder_input.value_input == "D:/being/typed"

    # This tab said a line of its own (a refusal, in red); another tab then chooses a folder: this
    # tab draws the new document's folder, whatever it held, and says nothing of the last choice.
    chosen = tmp_path / "data" / "plate-A"
    chosen.parent.mkdir()
    (chosen.parent / "notes.txt").write_text("a lab's own file", encoding="utf-8")
    press(view, str(chosen.parent))
    assert view.folder_line.visible
    assert view.folder_line.object
    press(other, str(chosen))
    view.tick()
    assert view.folder_input.value == str(chosen)
    assert view.folder_input.value_input == str(chosen)
    assert not view.folder_line.visible
    assert view.folder_line.object == ""

    # A new plate (any tab's) resets the row to the new document's folder.
    view.folder_input.value_input = "D:/typed/again"
    page.new_plate()
    update(view)
    assert view.folder_input.value == str(page.plate_folder)
    assert view.folder_input.value_input == str(page.plate_folder)


def test_a_new_plate_whose_document_cannot_be_read_shows_nothing_of_the_last_lists_path(
    page: PlatePage,
) -> None:
    # The path is state of a document (FM-322): a new document that a sync client or a virus
    # scanner holds reads as unreadable, so nothing recomputes the path, and only the reset
    # keeps the last plate's list from being offered on the next one.
    connect(page)
    finish(page)
    _export(page, file="nis-export/0123456789ab.xml")
    view = shown(page)
    assert view.state is not None
    assert view.state.screen == "done"
    assert view.list_path_input.value

    page.new_plate()
    page.run_doc.write_text("{ not json", encoding="utf-8")
    assert page.session.document()[1] is not None
    update(view)

    assert view.list_path_input.value == ""
    assert not view.list_row.visible


def test_a_use_posts_the_plates_question_for_a_held_stand_and_not_for_a_closed_one(
    recipe_page: PlatePage, tmp_path: Path
) -> None:
    page = recipe_page
    data = tmp_path / "data"
    data.mkdir()
    # A closed stand: nothing is posted, the first press of *Connect the stand* posts it.
    view = shown(page)
    press(view, str(data / "closed"))
    assert page.plate_folder == data / "closed"
    assert not page.run_doc.exists()

    connect(page)
    view.tick()
    press(view, str(data / "held"))
    assert page.join(WAIT_S)
    update(view)

    assert page.plate_folder == data / "held"
    stamps = RunDocument.load(page.run_doc).recipe
    assert stamps is not None
    assert [event.kind for event in stamps.events][-1] == "asked"
    assert view.state is not None
    assert (view.state.screen, view.state.step) == ("plate", "plate-on")
    # The folder is still open: the question is posted, not answered.
    assert page.plate_folder_open


def test_the_wells_tapped_before_a_use_are_still_chosen_after_it(
    page: PlatePage, tmp_path: Path
) -> None:
    connect(page)
    page.choose_plate("24-well")
    page.select_text("A1:B2")
    wells = page.selection
    view = shown(page)
    data = tmp_path / "data"
    data.mkdir()

    press(view, str(data / "plate-A"))

    assert page.selection == wells
    assert view.wells_line.object == "Wells chosen: " + ", ".join(wells)


# ---------------------------------------------------------------- the answer's check (D8)


def test_a_refused_answer_writes_no_stamp(
    recipe_page: PlatePage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The profile names the recipe's objectives and a holder: a stand that lacks one has no
    # button on its card (m5 §35 D6), and this test presses the plate's.
    page = recipe_page
    connect(page)
    page.choose_plate("24-well")
    page.select_text("A1")
    stamp(page, "started", "stand")
    stamp(page, "ended", "stand", how="done")
    stamp(page, "started", "plate-on")
    stamp(page, "asked", "plate-on", "ask plate-on", text="Is the plate on?")
    view = shown(page)
    assert view.button.label == LABEL_PLATE_ON
    before = len(RunDocument.load(page.run_doc).recipe.events)  # type: ignore[union-attr]
    said = "The disk has 1.0 MB free and this plate needs up to 85.7 MB."

    def refuse() -> None:
        raise PlateFolderError(said)

    # A context, not ``monkeypatch.undo()``: that would undo the conftest's autouse patches too.
    with monkeypatch.context() as refusing:
        refusing.setattr(page, "check_folder_for_the_wells", refuse)
        view.button.clicks += 1

        assert view.message.visible
        assert view.message.object == said
        assert len(RunDocument.load(page.run_doc).recipe.events) == before  # type: ignore[union-attr]
        assert page.status().running is None

    # Checked again at the next press: the folder is fine, and the answer is stamped.
    view.button.clicks += 1
    assert page.join(WAIT_S)
    events = RunDocument.load(page.run_doc).recipe.events  # type: ignore[union-attr]
    assert len(events) > before


# ---------------------------------------------------------------- the done screen (D9)


def test_the_done_screen_shows_the_lists_path_and_copy_holds_the_input(
    page: PlatePage,
) -> None:
    connect(page)
    finish(page)
    _export(page, file="nis-export/0123456789ab.xml")
    view = shown(page)

    assert view.state is not None
    assert view.state.screen == "done"
    expected = str(page.plate_folder / "nis-export" / "0123456789ab.xml")
    assert view.list_row.visible
    assert view.list_path_input.value == expected
    assert view.list_path_input.disabled
    assert view.copy_button.label == LABEL_COPY
    # *Copy* runs in the browser with the disabled input as its argument, so that what is
    # copied is the input's value as the server set it.
    callbacks = Callback.registry[view.copy_button]
    assert len(callbacks) == 1
    assert callbacks[0].args == {"path": view.list_path_input}
    assert list(callbacks[0].code.values()) == [COPY_CODE]
    assert "navigator.clipboard.writeText" in COPY_CODE
    assert "execCommand" in COPY_CODE
    # The link stays what it is, a copy for the browser; the input is the path NIS opens.
    assert view.written_line.object == WRITTEN_TO.format(folder=page.plate_folder)


def test_an_absolute_out_is_the_path_as_it_was_written(page: PlatePage) -> None:
    connect(page)
    finish(page)
    elsewhere = Path(page.plate_folder.anchor) / "nis" / "points.xml"
    _export(page, file=elsewhere.as_posix())
    view = shown(page)

    assert view.list_path_input.value == elsewhere.as_posix() or (
        view.list_path_input.value == str(elsewhere)
    )
    assert view.list_row.visible


def test_no_path_in_a_dry_run_and_none_without_a_record(
    page: PlatePage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(page)
    finish(page)
    view = shown(page)
    # No nis-export record: the folder, and no path to offer.
    assert view.state is not None
    assert view.state.screen == "done"
    assert not view.list_row.visible
    assert view.list_path_input.value == ""
    assert view.written_line.visible

    # A record of a dry run (or a dry-run page) offers none either: no list was written.
    _export(page, file="nis-export/0123456789ab.xml", dry_run=True)
    update(view)
    assert not view.list_row.visible
    status = page.status()
    _export(page, file="nis-export/0123456789ab.xml")
    monkeypatch.setattr(
        page, "status", lambda: dataclasses.replace(status, dry_run=True)
    )
    update(view)
    assert not view.list_row.visible
    assert view.list_path_input.value == ""


def test_a_record_that_did_not_end_done_offers_no_path(page: PlatePage) -> None:
    connect(page)
    finish(page)
    then = datetime.now(timezone.utc)
    write_stage(
        page.run_doc,
        StageRecord(
            plugin="nis-export",
            provides="nis-export",
            attempt="e1",
            status=StageStatus.failed,
            started_utc=then,
            finished_utc=then,
            profile=Profile.demo().microscope.name,
            dry_run=False,
            smc_version="0",
            params={},
            error="the folder cannot be written",
        ),
    )
    view = shown(page)
    assert not view.list_row.visible
    assert view.list_path_input.value == ""
